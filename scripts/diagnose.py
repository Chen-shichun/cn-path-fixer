#!/usr/bin/env python3
"""Read-only diagnostic: detect non-ASCII (e.g. Chinese) characters in the
Windows user profile path and in the data directories used by npm, conda,
git and cmake. Safe to run anytime - it only reads configuration."""
import json
import os
import shutil
import subprocess
import sys


def non_ascii(p):
    return bool(p) and any(ord(c) > 127 for c in p)


def _decode(b):
    if not b:
        return ""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return b.decode(enc)
        except Exception:
            continue
    return b.decode("utf-8", "replace")


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30)
        return _decode(r.stdout).strip()
    except Exception:
        return None


def which(tool):
    return shutil.which(tool)


def tag(value):
    if value is None:
        return "[unknown]"
    return "[NON-ASCII!]" if non_ascii(value) else "[ascii ok]"


def main():
    print("===== CN-PATH DIAGNOSTIC REPORT =====")

    profile = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    print()
    print(f"USERPROFILE : {profile}  {tag(profile)}")
    home = os.environ.get("HOME")
    if home:
        print(f"HOME (git)  : {home}  {tag(home)}")

    print("\n--- npm ---")
    npm_exe = which("npm")
    if not npm_exe:
        print("npm not found, skipped")
    else:
        prefix = run([npm_exe, "config", "get", "prefix"])
        cache = run([npm_exe, "config", "get", "cache"])
        print(f"prefix : {prefix}  {tag(prefix)}")
        print(f"cache  : {cache}  {tag(cache)}")

    print("\n--- conda ---")
    conda_exe = which("conda")
    if not conda_exe:
        print("conda not found, skipped")
    else:
        info = run([conda_exe, "info", "--json"])
        try:
            d = json.loads(info)
            for p in d.get("envs_dirs", []):
                print(f"envs_dirs: {p}  {tag(p)}")
            for p in d.get("pkgs_dirs", []):
                print(f"pkgs_dirs: {p}  {tag(p)}")
        except Exception:
            print("conda info parse failed")

    print("\n--- git ---")
    git_exe = which("git")
    if not git_exe:
        print("git not found, skipped")
    else:
        sd = run([git_exe, "config", "--global", "--get-all", "safe.directory"])
        if sd:
            for line in sd.splitlines():
                line = line.strip()
                if line:
                    print(f"safe.directory: {line}  {tag(line)}")
        print("note: git tolerates Chinese paths better than npm/conda, but repos "
              "under a Chinese path may trigger 'dubious ownership'.")

    print("\n--- cmake / build dir ---")
    cmake_exe = which("cmake")
    if cmake_exe:
        v = run([cmake_exe, "--version"])
        print("cmake: " + (v.splitlines()[0] if v else "?"))
    cwd = os.getcwd()
    print(f"current dir: {cwd}  {tag(cwd) if not non_ascii(cwd) else '[NON-ASCII! build may fail]'}")
    print("note: keep source/build trees in a pure-ASCII path (e.g. C:\\dev) "
          "to avoid toolchain encoding errors.")

    print("\n===== END =====")


if __name__ == "__main__":
    main()
    sys.exit(0)
