#!/usr/bin/env python3
"""CP-1 stage 15: read-only audit of existing measurement series.

No numerical result is declared confirmed solely from status=complete: check
CSV cardinality, fingerprints and (for parallel/SIMD) raw-to-aggregate matches.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import statistics
import zipfile
from collections import Counter, defaultdict
from pathlib import Path


# id, series prefix, expected summary rows (None means no summary), required
SERIES = [
    ("06", "matrix-", 4, False),
    ("07", "perf-", 6, True),
    ("08", "layout-calls-", 2, True),
    ("09", "layout-call-perf-", 10, True),
    ("10", "cache-sweep-", 120, True),
    ("11", "access-branch-", 112, True),
    ("12", "batch-", 32, True),
    ("13", "simd-", None, True),
    ("13.1", "simd-experiment-", 12, True),
    ("14", "parallel-", 160, True),
]

BINARIES = {
    "07": "layout_benchmark",
    "08": "layout_call_benchmark",
    "09": "layout_call_perf_benchmark",
    "10": "layout_cache_sweep_benchmark",
    "11": "layout_access_branch_benchmark",
    "12": "layout_batch_benchmark",
    "13.1": "layout_simd_benchmark",
    "14": "layout_parallel_benchmark",
}


def same_float(x: str | float, y: str | float, *, rtol: float = 2e-5) -> bool:
    return math.isclose(float(x), float(y), rel_tol=rtol, abs_tol=0.000002)


def parse_manifest(data: str) -> dict[str, str]:
    result = {}
    for line in data.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def csv_rows(data: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data)))


class EvidenceReader:
    def __init__(self, path: Path):
        self.path = path
        self.archive = zipfile.ZipFile(path) if path.is_file() else None
        self.entries = (self.archive.namelist() if self.archive else
                        [str(f.relative_to(path)) for f in path.rglob("*") if f.is_file()])

    def close(self):
        if self.archive:
            self.archive.close()

    def name(self, suffix: str) -> str | None:
        names = [name for name in self.entries if name.endswith(suffix)]
        return names[0] if len(names) == 1 else None

    def read(self, name: str) -> str:
        if self.archive:
            return self.archive.read(name).decode("utf-8-sig", errors="replace")
        return (self.path / name).read_text(encoding="utf-8-sig")

    def test_archive(self) -> None:
        if self.archive:
            failure = self.archive.testzip()
            if failure:
                raise ValueError(f"Damaged ZIP member: {failure}")


def select_latest(results: Path, prefix: str) -> tuple[Path | None, list[str]]:
    candidates = []
    for path in results.glob(prefix + "*"):
        if not (path.is_dir() or path.suffix == ".zip"):
            continue
        # simd- must exclude simd-experiment-, and archive names are series ids
        if prefix == "simd-" and path.name.startswith("simd-experiment-"):
            continue
        name = path.name.removesuffix(".zip")
        if not re.match(r"^" + re.escape(prefix) + r"\d{8}-\d{6}$", name):
            continue
        candidates.append(path)
    # Prefer newest completed series, and directory over ZIP for same series.
    candidates.sort(key=lambda x: (x.name.removesuffix(".zip"), x.is_dir()), reverse=True)
    seen, notes = set(), []
    for p in candidates:
        stem = p.name.removesuffix(".zip")
        if stem in seen:
            continue
        seen.add(stem)
        try:
            r = EvidenceReader(p)
            try:
                mn = r.name("/manifest.txt") or r.name("manifest.txt")
                if mn:
                    status = parse_manifest(r.read(mn)).get("status", "unknown")
                    if status == "complete":
                        return p, notes
                    notes.append(f"{stem}: {status}")
                else:
                    notes.append(f"{stem}: no manifest")
            finally:
                r.close()
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            notes.append(f"{stem}: unreadable ({e})")
    return None, notes


def validate_fingerprints(stage: str, rows: list[dict[str,str]]) -> None:
    if not rows or "fingerprint" not in rows[0]:
        return
    if stage in ("07", "09", "10", "14"):
        by_event = defaultdict(set)
        for row in rows:
            by_event[row.get("events", "unknown")].add(row["fingerprint"])
        if any(len(s) != 1 for s in by_event.values()):
            raise ValueError("different fingerprints for the same dataset size")
    if stage == "11":
        # Branch alternating/shuffled50 must have identical outputs, but
        # locality/shuffled may write in processing order and differ.
        by_event = defaultdict(lambda: defaultdict(set))
        for row in rows:
            if row.get("experiment") == "branch" and row.get("mode") in ("alternating", "shuffled50"):
                by_event[row["events"]][row["mode"]].add(row["fingerprint"])
        for event, modes in by_event.items():
            if modes.get("alternating") != modes.get("shuffled50"):
                raise ValueError(f"branch fingerprints differ at events={event}")


def audit_parallel(r: EvidenceReader, rows: list[dict[str,str]]) -> dict[str, object]:
    if len(rows) != 160:
        raise ValueError("expected 160 parallel measurements")
    seen = set()
    by_key = defaultdict(list)
    for row in rows:
        event = int(row["events"])
        if row["layout"] not in ("aos", "soa") or row["kernel"] not in ("scalar_opt", "simd"):
            raise ValueError("unknown layout/kernel")
        if row["profile"] not in ("single", "two_cores", "smt_siblings", "four_threads"):
            raise ValueError("unknown parallel profile")
        idx = int(row["run"])
        key = (event, row["layout"], row["kernel"], row["profile"], idx)
        if key in seen:
            raise ValueError(f"duplicate parallel measurement {key}")
        seen.add(key)
        expected_cpu = {"single": "0", "two_cores": "0;1", "smt_siblings": "0;2", "four_threads": "0;1;2;3"}[row["profile"]]
        if row["cpus"] != expected_cpu or row["pinned"] != "1":
            raise ValueError(f"wrong affinity in {key}")
        filename = f"n{event:08d}-{row['layout']}-{row['kernel']}-{row['profile']}-run{idx:02d}.csv"
        n = r.name("/" + filename) or r.name(filename)
        if not n:
            raise ValueError(f"missing raw CSV: {filename}")
        rr = csv_rows(r.read(n))
        if len(rr) != 1:
            raise ValueError(f"wrong raw CSV cardinality: {filename}")
        for field in ("layout", "kernel", "profile", "events", "passes", "threads", "cpus", "pinned", "elapsed_ns", "fingerprint"):
            if row[field] != rr[0][field]:
                raise ValueError(f"raw/summary mismatch {filename}, {field}")
        computed = int(row["elapsed_ns"]) / (event * int(row["passes"]))
        if not same_float(computed, row["ns_per_charge"]):
            raise ValueError(f"incorrect ns_per_charge {filename}")
        by_key[key[:4]].append(int(row["elapsed_ns"]))
    if len(by_key) != 32 or any(len(v) != 5 for v in by_key.values()):
        raise ValueError("parallel profiles are incomplete")
    mname = r.name("/medians.csv") or r.name("medians.csv")
    if not mname:
        raise ValueError("missing parallel medians.csv")
    mrows = csv_rows(r.read(mname))
    if len(mrows) != 32:
        raise ValueError("expected 32 parallel median rows")
    for row in mrows:
        key = (int(row["events"]), row["layout"], row["kernel"], row["profile"])
        if not same_float(statistics.median(by_key[key]), row["median_elapsed_ns"], rtol=2e-7):
            raise ValueError(f"median mismatch for {key}")
        base = (key[0], key[1], key[2], "single")
        speedup = statistics.median(by_key[base]) / statistics.median(by_key[key])
        if not same_float(speedup, row["speedup_vs_single"]):
            raise ValueError(f"incorrect speedup for {key}")
    return {"raw_crosschecked": 160, "median_crosschecked": 32,
            "fingerprints_by_events": {str(event): next(iter({row["fingerprint"] for row in rows if int(row["events"]) == event})) for event in (1_000_000, 10_000_000)}}


def audit_simd(r: EvidenceReader, summary: list[dict[str, str]]) -> dict[str, object]:
    by_key = defaultdict(list)
    fingerprints = defaultdict(set)
    measurements = 0
    for n in r.entries:
        # Only raw trial CSVs, not aggregates.
        if not re.search(r"n\d{8}-(?:aos|soa)-run\d\d\.csv$", n):
            continue
        rr = csv_rows(r.read(n))
        if len(rr) != 21:
            raise ValueError(f"SIMD trial count != 21: {n}")
        for row in rr:
            key = (int(row["events"]), row["layout"], row["mode"])
            by_key[key].append((int(row["trial"]), int(row["elapsed_ns"])))
            fingerprints[key[0]].add(row["fingerprint"])
            if not same_float(int(row["elapsed_ns"]) / (int(row["events"]) * int(row["passes"])), row["ns_per_charge"]):
                raise ValueError(f"SIMD time normalization differs: {n}")
            measurements += 1
    if measurements != 420 or len(by_key) != 12:
        raise ValueError(f"wrong SIMD raw cardinality: {measurements} / {len(by_key)}")
    if any(len(v) != 35 for v in by_key.values()) or any(len(v) != 1 for v in fingerprints.values()):
        raise ValueError("SIMD input fingerprints/count differ")
    for row in summary:
        key = (int(row["events"]), row["layout"], row["mode"])
        rdata = by_key[key]
        per_run = defaultdict(list)
        # Raw files repeat trial numbers 1..7; original filenames provide run IDs,
        # but their order within by_key is grouped in sorted directory listings.
        # For a robust median-of-medians compare file-grouped samples instead.
        for filename in sorted(x for x in r.entries if re.search(r"n\d{8}-(?:aos|soa)-run\d\d\.csv$", x)):
            records = [x for x in csv_rows(r.read(filename)) if
                       int(x["events"]) == key[0] and x["layout"] == key[1] and x["mode"] == key[2]]
            if records:
                per_run[filename] = [float(x["ns_per_charge"]) for x in records]
        if len(per_run) != 5:
            raise ValueError(f"expected 5 independent SIMD runs for {key}")
        median = statistics.median(statistics.median(values) for values in per_run.values())
        if not same_float(median, row["median_ns_per_charge"]):
            raise ValueError(f"SIMD summary median mismatch: {key}")
    return {"raw_crosschecked": 420, "aggregated_crosschecked": 12,
            "fingerprints": {str(k): next(iter(v)) for k,v in fingerprints.items()}}


def audit_one(stage: str, path: Path, build: Path | None) -> dict[str, object]:
    r = EvidenceReader(path)
    try:
        r.test_archive()
        mname = r.name("/manifest.txt") or r.name("manifest.txt")
        if not mname:
            raise ValueError("manifest.txt missing")
        manifest = parse_manifest(r.read(mname))
        if manifest.get("status") != "complete":
            raise ValueError("manifest status is not complete")
        if manifest.get("build_config") not in (None, "Release"):
            raise ValueError("historical measurement is not a Release build")
        expected = next(x[2] for x in SERIES if x[0] == stage)
        out = {"stage": stage, "series": path.name.removesuffix(".zip"),
               "location": str(path), "manifest_status": "complete", "summary_rows": "n/a",
               "binary_hash": "unavailable", "issues": [], "checks": {}}
        if expected is not None:
            name = r.name("/summary.csv") or r.name("summary.csv")
            if not name:
                raise ValueError("summary.csv missing")
            rows = csv_rows(r.read(name))
            if len(rows) != expected:
                raise ValueError(f"summary.csv has {len(rows)} rows; expected {expected}")
            out["summary_rows"] = len(rows)
            validate_fingerprints(stage, rows)
            if stage == "14":
                out["checks"] = audit_parallel(r, rows)
            if stage == "13.1":
                out["checks"] = audit_simd(r, rows)
        else:
            if manifest.get("synthetic_probe_check") != "pass" or manifest.get("compiled_diagnostic_objects") != "11":
                raise ValueError("SIMD compilation/probe evidence incomplete")
        bin_name = BINARIES.get(stage)
        reference_sha = manifest.get("executable_sha256", manifest.get("binary_sha256"))
        if bin_name and reference_sha and build:
            p = build / bin_name
            if not p.is_file():
                out["binary_hash"] = "current binary missing"
                out["issues"].append("current binary not found for hash check")
            else:
                with p.open("rb") as binary_file:
                    current_sha = hashlib.file_digest(binary_file, "sha256").hexdigest()
                out["binary_hash"] = "match" if current_sha == reference_sha else "different"
                if current_sha != reference_sha:
                    out["issues"].append("current executable differs from historical measurement")
        return out
    finally:
        r.close()


def run_audit(results: Path, build: Path | None = None) -> dict[str, object]:
    inventory = []
    errors = []
    for stage, prefix, count, required in SERIES:
        path, older = select_latest(results, prefix)
        if path is None:
            line = f"Stage {stage}: no completed {prefix} series"
            inventory.append({"stage": stage, "series": "missing", "location": "",
                              "summary_rows": "n/a", "manifest_status": "missing", "binary_hash": "n/a",
                              "issues": older, "checks": {}})
            if required:
                errors.append(line)
            continue
        try:
            inventory.append(audit_one(stage, path, build))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            inventory.append({"stage": stage, "series": path.name, "location": str(path),
                              "summary_rows": "error", "manifest_status": "error",
                              "binary_hash": "not checked", "issues": [str(e)], "checks": {}})
            errors.append(f"Stage {stage}: {e}")
    return {"ready": not errors, "errors": errors, "series": inventory}


def write_inventory(report: dict[str, object], output: Path) -> None:
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with output.with_suffix(".csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["stage", "series", "manifest_status", "summary_rows", "binary_hash", "issues"])
        for x in report["series"]:
            writer.writerow([x["stage"], x["series"], x["manifest_status"], x["summary_rows"],
                             x["binary_hash"], "; ".join(x["issues"])])


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="CP-1 stage 15 historical evidence audit")
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--build", type=Path)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    report = run_audit(a.results, a.build)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    write_inventory(report, a.output)
    for x in report["series"]:
        print(f"stage {x['stage']}: {x['manifest_status']}, {x['series']}, binary={x['binary_hash']}")
    if report["errors"]:
        print("AUDIT INCOMPLETE:", *report["errors"], sep="\n - ")
    raise SystemExit(0 if report["ready"] else 1)
