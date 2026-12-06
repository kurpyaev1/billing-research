#!/usr/bin/env python3
"""CP-1 stage 11: PMU study of access locality and branch distributions.

Core profiles: locality (cycles/instructions/cache-misses), branch
(cycles/instructions/branches/branch-misses). Optional memory detail is
measured separately to avoid event multiplexing. Never infer PMU values
from a simulated perf executable.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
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


SIZES = (4096, 1_000_000)
LOCALITY_MODES = ("direct", "indexed", "shuffled")
BRANCH_MODES = ("all_zero", "all_nonzero", "alternating", "shuffled50")
EVENT_MAP = {
    "locality": ("cycles:u", "instructions:u", "cache-misses:u"),
    "branch": ("cycles:u", "instructions:u", "branches:u", "branch-misses:u"),
    "memory_detail": ("L1-dcache-load-misses:u", "dTLB-load-misses:u"),
}
ALL_EVENTS = tuple(dict.fromkeys(event for events in EVENT_MAP.values() for event in events))
BENCHMARK_FIELDS = (
    "experiment", "layout", "mode", "events", "passes", "elapsed_ns", "fingerprint", "index_hash"
)
SUMMARY_FIELDS = (
    "round", "order_in_round", "profile", "experiment", "layout", "mode",
    "events", "active_bytes", "passes", "total_charges", "elapsed_ns",
    "fingerprint", "index_hash", "ns_per_charge", "mcharges_per_sec",
    "cycles", "instructions", "cache_misses", "branches", "branch_misses",
    "l1d_load_misses", "dtlb_load_misses", "ipc", "branch_miss_rate_pct", "cycles_per_charge",
    "instructions_per_charge", "cache_misses_per_charge", "branches_per_charge",
    "branch_misses_per_charge", "l1d_load_misses_per_charge", "dtlb_load_misses_per_charge",
    "cycles_running_pct", "instructions_running_pct", "cache_misses_running_pct",
    "branches_running_pct", "branch_misses_running_pct", "l1d_running_pct", "dtlb_running_pct",
)
MEDIAN_FIELDS = (
    "profile", "experiment", "layout", "mode", "events", "active_bytes", "runs",
    "passes", "total_charges", "median_ns_per_charge", "min_ns_per_charge",
    "max_ns_per_charge", "median_cycles_per_charge", "median_instructions_per_charge",
    "median_cache_misses_per_charge", "median_branches_per_charge",
    "median_branch_misses_per_charge", "median_l1d_load_misses_per_charge",
    "median_dtlb_load_misses_per_charge", "median_ipc", "median_branch_miss_rate_pct",
)
COMPARE_FIELDS = (
    "experiment", "layout", "events", "baseline_mode", "comparison_mode",
    "baseline_ns_per_charge", "comparison_ns_per_charge", "comparison_vs_baseline_pct",
    "comparison_speedup_baseline_over_comparison",
)
EVENT_COLUMNS = {
    "cycles:u": ("cycles", "cycles_running_pct"),
    "instructions:u": ("instructions", "instructions_running_pct"),
    "cache-misses:u": ("cache_misses", "cache_misses_running_pct"),
    "branches:u": ("branches", "branches_running_pct"),
    "branch-misses:u": ("branch_misses", "branch_misses_running_pct"),
    "L1-dcache-load-misses:u": ("l1d_load_misses", "l1d_running_pct"),
    "dTLB-load-misses:u": ("dtlb_load_misses", "dtlb_running_pct"),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def optional_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return "NA"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def command_output(command: list[str], timeout: int = 15) -> str:
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        return p.stdout if p.returncode == 0 else f"unavailable (exit {p.returncode}): {p.stderr}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}"


def machine_model() -> str:
    for line in optional_file(Path("/proc/cpuinfo")).splitlines():
        if line.startswith("model name") and ":" in line:
            return line.split(":", 1)[1].strip()
    return "NA"


def new_folder(root: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for suffix in range(1000):
        folder = root / (f"access-branch-{timestamp}" + (f"-{suffix:03d}" if suffix else ""))
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise RuntimeError("Cannot create a unique results directory")


def numeric_or_na(text: str) -> str:
    if not text or text.startswith("<") or text.lower() in {
            "not counted", "not supported", "n/a", "na"}:
        return "NA"
    try:
        x = Decimal(text)
    except InvalidOperation:
        return "NA"
    return str(x) if x.is_finite() and x >= 0 else "NA"


def parse_perf(raw: str, expected: tuple[str, ...]) -> dict[str, tuple[str, str]]:
    result = {event: ("NA", "NA") for event in expected}
    seen: set[str] = set()
    for record in csv.reader(io.StringIO(raw), delimiter=","):
        if len(record) < 3 or record[0].lstrip().startswith("#"):
            continue
        label = record[2].strip()
        # perf can omit the :u suffix in display; do not guess unrelated events.
        keys = [event for event in expected if label in {event, event.removesuffix(":u")}]
        if len(keys) != 1:
            continue
        event = keys[0]
        if event in seen:
            raise ValueError(f"Duplicate perf event: {event}")
        seen.add(event)
        value = numeric_or_na(record[0].strip())
        pct = numeric_or_na(record[4].strip()) if len(record) > 4 else "NA"
        if pct != "NA" and Decimal(pct) > 100:
            raise ValueError(f"Invalid perf scheduling percentage: {event}")
        result[event] = (value, pct)
    if seen != set(expected):
        raise ValueError(f"Missing perf events: {sorted(set(expected) - seen)}")
    return result


def parse_benchmark(stdout: str, case: tuple[str, str, str, int], passes: int) -> dict[str, str]:
    reader = csv.DictReader(io.StringIO(stdout))
    if tuple(reader.fieldnames or ()) != BENCHMARK_FIELDS:
        raise ValueError(f"Unexpected benchmark CSV header: {reader.fieldnames}")
    rows = list(reader)
    if len(rows) != 1:
        raise ValueError(f"Benchmark must print exactly one row, got {len(rows)}")
    row = rows[0]
    exp, layout, mode, size = case
    if (row["experiment"], row["layout"], row["mode"], row["events"], row["passes"]) != (
            exp, layout, mode, str(size), str(passes)):
        raise ValueError(f"Unexpected benchmark parameters: {row}")
    if int(row["elapsed_ns"]) <= 0 or int(row["fingerprint"]) < 0 or int(row["index_hash"]) < 0:
        raise ValueError(f"Invalid duration or fingerprints: {row}")
    return row


def ratio(n: str, d: str | int, places: int = 9) -> str:
    if n == "NA" or str(d) == "NA" or Decimal(str(d)) == 0:
        return "NA"
    return f"{Decimal(n) / Decimal(str(d)):.{places}f}"


def cases_for_sizes(sizes: tuple[int, ...]) -> list[tuple[str, str, str, int]]:
    result: list[tuple[str, str, str, int]] = []
    for n in sizes:
        for layout in ("aos", "soa"):
            for mode in LOCALITY_MODES:
                result.append(("locality", layout, mode, n))
        for mode in BRANCH_MODES:
            result.append(("branch", "aos", mode, n))
    return result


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


def profile_once(perf: str, binary: Path, folder: Path, case: tuple[str, str, str, int],
                 profile: str, passes: int, round_number: int, order_number: int,
                 cpu: int | None) -> dict[str, str]:
    exp, layout, mode, n = case
    stem = f"n{n:08d}-{exp}-{layout}-{mode}-{profile}-r{round_number:02d}"
    raw_csv = folder / f"{stem}.perf.csv"
    program_csv = folder / f"{stem}.benchmark.csv"
    stderr_file = folder / f"{stem}.stderr.txt"
    events = EVENT_MAP[profile]
    with tempfile.TemporaryDirectory(prefix="cp1-access-branch-") as temp:
        control = Path(temp) / "control.fifo"
        ack = Path(temp) / "ack.fifo"
        os.mkfifo(control, 0o600)
        os.mkfifo(ack, 0o600)
        ctl_hold = os.open(control, os.O_RDWR | os.O_NONBLOCK)
        ack_hold = os.open(ack, os.O_RDWR | os.O_NONBLOCK)
        try:
            cmd = [perf, "stat", "--delay=-1", f"--control=fifo:{control},{ack}",
                   "-x,", "-o", str(raw_csv), "-e", ",".join(events), "--",
                   str(binary), "--experiment", exp, "--layout", layout,
                   "--mode", mode, "--events", str(n), "--passes", str(passes),
                   "--perf-control", str(control), "--perf-ack", str(ack)]
            with pinned_cpu(cpu):
                try:
                    p = subprocess.run(cmd, text=True, capture_output=True,
                                       check=False, timeout=240)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError(f"{stem}: profiling timed out") from exc
        finally:
            os.close(ack_hold)
            os.close(ctl_hold)
    program_csv.write_text(p.stdout, encoding="utf-8")
    stderr_file.write_text(p.stderr, encoding="utf-8")
    if p.returncode != 0:
        raise RuntimeError(f"{stem}: perf/benchmark exit={p.returncode}; see {stderr_file}")
    measured = parse_benchmark(p.stdout, case, passes)
    if not raw_csv.is_file():
        raise RuntimeError(f"{stem}: perf did not save its raw events")
    counters = parse_perf(raw_csv.read_text(encoding="utf-8", errors="replace"), events)
    if profile != "memory_detail" and any(counters[name][0] == "NA" for name in ("cycles:u", "instructions:u")):
        raise RuntimeError(f"{stem}: required PMU cycles/instructions unavailable")

    total = n * passes
    row = dict.fromkeys(SUMMARY_FIELDS, "NA")
    row.update({
        "round": str(round_number), "order_in_round": str(order_number),
        "profile": profile, "experiment": exp, "layout": layout, "mode": mode,
        "events": str(n), "active_bytes": str(n * (36 if exp == "locality" and mode != "direct" else 32)),
        "passes": str(passes), "total_charges": str(total),
        "elapsed_ns": measured["elapsed_ns"], "fingerprint": measured["fingerprint"],
        "index_hash": measured["index_hash"],
        "ns_per_charge": ratio(measured["elapsed_ns"], total),
        "mcharges_per_sec": ratio(str(total * 1000), measured["elapsed_ns"], 6),
    })
    for name in events:
        value, running_pct = counters[name]
        col, pct = EVENT_COLUMNS[name]
        row[col] = value
        row[pct] = running_pct
        row[f"{col}_per_charge"] = ratio(value, total, 12)
    row["ipc"] = ratio(row["instructions"], row["cycles"])
    if row["branch_misses"] != "NA" and row["branches"] != "NA":
        row["branch_miss_rate_pct"] = ratio(str(Decimal(row["branch_misses"]) * 100), row["branches"], 6)
    return row


def check_fingerprints(rows: list[dict[str, str]], sizes: tuple[int, ...]) -> None:
    for n in sizes:
        loc = [r for r in rows if r["events"] == str(n) and r["experiment"] == "locality"]
        if len({r["fingerprint"] for r in loc}) != 1:
            raise RuntimeError(f"Locality computations disagree at N={n}")
        order_hashes: dict[str, set[str]] = {}
        for r in loc:
            order_hashes.setdefault(r["mode"], set()).add(r["index_hash"])
        if any(len(values) != 1 for values in order_hashes.values()):
            raise RuntimeError(f"Inconsistent index order at N={n}")
        if order_hashes.get("direct") != order_hashes.get("indexed"):
            raise RuntimeError(f"Identity index order does not match direct order at N={n}")
        if order_hashes.get("shuffled") == order_hashes.get("indexed"):
            raise RuntimeError(f"Shuffled order equals identity at N={n}")
        branch = [r for r in rows if r["events"] == str(n) and r["experiment"] == "branch"]
        for mode in BRANCH_MODES:
            if len({r["fingerprint"] for r in branch if r["mode"] == mode}) != 1:
                raise RuntimeError(f"Branch results changed across runs at N={n} / {mode}")
        alternating = {r["fingerprint"] for r in branch if r["mode"] == "alternating"}
        shuffled = {r["fingerprint"] for r in branch if r["mode"] == "shuffled50"}
        if alternating != shuffled:
            raise RuntimeError(f"Mixed branch distributions have different results at N={n}")


def median_raw(values: list[str]) -> str:
    return "NA" if not values or "NA" in values else str(statistics.median(Decimal(v) for v in values))


def save_csv(path: Path, cols: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)


def write_tables(folder: Path, rows: list[dict[str, str]], sizes: tuple[int, ...], runs: int,
                 memory_runs: int) -> None:
    save_csv(folder / "summary.csv", SUMMARY_FIELDS, rows)
    median_rows: list[dict[str, str]] = []
    groups: dict[tuple[str, str, str, str, int], list[dict[str, str]]] = {}
    for row in rows:
        key = (row["profile"], row["experiment"], row["layout"], row["mode"], int(row["events"]))
        groups.setdefault(key, []).append(row)
    for (profile, exp, layout, mode, n), group in sorted(groups.items()):
        expected = memory_runs if profile == "memory_detail" else runs
        if len(group) != expected:
            raise RuntimeError(f"Incomplete case {profile}/{exp}/{layout}/{mode}/{n}")
        def median_col(name: str) -> str:
            return median_raw([r[name] for r in group])
        med = {
            "profile": profile, "experiment": exp, "layout": layout, "mode": mode,
            "events": str(n), "active_bytes": group[0]["active_bytes"],
            "runs": str(len(group)), "passes": group[0]["passes"],
            "total_charges": group[0]["total_charges"],
            "median_ns_per_charge": median_col("ns_per_charge"),
            "min_ns_per_charge": str(min(Decimal(r["ns_per_charge"]) for r in group)),
            "max_ns_per_charge": str(max(Decimal(r["ns_per_charge"]) for r in group)),
            "median_ipc": median_col("ipc"),
            "median_branch_miss_rate_pct": median_col("branch_miss_rate_pct"),
        }
        for column in ("cycles", "instructions", "cache_misses", "branches", "branch_misses",
                       "l1d_load_misses", "dtlb_load_misses"):
            med[f"median_{column}_per_charge"] = median_col(f"{column}_per_charge")
        median_rows.append(med)
    save_csv(folder / "medians.csv", MEDIAN_FIELDS, median_rows)

    index = {(r["profile"], r["experiment"], r["layout"], r["mode"], r["events"]): r
             for r in median_rows}
    comparisons: list[dict[str, str]] = []
    for n in sizes:
        for layout in ("aos", "soa"):
            for baseline, other in (("direct", "indexed"), ("indexed", "shuffled")):
                a = index[("locality", "locality", layout, baseline, str(n))]["median_ns_per_charge"]
                b = index[("locality", "locality", layout, other, str(n))]["median_ns_per_charge"]
                comparisons.append({
                    "experiment": "locality", "layout": layout, "events": str(n),
                    "baseline_mode": baseline, "comparison_mode": other,
                    "baseline_ns_per_charge": a, "comparison_ns_per_charge": b,
                    "comparison_vs_baseline_pct": ratio(str((Decimal(b) - Decimal(a)) * 100), a, 4),
                    "comparison_speedup_baseline_over_comparison": ratio(a, b, 6),
                })
        a = index[("branch", "branch", "aos", "alternating", str(n))]["median_ns_per_charge"]
        b = index[("branch", "branch", "aos", "shuffled50", str(n))]["median_ns_per_charge"]
        comparisons.append({
            "experiment": "branch", "layout": "aos", "events": str(n),
            "baseline_mode": "alternating", "comparison_mode": "shuffled50",
            "baseline_ns_per_charge": a, "comparison_ns_per_charge": b,
            "comparison_vs_baseline_pct": ratio(str((Decimal(b) - Decimal(a)) * 100), a, 4),
            "comparison_speedup_baseline_over_comparison": ratio(a, b, 6),
        })
    save_csv(folder / "comparison.csv", COMPARE_FIELDS, comparisons)


def probe_optional_memory(perf: str, cpu: int | None, folder: Path) -> bool:
    cmd = [perf, "stat", "-x,", "-e", ",".join(EVENT_MAP["memory_detail"]), "--", "/bin/true"]
    try:
        with pinned_cpu(cpu):
            p = subprocess.run(cmd, text=True, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        (folder / "optional-memory-probe.txt").write_text(f"Error: {exc}\n", encoding="utf-8")
        return False
    (folder / "optional-memory-probe.txt").write_text(
        f"command={' '.join(cmd)}\nexit={p.returncode}\nstdout:\n{p.stdout}\nstderr:\n{p.stderr}",
        encoding="utf-8")
    if p.returncode != 0:
        return False
    try:
        probe = parse_perf(p.stderr, EVENT_MAP["memory_detail"])
        return all(value != "NA" for value, _ in probe.values())
    except ValueError:
        return False


def select_cpu(text: str) -> int | None:
    if text == "none":
        return None
    possible = sorted(os.sched_getaffinity(0))
    if not possible:
        raise RuntimeError("No available logical CPU")
    if text == "auto":
        return possible[0]
    chosen = int(text)
    if chosen not in possible:
        raise ValueError(f"Requested CPU {chosen} not in allowed CPU set {possible}")
    return chosen


def execute(args: argparse.Namespace) -> Path:
    if args.build_config != "Release":
        raise ValueError("Stage 11 hardware profiling requires Release")
    if platform.system() != "Linux":
        raise ValueError("Stage 11 hardware profiling requires Linux")
    kernel = optional_file(Path("/proc/sys/kernel/osrelease")).lower()
    if "microsoft" in kernel or "wsl" in kernel:
        raise ValueError("Stage 11 PMU measurements require native Linux, not WSL")
    if not 1 <= args.runs <= 10 or not 1 <= args.memory_runs <= 10:
        raise ValueError("--runs and --memory-runs must be in 1..10")
    if not 1_000_000 <= args.target_charges <= 100_000_000:
        raise ValueError("--target-charges must be in 1000000..100000000")
    sizes = tuple(sorted(set(int(v) for v in args.sizes.split(","))))
    if not sizes or any(v < 256 or v > 1_000_000 or v % 2 for v in sizes):
        raise ValueError("--sizes must contain even counts in 256..1000000")
    if any((args.target_charges + n - 1) // n > 100_000 for n in sizes):
        raise ValueError("Requested work exceeds the pass limit")
    binary = args.executable.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Benchmark binary is not executable")
    perf = shutil.which("perf")
    if perf is None:
        raise RuntimeError("Linux perf not found")
    cpu = select_cpu(args.cpu)
    root = args.results_dir.resolve()
    root.mkdir(exist_ok=True, parents=True)
    folder = new_folder(root)
    binary_sha = sha256(binary)
    cases = cases_for_sizes(sizes)
    metadata = {
        "series_id": folder.name, "started_utc": utc_now(),
        "build_config": args.build_config, "sizes": ",".join(map(str, sizes)),
        "runs_per_case": str(args.runs), "target_charges_per_case": str(args.target_charges),
        "core_case_count": str(len(cases)), "expected_core_processes": str(len(cases) * args.runs),
        "extra_memory_mode": args.extra_memory, "extra_memory_runs": str(args.memory_runs),
        "measurement_scope": "perf-gated-compute-only",
        "affinity_cpu": str(cpu) if cpu is not None else "unrestricted",
        "seed_hex": "0xC0FFEE0D15EA5E11", "executable_sha256": binary_sha,
        "core_locality_events": ",".join(EVENT_MAP["locality"]),
        "core_branch_events": ",".join(EVENT_MAP["branch"]),
        "optional_memory_events": ",".join(EVENT_MAP["memory_detail"]),
    }

    def manifest(status: str, failure: str = "") -> None:
        entries = dict(metadata)
        entries["status"] = status
        if status == "complete":
            entries["finished_utc"] = utc_now()
        if failure:
            entries["failure"] = failure.replace("\n", " ")[:500]
        (folder / "manifest.txt").write_text(
            "".join(f"{k}={v}\n" for k, v in entries.items()), encoding="utf-8")

    manifest("incomplete")
    system = (
        f"recorded_utc={utc_now()}\nhostname={platform.node()}\nos={platform.platform()}\n"
        f"kernel={kernel}\ncpu_model={machine_model()}\n"
        f"allowed_cpu_set={sorted(os.sched_getaffinity(0))}\nselected_cpu={cpu}\n"
        f"compiler={args.compiler}\ncompiler_version={args.compiler_version}\n"
        f"cxx_flags={args.cxx_flags}\nrelease_flags={args.release_flags}\n"
        f"python={sys.version.split()[0]}\n"
        f"binary={binary}\nbinary_sha256={binary_sha}\nperf={perf}\n"
        f"perf_version={command_output([perf, '--version']).strip()}\n"
        f"perf_event_paranoid={optional_file(Path('/proc/sys/kernel/perf_event_paranoid'))}\n"
        f"scaling_governor={optional_file(Path(f'/sys/devices/system/cpu/cpu{cpu or 0}/cpufreq/scaling_governor'))}\n"
        f"nmi_watchdog={optional_file(Path('/proc/sys/kernel/nmi_watchdog'))}\n"
        f"\n[lscpu]\n{command_output(['lscpu'])}\n"
        f"\n[Memory]\n" + "\n".join(line for line in optional_file(Path("/proc/meminfo")).splitlines()
                                        if line.startswith(("MemTotal:", "MemAvailable:"))) + "\n"
    )
    (folder / "system.txt").write_text(system, encoding="utf-8")
    (folder / "perf-list-cache.txt").write_text(command_output([perf, "list", "cache"]), encoding="utf-8")

    rows: list[dict[str, str]] = []
    print(f"CP-1 stage 11 locality and branches: {folder}", flush=True)
    print(f"Pinned logical CPU: {cpu}; {len(cases)} cases x {args.runs} runs", flush=True)
    try:
        for run in range(1, args.runs + 1):
            ordered = list(cases)
            rotate = (run * 7) % len(ordered)
            ordered = ordered[rotate:] + ordered[:rotate]
            if run % 2 == 0:
                ordered.reverse()
            for position, case in enumerate(ordered, start=1):
                n = case[3]
                passes = (args.target_charges + n - 1) // n
                print(f"Core {run}/{args.runs}, {position}/{len(ordered)}: "
                      f"{case[0]}/{case[1]}/{case[2]} N={n} x{passes}", flush=True)
                row = profile_once(perf, binary, folder, case, case[0], passes, run, position, cpu)
                if sha256(binary) != binary_sha:
                    raise RuntimeError("Benchmark executable changed during the series")
                rows.append(row)
        if len(rows) != len(cases) * args.runs:
            raise RuntimeError("Incomplete core matrix")
        check_fingerprints(rows, sizes)
        optional_supported = False
        if args.extra_memory != "off" and 1_000_000 in sizes:
            optional_supported = probe_optional_memory(perf, cpu, folder)
            if args.extra_memory == "on" and not optional_supported:
                raise RuntimeError("Requested detailed memory counters are unavailable")
        metadata["optional_memory_status"] = (
            "measured" if optional_supported else
            ("unavailable" if args.extra_memory != "off" and 1_000_000 in sizes else "not_requested")
        )
        extra_cases = [case for case in cases if case[0] == "locality" and
                       case[3] == 1_000_000 and case[2] in {"indexed", "shuffled"}]
        metadata["expected_extra_processes"] = str(len(extra_cases) * args.memory_runs if optional_supported else 0)
        if optional_supported:
            for run in range(1, args.memory_runs + 1):
                ordered = extra_cases if run % 2 else list(reversed(extra_cases))
                for position, case in enumerate(ordered, start=1):
                    n = case[3]
                    passes = (args.target_charges + n - 1) // n
                    print(f"Memory {run}/{args.memory_runs}, {position}/{len(ordered)}: "
                          f"{case[1]}/{case[2]} N={n}", flush=True)
                    row = profile_once(perf, binary, folder, case, "memory_detail", passes,
                                       run, position, cpu)
                    if sha256(binary) != binary_sha:
                        raise RuntimeError("Benchmark executable changed during the series")
                    rows.append(row)
            check_fingerprints(rows, sizes)
        write_tables(folder, rows, sizes, args.runs, args.memory_runs)
        manifest("complete")
        print(f"Complete: {folder}", flush=True)
        for row in rows:
            for event, (column, pct_column) in EVENT_COLUMNS.items():
                if row[column] == "NA":
                    continue
                if row[pct_column] != "NA" and Decimal(row[pct_column]) < Decimal("99"):
                    print(f"WARNING: {row['experiment']}/{row['layout']}/{row['mode']}: "
                          f"{event} scheduled {row[pct_column]}%", file=sys.stderr)
        return folder
    except (RuntimeError, ValueError, OSError) as exc:
        manifest("incomplete", str(exc))
        print(f"ERROR: {exc}; partial data: {folder}", file=sys.stderr)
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
    parser.add_argument("--memory-runs", type=int, default=3)
    parser.add_argument("--target-charges", type=int, default=10_000_000)
    parser.add_argument("--sizes", default=",".join(str(size) for size in SIZES))
    parser.add_argument("--cpu", default="auto", help="auto or an allowed logical CPU number; none disables pinning")
    parser.add_argument("--extra-memory", choices=("auto", "off", "on"), default="auto")
    args = parser.parse_args()
    try:
        execute(args)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Stage 11 ended without a complete series: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
