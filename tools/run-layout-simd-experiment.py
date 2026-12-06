#!/usr/bin/env python3
"""CP-1 stage 13.1: paired scalar/SSE2 layout comparison (timed, no PMU)."""

import argparse
import contextlib
import csv
from datetime import datetime, timezone
import hashlib
import io
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import zipfile

SIZES = (4_096, 1_000_000)
LAYOUTS = ("aos", "soa")
MODES = ("baseline_fields", "scalar_opt", "simd")
FIELDS = ("layout", "events", "passes", "trial", "order_index", "mode",
          "elapsed_ns", "ns_per_charge", "fingerprint")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_sha(path):
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def new_folder(root):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        name = f"simd-experiment-{stamp}" + (f"-{suffix:03d}" if suffix else "")
        folder = root / name
        try:
            folder.mkdir(parents=False, exist_ok=False)
            return folder
        except FileExistsError:
            pass
    raise RuntimeError("Cannot create a unique stage 13.1 results directory")


def command_output(command, timeout=15):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                check=False)
        return result.stdout + result.stderr
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"Unavailable: {error}\n"


def choose_cpu(value):
    allowed = sorted(os.sched_getaffinity(0))
    if not allowed:
        raise RuntimeError("No allowed CPUs")
    if value == "none":
        return None, allowed
    if value == "auto":
        return allowed[0], allowed
    selected = int(value)
    if selected not in allowed:
        raise RuntimeError(f"CPU {selected} is not in allowed affinity set {allowed}")
    return selected, allowed


@contextlib.contextmanager
def pinned_cpu(cpu):
    if cpu is None:
        yield
        return
    original = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {cpu})
    try:
        yield
    finally:
        os.sched_setaffinity(0, original)


def parse_measurements(csv_text, layout, events, passes, trials, rotation):
    reader = csv.DictReader(io.StringIO(csv_text))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError(f"Unexpected benchmark CSV columns {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != len(MODES) * trials:
        raise ValueError(f"Expected {len(MODES) * trials} rows, got {len(rows)}")
    by_mode = {mode: [] for mode in MODES}
    fingerprints = set()
    for trial in range(1, trials + 1):
        for position in range(len(MODES)):
            row = rows[(trial - 1) * len(MODES) + position]
            index = (trial - 1 + rotation + position) % len(MODES)
            expected = (layout, events, passes, trial, position + 1, MODES[index])
            actual = (row["layout"], int(row["events"]), int(row["passes"]),
                      int(row["trial"]), int(row["order_index"]), row["mode"])
            if expected != actual:
                raise ValueError(f"Wrong trial/order/mode: {actual} instead of {expected}")
            elapsed = int(row["elapsed_ns"])
            normalized = float(row["ns_per_charge"])
            if elapsed <= 0 or not math.isfinite(normalized) or normalized <= 0:
                raise ValueError("Invalid time")
            if abs(normalized - elapsed / (events * passes)) > 1e-5:
                raise ValueError("Normalized time differs from elapsed_ns")
            fingerprints.add(int(row["fingerprint"]))
            by_mode[row["mode"]].append(elapsed)
    if len(fingerprints) != 1:
        raise ValueError("The three modes produce different fingerprints")
    return by_mode, next(iter(fingerprints)), rows


def median_of_medians(runs, mode):
    return float(statistics.median([statistics.median(run[mode]) for run in runs]))


def archive_complete(folder, root):
    result = root / f"{folder.name}.zip"
    temporary = root / f".{folder.name}.zip.tmp"
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(root))
        with zipfile.ZipFile(temporary) as check:
            if check.testzip() is not None:
                raise RuntimeError("ZIP integrity check failed")
            if f"{folder.name}/manifest.txt" not in check.namelist():
                raise RuntimeError("Missing manifest in ZIP")
        os.replace(temporary, result)
        return result
    finally:
        temporary.unlink(missing_ok=True)


def run(args):
    if args.build_config != "Release":
        raise RuntimeError("Stage 13.1 requires Release")
    if platform.system() != "Linux":
        raise RuntimeError("Stage 13.1 experiment requires Linux")
    if args.runs < 1 or args.runs > 20 or args.trials < 1 or args.trials > 50:
        raise RuntimeError("Invalid runs/trials")
    if args.target_charges < 1_000_000:
        raise RuntimeError("target-charges must be >= 1000000")
    binary = Path(args.executable).expanduser().resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError("Benchmark binary is not executable")
    root = Path(args.results_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = new_folder(root)
    cpu, allowed = choose_cpu(args.cpu)
    original_hash = file_sha(binary)
    metadata = {
        "series_id": folder.name,
        "started_utc": utc_now(),
        "build_config": args.build_config,
        "compiler": args.compiler,
        "compiler_version": args.compiler_version,
        "cxx_flags": args.cxx_flags,
        "release_flags": args.release_flags,
        "executable_sha256": original_hash,
        "sizes": ",".join(map(str, SIZES)),
        "layouts": ",".join(LAYOUTS),
        "modes": ",".join(MODES),
        "runs_per_case": str(args.runs),
        "trials_per_run": str(args.trials),
        "target_charges": str(args.target_charges),
        "affinity_cpu": str(cpu) if cpu is not None else "unrestricted",
        "expected_processes": str(len(SIZES) * len(LAYOUTS) * args.runs),
        "expected_measurements": str(len(SIZES) * len(LAYOUTS) * args.runs *
                                      args.trials * len(MODES)),
        "simd_fast_path": "q,p <= INT32_MAX; f >= 0; two packed uint32 products",
        "simd_fast_path_fraction_in_benchmark": "1.0 (by input construction)",
        "input": "q=1+i%23,p=50+(i*17)%10000,f=(i%11)*13",
        "pmu_status": "not measured; timed stage 13.1 pilot",
    }

    def write_manifest(status, failure=""):
        metadata["status"] = status
        if failure:
            metadata["failure"] = str(failure).replace("\n", " ")[:600]
        if status == "complete":
            metadata["finished_utc"] = utc_now()
        (folder / "manifest.txt").write_text(
            "".join(f"{key}={value}\n" for key, value in metadata.items()), encoding="utf-8")

    write_manifest("incomplete")
    governor_path = Path(f"/sys/devices/system/cpu/cpu{cpu or 0}/cpufreq/scaling_governor")
    governor = governor_path.read_text(encoding="utf-8").strip() if governor_path.is_file() else "unavailable"
    system = (
        f"hostname={platform.node()}\nplatform={platform.platform()}\n"
        f"kernel={platform.release()}\npython={sys.version.split()[0]}\n"
        f"allowed_cpu_set={allowed}\nselected_cpu={cpu}\n"
        f"cpu_governor={governor}\nbinary={binary}\nbinary_sha256={original_hash}\n"
        "\n[lscpu]\n" + command_output(["lscpu"])
        + "\n[compiler]\n" + command_output([args.compiler, "--version"])
    )
    (folder / "system.txt").write_text(system, encoding="utf-8")

    try:
        disassembly = subprocess.run([args.objdump, "-d", "-C", "--no-show-raw-insn",
                                      str(binary)], capture_output=True, text=True,
                                     timeout=20, check=False)
        if disassembly.returncode != 0:
            raise RuntimeError("objdump failed: " + disassembly.stderr[:500])
        (folder / "disassembly.txt").write_text(disassembly.stdout, encoding="utf-8")
        mul_count = len(re.findall(r"\b(?:v?pmuludq)\b", disassembly.stdout))
        if mul_count < 1:
            raise RuntimeError("No SIMD packed 32x32 -> 64 multiplication found in executable")
        metadata["pmuludq_instructions_in_disassembly"] = str(mul_count)
        write_manifest("incomplete")

        collected = {}
        all_hashes = {}
        all_rows = []
        processes = 0
        for events in SIZES:
            passes = (args.target_charges + events - 1) // events
            for number in range(1, args.runs + 1):
                # Alternate layout order and rotate modes by trial.
                layouts = LAYOUTS if number % 2 else tuple(reversed(LAYOUTS))
                for layout in layouts:
                    rotation = (number - 1) % len(MODES)
                    stem = f"n{events:08d}-{layout}-run{number:02d}"
                    command = [str(binary), "--layout", layout, "--events", str(events),
                               "--passes", str(passes), "--trials", str(args.trials),
                               "--rotation", str(rotation)]
                    print(f"Stage 13.1: {stem} ({events * passes} charges/trial)", flush=True)
                    with pinned_cpu(cpu):
                        result = subprocess.run(command, capture_output=True, text=True,
                                                timeout=300, check=False)
                    (folder / f"{stem}.csv").write_text(result.stdout, encoding="utf-8")
                    (folder / f"{stem}.stderr.txt").write_text(result.stderr, encoding="utf-8")
                    if result.returncode != 0:
                        raise RuntimeError(f"{stem}: exit={result.returncode}; see stderr")
                    times, fingerprint, rows = parse_measurements(result.stdout, layout,
                                                                events, passes, args.trials,
                                                                rotation)
                    if events in all_hashes and all_hashes[events] != fingerprint:
                        raise RuntimeError(f"AoS/SoA fingerprints differ at N={events}")
                    all_hashes[events] = fingerprint
                    collected.setdefault((events, layout), []).append(times)
                    all_rows.extend(rows)
                    processes += 1
                    if file_sha(binary) != original_hash:
                        raise RuntimeError("Executable changed during experiment")

        required = len(SIZES) * len(LAYOUTS) * args.runs
        required_rows = required * len(MODES) * args.trials
        if processes != required or len(all_rows) != required_rows:
            raise RuntimeError("Incorrect number of processes or measurements")

        median_times = {}
        with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["events", "layout", "mode", "runs", "trials_per_run",
                             "passes", "charges_per_trial", "median_elapsed_ms",
                             "median_ns_per_charge", "speedup_vs_baseline",
                             "speedup_vs_scalar_opt"])
            for events in SIZES:
                passes = (args.target_charges + events - 1) // events
                for layout in LAYOUTS:
                    runs = collected[(events, layout)]
                    medians = {mode: median_of_medians(runs, mode) for mode in MODES}
                    for mode in MODES:
                        elapsed = medians[mode]
                        median_times[(events, layout, mode)] = elapsed
                        writer.writerow([events, layout, mode, args.runs, args.trials, passes,
                                         events * passes, f"{elapsed/1e6:.6f}",
                                         f"{elapsed/(events*passes):.6f}",
                                         f"{medians['baseline_fields']/elapsed:.6f}",
                                         f"{medians['scalar_opt']/elapsed:.6f}"])

        with (folder / "run_medians.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["events", "layout", "run", "mode", "median_elapsed_ns",
                             "median_ns_per_charge"])
            for (events, layout), runs in collected.items():
                passes = (args.target_charges + events - 1) // events
                for i, times in enumerate(runs, 1):
                    for mode in MODES:
                        duration = float(statistics.median(times[mode]))
                        writer.writerow([events, layout, i, mode, f"{duration:.1f}",
                                         f"{duration/(events*passes):.6f}"])

        with (folder / "comparison.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["events", "mode", "aos_ns_per_charge", "soa_ns_per_charge",
                             "soa_over_aos", "aos_over_soa"])
            for events in SIZES:
                passes = (args.target_charges + events - 1) // events
                charges = events * passes
                for mode in MODES:
                    aos = median_times[(events, "aos", mode)]
                    soa = median_times[(events, "soa", mode)]
                    writer.writerow([events, mode, f"{aos/charges:.6f}",
                                     f"{soa/charges:.6f}", f"{soa/aos:.6f}",
                                     f"{aos/soa:.6f}"])

        write_manifest("complete")
        archive = archive_complete(folder, root)
        print(f"Stage 13.1 complete: {processes} processes, {len(all_rows)} measurements")
        print(f"Raw results: {folder}")
        print(f"Ready-to-transfer ZIP: {archive}")
    except Exception as error:
        write_manifest("incomplete", str(error))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--build-config", required=True)
    parser.add_argument("--objdump", default="objdump")
    parser.add_argument("--compiler", default="g++")
    parser.add_argument("--compiler-version", default="unknown")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--target-charges", type=int, default=5_000_000)
    parser.add_argument("--cpu", default="auto")
    args = parser.parse_args()
    try:
        run(args)
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Stage 13.1 failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
