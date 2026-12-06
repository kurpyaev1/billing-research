#!/usr/bin/env python3
"""CP-1 diagnostic 2x2 call/layout experiment. Python standard library only."""

import argparse
import csv
import hashlib
import io
import os
import platform
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from datetime import datetime, timezone

NAMES = ("aos_ref", "soa_ref", "aos_values", "soa_values")
FIELDS = ("variant", "events", "trial", "order_index", "elapsed_ns",
          "events_per_second", "fingerprint")
SIZES = (10_000, 1_000_000)  # Pilot: small/large; extend only after reviewing results.
RUNS = 3
TRIALS = 7


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def create_directory(results: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        name = f"layout-calls-{stamp}" + (f"-{suffix:03d}" if suffix else "")
        candidate = results / name
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("Cannot find a unique result directory")


def parse_result(data: str, size: int) -> dict[str, list[int]]:
    reader = csv.DictReader(io.StringIO(data))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError(f"Unexpected CSV columns: {reader.fieldnames!r}")
    rows = list(reader)
    if len(rows) != len(NAMES) * TRIALS:
        raise ValueError(f"Expected {len(NAMES) * TRIALS} measurements, got {len(rows)}")

    per_variant = {name: [] for name in NAMES}
    fingerprints: set[int] = set()
    for trial in range(1, TRIALS + 1):
        group = rows[(trial - 1) * len(NAMES):trial * len(NAMES)]
        expected_order = [NAMES[(trial - 1 + index) % len(NAMES)]
                          for index in range(len(NAMES))]
        if [row["variant"] for row in group] != expected_order:
            raise ValueError(f"Unexpected variant order for trial {trial}")
        for order_index, row in enumerate(group, start=1):
            if (int(row["events"]) != size or int(row["trial"]) != trial or
                    int(row["order_index"]) != order_index):
                raise ValueError("Invalid event/trial/order field")
            duration = int(row["elapsed_ns"])
            if duration <= 0 or float(row["events_per_second"]) <= 0:
                raise ValueError("Missing or invalid timing value")
            fingerprints.add(int(row["fingerprint"]))
            per_variant[row["variant"]].append(duration)
    if len(fingerprints) != 1:
        raise ValueError("Output fingerprints differ across experiment variants")
    return per_variant


def median_of_run_medians(per_run: list[dict[str, list[int]]], name: str) -> float:
    return float(statistics.median([statistics.median(item[name]) for item in per_run]))


def execute(args: argparse.Namespace) -> Path:
    executable = Path(args.executable).expanduser().resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise RuntimeError("Experiment executable missing or not executable")
    results = Path(args.results).expanduser().resolve()
    results.mkdir(parents=True, exist_ok=True)
    directory = create_directory(results)
    binary_hash = digest(executable)

    manifest = directory / "manifest.txt"
    started = datetime.now(timezone.utc).isoformat()
    metadata = {
        "series_id": directory.name,
        "started_utc": started,
        "build_config": "Release",
        "sizes": ",".join(map(str, SIZES)),
        "runs_per_size": str(RUNS),
        "trials_per_run": str(TRIALS),
        "compiler": args.compiler,
        "compiler_version": args.compiler_version,
        "cxx_flags": args.cxx_flags,
        "release_flags": args.release_flags,
        "executable_sha256": binary_hash,
    }

    def write_manifest(status: str, error: str = "") -> None:
        metadata["status"] = status
        if error:
            metadata["error"] = error.replace("\n", " ")[:500]
        if status == "complete":
            metadata["finished_utc"] = datetime.now(timezone.utc).isoformat()
        manifest.write_text("".join(f"{key}={value}\n" for key, value in metadata.items()),
                            encoding="utf-8")

    write_manifest("incomplete")
    system_data = (
        f"hostname={platform.node()}\n"
        f"platform={platform.platform()}\n"
        f"python={sys.version.split()[0]}\n"
        f"executable={executable}\n"
        f"sha256={binary_hash}\n"
    )
    if shutil.which("lscpu"):
        lscpu = subprocess.run(["lscpu"], text=True, capture_output=True, check=False)
        system_data += "\n[lscpu]\n" + lscpu.stdout + lscpu.stderr
    (directory / "system.txt").write_text(system_data, encoding="utf-8")

    try:
        all_sizes: dict[int, list[dict[str, list[int]]]] = {}
        for size in SIZES:
            runs = []
            for run in range(1, RUNS + 1):
                stem = f"calls-{size}-run{run:02d}"
                print(f"Size {size}: run {run}/{RUNS} ...", flush=True)
                process = subprocess.run(
                    [str(executable), str(size), str(TRIALS)],
                    capture_output=True, text=True, timeout=300, check=False,
                )
                (directory / f"{stem}.stderr.txt").write_text(process.stderr, encoding="utf-8")
                (directory / f"{stem}.csv").write_text(process.stdout, encoding="utf-8")
                if process.returncode != 0:
                    raise RuntimeError(f"{stem}: exit {process.returncode}; see stderr")
                runs.append(parse_result(process.stdout, size))
                if digest(executable) != binary_hash:
                    raise RuntimeError("Executable was changed during the experiment")
            all_sizes[size] = runs

        summary_fields = (
            "events", "runs", "trials_per_run", "median_aos_ref_ms",
            "median_soa_ref_ms", "median_aos_values_ms", "median_soa_values_ms",
            "soa_ref_vs_aos_ref", "soa_values_vs_aos_values",
            "soa_values_vs_soa_ref", "aos_values_vs_aos_ref",
        )
        with (directory / "summary.csv").open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=summary_fields)
            writer.writeheader()
            for size, runs in all_sizes.items():
                med = {name: median_of_run_medians(runs, name) for name in NAMES}
                writer.writerow({
                    "events": size,
                    "runs": RUNS,
                    "trials_per_run": TRIALS,
                    "median_aos_ref_ms": f"{med['aos_ref'] / 1e6:.6f}",
                    "median_soa_ref_ms": f"{med['soa_ref'] / 1e6:.6f}",
                    "median_aos_values_ms": f"{med['aos_values'] / 1e6:.6f}",
                    "median_soa_values_ms": f"{med['soa_values'] / 1e6:.6f}",
                    "soa_ref_vs_aos_ref": f"{med['aos_ref'] / med['soa_ref']:.6f}",
                    "soa_values_vs_aos_values": f"{med['aos_values'] / med['soa_values']:.6f}",
                    "soa_values_vs_soa_ref": f"{med['soa_ref'] / med['soa_values']:.6f}",
                    "aos_values_vs_aos_ref": f"{med['aos_ref'] / med['aos_values']:.6f}",
                })
        write_manifest("complete")
        print(f"Complete: {directory}")
        print(f"Summary: {directory / 'summary.csv'}")
        return directory
    except Exception as error:
        write_manifest("incomplete", str(error))
        print(f"Incomplete results: {directory}", file=sys.stderr)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("--results", required=True)
    parser.add_argument("--compiler", default="unknown")
    parser.add_argument("--compiler-version", default="unknown")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    args = parser.parse_args()
    try:
        execute(args)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
