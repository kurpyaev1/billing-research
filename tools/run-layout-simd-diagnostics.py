#!/usr/bin/env python3
"""CP-1 stage 13. Inspect vectorization; never modify existing project binaries.

Produces controlled GCC translation-unit diagnostics and a separate disassembly of
already built Release executables. Synthetic controls are not tariff calculations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import shlex
import subprocess
import sys
import traceback
import zipfile
from datetime import datetime, timezone
from pathlib import Path


SOURCES = (
    "cpu/src/layout.cpp",
    "cpu/src/layout_call_experiment.cpp",
    "cpu/src/charge_fields_diagnostic.cpp",
    "cpu/src/layout_batch.cpp",
    "cpu/experiments/simd_kernels.cpp",
)


def run(command: list[str], cwd: Path, *, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, text=True, capture_output=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          check=False)


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def new_result_directory(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("simd-%Y%m%d-%H%M%S")
    candidate = root / timestamp
    suffix = 2
    while candidate.exists():
        candidate = root / f"{timestamp}-{suffix}"
        suffix += 1
    candidate.mkdir(parents=True)
    return candidate


def require_success(result: subprocess.CompletedProcess[str], label: str) -> None:
    if result.returncode:
        error = (result.stderr or result.stdout)[-1800:]
        raise RuntimeError(f"{label}: exit={result.returncode}\n{error}")


def inspection(root: Path, results: Path, opts: argparse.Namespace) -> None:
    probe = Path(opts.probe_binary).resolve()
    base = Path(opts.base_binary).resolve()
    batch = Path(opts.batch_binary).resolve()
    for binary in (probe, base, batch):
        if not binary.is_file():
            raise FileNotFoundError(f"Missing Release binary: {binary}")
    for relative in SOURCES:
        if not (root / relative).is_file():
            raise FileNotFoundError(f"Missing source: {relative}")

    compiler_version = run([opts.compiler, "--version"], root)
    require_success(compiler_version, "compiler version")
    compiler_details = run([opts.compiler, "-v"], root)
    require_success(compiler_details, "compiler details")
    if "gcc version" not in (compiler_details.stdout + compiler_details.stderr).lower():
        raise RuntimeError("This experiment requires GCC, not a different compiler")

    metadata = [
        f"started_utc={datetime.now(timezone.utc).isoformat()}",
        f"compiler={opts.compiler}",
        f"compiler_first_line={compiler_version.stdout.splitlines()[0]}",
        f"cmake_cxx_flags={opts.cmake_flags}",
        f"cmake_release_flags={opts.cmake_release_flags}",
        "diagnostic_flags=-std=c++20 -O3 -DNDEBUG -march=x86-64 / -march=ivybridge",
        "diagnostic_translation_units_compiled_separately=true",
        "existing_Release_executables_disassembled_without_rebuilding=true",
        "perf_used=false",
        "tariff_kernel_modified=false",
        "probe_semantics=unsigned modular arithmetic; not financial semantics",
    ]
    for binary in (base, batch, probe):
        metadata.append(f"sha256_{binary.name}={sha256(binary)}")
    for relative in SOURCES:
        metadata.append(f"sha256_{relative}={sha256(root / relative)}")
    write(results / "source-provenance.txt", "\n".join(metadata) + "\n")

    system_commands = [
        ["uname", "-a"], ["lscpu"], ["bash", "-c", "grep -m1 '^flags' /proc/cpuinfo || true"],
    ]
    sysinfo = []
    for cmd in system_commands:
        try:
            res = run(cmd, root, timeout=15)
            sysinfo.append(f"$ {shlex.join(cmd)}\n{res.stdout}\n{res.stderr}\n")
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            sysinfo.append(f"$ {shlex.join(cmd)}\nUNAVAILABLE: {exc}\n")
    write(results / "system.txt", "\n".join(sysinfo))

    smoke = run([str(probe)], root, timeout=30)
    write(results / "probe-smoke.txt", f"exit={smoke.returncode}\n{smoke.stdout}{smoke.stderr}")
    require_success(smoke, "SIMD probe smoke test")

    # These are the CMake-produced binaries, not the controlled diagnostic objects.
    for label, binary in (("layout_call_benchmark", base),
                          ("layout_batch_benchmark", batch),
                          ("layout_simd_probe", probe)):
        disasm = run([opts.objdump, "-d", "-C", "--no-show-raw-insn", str(binary)], root)
        write(results / "built-binaries" / f"{label}.disasm.txt", disasm.stdout + disasm.stderr)
        require_success(disasm, f"objdump executable {label}")
        sym = run([opts.nm, "-C", "--defined-only", str(binary)], root)
        write(results / "built-binaries" / f"{label}.nm.txt", sym.stdout + sym.stderr)
        require_success(sym, f"nm executable {label}")

    rows: list[dict[str, str | int]] = []
    configs = (
        ("generic", ["-march=x86-64"]),
        ("ivybridge", ["-march=ivybridge"]),
    )
    for source in SOURCES:
        for config, arch_flags in configs:
            compile_unit(root, results, opts, source, config, arch_flags, rows)
    compile_unit(root, results, opts, "cpu/experiments/simd_kernels.cpp",
                 "ivybridge_no_vectorizer", ["-march=ivybridge", "-fno-tree-vectorize"], rows)

    with (results / "vectorization-overview.csv").open("w", encoding="utf-8", newline="") as stream:
        fields = ("source", "config", "vectorized_messages", "missed_messages",
                  "paddq_in_object", "pmulld_in_object", "compiler_exit")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    write(results / "notes.txt", "\n".join([
        "CP-1 stage 13: controlled compiler inspection, NOT a performance benchmark.",
        "IMPORTANT: Reports refer to separately compiled translation units with -O3 -DNDEBUG.",
        "They are NOT necessarily bit-identical to the existing CMake Release objects.",
        "built-binaries/ contains the actual existing CMake-produced Release binaries.",
        "Vectorized message counts may include conversion, initialization and other loops.",
        "Determine whether calculation loops are vectorized by correlating compiler messages",
        "to the source function and its assembly. An XMM instruction alone is insufficient.",
        "Synthetic cp1_probe_* kernels use wraparound unsigned math; they do not",
        "preserve tariff overflow checks and must never be treated as billing alternatives.",
        "Compare generic (-march=x86-64), ivybridge (-march=ivybridge), and",
        "ivybridge_no_vectorizer (probe only) as diagnostic compiler profiles.",
        "GCC: -fopt-info-vec-optimized-missed is recorded on stderr per translation unit.",
        "All diagnostic compilation commands are available in compiler/*.command.txt.",
        "No additional runtime benchmarks were performed.",
        "",
    ]))


def compile_unit(root: Path, results: Path, opts: argparse.Namespace,
                 source: str, config: str, arch_flags: list[str],
                 rows: list[dict[str, str | int]]) -> None:
    source_path = root / source
    short = source_path.stem
    key = f"{short}-{config}"
    obj = results / "objects" / f"{key}.o"
    obj.parent.mkdir(exist_ok=True)
    command = [opts.compiler, "-std=c++20", "-O3", "-DNDEBUG", *arch_flags,
               "-fopt-info-vec-optimized-missed", "-I", str(root / "cpu/include"),
               "-c", str(source_path), "-o", str(obj)]
    write(results / "compiler" / f"{key}.command.txt", shlex.join(command) + "\n")
    completed = run(command, root)
    write(results / "compiler" / f"{key}.stdout.txt", completed.stdout)
    write(results / "compiler" / f"{key}.vec.txt", completed.stderr)
    require_success(completed, f"compile {source} ({config})")

    disasm = run([opts.objdump, "-d", "-C", "--no-show-raw-insn", str(obj)], root)
    write(results / "disasm" / f"{key}.txt", disasm.stdout + disasm.stderr)
    require_success(disasm, f"objdump {key}")
    symbols = run([opts.nm, "-C", "--defined-only", str(obj)], root)
    write(results / "symbols" / f"{key}.txt", symbols.stdout + symbols.stderr)
    require_success(symbols, f"nm {key}")

    output = completed.stderr
    rows.append({
        "source": source,
        "config": config,
        "vectorized_messages": sum("optimized: loop vectorized" in line or
                                   "optimized: basic block part vectorized" in line
                                   for line in output.splitlines()),
        "missed_messages": sum("missed:" in line for line in output.splitlines()),
        "paddq_in_object": len(re.findall(r"\b(?:v?paddq)\b", disasm.stdout)),
        "pmulld_in_object": len(re.findall(r"\b(?:v?pmulld)\b", disasm.stdout)),
        "compiler_exit": completed.returncode,
    })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--compiler", required=True)
    parser.add_argument("--objdump", required=True)
    parser.add_argument("--nm", required=True)
    parser.add_argument("--base-binary", required=True)
    parser.add_argument("--batch-binary", required=True)
    parser.add_argument("--probe-binary", required=True)
    parser.add_argument("--cmake-flags", default="")
    parser.add_argument("--cmake-release-flags", default="")
    opts = parser.parse_args()
    root = opts.root.resolve()
    results = new_result_directory(opts.results.resolve())
    manifest_path = results / "manifest.txt"
    write(manifest_path, "status=incomplete\nstage=13\n")
    try:
        inspection(root, results, opts)
        write(manifest_path, "\n".join([
            "status=complete", "stage=13",
            f"series_id={results.name}",
            "compiled_diagnostic_objects=11", "built_release_binaries_disassembled=3",
            "synthetic_probe_check=pass", "perf_used=false",
            f"finished_utc={datetime.now(timezone.utc).isoformat()}", "",
        ]))
        archive = results.with_suffix(".zip")
        temporary = archive.with_suffix(".zip.tmp")
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6) as target:
            for path in sorted(results.rglob("*")):
                if path.is_file():
                    target.write(path, arcname=f"{results.name}/{path.relative_to(results)}")
        os.replace(temporary, archive)
        print(f"CP-1 stage 13 COMPLETE: {results}\nZIP: {archive}")
        return 0
    except Exception as exc:
        write(results / "failure.txt", traceback.format_exc())
        write(manifest_path, f"status=incomplete\nstage=13\nfailure={str(exc).replace(chr(10), ' ')}\n")
        print(f"CP-1 stage 13 FAILED: {exc}\nSee {results}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
