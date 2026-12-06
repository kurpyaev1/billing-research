#!/usr/bin/env python3
"""CP-1 stage 10: gated Linux PMU sweep over cache-sized working sets.

This records raw perf output; hardware values must only be obtained on the
physical machine. It never writes to the older experiment directories.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Iterator


VARIANTS = ("aos_values", "soa_values")
PMU_EVENTS = ("cycles:u", "instructions:u", "cache-misses:u")
SIZES = (256, 512, 1024, 2048, 4096, 8192, 16384, 65536,
         98304, 131072, 1_000_000, 10_000_000)
BENCHMARK_FIELDS = ("variant", "events", "passes", "elapsed_ns", "fingerprint")
SUMMARY_FIELDS = (
    "round", "order_in_round", "variant", "events", "active_bytes",
    "passes", "total_charges", "elapsed_ns", "fingerprint",
    "ns_per_charge", "mcharges_per_sec", "cycles", "instructions", "cache_misses",
    "ipc", "cycles_per_charge", "instructions_per_charge",
    "cache_misses_per_charge", "cycles_running_pct",
    "instructions_running_pct", "cache_misses_running_pct",
)
MEDIAN_FIELDS = (
    "events", "active_bytes", "variant", "runs", "passes", "total_charges",
    "median_elapsed_ns", "min_elapsed_ns", "max_elapsed_ns",
    "median_ns_per_charge", "median_mcharges_per_sec", "median_cycles_per_charge",
    "median_instructions_per_charge", "median_cache_misses_per_charge",
    "median_ipc", "median_cache_misses_running_pct",
)
COMPARE_FIELDS = (
    "events", "active_bytes", "aos_median_ns_per_charge",
    "soa_median_ns_per_charge", "soa_vs_aos_pct", "aos_speedup",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_output(command: list[str], timeout: int = 15) -> str:
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                 check=False)
        if process.returncode == 0:
            return process.stdout
        return "unavailable (exit=%d): %s\n" % (process.returncode, process.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}\n"


def optional_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return "NA"


def cpu_model() -> str:
    for line in optional_file(Path("/proc/cpuinfo")).splitlines():
        if line.startswith("model name") and ":" in line:
            return line.partition(":")[2].strip()
    return "NA"


def cache_metadata(cpu: int) -> str:
    lines: list[str] = []
    root = Path(f"/sys/devices/system/cpu/cpu{cpu}/cache")
    for cache in sorted(root.glob("index*")):
        data = ",".join(f"{field}={optional_file(cache / field)}" for field in
                        ("level", "type", "size", "coherency_line_size", "shared_cpu_list"))
        lines.append(f"{cache.name}: {data}")
    return "\n".join(lines) if lines else "unavailable"


def new_directory(root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        name = f"cache-sweep-{stamp}" + (f"-{suffix:03d}" if suffix else "")
        directory = root / name
        try:
            directory.mkdir()
            return directory
        except FileExistsError:
            continue
    raise RuntimeError("Cannot reserve results directory")


def parse_program(stdout: str, variant: str, events: int, passes: int) -> dict[str, str]:
    reader = csv.DictReader(io.StringIO(stdout))
    if tuple(reader.fieldnames or ()) != BENCHMARK_FIELDS:
        raise ValueError(f"Unexpected benchmark CSV header: {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != 1:
        raise ValueError(f"Expected 1 benchmark CSV row, got {len(rows)}")
    row = rows[0]
    if row["variant"] != variant or row["events"] != str(events) or row["passes"] != str(passes):
        raise ValueError(f"Unexpected benchmark parameters: {row}")
    if int(row["elapsed_ns"]) <= 0 or int(row["fingerprint"]) < 0:
        raise ValueError("Invalid benchmark duration/fingerprint")
    return row


def numeric_or_na(value: str) -> str:
    if value.startswith("<") or value == "" or value.lower() in {
            "not supported", "not counted", "n/a", "na"}:
        return "NA"
    try:
        number = Decimal(value)
    except InvalidOperation:
        return "NA"
    if not number.is_finite() or number < 0:
        return "NA"
    return str(number)


def parse_perf(raw: str) -> dict[str, tuple[str, str]]:
    counters = {event: ("NA", "NA") for event in PMU_EVENTS}
    seen: set[str] = set()
    for row in csv.reader(io.StringIO(raw), delimiter=","):
        if len(row) < 3 or row[0].lstrip().startswith("#"):
            continue
        event = row[2].strip()
        if event not in counters:
            continue
        if event in seen:
            raise ValueError(f"Duplicate PMU event {event}")
        seen.add(event)
        value = numeric_or_na(row[0].strip())
        running_pct = numeric_or_na(row[4].strip()) if len(row) > 4 else "NA"
        if running_pct != "NA" and Decimal(running_pct) > 100:
            raise ValueError(f"Invalid running percentage for {event}")
        counters[event] = (value, running_pct)
    if seen != set(PMU_EVENTS):
        raise ValueError(f"Missing PMU events: {sorted(set(PMU_EVENTS) - seen)}")
    return counters


def ratio(numerator: str, denominator: int | str, precision: int = 9) -> str:
    if numerator == "NA":
        return "NA"
    number = Decimal(denominator)
    if number == 0:
        return "NA"
    return f"{Decimal(numerator) / number:.{precision}f}"


def passes_for_size(size: int, target_charges: int) -> int:
    # Equal work, not equal iteration count. Max 100000 passes is enforced in C++.
    return max(1, (target_charges + size - 1) // size)


@contextmanager
def pinned_cpu(cpu: int | None) -> Iterator[None]:
    if cpu is None:
        yield
        return
    original = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {cpu})
    try:
        yield
    finally:
        os.sched_setaffinity(0, original)


def one_run(perf: str, binary: Path, folder: Path, variant: str, events: int,
            passes: int, round_index: int, order_index: int,
            cpu: int | None) -> dict[str, str]:
    stem = f"n{events:08d}-{variant}-r{round_index:02d}"
    perf_csv = folder / f"{stem}.perf.csv"
    bench_csv = folder / f"{stem}.benchmark.csv"
    diagnostics = folder / f"{stem}.stderr.txt"

    with tempfile.TemporaryDirectory(prefix="cp1-cache-sweep-") as temporary:
        ctl = Path(temporary) / "control.fifo"
        ack = Path(temporary) / "ack.fifo"
        os.mkfifo(ctl, 0o600)
        os.mkfifo(ack, 0o600)
        # Pre-open read/write endpoints to avoid FIFO open-order deadlocks.
        held_ctl = os.open(ctl, os.O_RDWR | os.O_NONBLOCK)
        held_ack = os.open(ack, os.O_RDWR | os.O_NONBLOCK)
        try:
            command = [
                perf, "stat", "--delay=-1", f"--control=fifo:{ctl},{ack}",
                "-x,", "-o", str(perf_csv), "-e", ",".join(PMU_EVENTS), "--",
                str(binary), "--variant", variant, "--events", str(events),
                "--passes", str(passes), "--perf-control", str(ctl),
                "--perf-ack", str(ack),
            ]
            try:
                with pinned_cpu(cpu):
                    process = subprocess.run(command, text=True, capture_output=True,
                                             check=False, timeout=240)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"{stem}: profiling timed out after 240s") from exc
        finally:
            os.close(held_ack)
            os.close(held_ctl)

    bench_csv.write_text(process.stdout, encoding="utf-8")
    diagnostics.write_text(process.stderr, encoding="utf-8")
    if process.returncode != 0:
        raise RuntimeError(f"{stem}: perf/benchmark exit={process.returncode}; see {diagnostics}")
    program = parse_program(process.stdout, variant, events, passes)
    if not perf_csv.is_file():
        raise RuntimeError(f"{stem}: perf did not save raw counter CSV")
    counters = parse_perf(perf_csv.read_text(encoding="utf-8", errors="replace"))
    cycles, cycles_pct = counters["cycles:u"]
    instructions, instructions_pct = counters["instructions:u"]
    misses, misses_pct = counters["cache-misses:u"]
    if cycles == "NA" or instructions == "NA" or Decimal(cycles) <= 0:
        raise RuntimeError(f"{stem}: cycles/instructions unavailable; see {perf_csv}")

    total = events * passes
    return {
        "round": str(round_index), "order_in_round": str(order_index),
        "variant": variant, "events": str(events),
        "active_bytes": str(events * 32), "passes": str(passes),
        "total_charges": str(total), "elapsed_ns": program["elapsed_ns"],
        "fingerprint": program["fingerprint"],
        "ns_per_charge": ratio(program["elapsed_ns"], total),
        "mcharges_per_sec": ratio(str(total * 1000), program["elapsed_ns"], 6),
        "cycles": cycles, "instructions": instructions, "cache_misses": misses,
        "ipc": ratio(instructions, cycles),
        "cycles_per_charge": ratio(cycles, total),
        "instructions_per_charge": ratio(instructions, total),
        "cache_misses_per_charge": ratio(misses, total, 12),
        "cycles_running_pct": cycles_pct,
        "instructions_running_pct": instructions_pct,
        "cache_misses_running_pct": misses_pct,
    }


def write_tables(folder: Path, rows: list[dict[str, str]], sizes: tuple[int, ...],
                 runs: int) -> None:
    with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    medians: dict[tuple[int, str], dict[str, str]] = {}
    with (folder / "medians.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MEDIAN_FIELDS)
        writer.writeheader()
        for n in sizes:
            for variant in VARIANTS:
                selected = [r for r in rows if r["events"] == str(n)
                            and r["variant"] == variant]
                if len(selected) != runs:
                    raise RuntimeError(f"Missing runs for {n} / {variant}")

                def median(key: str) -> str:
                    raw = [r[key] for r in selected]
                    return "NA" if "NA" in raw else str(statistics.median(Decimal(v) for v in raw))

                output = {
                    "events": str(n), "active_bytes": str(n * 32),
                    "variant": variant, "runs": str(len(selected)),
                    "passes": selected[0]["passes"],
                    "total_charges": selected[0]["total_charges"],
                    "median_elapsed_ns": median("elapsed_ns"),
                    "min_elapsed_ns": str(min(int(r["elapsed_ns"]) for r in selected)),
                    "max_elapsed_ns": str(max(int(r["elapsed_ns"]) for r in selected)),
                    "median_ns_per_charge": median("ns_per_charge"),
                    "median_mcharges_per_sec": median("mcharges_per_sec"),
                    "median_cycles_per_charge": median("cycles_per_charge"),
                    "median_instructions_per_charge": median("instructions_per_charge"),
                    "median_cache_misses_per_charge": median("cache_misses_per_charge"),
                    "median_ipc": median("ipc"),
                    "median_cache_misses_running_pct": median("cache_misses_running_pct"),
                }
                medians[(n, variant)] = output
                writer.writerow(output)

    with (folder / "comparison.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COMPARE_FIELDS)
        writer.writeheader()
        for n in sizes:
            aos = medians[(n, "aos_values")]["median_ns_per_charge"]
            soa = medians[(n, "soa_values")]["median_ns_per_charge"]
            a = Decimal(aos)
            s = Decimal(soa)
            writer.writerow({
                "events": str(n), "active_bytes": str(n * 32),
                "aos_median_ns_per_charge": aos, "soa_median_ns_per_charge": soa,
                "soa_vs_aos_pct": ratio(str((s - a) * 100), str(a), 4),
                "aos_speedup": ratio(str(s), str(a), 6),
            })


def pick_cpu(requested: str) -> int | None:
    if requested == "none":
        return None
    affinity = sorted(os.sched_getaffinity(0))
    if not affinity:
        raise RuntimeError("No CPU available in the process affinity mask")
    if requested == "auto":
        return affinity[0]
    cpu = int(requested)
    if cpu not in affinity:
        raise ValueError(f"CPU {cpu} not allowed; available: {affinity}")
    return cpu


def execute(args: argparse.Namespace) -> Path:
    if args.build_config != "Release":
        raise ValueError("Hardware cache sweep requires Release")
    if platform.system() != "Linux":
        raise ValueError("Hardware cache sweep requires native Linux")
    kernel = optional_file(Path("/proc/sys/kernel/osrelease")).lower()
    if "microsoft" in kernel or "wsl" in kernel:
        raise ValueError("Hardware cache sweep must run on native Linux, not WSL")
    if not 1 <= args.runs <= 20 or not 1_000_000 <= args.target_charges <= 100_000_000:
        raise ValueError("--runs must be 1..20; --target-charges 1000000..100000000")
    sizes = tuple(sorted(set(int(s) for s in args.sizes.split(","))))
    if not sizes or any(s < 256 or s > 10_000_000 for s in sizes):
        raise ValueError("--sizes must contain unique values 256..10000000")
    if any(passes_for_size(s, args.target_charges) > 100_000 for s in sizes):
        raise ValueError("Too many passes: reduce --target-charges or increase smallest size")
    binary = args.executable.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Benchmark executable missing or not executable")
    perf = shutil.which("perf")
    if perf is None:
        raise RuntimeError("Linux perf executable not found")
    cpu = pick_cpu(args.cpu)

    root = args.results_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = new_directory(root)
    binary_hash = sha256(binary)
    manifest_path = folder / "manifest.txt"
    metadata = {
        "series_id": folder.name, "started_utc": utc_now(),
        "build_config": args.build_config, "variants": ",".join(VARIANTS),
        "sizes": ",".join(str(s) for s in sizes),
        "target_charges_per_process": str(args.target_charges),
        "runs_per_variant_and_size": str(args.runs),
        "expected_processes": str(len(sizes) * len(VARIANTS) * args.runs),
        "hardware_events": ",".join(PMU_EVENTS),
        "measurement_scope": "perf-gated-compute-passes",
        "working_set_estimate": "32_bytes_per_charge_three_inputs_one_output",
        "affinity_cpu": str(cpu) if cpu is not None else "unrestricted",
        "executable_sha256": binary_hash,
    }

    def save_manifest(status: str, failure: str = "") -> None:
        data = dict(metadata)
        data["status"] = status
        if status == "complete":
            data["finished_utc"] = utc_now()
        if failure:
            data["failure"] = failure.replace("\n", " ")[:500]
        manifest_path.write_text("".join(f"{k}={v}\n" for k, v in data.items()),
                                 encoding="utf-8")

    save_manifest("incomplete")
    system = (
        f"recorded_utc={utc_now()}\n"
        f"hostname={platform.node()}\n"
        f"os={platform.platform()}\n"
        f"kernel={kernel}\n"
        f"cpu_model={cpu_model()}\n"
        f"affinity_before={sorted(os.sched_getaffinity(0))}\n"
        f"selected_cpu={cpu}\n"
        f"cache_metadata_for_cpu={cpu}\n{cache_metadata(cpu if cpu is not None else min(os.sched_getaffinity(0)))}\n"
        f"python={sys.version.split()[0]}\n"
        f"compiler={args.compiler}\n"
        f"compiler_version={args.compiler_version}\n"
        f"cxx_flags={args.cxx_flags}\n"
        f"release_flags={args.release_flags}\n"
        f"binary={binary}\n"
        f"binary_sha256={binary_hash}\n"
        f"perf_path={perf}\n"
        f"perf_version={safe_output([perf, '--version']).strip()}\n"
        f"perf_event_paranoid={optional_file(Path('/proc/sys/kernel/perf_event_paranoid'))}\n"
        f"scaling_governor={optional_file(Path(f'/sys/devices/system/cpu/cpu{cpu if cpu is not None else 0}/cpufreq/scaling_governor'))}\n"
        f"nmi_watchdog={optional_file(Path('/proc/sys/kernel/nmi_watchdog'))}\n"
        "\n[lscpu]\n" + safe_output(["lscpu"]) + "\n"
        "\n[meminfo]\n" + "\n".join(
            line for line in optional_file(Path("/proc/meminfo")).splitlines()
            if line.startswith(("MemTotal:", "MemAvailable:"))) + "\n"
    )
    (folder / "system.txt").write_text(system, encoding="utf-8")
    (folder / "perf-list-cache.txt").write_text(
        safe_output([perf, "list", "cache"]), encoding="utf-8")

    rows: list[dict[str, str]] = []
    expected_fingerprints: dict[int, str] = {}
    print(f"CP-1 stage 10 cache sweep: {folder}", flush=True)
    print(f"Active bytes per charge: 32, CPU affinity: {cpu}", flush=True)
    try:
        for run in range(1, args.runs + 1):
            sequence = list(sizes)
            rotate = (run - 1) * 3 % len(sequence)
            sequence = sequence[rotate:] + sequence[:rotate]
            if run % 2 == 0:
                sequence.reverse()
            for size_index, size in enumerate(sequence):
                passes = passes_for_size(size, args.target_charges)
                variants = VARIANTS if (run + size_index) % 2 else tuple(reversed(VARIANTS))
                for variant in variants:
                    order_index = size_index * 2 + variants.index(variant) + 1
                    print(f"Round {run}/{args.runs}, item {order_index}/{len(sizes)*2}: "
                          f"{variant}, N={size}, passes={passes}", flush=True)
                    row = one_run(perf, binary, folder, variant, size, passes, run,
                                  order_index, cpu)
                    expected = expected_fingerprints.setdefault(size, row["fingerprint"])
                    if row["fingerprint"] != expected:
                        raise RuntimeError(f"Inconsistent results for size {size}")
                    if sha256(binary) != binary_hash:
                        raise RuntimeError("Benchmark binary changed during measurements")
                    rows.append(row)
        if len(rows) != len(sizes) * len(VARIANTS) * args.runs:
            raise RuntimeError("Incomplete result matrix")
        write_tables(folder, rows, sizes, args.runs)
        save_manifest("complete")
        print(f"Complete: {folder}", flush=True)

        for row in rows:
            if row["cache_misses"] == "NA":
                print(f"WARNING: N={row['events']}, {row['variant']}: cache-misses unavailable",
                      file=sys.stderr)
            for event in ("cycles", "instructions", "cache_misses"):
                pct = row[f"{event}_running_pct"]
                if pct != "NA" and Decimal(pct) < Decimal("99.0"):
                    print(f"WARNING: N={row['events']}, {row['variant']}: "
                          f"{event} scheduled only {pct}%", file=sys.stderr)
        return folder
    except (RuntimeError, ValueError, OSError) as exc:
        save_manifest("incomplete", str(exc))
        print(f"ERROR: {exc}; partial results: {folder}", file=sys.stderr)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path, required=True)
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--build-config", required=True)
    parser.add_argument("--compiler", default="")
    parser.add_argument("--compiler-version", default="")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--target-charges", type=int, default=10_000_000)
    parser.add_argument("--sizes", default=",".join(str(s) for s in SIZES))
    parser.add_argument("--cpu", default="auto",
                        help="auto=lowest permitted logical CPU; none=no affinity")
    args = parser.parse_args()
    try:
        execute(args)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Cache sweep ended without a complete series: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
