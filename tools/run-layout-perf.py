#!/usr/bin/env python3
"""CP-1 stage 07. perf stat counts only acknowledged, gated compute passes.

Requires Linux perf stat with --control=fifo and --delay=-1. No pip modules.
The resulting counter values include the small enable/disable boundary overhead;
cache-misses is a generic hardware event, not a named cache level.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


EVENTS = ("cycles:u", "instructions:u", "cache-misses:u")
CSV_HEADER = "layout,events,passes,elapsed_ns,fingerprint"


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_output(command: list[str]) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable\n"
    if result.returncode != 0:
        return "unavailable: " + result.stderr.strip() + "\n"
    return result.stdout


def model_name() -> str:
    path = Path("/proc/cpuinfo")
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            if line.startswith("model name") and ":" in line:
                return line.partition(":")[2].strip()
    return "unavailable"


def hash_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def write_text(path: Path, data: str) -> None:
    path.write_text(data, encoding="utf-8")


def make_series(results: Path) -> tuple[str, Path]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(10000):
        series_id = f"perf-{stamp}" + (f"-{suffix}" if suffix else "")
        series_dir = results / series_id
        try:
            series_dir.mkdir()
            return series_id, series_dir
        except FileExistsError:
            continue
    raise RuntimeError("Could not reserve a unique profiling directory")


def parse_single_row(text: str, layout: str, events: int, passes: int) -> dict[str, str]:
    lines = text.strip().splitlines()
    if len(lines) != 2 or lines[0] != CSV_HEADER:
        raise RuntimeError(f"Unexpected program CSV output for {layout}: {text!r}")
    values = next(csv.DictReader(lines))
    if (values.get("layout", "").lower() != layout or values.get("events") != str(events)
            or values.get("passes") != str(passes)):
        raise RuntimeError(f"Unexpected profile output values: {values}")
    try:
        if int(values["elapsed_ns"]) <= 0 or int(values["fingerprint"]) < 0:
            raise ValueError("Non-positive elapsed time or invalid checksum")
    except (ValueError, TypeError) as error:
        raise RuntimeError("Invalid profile timing or checksum") from error
    return values


def parse_perf_values(raw: str) -> dict[str, str]:
    # perf -x, emits one counter per line; it may report <not supported>
    # or <not counted>. These are missing observations, NEVER zeroes.
    result = {name: "NA" for name in EVENTS}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 3:
            continue
        event_name = parts[2]
        if event_name not in result or result[event_name] != "NA":
            continue
        observed = parts[0]
        if observed.startswith("<") or observed in ("", "not supported", "not counted"):
            continue
        try:
            numeric = Decimal(observed)
        except InvalidOperation:
            continue
        if numeric.is_finite() and numeric >= 0:
            result[event_name] = str(numeric)
    return result


def run_one(perf: str, executable: Path, directory: Path, layout: str,
            run_index: int, events: int, passes: int) -> dict[str, str]:
    stem = f"{layout}-run{run_index:02d}"
    perf_csv = directory / f"{stem}.perf.csv"
    program_csv = directory / f"{stem}.benchmark.csv"
    diagnostics = directory / f"{stem}.stderr.txt"
    with tempfile.TemporaryDirectory(prefix="cp1-perf-") as temp:
        ctl = Path(temp) / "control.fifo"
        ack = Path(temp) / "ack.fifo"
        os.mkfifo(ctl, 0o600)
        os.mkfifo(ack, 0o600)
        # Keep both pipe ends present before perf starts. This prevents
        # opening-order deadlocks between perf and the benchmark subprocess.
        held_ctl = os.open(ctl, os.O_RDWR | os.O_NONBLOCK)
        held_ack = os.open(ack, os.O_RDWR | os.O_NONBLOCK)
        try:
            command = [
                perf, "stat", "--delay=-1",
                f"--control=fifo:{ctl},{ack}",
                "-x,", "-o", str(perf_csv),
                "-e", ",".join(EVENTS), "--",
                str(executable), "--layout", layout,
                "--events", str(events), "--passes", str(passes),
                "--perf-control", str(ctl), "--perf-ack", str(ack),
            ]
            try:
                execution = subprocess.run(command, capture_output=True, text=True,
                                           timeout=120, check=False)
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(f"Profile process exceeded 120s for {stem}") from error
        finally:
            os.close(held_ack)
            os.close(held_ctl)

    write_text(program_csv, execution.stdout)
    write_text(diagnostics, execution.stderr)
    if execution.returncode != 0:
        raise RuntimeError(f"perf or benchmark failed for {stem} (exit={execution.returncode}). "
                           f"See {diagnostics}")
    measured = parse_single_row(execution.stdout, layout, events, passes)
    if not perf_csv.is_file():
        raise RuntimeError(f"perf did not write a counter file for {stem}")
    counters = parse_perf_values(perf_csv.read_text(encoding="utf-8", errors="replace"))
    cycles = counters["cycles:u"]
    instructions = counters["instructions:u"]
    ipc = "NA"
    if cycles != "NA" and instructions != "NA" and Decimal(cycles) != 0:
        ipc = f"{Decimal(instructions) / Decimal(cycles):.5f}"
    return {
        "run": str(run_index),
        "layout": layout,
        "events": str(events),
        "passes": str(passes),
        "elapsed_ns": measured["elapsed_ns"],
        "fingerprint": measured["fingerprint"],
        "cycles": cycles,
        "instructions": instructions,
        "cache_misses": counters["cache-misses:u"],
        "ipc": ipc,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated perf counters for CP-1 AoS/SoA")
    parser.add_argument("--executable", type=Path, required=True)
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--compiler", default="")
    parser.add_argument("--compiler-id", default="")
    parser.add_argument("--compiler-version", default="")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    parser.add_argument("--events", type=int, default=1_000_000)
    parser.add_argument("--passes", type=int, default=100)
    parser.add_argument("--runs", type=int, default=3)
    arguments = parser.parse_args()

    if arguments.config != "Release":
        parser.error("Hardware profiling requires Release")
    if platform.system() != "Linux":
        parser.error("perf profiling requires Linux")
    if not (10_000 <= arguments.events <= 10_000_000):
        parser.error("--events outside 10000..10000000")
    if not (1 <= arguments.passes <= 1000 and 1 <= arguments.runs <= 20):
        parser.error("passes must be 1..1000, runs 1..20")
    executable = arguments.executable.resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        parser.error("Benchmark executable is not runnable")
    perf = shutil.which("perf")
    if perf is None:
        parser.error("perf not found. Install linux-perf and verify perf --version")

    results = arguments.results_dir.resolve()
    results.mkdir(parents=True, exist_ok=True)
    series_id, directory = make_series(results)
    manifest = directory / "manifest.txt"
    manifest_info = (
        f"series_id={series_id}\n"
        f"started_utc={utc()}\n"
        f"build_config={arguments.config}\n"
        f"events={arguments.events}\n"
        f"passes={arguments.passes}\n"
        f"runs_per_layout={arguments.runs}\n"
        f"event_names={','.join(EVENTS)}\n"
        f"measurement_scope=perf-gated-compute-passes\n"
    )
    write_text(manifest, manifest_info + "status=incomplete\n")
    system = (
        f"recorded_utc={utc()}\n"
        f"os={platform.platform()}\n"
        f"cpu_model={model_name()}\n"
        f"compiler={arguments.compiler}\n"
        f"compiler_id={arguments.compiler_id}\n"
        f"compiler_version={arguments.compiler_version}\n"
        f"cxx_flags={arguments.cxx_flags}\n"
        f"cxx_flags_release={arguments.release_flags}\n"
        f"executable_sha256={hash_file(executable)}\n"
        f"perf_version={safe_output([perf, '--version']).strip()}\n"
        f"perf_event_paranoid={Path('/proc/sys/kernel/perf_event_paranoid').read_text().strip() if Path('/proc/sys/kernel/perf_event_paranoid').exists() else 'unavailable'}\n"
        "\n--- lscpu ---\n" + safe_output(["lscpu"])
    )
    write_text(directory / "system.txt", system)

    rows: list[dict[str, str]] = []
    expected_fingerprint: str | None = None
    print(f"CP-1 hardware profiling: {directory}", flush=True)
    try:
        for run_index in range(1, arguments.runs + 1):
            order = ("aos", "soa") if run_index % 2 else ("soa", "aos")
            for layout in order:
                print(f"Run {run_index}/{arguments.runs}: {layout}, "
                      f"{arguments.events} events x {arguments.passes} passes", flush=True)
                row = run_one(perf, executable, directory, layout,
                              run_index, arguments.events, arguments.passes)
                if expected_fingerprint is None:
                    expected_fingerprint = row["fingerprint"]
                if row["fingerprint"] != expected_fingerprint:
                    raise RuntimeError("AoS/SoA result fingerprints differ between runs")
                rows.append(row)
        output = directory / "summary.csv"
        with output.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        write_text(manifest, manifest_info + f"finished_utc={utc()}\nstatus=complete\n")
        print(f"Finished. Raw counters + summary: {directory}", flush=True)
        for row in rows:
            missing = [name for name in ("cycles", "instructions", "cache_misses")
                       if row[name] == "NA"]
            if missing:
                print(f"WARNING: {row['layout']} run {row['run']} unavailable: "
                      + ", ".join(missing), file=sys.stderr)
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        # Preserve original files and status=incomplete for diagnosis.
        print(f"ERROR: {error}", file=sys.stderr)
        print(f"Incomplete results remain in {directory}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
