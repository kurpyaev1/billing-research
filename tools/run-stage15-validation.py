#!/usr/bin/env python3
"""CP-1 stage 15. Final Release/Ctest/historical-evidence/repeatability check.

Read-only for existing project sources and historical measurements. Writes only
new results/final-validation-* series plus the experiment lock file.
"""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import traceback
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from stage15_audit import run_audit, write_inventory

# Expected CTest groups based on stage 01-14 source files. Count every test,
# including CTest smoke tests, not only GoogleTest TEST() macros.
REQUIRED_GROUPS = {
    "reference": (["TariffValue.", "TariffInvalid.", "TariffOverflow."], 20),
    "layout": (["LayoutConversion.", "LayoutCalculation.", "LayoutContract.", "LayoutFailure.", "LayoutShape."], 15),
    "call": (["LayoutCallExperiment."], 12),
    "call_perf": (["LayoutCallPerf."], 2),
    "cache": (["LayoutCacheSweep."], 2),
    "locality": (["LayoutAccessBranch.", "LayoutAccessBranchSmoke."], 19),
    "batch": (["LayoutBatch.", "LayoutBatchSmoke."], 18),
    "vectorization": (["LayoutSimdProbe."], 1),
    "simd": (["LayoutSimdExperiment."], 21),
    "parallel": (["LayoutParallel."], 14),
}
PROFILES = {
    "single": ("0", 1),
    "two_cores": ("0,1", 2),
    "smt_siblings": ("0,2", 2),
    "four_threads": ("0,1,2,3", 4),
}


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_command(args: list[str], output: Path, *, cwd: Path | None = None,
                timeout: int = 900) -> subprocess.CompletedProcess:
    with output.open("w", encoding="utf-8") as handle:
        handle.write("$ " + " ".join(args) + "\n")
        handle.flush()
        p = subprocess.run(args, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, check=False)
        handle.write(f"\n[exit_code={p.returncode}]\n")
    return p


def cmd_text(args: list[str], timeout: int = 12) -> str:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           check=False)
        return (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"UNAVAILABLE: {e}"


def cache_variables(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("//") or line.startswith("#") or "=" not in line:
            continue
        key_type, val = line.split("=", 1)
        values[key_type.split(":", 1)[0]] = val
    return values


def read_core(cpu: int) -> tuple[str, str]:
    base = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
    return ((base / "physical_package_id").read_text().strip(),
            (base / "core_id").read_text().strip())


def check_topology() -> dict[str, object]:
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise ValueError("Full stage 15 validation requires physical Linux x86-64 Mac mini")
    available = os.sched_getaffinity(0)
    if not {0, 1, 2, 3}.issubset(available):
        raise ValueError(f"CPUs 0,1,2,3 are not all available: {sorted(available)}")
    topology = {cpu: read_core(cpu) for cpu in (0, 1, 2, 3)}
    if not (topology[0] == topology[2] and topology[1] == topology[3]
            and topology[0] != topology[1] and
            len(set(package for package, _ in topology.values())) == 1):
        raise ValueError(f"Unexpected CPU topology: {topology}")
    model = next((line.split(":", 1)[1].strip() for line in
                  Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")), "unknown")
    if "i5-3210M" not in model:
        raise ValueError(f"This reproduction targets Intel Core i5-3210M, got {model}")
    return {"logical_cpu_map": {str(k): {"socket": v[0], "core": v[1]}
                                for k, v in topology.items()},
            "model": model, "affinity_allowed": sorted(available)}


def capture_system(output: Path, topology: dict[str, object] | None) -> None:
    sections = [f"created_utc={now_utc()}",
                f"uname={platform.uname()}",
                f"python={sys.version}",
                "\n[CPU topology check]", json.dumps(topology, ensure_ascii=False, indent=2),
                "\n[lscpu -e]", cmd_text(["lscpu", "-e=CPU,CORE,SOCKET,ONLINE"]),
                "\n[lscpu]", cmd_text(["lscpu"]),
                "\n[cmake --version]", cmd_text(["cmake", "--version"]),
                "\n[g++ --version]", cmd_text(["g++", "--version"]),
                "\n[free -h]", cmd_text(["free", "-h"]),
                "\n[governor]"]
    for cpu in [0, 1]:
        p = Path(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_governor")
        sections.append(f"cpu{cpu}=" + (p.read_text().strip() if p.exists() else "unavailable"))
    output.write_text("\n".join(sections) + "\n", encoding="utf-8")


def snapshot_sources(root: Path, output: Path) -> str:
    source_files = [root / "CMakeLists.txt"]
    for folder in ("cpu/include", "cpu/src", "cpu/tests", "cpu/benchmarks", "cpu/experiments", "cmake", "tools"):
        d = root / folder
        if d.is_dir():
            source_files.extend(f for f in d.rglob("*") if f.is_file() and
                                (f.suffix in (".cpp", ".hpp", ".h", ".cmake", ".py") or f.name == "CMakeLists.txt"))
    source_files = sorted(set(p for p in source_files if p.is_file()))
    digest = hashlib.sha256()
    with output.open("w", newline="", encoding="utf-8") as h:
        writer = csv.writer(h)
        writer.writerow(["path", "bytes", "sha256"])
        for p in source_files:
            relative = p.relative_to(root).as_posix()
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            digest.update(relative.encode() + b"\0" + sha.encode() + b"\n")
            writer.writerow([relative, p.stat().st_size, sha])
    return digest.hexdigest()


def binary_snapshot(build: Path, output: Path) -> dict[str, str]:
    targets = ["layout_benchmark", "layout_call_benchmark", "layout_call_perf_benchmark",
               "layout_cache_sweep_benchmark", "layout_access_branch_benchmark",
               "layout_batch_benchmark", "layout_simd_benchmark", "layout_parallel_benchmark"]
    fingerprints = {}
    with output.open("w", encoding="utf-8", newline="") as h:
        writer = csv.writer(h)
        writer.writerow(["target", "sha256"])
        for name in targets:
            binary = build / name
            if not binary.is_file():
                raise ValueError(f"Missing built executable: {binary}")
            sha = hashlib.sha256(binary.read_bytes()).hexdigest()
            fingerprints[name] = sha
            writer.writerow([name, sha])
    return fingerprints


def tests_discovered(build: Path, folder: Path) -> dict[str, object]:
    p = subprocess.run(["ctest", "--test-dir", str(build), "--show-only=json-v1"],
                       capture_output=True, text=True, timeout=100, check=False)
    (folder / "ctest-discovery.json").write_text(p.stdout, encoding="utf-8")
    (folder / "ctest-discovery.stderr.txt").write_text(p.stderr, encoding="utf-8")
    if p.returncode != 0:
        raise ValueError(f"CTest discovery failed: {p.stderr.strip()}")
    names = [x["name"] for x in json.loads(p.stdout)["tests"]]
    coverage = {}
    for group, (prefixes, expected_minimum) in REQUIRED_GROUPS.items():
        selected = [n for n in names if any(n.startswith(prefix) for prefix in prefixes)]
        coverage[group] = {"registered": len(selected), "required": expected_minimum}
        if len(selected) < expected_minimum:
            raise ValueError(f"CTest group {group}: {len(selected)} tests; expected at least {expected_minimum}")
    return {"registered": len(names), "groups": coverage, "test_names": names}


def run_tests(build: Path, folder: Path) -> dict[str, object]:
    xml = folder / "ctest-junit.xml"
    args = ["ctest", "--test-dir", str(build), "--parallel", "2", "--output-on-failure",
            "--output-junit", str(xml)]
    p = run_command(args, folder / "ctest.log", timeout=900)
    if not xml.is_file():
        raise ValueError(f"CTest did not produce JUnit XML; see ctest.log (exit={p.returncode})")
    root = ET.parse(xml).getroot()
    cases = root.findall(".//testcase")
    failures = sum(bool(c.findall("failure") or c.findall("error")) for c in cases)
    skipped = sum(bool(c.findall("skipped")) for c in cases)
    result = {"executed": len(cases), "failures": failures, "skipped": skipped,
              "exit_code": p.returncode}
    if p.returncode or failures or skipped or len(cases) < 124:
        raise ValueError(f"Full CTest suite unsuccessful: {result}; see ctest.log and JUnit")
    return result


def available_kib() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def replay(build: Path, folder: Path, historical_fingerprints: dict[str, str],
           rounds: int, sizes: tuple[int, ...], passes: dict[int, int]) -> dict[str, object]:
    binary = build / "layout_parallel_benchmark"
    if not binary.is_file():
        raise ValueError(f"Missing benchmark executable: {binary}")
    raw_dir = folder / "replay-raw"
    raw_dir.mkdir()
    runs = []
    run_keys = [(size, layout, kernel, profile, index)
                for index in range(1, rounds + 1)
                for size in sizes
                for layout in ("aos", "soa")
                for kernel in ("scalar_opt", "simd")
                for profile in PROFILES]
    # Balanced, deterministic rotation between rounds to limit order bias.
    random.Random(20261206).shuffle(run_keys)
    for number, (size, layout, kernel, profile, round_number) in enumerate(run_keys, 1):
        if size == 10_000_000:
            free = available_kib()
            if free is not None and free < 1_000_000:
                raise ValueError(f"Only {free} KiB MemAvailable; stop before 10m replay")
        cpus, nthreads = PROFILES[profile]
        cmd = [str(binary), "--layout", layout, "--kernel", kernel,
               "--profile", profile, "--events", str(size), "--passes", str(passes[size]),
               "--cpus", cpus, "--pin", "1"]
        stdout = raw_dir / f"run{number:03d}.csv"
        stderr = raw_dir / f"run{number:03d}.stderr.txt"
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=240, check=False)
        stdout.write_text(completed.stdout, encoding="utf-8")
        stderr.write_text(completed.stderr, encoding="utf-8")
        if completed.returncode:
            raise ValueError(f"Replay #{number} failed: {completed.stderr.strip()}")
        parsed = list(csv.DictReader(completed.stdout.splitlines()))
        if len(parsed) != 1:
            raise ValueError(f"Replay #{number}: missing/duplicate CSV row")
        row = parsed[0]
        expected = {"layout":layout, "kernel":kernel, "profile":profile,
                    "events":str(size), "passes":str(passes[size]),
                    "threads":str(nthreads), "cpus":cpus.replace(",",";"), "pinned":"1"}
        for key, value in expected.items():
            if row.get(key) != value:
                raise ValueError(f"Replay #{number}: {key}={row.get(key)!r} expected {value!r}")
        if int(row["elapsed_ns"]) <= 0:
            raise ValueError(f"Replay #{number}: nonpositive elapsed time")
        computed = int(row["elapsed_ns"]) / (size * passes[size])
        if abs(computed-float(row["ns_per_charge"])) > max(0.0001, computed*0.0001):
            raise ValueError(f"Replay #{number}: inconsistent normalized time")
        reference = historical_fingerprints.get(str(size))
        if reference is not None and row["fingerprint"] != reference:
            raise ValueError(f"Replay #{number}: fingerprint differs from stage 14 baseline at N={size}")
        runs.append({"round": round_number, "order": number, **row})
        if number % 12 == 0 or number == len(run_keys):
            print(f"[stage15] repeatability {number}/{len(run_keys)} processes", flush=True)
    by_event = defaultdict(set)
    for row in runs:
        by_event[int(row["events"])].add(row["fingerprint"])
    if any(len(v) != 1 for v in by_event.values()):
        raise ValueError("Different reference fingerprints across replay executors")
    with (folder / "replay-runs.csv").open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=["round", "order"] + list(parsed[0].keys()))
        w.writeheader(); w.writerows(runs)
    groups = defaultdict(list)
    for row in runs:
        groups[(int(row["events"]), row["layout"], row["kernel"], row["profile"])].append(int(row["elapsed_ns"]))
    if any(len(x) != rounds for x in groups.values()) or len(groups) != len(sizes) * 2 * 2 * 4:
        raise ValueError("Replay group is incomplete")
    comparisons = []
    with (folder / "replay-medians.csv").open("w", newline="", encoding="utf-8") as handle:
        w = csv.writer(handle)
        w.writerow(["events","layout","kernel","profile","runs","passes","median_elapsed_ns",
                    "median_ns_per_charge","speedup_vs_single","efficiency"])
        for (size, layout, kernel, profile), values in sorted(groups.items()):
            elapsed = statistics.median(values)
            base = statistics.median(groups[(size,layout,kernel,"single")])
            threads = PROFILES[profile][1]
            w.writerow([size, layout, kernel, profile, rounds, passes[size], f"{elapsed:.1f}",
                        f"{elapsed/(size*passes[size]):.7f}", f"{base/elapsed:.6f}",
                        f"{base/elapsed/threads:.6f}"])
    for size in sizes:
        for layout in ("aos", "soa"):
            for kernel in ("scalar_opt", "simd"):
                two = statistics.median(groups[(size,layout,kernel,"two_cores")])
                smt = statistics.median(groups[(size,layout,kernel,"smt_siblings")])
                single = statistics.median(groups[(size,layout,kernel,"single")])
                comparisons.append({"events":size,"layout":layout,"kernel":kernel,
                                    "two_cores_vs_single_speedup":round(single/two,5),
                                    "two_cores_vs_smt_speedup":round(smt/two,5),
                                    "two_cores_faster_than_smt":two<smt})
    with (folder / "replay-comparisons.csv").open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=list(comparisons[0].keys()))
        w.writeheader();w.writerows(comparisons)
    # A changed ranking is not a test failure: timings have noise. Log it for
    # scientific interpretation rather than falsely asserting determinism.
    anomalies = [x for x in comparisons if not x["two_cores_faster_than_smt"]]
    return {"processes":len(runs), "groups":len(groups),
            "fingerprints":{str(k):next(iter(v)) for k,v in by_event.items()},
            "comparison_anomalies":anomalies}


def produce_zip(folder: Path) -> Path:
    archive = folder.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                z.write(p, arcname=str(p.relative_to(folder.parent)))
    return archive


def main() -> int:
    ap = argparse.ArgumentParser(description="CP-1 stage 15 final project validation")
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--build", type=Path, required=True)
    ap.add_argument("--skip-build", action="store_true", help="CMake target already built dependencies")
    ap.add_argument("--quick", action="store_true", help="1m, 2 repetitions; diagnostic only")
    args = ap.parse_args()
    root, build = args.root.resolve(), args.build.resolve()
    results = root / "results"
    results.mkdir(exist_ok=True, parents=True)
    folder = results / ("final-validation-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(exist_ok=False)
    manifest: dict[str, object] = {"series_id":folder.name,"stage":"15",
        "created_utc":now_utc(), "project_root":str(root), "build_dir":str(build),
        "mode":"diagnostic_quick" if args.quick else "full", "status":"incomplete"}
    lock_path = results / ".layout-benchmark.lock"
    lock = lock_path.open("a+")
    try:
        # Avoid concurrent PMU and timing runs from other stages. It is an
        # advisory project lock. It does not stop unrelated OS activity.
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another CP-1 experiment holds results lock") from exc
        if not (root / "CMakeLists.txt").is_file():
            raise ValueError("Project root not found")
        if not (build / "CMakeCache.txt").is_file():
            raise ValueError("CMakeCache.txt not found: configure Release first")
        cache = cache_variables(build / "CMakeCache.txt")
        if cache.get("CMAKE_HOME_DIRECTORY") != str(root):
            raise ValueError("CMake build directory points to another source tree")
        if cache.get("CMAKE_BUILD_TYPE") != "Release":
            raise ValueError(f"Expected Release, got {cache.get('CMAKE_BUILD_TYPE')!r}")
        if cache.get("BUILD_TESTING", "ON").upper() not in ("ON", "TRUE", "1"):
            raise ValueError("BUILD_TESTING must be ON")
        if "-O3" not in cache.get("CMAKE_CXX_FLAGS_RELEASE", ""):
            raise ValueError("Release flags do not include -O3")
        manifest["compiler"] = cache.get("CMAKE_CXX_COMPILER", "unknown")
        manifest["release_flags"] = cache.get("CMAKE_CXX_FLAGS_RELEASE", "")
        manifest["source_tree_sha256"] = snapshot_sources(root, folder / "source-files-sha256.csv")
        manifest["git_head"] = cmd_text(["git", "-C", str(root), "rev-parse", "HEAD"])
        (folder / "git-status.txt").write_text(cmd_text(["git", "-C", str(root), "status", "--short"]) + "\n", encoding="utf-8")
        print("[stage15] Release configuration verified", flush=True)
        if not args.skip_build:
            p = run_command(["cmake", "--build", str(build), "--target", "all", "--parallel", "2"],
                            folder / "build.log", timeout=900)
            if p.returncode:
                raise ValueError("Release build failed; see build.log")
        else:
            (folder / "build.log").write_text("Build delegated to CMake target dependencies.\n", encoding="utf-8")
        manifest["binary_sha256"] = binary_snapshot(build, folder / "binary-sha256.csv")
        discovery = tests_discovered(build, folder)
        manifest["ctest_registered"] = discovery["registered"]
        (folder / "test-groups.json").write_text(json.dumps(discovery["groups"], indent=2) + "\n")
        print(f"[stage15] discovered {discovery['registered']} CTest tests", flush=True)
        manifest["ctest"] = run_tests(build, folder)
        print("[stage15] full CTest suite passed", flush=True)
        audited = run_audit(results, build)
        write_inventory(audited, folder / "historical-evidence.json")
        if not audited["ready"]:
            raise ValueError("Historical evidence incomplete: " + "; ".join(audited["errors"]))
        print("[stage15] historical series audited", flush=True)
        original = next(x for x in audited["series"] if x["stage"] == "14")
        historical_fingerprints = original["checks"]["fingerprints_by_events"]
        topology = check_topology()
        capture_system(folder / "system.txt", topology)
        rounds = 2 if args.quick else 3
        sizes = (1_000_000,) if args.quick else (1_000_000,10_000_000)
        manifest["replay"] = replay(build, folder, historical_fingerprints,
                                    rounds, sizes, {1_000_000:48,10_000_000:8})
        # Ensure no source was changed while validating.
        after = snapshot_sources(root, folder / "source-files-sha256-after.csv")
        if manifest["source_tree_sha256"] != after:
            raise ValueError("Source tree changed during validation")
        manifest["completed_utc"] = now_utc()
        manifest["status"] = "diagnostic_complete" if args.quick else "complete"
        print(f"[stage15] validation status={manifest['status']}", flush=True)
        return 0
    except Exception as exc:
        manifest["status"] = "incomplete"
        manifest["failure"] = str(exc)
        (folder / "failure.txt").write_text(str(exc) + "\n" + traceback.format_exc(), encoding="utf-8")
        print(f"[stage15] FAILED: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        manifest["finished_utc"] = now_utc()
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        archive = produce_zip(folder)
        print(f"[stage15] ARCHIVE: {archive}", flush=True)
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
