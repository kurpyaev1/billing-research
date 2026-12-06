#!/usr/bin/env python3
"""CP-1 stage 12: repeatable, CPU-pinned, timed batch-size matrix (no perf/PMU)."""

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
import shutil
import statistics
import subprocess
import sys
import zipfile

SIZES = (4096, 1_000_000)
LAYOUTS = ("aos", "soa")
MODES = ("per_operation", "batch_1", "batch_16", "batch_64", "batch_256",
         "batch_1024", "batch_4096", "batch_16384")
BATCH_SIZES = (0, 1, 16, 64, 256, 1024, 4096, 16384)
FIELDS = ("layout", "events", "passes", "trial", "order_index", "mode",
          "batch_size", "elapsed_ns", "ns_per_charge", "fingerprint")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def new_folder(root):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        name = f"batch-{stamp}" + (f"-{suffix:03d}" if suffix else "")
        folder = root / name
        try:
            folder.mkdir(parents=False, exist_ok=False)
            return folder
        except FileExistsError:
            continue
    raise RuntimeError("Cannot create a unique stage-12 results directory")


def command_output(command):
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=15,
                                   check=False)
        return completed.stdout + completed.stderr
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"Unavailable: {error}\n"


def cpu_choice(value):
    allowed = sorted(os.sched_getaffinity(0))
    if not allowed:
        raise RuntimeError("No allowed CPUs for process affinity")
    if value == "none":
        return None, allowed
    if value == "auto":
        return allowed[0], allowed
    cpu = int(value)
    if cpu not in allowed:
        raise RuntimeError(f"Requested CPU {cpu} is outside allowed set {allowed}")
    return cpu, allowed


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


def parse_run(text, layout, events, passes, trials, rotation):
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError(f"Unexpected benchmark CSV columns {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != len(MODES) * trials:
        raise ValueError(f"Expected {len(MODES) * trials} timed rows, got {len(rows)}")
    fingerprints = set()
    by_mode = {mode: [] for mode in MODES}
    for trial in range(1, trials + 1):
        for position in range(len(MODES)):
            row = rows[(trial - 1) * len(MODES) + position]
            index = (trial - 1 + rotation + position) % len(MODES)
            expected = (layout, events, passes, trial, position + 1,
                        MODES[index], BATCH_SIZES[index])
            actual = (row["layout"], int(row["events"]), int(row["passes"]),
                      int(row["trial"]), int(row["order_index"]), row["mode"],
                      int(row["batch_size"]))
            if expected != actual:
                raise ValueError(f"Unexpected scenario/position: {actual} != {expected}")
            duration = int(row["elapsed_ns"])
            ns_per_charge = float(row["ns_per_charge"])
            if duration <= 0 or not math.isfinite(ns_per_charge):
                raise ValueError("Invalid measurement")
            if abs(ns_per_charge - duration / (events * passes)) > 1e-5:
                raise ValueError("Incorrect normalized time")
            fingerprints.add(int(row["fingerprint"]))
            by_mode[row["mode"]].append(duration)
    if len(fingerprints) != 1:
        raise ValueError("Different output fingerprints for batch sizes")
    return by_mode, next(iter(fingerprints)), rows


def median_of_medians(runs, mode):
    return float(statistics.median([statistics.median(run[mode]) for run in runs]))


def create_archive(folder, root):
    archive = root / (folder.name + ".zip")
    staging = root / ("." + folder.name + ".zip.tmp")
    try:
        with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as output:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    output.write(path, path.relative_to(root))
        with zipfile.ZipFile(staging) as check:
            if check.testzip() is not None:
                raise RuntimeError("Archive integrity check failed")
            if f"{folder.name}/manifest.txt" not in check.namelist():
                raise RuntimeError("Archive is missing manifest")
        os.replace(staging, archive)
        return archive
    finally:
        staging.unlink(missing_ok=True)


def perform(args):
    if args.build_config != "Release":
        raise RuntimeError("Stage 12 must be built and run in Release")
    if platform.system() != "Linux":
        raise RuntimeError("Stage 12 hardware experiment requires Linux")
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
    cpu, allowed = cpu_choice(args.cpu)
    initial_sha = sha256(binary)
    manifest_data = {
        "series_id": folder.name,
        "started_utc": utc_now(),
        "build_config": args.build_config,
        "compiler": args.compiler,
        "compiler_version": args.compiler_version,
        "cxx_flags": args.cxx_flags,
        "release_flags": args.release_flags,
        "executable_sha256": initial_sha,
        "sizes": ",".join(map(str, SIZES)),
        "layouts": ",".join(LAYOUTS),
        "modes": ",".join(MODES),
        "runs_per_case": str(args.runs),
        "trials_per_run": str(args.trials),
        "target_charges": str(args.target_charges),
        "affinity_cpu": str(cpu) if cpu is not None else "unrestricted",
        "expected_processes": str(len(SIZES) * len(LAYOUTS) * args.runs),
        "expected_measurements": str(len(SIZES) * len(LAYOUTS) * args.runs * args.trials * len(MODES)),
    }

    def write_manifest(status, failure=""):
        manifest_data["status"] = status
        if failure:
            manifest_data["failure"] = str(failure).replace("\n", " ")[:600]
        if status == "complete":
            manifest_data["finished_utc"] = utc_now()
        (folder / "manifest.txt").write_text(
            "".join(f"{key}={value}\n" for key, value in manifest_data.items()),
            encoding="utf-8")

    write_manifest("incomplete")
    system = (
        f"hostname={platform.node()}\n"
        f"platform={platform.platform()}\n"
        f"kernel={platform.release()}\n"
        f"python={sys.version.split()[0]}\n"
        f"allowed_cpu_set={allowed}\nselected_cpu={cpu}\n"
        f"binary={binary}\nbinary_sha256={initial_sha}\n"
        f"governor={Path(f'/sys/devices/system/cpu/cpu{cpu or 0}/cpufreq/scaling_governor').read_text(encoding='utf-8').strip() if Path(f'/sys/devices/system/cpu/cpu{cpu or 0}/cpufreq/scaling_governor').is_file() else 'unavailable'}\n"
        "\n[lscpu]\n" + command_output(["lscpu"])
    )
    (folder / "system.txt").write_text(system, encoding="utf-8")

    try:
        collected = {}
        all_rows = []
        all_hashes = {}
        process_count = 0
        for events in SIZES:
            passes = (args.target_charges + events - 1) // events
            for run in range(1, args.runs + 1):
                # Alternate layout order by run; rotate scenario order by run/trial.
                layouts = LAYOUTS if run % 2 == 1 else tuple(reversed(LAYOUTS))
                for layout in layouts:
                    rotation = (run - 1) * 2 % len(MODES)
                    stem = f"n{events:08d}-{layout}-run{run:02d}"
                    command = [str(binary), "--layout", layout,
                               "--events", str(events), "--passes", str(passes),
                               "--trials", str(args.trials), "--rotation", str(rotation)]
                    print(f"Stage 12: {stem}, {events * passes} charges per trial", flush=True)
                    with pinned_cpu(cpu):
                        result = subprocess.run(command, capture_output=True, text=True,
                                                timeout=300, check=False)
                    (folder / f"{stem}.csv").write_text(result.stdout, encoding="utf-8")
                    (folder / f"{stem}.stderr.txt").write_text(result.stderr, encoding="utf-8")
                    if result.returncode != 0:
                        raise RuntimeError(f"{stem}: exit={result.returncode}; see stderr")
                    modes, fingerprint, rows = parse_run(result.stdout, layout, events,
                                                         passes, args.trials, rotation)
                    if (events in all_hashes and all_hashes[events] != fingerprint):
                        raise RuntimeError(f"Output fingerprints differ at N={events}")
                    all_hashes[events] = fingerprint
                    collected.setdefault((events, layout), []).append(modes)
                    all_rows.extend(rows)
                    process_count += 1
                    if sha256(binary) != initial_sha:
                        raise RuntimeError("Binary changed during the experiment")

        expected_measurements = len(SIZES) * len(LAYOUTS) * args.runs * args.trials * len(MODES)
        if process_count != len(SIZES) * len(LAYOUTS) * args.runs or len(all_rows) != expected_measurements:
            raise RuntimeError("Missing or duplicated measurements")

        with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["events", "layout", "mode", "batch_size", "runs", "trials_per_run",
                             "passes", "charges_per_trial", "median_elapsed_ms", "median_ns_per_charge",
                             "speedup_vs_per_operation", "speedup_vs_batch_1"])
            for events in SIZES:
                passes = (args.target_charges + events - 1) // events
                for layout in LAYOUTS:
                    runs = collected[(events, layout)]
                    medians = {mode: median_of_medians(runs, mode) for mode in MODES}
                    for mode, batch_size in zip(MODES, BATCH_SIZES):
                        elapsed = medians[mode]
                        writer.writerow([events, layout, mode, batch_size, args.runs, args.trials,
                                         passes, events * passes, f"{elapsed / 1e6:.6f}",
                                         f"{elapsed / (events * passes):.6f}",
                                         f"{medians['per_operation'] / elapsed:.6f}",
                                         f"{medians['batch_1'] / elapsed:.6f}"])

        with (folder / "run_medians.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["events", "layout", "run", "mode", "median_elapsed_ns", "median_ns_per_charge"])
            for (events, layout), runs in collected.items():
                passes = (args.target_charges + events - 1) // events
                for run, modes in enumerate(runs, 1):
                    for mode in MODES:
                        elapsed = float(statistics.median(modes[mode]))
                        writer.writerow([events, layout, run, mode, f"{elapsed:.1f}",
                                         f"{elapsed / (events * passes):.6f}"])

        write_manifest("complete")
        archive = create_archive(folder, root)
        print(f"Stage 12 complete: {process_count} processes, {len(all_rows)} timed measurements")
        print(f"Results: {folder}")
        print(f"Ready-to-transfer ZIP: {archive}")
        return archive
    except Exception as error:
        write_manifest("incomplete", str(error))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--build-config", required=True)
    parser.add_argument("--compiler", default="unknown")
    parser.add_argument("--compiler-version", default="unknown")
    parser.add_argument("--cxx-flags", default="")
    parser.add_argument("--release-flags", default="")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--target-charges", type=int, default=1_000_000)
    parser.add_argument("--cpu", default="auto")
    args = parser.parse_args()
    try:
        perform(args)
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Stage 12 failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
