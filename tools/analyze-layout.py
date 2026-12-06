#!/usr/bin/env python3
"""Summarize one AoS/SoA benchmark CSV; stdlib only, no new measurements."""

from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

HEADERS = [
    "layout", "events", "trial", "elapsed_ns", "events_per_second", "fingerprint"
]


def latest_csv(directory: Path) -> Path:
    files = list(directory.glob("layout-*.csv"))
    if not files:
        raise ValueError(f"No layout-*.csv files in {directory}")
    return max(files, key=lambda file: (file.stat().st_mtime_ns, file.name))


def load_csv(filename: Path) -> tuple[int, dict[int, dict[str, int]]]:
    rows: dict[int, dict[str, int]] = {}
    seen_fingerprints: set[int] = set()
    event_counts: set[int] = set()
    with filename.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADERS:
            raise ValueError(f"Unexpected CSV header in {filename}")
        for number, row in enumerate(reader, start=2):
            try:
                layout = row["layout"]
                events = int(row["events"])
                trial = int(row["trial"])
                elapsed = int(row["elapsed_ns"])
                reported_rate = float(row["events_per_second"])
                fingerprint = int(row["fingerprint"])
            except (ValueError, TypeError, KeyError) as exc:
                raise ValueError(f"Invalid data in CSV line {number}") from exc
            if layout not in ("AoS", "SoA"):
                raise ValueError(f"Invalid layout in CSV line {number}: {layout}")
            if events <= 0 or trial <= 0 or elapsed <= 0 or reported_rate <= 0:
                raise ValueError(f"Non-positive metric in CSV line {number}")
            items = rows.setdefault(trial, {})
            if layout in items:
                raise ValueError(f"Duplicate {layout} measurement for trial {trial}")
            items[layout] = elapsed
            event_counts.add(events)
            seen_fingerprints.add(fingerprint)
    if not rows:
        raise ValueError("No measurements found")
    if len(event_counts) != 1:
        raise ValueError("Different event counts in one CSV")
    if len(seen_fingerprints) != 1:
        raise ValueError("AoS and SoA fingerprints differ")
    if sorted(rows) != list(range(1, len(rows) + 1)):
        raise ValueError("Trial numbers are not consecutive from 1")
    for trial, items in rows.items():
        if set(items) != {"AoS", "SoA"}:
            raise ValueError(f"Missing AoS/SoA measurement for trial {trial}")
    return next(iter(event_counts)), rows


def metadata_for(csv_path: Path) -> dict[str, str]:
    txt_path = csv_path.with_suffix(".txt")
    if not txt_path.is_file():
        return {}
    pairs = {}
    for line in txt_path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            pairs[key] = value
    return pairs


def analyze(filename: Path) -> None:
    events, trials = load_csv(filename)
    metadata = metadata_for(filename)
    aos = [trials[i]["AoS"] for i in sorted(trials)]
    soa = [trials[i]["SoA"] for i in sorted(trials)]
    aos_median = statistics.median(aos)
    soa_median = statistics.median(soa)
    speedup = aos_median / soa_median
    saved_pct = (1 - soa_median / aos_median) * 100
    paired_speedups = [a / s for a, s in zip(aos, soa)]

    print(f"CSV: {filename}")
    print(f"Events: {events:,}; paired trials: {len(trials)}")
    if metadata:
        print("Environment: " + ", ".join(
            f"{key}={metadata[key]}" for key in
            ("build_config", "compiler_id", "compiler_version", "os", "processor")
            if metadata.get(key)
        ))
        if metadata.get("build_config") != "Release":
            print("WARNING: build configuration is not recorded as Release")
        if metadata.get("events") and int(metadata["events"]) != events:
            print("WARNING: event count differs between CSV and metadata")
        if metadata.get("trials") and int(metadata["trials"]) != len(trials):
            print("WARNING: trial count differs between CSV and metadata")
    else:
        print("WARNING: matching .txt metadata file is missing")
    print("Layout     median ms    min ms    max ms    spread % of median")
    for label, values in (("AoS", aos), ("SoA", soa)):
        median = statistics.median(values)
        spread = (max(values) - min(values)) / median * 100
        print(f"{label:<8} {median / 1e6:>9.3f} {min(values) / 1e6:>9.3f} "
              f"{max(values) / 1e6:>9.3f} {spread:>20.1f}")
    print(f"Speedup (ratio of medians AoS/SoA): {speedup:.3f}x")
    if saved_pct >= 0:
        print(f"SoA median time is lower by: {saved_pct:.1f}%")
    else:
        print(f"SoA median time is higher by: {-saved_pct:.1f}%")
    print(f"Median paired speedup: {statistics.median(paired_speedups):.3f}x")
    if len(trials) < 5:
        print("NOTE: few trials: do not draw stable performance conclusions")
    print("NOTE: exploratory result; repeats within one process are not independent runs")



def read_properties(filename: Path) -> dict[str, str]:
    if not filename.is_file():
        raise ValueError(f"Metadata file not found: {filename}")
    values: dict[str, str] = {}
    for line in filename.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            name, value = line.split("=", 1)
            if name in values:
                raise ValueError(f"Duplicate metadata key '{name}' in {filename}")
            values[name] = value
    return values


def latest_matrix(directory: Path) -> Path:
    candidates = [p for p in directory.glob("matrix-*") if p.is_dir()]
    if not candidates:
        raise ValueError(f"No matrix-* directories in {directory}")
    return max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name))


def analyze_matrix(folder: Path) -> None:
    manifest = read_properties(folder / "manifest.txt")
    if manifest.get("status") != "complete":
        raise ValueError(f"Matrix is incomplete: {folder}")
    if manifest.get("series_id") != folder.name:
        raise ValueError("Series ID and directory name differ")
    if manifest.get("build_config") != "Release":
        raise ValueError("Matrix must be built with Release")
    try:
        sizes = [int(value) for value in manifest["events"].split(",")]
        runs_count = int(manifest["runs_per_size"])
        trials_count = int(manifest["trials_per_run"])
    except (KeyError, ValueError) as exc:
        raise ValueError("Invalid matrix manifest") from exc
    if not sizes or len(set(sizes)) != len(sizes) or any(x <= 0 for x in sizes):
        raise ValueError("Invalid event counts in matrix manifest")
    if runs_count < 1 or trials_count < 1:
        raise ValueError("Runs and trials must be positive")

    expected_csv = {
        folder / f"layout-{events}-run{index:02d}.csv"
        for events in sizes for index in range(1, runs_count + 1)
    }
    actual_csv = set(folder.glob("layout-*.csv"))
    if actual_csv != expected_csv:
        missing = sorted(str(p.name) for p in expected_csv - actual_csv)
        unexpected = sorted(str(p.name) for p in actual_csv - expected_csv)
        raise ValueError(f"Matrix files mismatch: missing={missing}; unexpected={unexpected}")

    summaries: list[dict[str, str]] = []
    shared_environment: tuple[str, ...] | None = None
    for events in sizes:
        per_run_aos: list[float] = []
        per_run_soa: list[float] = []
        for index in range(1, runs_count + 1):
            csv_path = folder / f"layout-{events}-run{index:02d}.csv"
            actual_events, trials = load_csv(csv_path)  # Reuse the single-run checks.
            metadata = read_properties(csv_path.with_suffix(".txt"))
            if actual_events != events or len(trials) != trials_count:
                raise ValueError(f"Unexpected events or trial count: {csv_path}")
            required = {
                "build_config": "Release",
                "events": str(events),
                "trials": str(trials_count),
                "series_id": folder.name,
                "run_index": str(index),
            }
            for key, value in required.items():
                if metadata.get(key) != value:
                    raise ValueError(f"Metadata {key} mismatch in {csv_path}")
            identity_keys = (
                "executable_sha256", "compiler", "compiler_id", "compiler_version",
                "cxx_flags", "cxx_flags_release", "os", "os_release", "processor",
            )
            if any(not metadata.get(key) for key in ("executable_sha256", "compiler_id")):
                raise ValueError(f"Missing build identity in {csv_path}")
            identity = tuple(metadata.get(key, "") for key in identity_keys)
            if shared_environment is None:
                shared_environment = identity
            elif shared_environment != identity:
                raise ValueError(f"Build/host metadata differs within matrix: {csv_path}")

            aos_ns = [trials[t]["AoS"] for t in sorted(trials)]
            soa_ns = [trials[t]["SoA"] for t in sorted(trials)]
            per_run_aos.append(statistics.median(aos_ns))
            per_run_soa.append(statistics.median(soa_ns))

        aos_median = statistics.median(per_run_aos)
        soa_median = statistics.median(per_run_soa)
        speedup = aos_median / soa_median
        paired_run_speedup = statistics.median(
            a / s for a, s in zip(per_run_aos, per_run_soa)
        )
        summaries.append({
            "events": str(events),
            "independent_runs": str(runs_count),
            "paired_trials_per_run": str(trials_count),
            "aos_median_of_run_medians_ms": f"{aos_median / 1e6:.6f}",
            "soa_median_of_run_medians_ms": f"{soa_median / 1e6:.6f}",
            "aos_run_median_min_ms": f"{min(per_run_aos) / 1e6:.6f}",
            "aos_run_median_max_ms": f"{max(per_run_aos) / 1e6:.6f}",
            "soa_run_median_min_ms": f"{min(per_run_soa) / 1e6:.6f}",
            "soa_run_median_max_ms": f"{max(per_run_soa) / 1e6:.6f}",
            "speedup_ratio_of_medians": f"{speedup:.6f}",
            "median_paired_run_speedup": f"{paired_run_speedup:.6f}",
            "time_saved_pct": f"{(1 - soa_median / aos_median) * 100:.3f}",
        })

    # Derived file; raw measurements and metadata remain untouched.
    summary_file = folder / "summary.csv"
    with summary_file.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    print(f"Matrix: {folder}")
    print(f"Independent processes per size: {runs_count}; paired trials per process: {trials_count}")
    print("Events       AoS median ms   SoA median ms   Speedup   Time saved")
    for row in summaries:
        print(f"{int(row['events']):>10,}  "
              f"{float(row['aos_median_of_run_medians_ms']):>13.3f}  "
              f"{float(row['soa_median_of_run_medians_ms']):>13.3f}  "
              f"{float(row['speedup_ratio_of_medians']):>7.3f}x  "
              f"{float(row['time_saved_pct']):>9.1f}%")
    print(f"Summary: {summary_file}")
    print("NOTE: these are medians of per-process medians, not 21 independent trials")
    print("NOTE: WSL measurements are preliminary, not physical-CPU cache evidence")


def main(args: list[str]) -> int:
    if len(args) == 2 and args[0] == "--matrix":
        matrix_mode = True
        target = args[1]
    elif len(args) == 1:
        matrix_mode = False
        target = args[0]
    else:
        print("Usage: analyze-layout.py <results-dir | run.csv>\n"
              "       analyze-layout.py --matrix <results-dir | matrix-dir>",
              file=sys.stderr)
        return 2
    try:
        input_path = Path(target).expanduser().resolve()
        if matrix_mode:
            series = (input_path if input_path.name.startswith("matrix-")
                      else latest_matrix(input_path))
            if not series.is_dir():
                raise ValueError(f"Matrix directory not found: {series}")
            analyze_matrix(series)
        else:
            filename = latest_csv(input_path) if input_path.is_dir() else input_path
            if not filename.is_file():
                raise ValueError(f"CSV not found: {filename}")
            analyze(filename)
    except (OSError, ValueError) as error:
        print(f"Analysis error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
