#!/usr/bin/env python3
"""CP-1 stage 09: gated Linux perf for AoS-values versus SoA-values.

Uses Python standard library. The enabled region contains only repeated calls
of one executor, with small clock/FIFO boundary overhead. Raw perf output is
preserved. Generic cache-misses is NOT evidence for any specific cache level.
"""

from __future__ import annotations

import argparse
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


VARIANTS = ("aos_values", "soa_values")
EVENTS = ("cycles:u", "instructions:u", "cache-misses:u")
BENCHMARK_FIELDS = ("variant", "events", "passes", "elapsed_ns", "fingerprint")
SUMMARY_FIELDS = (
    "run", "variant", "events", "passes", "elapsed_ns", "fingerprint",
    "cycles", "instructions", "cache_misses", "ipc",
    "cycles_per_charge", "instructions_per_charge", "cache_misses_per_charge",
    "cycles_running_pct", "instructions_running_pct", "cache_misses_running_pct",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def safe_output(cmd: list[str]) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        return result.stdout.strip() if result.returncode == 0 else (
            "unavailable: " + result.stderr.strip())
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(errors="replace").splitlines():
            if line.startswith("model name") and ":" in line:
                return line.partition(":")[2].strip()
    return "unavailable"


def new_directory(root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        name = f"layout-call-perf-{stamp}" + (f"-{suffix:03d}" if suffix else "")
        result = root / name
        try:
            result.mkdir()
            return result
        except FileExistsError:
            continue
    raise RuntimeError("Cannot reserve a unique results directory")


def parse_program(stdout: str, variant: str, events: int, passes: int) -> dict[str, str]:
    reader = csv.DictReader(io.StringIO(stdout))
    if tuple(reader.fieldnames or ()) != BENCHMARK_FIELDS:
        raise ValueError(f"Unexpected benchmark CSV header: {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != 1:
        raise ValueError(f"Expected exactly one benchmark CSV row, got {len(rows)}")
    row = rows[0]
    if (row["variant"] != variant or row["events"] != str(events)
            or row["passes"] != str(passes)):
        raise ValueError(f"Unexpected benchmark CSV fields: {row}")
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
    """Returns one (counter, percentage scheduled) tuple per requested event."""
    counters = {event: ("NA", "NA") for event in EVENTS}
    seen: set[str] = set()
    for row in csv.reader(io.StringIO(raw), delimiter=","):
        if len(row) < 3 or row[0].lstrip().startswith("#"):
            continue
        event = row[2].strip()
        if event not in counters:
            continue
        if event in seen:
            raise ValueError(f"Duplicate perf counter row for {event}")
        seen.add(event)
        value = numeric_or_na(row[0].strip())
        running_pct = numeric_or_na(row[4].strip()) if len(row) > 4 else "NA"
        if running_pct != "NA" and Decimal(running_pct) > 100:
            raise ValueError(f"Invalid perf percentage for {event}: {running_pct}")
        counters[event] = (value, running_pct)
    if seen != set(EVENTS):
        raise ValueError(f"Missing perf event rows: {sorted(set(EVENTS) - seen)}")
    return counters


def ratio(numerator: str, denominator: int | str, precision: int = 6) -> str:
    if numerator == "NA":
        return "NA"
    value = Decimal(denominator)
    if value == 0:
        return "NA"
    return f"{Decimal(numerator) / value:.{precision}f}"


def one_run(perf: str, binary: Path, folder: Path, variant: str,
            run_index: int, events: int, passes: int) -> dict[str, str]:
    stem = f"{variant}-run{run_index:02d}"
    perf_csv = folder / f"{stem}.perf.csv"
    bench_csv = folder / f"{stem}.benchmark.csv"
    diagnostics = folder / f"{stem}.stderr.txt"

    with tempfile.TemporaryDirectory(prefix="cp1-layout-call-perf-") as temp:
        ctl = Path(temp) / "control.fifo"
        ack = Path(temp) / "ack.fifo"
        os.mkfifo(ctl, 0o600)
        os.mkfifo(ack, 0o600)
        # Avoid FIFO open-order deadlocks: the controlling process already
        # has both ends open before perf and the benchmark start.
        held_ctl = os.open(ctl, os.O_RDWR | os.O_NONBLOCK)
        held_ack = os.open(ack, os.O_RDWR | os.O_NONBLOCK)
        try:
            command = [
                perf, "stat", "--delay=-1", f"--control=fifo:{ctl},{ack}",
                "-x,", "-o", str(perf_csv), "-e", ",".join(EVENTS), "--",
                str(binary), "--variant", variant, "--events", str(events),
                "--passes", str(passes), "--perf-control", str(ctl),
                "--perf-ack", str(ack),
            ]
            try:
                execution = subprocess.run(command, text=True, capture_output=True,
                                           check=False, timeout=180)
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(f"{stem}: profiling timed out after 180 s") from error
        finally:
            os.close(held_ack)
            os.close(held_ctl)

    bench_csv.write_text(execution.stdout, encoding="utf-8")
    diagnostics.write_text(execution.stderr, encoding="utf-8")
    if execution.returncode != 0:
        raise RuntimeError(f"{stem}: perf/benchmark exit={execution.returncode}; see {diagnostics}")
    program = parse_program(execution.stdout, variant, events, passes)
    if not perf_csv.is_file():
        raise RuntimeError(f"{stem}: perf did not save its raw counter file")
    hardware = parse_perf(perf_csv.read_text(encoding="utf-8", errors="replace"))
    cycles, cycles_pct = hardware["cycles:u"]
    instructions, instructions_pct = hardware["instructions:u"]
    misses, misses_pct = hardware["cache-misses:u"]
    if cycles == "NA" or instructions == "NA":
        raise RuntimeError(f"{stem}: cycles/instructions unavailable; see {perf_csv}")

    total = events * passes
    return {
        "run": str(run_index), "variant": variant,
        "events": str(events), "passes": str(passes),
        "elapsed_ns": program["elapsed_ns"], "fingerprint": program["fingerprint"],
        "cycles": cycles, "instructions": instructions, "cache_misses": misses,
        "ipc": ratio(instructions, cycles),
        "cycles_per_charge": ratio(cycles, total),
        "instructions_per_charge": ratio(instructions, total),
        "cache_misses_per_charge": ratio(misses, total, precision=9),
        "cycles_running_pct": cycles_pct,
        "instructions_running_pct": instructions_pct,
        "cache_misses_running_pct": misses_pct,
    }


def create_medians(folder: Path, rows: list[dict[str, str]]) -> None:
    fields = (
        "variant", "runs", "events", "passes", "median_elapsed_ns", "median_cycles",
        "median_instructions", "median_cache_misses", "median_ipc",
        "median_instructions_per_charge", "median_cache_misses_per_charge",
    )

    def median(key: str, selected: list[dict[str, str]]) -> str:
        values = [Decimal(r[key]) for r in selected if r[key] != "NA"]
        if len(values) != len(selected):
            return "NA"
        return str(statistics.median(values))

    with (folder / "medians.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for variant in VARIANTS:
            selected = [r for r in rows if r["variant"] == variant]
            writer.writerow({
                "variant": variant, "runs": len(selected),
                "events": selected[0]["events"], "passes": selected[0]["passes"],
                "median_elapsed_ns": median("elapsed_ns", selected),
                "median_cycles": median("cycles", selected),
                "median_instructions": median("instructions", selected),
                "median_cache_misses": median("cache_misses", selected),
                "median_ipc": median("ipc", selected),
                "median_instructions_per_charge": median("instructions_per_charge", selected),
                "median_cache_misses_per_charge": median("cache_misses_per_charge", selected),
            })


def execute(args: argparse.Namespace) -> Path:
    if args.build_config != "Release":
        raise ValueError("Hardware profiling requires Release")
    if platform.system() != "Linux":
        raise ValueError("Hardware profiling requires Linux")
    if not 10_000 <= args.events <= 10_000_000:
        raise ValueError("--events must be 10000..10000000")
    if not 1 <= args.passes <= 1000 or not 1 <= args.runs <= 20:
        raise ValueError("--passes must be 1..1000 and --runs must be 1..20")

    executable = args.executable.resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("Experiment executable missing or not executable")
    perf = shutil.which("perf")
    if perf is None:
        raise RuntimeError("perf executable not found")

    root = args.results_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    folder = new_directory(root)
    binary_hash = sha256(executable)
    manifest_path = folder / "manifest.txt"
    metadata = {
        "series_id": folder.name,
        "started_utc": utc_now(),
        "build_config": args.build_config,
        "variants": ",".join(VARIANTS),
        "events": str(args.events), "passes": str(args.passes),
        "runs_per_variant": str(args.runs),
        "hardware_events": ",".join(EVENTS),
        "measurement_scope": "perf-gated-compute-passes",
        "fingerprint_baseline": "calculate_aos reference",
        "executable_sha256": binary_hash,
    }

    def save_manifest(status: str, failure: str = "") -> None:
        data = dict(metadata)
        data["status"] = status
        if status == "complete":
            data["finished_utc"] = utc_now()
        if failure:
            data["failure"] = failure.replace("\n", " ")[:500]
        manifest_path.write_text(
            "".join(f"{key}={value}\n" for key, value in data.items()), encoding="utf-8")

    save_manifest("incomplete")
    perf_paranoid = Path("/proc/sys/kernel/perf_event_paranoid")
    system = (
        f"recorded_utc={utc_now()}\n"
        f"hostname={platform.node()}\n"
        f"os={platform.platform()}\n"
        f"cpu_model={cpu_model()}\n"
        f"python={sys.version.split()[0]}\n"
        f"compiler={args.compiler}\n"
        f"compiler_version={args.compiler_version}\n"
        f"cxx_flags={args.cxx_flags}\n"
        f"release_flags={args.release_flags}\n"
        f"binary={executable}\n"
        f"binary_sha256={binary_hash}\n"
        f"perf_path={perf}\n"
        f"perf_version={safe_output([perf, '--version'])}\n"
        f"perf_event_paranoid={perf_paranoid.read_text().strip() if perf_paranoid.exists() else 'NA'}\n"
        "\n[lscpu]\n" + safe_output(["lscpu"]) + "\n"
    )
    (folder / "system.txt").write_text(system, encoding="utf-8")
    rows: list[dict[str, str]] = []
    expected_fingerprint: str | None = None
    print(f"CP-1 stage 09 profiling: {folder}", flush=True)
    try:
        for run in range(1, args.runs + 1):
            order = VARIANTS if run % 2 else tuple(reversed(VARIANTS))
            for variant in order:
                print(f"Run {run}/{args.runs}: {variant}, "
                      f"{args.events} events x {args.passes} passes", flush=True)
                row = one_run(perf, executable, folder, variant,
                              run, args.events, args.passes)
                if expected_fingerprint is None:
                    expected_fingerprint = row["fingerprint"]
                if row["fingerprint"] != expected_fingerprint:
                    raise RuntimeError("Calculation fingerprints disagree across runs")
                if sha256(executable) != binary_hash:
                    raise RuntimeError("Benchmark binary changed during profiling")
                rows.append(row)

        with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        create_medians(folder, rows)
        save_manifest("complete")
        print(f"Complete: {folder}", flush=True)

        for row in rows:
            if row["cache_misses"] == "NA":
                print(f"WARNING: {row['variant']} run {row['run']}: "
                      "cache-misses unavailable", file=sys.stderr)
            for event in ("cycles", "instructions", "cache_misses"):
                pct = row[f"{event}_running_pct"]
                if pct != "NA" and Decimal(pct) < Decimal("99.0"):
                    print(f"WARNING: {row['variant']} run {row['run']}: "
                          f"{event} scheduled only {pct}% (multiplexed)", file=sys.stderr)
        return folder
    except (RuntimeError, ValueError, OSError) as exc:
        save_manifest("incomplete", str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        print(f"Partial files remain in: {folder}", file=sys.stderr)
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
    parser.add_argument("--events", type=int, default=1_000_000)
    parser.add_argument("--passes", type=int, default=100)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    try:
        execute(args)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"Profiling ended without a complete series: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
