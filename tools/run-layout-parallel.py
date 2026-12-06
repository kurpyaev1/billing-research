#!/usr/bin/env python3
"""CP-1 stage 14. Hardware-pinned multithread scaling on the Mac mini.

Uses only Python's standard library. The normal mode requires the exact
reported Mac mini topology. --development is for infrastructure validation
only and NEVER yields an accepted hardware-result manifest.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import itertools
import os
import pathlib
import statistics
import subprocess
import sys
import zipfile
from datetime import datetime, timezone

LAYOUTS = ("aos", "soa")
KERNELS = ("scalar_opt", "simd")
PROFILES = ("single", "two_cores", "smt_siblings", "four_threads")
REQUIRED_COLUMNS = (
    "layout", "kernel", "profile", "events", "passes", "threads", "cpus",
    "pinned", "elapsed_ns", "ns_per_charge",
    "million_charges_per_second", "fingerprint",
)


def args_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=pathlib.Path, required=True)
    parser.add_argument("--results-dir", type=pathlib.Path, required=True)
    parser.add_argument("--build-config", required=True)
    parser.add_argument("--compiler", default="unknown")
    parser.add_argument("--compiler-version", default="unknown")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--small-events", type=int, default=1_000_000)
    parser.add_argument("--large-events", type=int, default=10_000_000)
    parser.add_argument("--small-passes", type=int, default=48)
    parser.add_argument("--large-passes", type=int, default=8)
    parser.add_argument("--cpu-map", default="0,1,2,3")
    parser.add_argument("--development", action="store_true", help="Internal validation, not hardware evidence")
    return parser


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_file(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return "unavailable"


def command_output(command: list[str]) -> str:
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
        return (proc.stdout + proc.stderr).strip() if proc.returncode == 0 else f"unavailable (exit={proc.returncode})"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}"


def cpu_topology(cpus: tuple[int, int, int, int], development: bool) -> dict[int, tuple[int, int]]:
    if sys.platform != "linux" or not hasattr(os, "sched_getaffinity"):
        raise RuntimeError("Stage 14 must run on native Linux")
    allowed = os.sched_getaffinity(0)
    if any(cpu not in allowed for cpu in cpus):
        raise RuntimeError(f"Requested CPUs {cpus} not in allowed affinity set {sorted(allowed)}")
    if len(set(cpus)) != 4:
        raise RuntimeError("Four distinct logical CPU IDs are required")
    topo = {}
    for cpu in cpus:
        root = pathlib.Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        package = int(read_file(root / "physical_package_id"))
        core = int(read_file(root / "core_id"))
        topo[cpu] = (package, core)
    c0, c1, c2, c3 = cpus
    valid = topo[c0] == topo[c2] and topo[c1] == topo[c3] and topo[c0] != topo[c1]
    valid = valid and topo[c0][0] == topo[c1][0]
    if not valid and not development:
        raise RuntimeError(
            "CPU topology differs from Mac mini: expected CPUs 0/2 on one "
            "physical core and CPUs 1/3 on another. No hardware series created."
        )
    return topo


def profiles(cpus: tuple[int, int, int, int]) -> dict[str, tuple[int, ...]]:
    c0, c1, c2, c3 = cpus
    return {"single": (c0,), "two_cores": (c0, c1),
            "smt_siblings": (c0, c2), "four_threads": (c0, c1, c2, c3)}


def read_measurement(raw: str, expected: dict, cpu_tuple: tuple[int, ...]) -> dict:
    reader = csv.DictReader(io.StringIO(raw))
    if reader.fieldnames != list(REQUIRED_COLUMNS):
        raise RuntimeError(f"Unexpected benchmark CSV columns: {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != 1:
        raise RuntimeError("Benchmark must return exactly one measurement")
    row = rows[0]
    for key in ("layout", "kernel", "profile"):
        if row[key] != expected[key]:
            raise RuntimeError(f"Wrong {key}: {row[key]} != {expected[key]}")
    for key in ("events", "passes"):
        if int(row[key]) != expected[key]:
            raise RuntimeError(f"Wrong {key}")
    if int(row["threads"]) != len(cpu_tuple) or int(row["pinned"]) != 1:
        raise RuntimeError("Invalid worker count or missing affinity verification")
    if row["cpus"] != ";".join(map(str, cpu_tuple)):
        raise RuntimeError("Unexpected CPU mapping")
    ns = int(row["elapsed_ns"])
    if ns <= 0 or int(row["fingerprint"]) < 0:
        raise RuntimeError("Invalid elapsed time or fingerprint")
    total = int(row["events"]) * int(row["passes"])
    if abs(float(row["ns_per_charge"]) - ns / total) > 0.000002:
        raise RuntimeError("Reported ns_per_charge inconsistent with elapsed_ns")
    if abs(float(row["million_charges_per_second"]) - total * 1000 / ns) > 0.00001:
        raise RuntimeError("Reported throughput inconsistent with elapsed_ns")
    return row


def write_csv(path: pathlib.Path, fieldnames: list[str], rows: list[dict]):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def free_mem_kib() -> int | None:
    try:
        for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def main() -> int:
    args = args_parser().parse_args()
    if args.build_config != "Release":
        raise RuntimeError(f"Stage 14 requires Release, received {args.build_config}")
    if args.runs < 1 or args.runs > 20:
        raise RuntimeError("--runs must be in 1..20")
    if not args.development and (args.runs != 5 or
                                 (args.small_events, args.large_events) != (1_000_000, 10_000_000) or
                                 (args.small_passes, args.large_passes) != (48, 8) or
                                 args.cpu_map != "0,1,2,3"):
        raise RuntimeError("Normal hardware series uses fixed Mac mini parameters; custom values require --development")
    for event_count, passes in ((args.small_events, args.small_passes),
                                (args.large_events, args.large_passes)):
        if not (256 <= event_count <= 10_000_000 and 1 <= passes <= 100_000):
            raise RuntimeError("Invalid experimental event/pass count")
    binary = args.executable.resolve(strict=True)
    if not os.access(binary, os.X_OK):
        raise RuntimeError("Benchmark is not executable")
    root = args.results_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    cpu_parts = tuple(int(part) for part in args.cpu_map.split(","))
    if len(cpu_parts) != 4:
        raise RuntimeError("--cpu-map must contain four CPU numbers")
    cpu_parts = (cpu_parts[0], cpu_parts[1], cpu_parts[2], cpu_parts[3])
    topology = cpu_topology(cpu_parts, args.development)
    cpu_model = "unknown"
    try:
        cpu_info = pathlib.Path("/proc/cpuinfo").read_text(encoding="utf-8")
        for line in cpu_info.splitlines():
            if line.startswith("model name"):
                cpu_model = line.partition(":")[2].strip()
                break
    except OSError:
        pass
    if not args.development and "i5-3210M" not in cpu_model:
        raise RuntimeError(f"Unexpected CPU model {cpu_model!r}: stage 14 requires physical Mac mini i5-3210M")
    mapping = profiles(cpu_parts)
    available_kib = free_mem_kib()
    if args.large_events >= 10_000_000 and available_kib is not None and available_kib < 1_000_000:
        raise RuntimeError(
            f"MemAvailable={available_kib} KiB; 10M workload needs around 610 MiB of arrays. "
            "Avoid swapping; free memory before the hardware experiment."
        )
    baseline_sha = sha256(binary)
    now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suffix = "-development" if args.development else ""
    folder = root / f"parallel-{now}{suffix}"
    if folder.exists():
        raise RuntimeError(f"Result directory already exists: {folder}")
    folder.mkdir()
    manifest = {
        "stage": "14", "series_id": folder.name, "created_utc": datetime.now(timezone.utc).isoformat(),
        "build_config": args.build_config, "compiler": args.compiler,
        "compiler_version": args.compiler_version, "cxx_flags": args.cxx_flags,
        "release_flags": args.release_flags, "binary": str(binary),
        "binary_sha256": baseline_sha, "logical_cpu_map": args.cpu_map,
        "cpu_model": cpu_model,
        "topology_verified": "0" if args.development else "1",
        "development": "1" if args.development else "0", "runs": str(args.runs),
        "sizes": f"{args.small_events};{args.large_events}",
        "passes": f"{args.small_passes};{args.large_passes}",
        "expected_processes": str(args.runs * 2 * len(LAYOUTS) * len(KERNELS) * len(PROFILES)),
        "measured_processes": "0", "failure": "none",
    }

    def write_manifest(status: str) -> None:
        text = "\n".join(f"{key}={value}" for key, value in (list(manifest.items()) + [("status", status)])) + "\n"
        (folder / "manifest.txt").write_text(text, encoding="utf-8")

    write_manifest("incomplete")
    topo_lines = [{"logical_cpu": cpu, "socket": topology[cpu][0], "core": topology[cpu][1]}
                  for cpu in cpu_parts]
    write_csv(folder / "topology.csv", ["logical_cpu", "socket", "core"], topo_lines)
    (folder / "system.txt").write_text(
        f"date_utc={datetime.now(timezone.utc).isoformat()}\n"
        f"binary_sha256={baseline_sha}\n"
        f"MemAvailable_kib={available_kib}\n"
        f"cpu_map={args.cpu_map}\n"
        "\n[uname]\n" + command_output(["uname", "-a"]) + "\n"
        "\n[lscpu]\n" + command_output(["lscpu"]) + "\n"
        "\n[lscpu topology]\n" + command_output(["lscpu", "-e=CPU,CORE,SOCKET,ONLINE"]) + "\n"
        "\n[governors]\n" + "\n".join(
            f"cpu{cpu}=" + read_file(pathlib.Path(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_governor"))
            for cpu in cpu_parts) + "\n",
        encoding="utf-8",
    )
    all_rows: list[dict] = []
    fingerprints: dict[int, str] = {}
    total_expected = int(manifest["expected_processes"])
    try:
        work_sizes = ((args.small_events, args.small_passes),
                      (args.large_events, args.large_passes))
        for run in range(1, args.runs + 1):
            families = list(itertools.product(work_sizes, LAYOUTS, KERNELS))
            shift = (run - 1) % len(families)
            if run % 2 == 0:
                families.reverse()
            families = families[shift:] + families[:shift]
            for family_index, ((events, passes), layout, kernel) in enumerate(families):
                shift_profile = (run + family_index - 1) % len(PROFILES)
                rotated_profiles = PROFILES[shift_profile:] + PROFILES[:shift_profile]
                for profile in rotated_profiles:
                    cpus = mapping[profile]
                    stem = f"n{events:08d}-{layout}-{kernel}-{profile}-run{run:02d}"
                    command = [str(binary), "--layout", layout, "--kernel", kernel,
                               "--profile", profile, "--events", str(events),
                               "--passes", str(passes), "--cpus", ",".join(map(str, cpus))]
                    print(f"Stage 14 ({len(all_rows)+1}/{total_expected}): {stem}", flush=True)
                    proc = subprocess.run(command, capture_output=True, text=True,
                                          timeout=180, check=False)
                    (folder / f"{stem}.csv").write_text(proc.stdout, encoding="utf-8")
                    (folder / f"{stem}.stderr.txt").write_text(proc.stderr, encoding="utf-8")
                    if proc.returncode != 0:
                        raise RuntimeError(f"{stem}: exit={proc.returncode}: {proc.stderr.strip()[:400]}")
                    expected = {"layout": layout, "kernel": kernel, "profile": profile,
                                "events": events, "passes": passes}
                    row = read_measurement(proc.stdout, expected, cpus)
                    if events in fingerprints and fingerprints[events] != row["fingerprint"]:
                        raise RuntimeError(f"Reference fingerprint mismatch for N={events}: {stem}")
                    fingerprints[events] = row["fingerprint"]
                    all_rows.append({"run": run, **row})
                    manifest["measured_processes"] = str(len(all_rows))
                    if sha256(binary) != baseline_sha:
                        raise RuntimeError("Benchmark binary changed during experiment")
        if len(all_rows) != total_expected:
            raise RuntimeError("Incorrect number of results")

        raw_fields = ["run", *REQUIRED_COLUMNS]
        write_csv(folder / "summary.csv", raw_fields, all_rows)
        medians = {}
        median_rows = []
        for events, layout, kernel, profile in itertools.product(
            (args.small_events, args.large_events), LAYOUTS, KERNELS, PROFILES):
            selected = [int(row["elapsed_ns"]) for row in all_rows
                        if int(row["events"]) == events and row["layout"] == layout
                        and row["kernel"] == kernel and row["profile"] == profile]
            if len(selected) != args.runs:
                raise RuntimeError("Incomplete group in summary")
            median_ns = statistics.median(selected)
            medians[(events, layout, kernel, profile)] = median_ns
            passes = args.small_passes if events == args.small_events else args.large_passes
            median_rows.append({"events": events, "layout": layout, "kernel": kernel,
                                "profile": profile, "threads": len(mapping[profile]),
                                "runs": args.runs, "passes": passes,
                                "median_elapsed_ns": int(median_ns),
                                "median_ns_per_charge": f"{median_ns/(events*passes):.7f}",
                                "median_throughput_million_per_s": f"{events*passes*1000/median_ns:.7f}",
                                "speedup_vs_single": "", "efficiency": ""})
        for item in median_rows:
            base = medians[(item["events"], item["layout"], item["kernel"], "single")]
            ratio = base / item["median_elapsed_ns"]
            item["speedup_vs_single"] = f"{ratio:.6f}"
            item["efficiency"] = f"{ratio/item['threads']:.6f}"
        median_fields = list(median_rows[0].keys())
        write_csv(folder / "medians.csv", median_fields, median_rows)
        # Within-round pairs allow inspection of variation rather than just a ratio of medians.
        paired = []
        by_key = {(int(row["events"]), row["layout"], row["kernel"], int(row["run"]), row["profile"]):
                  int(row["elapsed_ns"]) for row in all_rows}
        for events, layout, kernel, run in itertools.product(
            (args.small_events, args.large_events), LAYOUTS, KERNELS, range(1, args.runs+1)):
            base = by_key[(events, layout, kernel, run, "single")]
            for profile in PROFILES:
                cur = by_key[(events, layout, kernel, run, profile)]
                paired.append({"events": events, "layout": layout, "kernel": kernel,
                               "run": run, "profile": profile,
                               "threads": len(mapping[profile]),
                               "single_elapsed_ns": base, "elapsed_ns": cur,
                               "paired_speedup": f"{base/cur:.6f}",
                               "paired_efficiency": f"{base/cur/len(mapping[profile]):.6f}"})
        write_csv(folder / "pairwise.csv", list(paired[0].keys()), paired)
        manifest["fingerprint_small"] = fingerprints[args.small_events]
        manifest["fingerprint_large"] = fingerprints[args.large_events]
        manifest["finished_utc"] = datetime.now(timezone.utc).isoformat()
        write_manifest("development_complete" if args.development else "complete")
        archive = folder.with_suffix(".zip")
        if archive.exists():
            raise RuntimeError("Refusing to overwrite an existing ZIP")
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6) as handle:
            for file in sorted(folder.rglob("*")):
                if file.is_file():
                    handle.write(file, arcname=str(file.relative_to(root)))
        print(f"COMPLETE: {folder} ({len(all_rows)} independent processes)")
        print(f"ARCHIVE: {archive}")
        return 0
    except Exception as exc:
        manifest["failure"] = str(exc)
        manifest["finished_utc"] = datetime.now(timezone.utc).isoformat()
        write_manifest("incomplete")
        print(f"FAILED: {folder}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"CP-1 stage 14 setup failed: {exc}", file=sys.stderr)
        raise SystemExit(2)
