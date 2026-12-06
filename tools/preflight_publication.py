#!/usr/bin/env python3
"""Check the Git index before publishing this research repository.

No network access or file modification. This is a conservative safety gate,
not a substitute for a human review of `git diff --cached`.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

REQUIRED = {
    ".gitignore",
    "README.md",
    "CMakeLists.txt",
    "cpu/src/tariff.cpp",
    "cpu/include/cpu_research/tariff.hpp",
    "cpu/include/cpu_research/layout.hpp",
}

DENIED_PARTS = {"build", "results-archive", ".vscode", "__pycache__"}
DENIED_SUFFIXES = {".zip", ".bak", ".before_diag", ".o", ".a", ".exe", ".pem", ".key", ".p12", ".log"}
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----"),
    "GitHub token": re.compile(r"(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    "API token": re.compile(r"(?:sk-proj-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})"),
    "personal Linux home": re.compile(r"/home/(?!user/|example/|USERNAME/)[A-Za-z0-9._-]+/"),
    "Windows user home": re.compile(r"[A-Za-z]:[\\/](?:Users|Documents and Settings)[\\/][^\\/]+"),
    "local IPv4": re.compile(r"\b(?:192\.168\.[0-9]{1,3}\.[0-9]{1,3}|10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})\b"),
}


def run_git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], stderr=subprocess.PIPE)


def main() -> int:
    try:
        root = pathlib.Path(run_git("rev-parse", "--show-toplevel").decode().strip())
        names = [name.decode() for name in run_git("-C", str(root), "ls-files", "--cached", "-z").split(b"\0") if name]
    except (subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        print(f"ERROR: Git index unavailable: {exc}", file=sys.stderr)
        return 2

    errors: list[str] = []
    tracked = set(names)
    for name in sorted(REQUIRED - tracked):
        errors.append(f"Required source file not tracked: {name}")

    for name in names:
        path = pathlib.PurePosixPath(name)
        if any(part in DENIED_PARTS or part.startswith("build-") for part in path.parts):
            errors.append(f"Generated/editor directory tracked: {name}")
        if name.startswith("results/") and name != "results/README.md":
            errors.append(f"Measurement data tracked: {name}")
        if path.name.startswith("README-CP1-") or path.name.startswith("README-STAGE") or path.name.startswith("PATCH-CP1-"):
            errors.append(f"Historical install/patch document tracked: {name}")
        if path.suffix in DENIED_SUFFIXES or name.endswith(".tar.gz"):
            errors.append(f"Backup, archive or generated file tracked: {name}")
        if name.startswith("docs/validation/"):
            errors.append(f"Historical local validation artifact tracked: {name}")

        try:
            content = run_git("-C", str(root), "show", f":{name}")
        except subprocess.CalledProcessError:
            errors.append(f"Could not inspect staged content: {name}")
            continue
        if b"\x00" in content[:4096]:
            errors.append(f"Binary content tracked: {name}")
            continue
        text = content.decode("utf-8", errors="replace")
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                errors.append(f"Review {label} in: {name}")
        if name.endswith((".cpp", ".hpp", ".h")):
            for header in re.findall(r'#include\s+"(cpu_research/[^"\n]+)"', text):
                expected = f"cpu/include/{header}"
                if expected not in tracked:
                    errors.append(f"Included header not tracked: {name} -> {expected}")

    if errors:
        print(f"PUBLICATION PREFLIGHT FAILED ({len(errors)} issue(s)):")
        for err in sorted(set(errors)):
            print("  -", err)
        return 1
    print(f"PUBLICATION PREFLIGHT PASSED: {len(names)} tracked paths, all referenced local cpu_research headers present.")
    print("NOTE: This is not a full security audit. Review `git diff --cached` before publishing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
