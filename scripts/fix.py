#!/usr/bin/env python3
"""Relocate npm / conda data directories onto a pure-ASCII path to avoid
breakage caused by a Chinese (non-ASCII) Windows user profile path.

Usage (run with the managed Python interpreter):
    python fix.py [-Tool npm|conda|all] [-Base C:\\tools] [-DryRun] [-AddToPath]
    python fix.py -Rollback [-DryRun]

Before changing anything the script records the previous settings in a small
state file, so a later -Rollback can restore the most recent applied change.

This changes global tool configuration. Always run -DryRun first and confirm
with the user before applying.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess

try:
    import winreg
except Exception:
    winreg = None

STATE_DIR_ENV = "CN_PATH_FIXER_STATE_DIR"
STATE_FILENAME = "last-run.json"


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


def norm_path(p):
    """Normalize a path for comparison; Windows paths are case-insensitive."""
    return os.path.normcase(os.path.normpath(p)) if p else ""


def run(cmd):
    """Run a read-only command; return stripped stdout, or None on failure."""
    try:
        r = subprocess.run(cmd, capture_output=True, shell=False, timeout=60)
        return _decode(r.stdout).strip()
    except Exception:
        return None


def run_check(cmd):
    """Run a mutating command; return (returncode, stdout, stderr)."""
    try:
        r = subprocess.run(cmd, capture_output=True, shell=False, timeout=60)
        return r.returncode, _decode(r.stdout).strip(), _decode(r.stderr).strip()
    except Exception as e:
        return -1, "", str(e)


def which(tool):
    # On Windows this usually resolves to npm.cmd / conda.bat. A bare tool
    # name cannot be started by CreateProcess, so keep the full path and use
    # it as argv[0] everywhere.
    return shutil.which(tool)


def ensure_dir(p, dry):
    if not os.path.isdir(p):
        if dry:
            print(f"[DRYRUN] create dir: {p}")
        else:
            os.makedirs(p, exist_ok=True)
            print(f"created dir: {p}")
    else:
        print(f"dir exists: {p}")


def broadcast_env_change():
    """Tell Windows that the user environment changed."""
    try:
        import ctypes
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(result)
        )
    except Exception:
        pass


def get_user_path():
    if not winreg:
        return ""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment")
        try:
            val, _ = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            val = ""
        winreg.CloseKey(key)
        return val or ""
    except Exception:
        return ""


def set_user_path(val):
    if not winreg:
        return False
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0,
                             winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, val)
        winreg.CloseKey(key)
        broadcast_env_change()
        return True
    except Exception:
        return False


def _split_path(value):
    return [p.strip() for p in (value or "").split(";") if p.strip()]


def path_contains(value, target):
    key = norm_path(target)
    return any(norm_path(entry) == key for entry in _split_path(value))


def _state_dir():
    return os.environ.get(STATE_DIR_ENV) or os.path.join(os.path.expanduser("~"), ".cn-path-fixer")


def _state_path():
    return os.path.join(_state_dir(), STATE_FILENAME)


def load_state():
    path = _state_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def save_state(state):
    directory = _state_dir()
    os.makedirs(directory, exist_ok=True)
    path = _state_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def clear_state():
    path = _state_path()
    if os.path.isfile(path):
        os.remove(path)


def _conda_get_list(conda_exe, key):
    raw = run([conda_exe, "config", "--show", key, "--json"])
    if raw:
        start = raw.find("{")
        if start != -1:
            try:
                data = json.loads(raw[start:])
            except Exception:
                data = None
            if isinstance(data, dict) and isinstance(data.get(key), list):
                return data[key]
    raw = run([conda_exe, "config", "--show", key])
    if raw:
        values = []
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("- "):
                values.append(line[2:].strip().strip("'\""))
        return values
    return None


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Relocate npm or conda data to an ASCII-only Windows path."
    )
    parser.add_argument("-Tool", "--tool", choices=("npm", "conda", "all"),
                        default="all", type=str.lower)
    parser.add_argument("-Base", "--base", default=r"C:\tools")
    parser.add_argument("-DryRun", "--dry-run", "-dry", action="store_true")
    parser.add_argument("-AddToPath", "--add-to-path", action="store_true")
    parser.add_argument("-Rollback", "--rollback", action="store_true",
                        help="restore the settings saved by the last applied run")
    return parser.parse_args(argv)


def _apply(tool, base, dry, add_path):
    print(f"===== CN-PATH FIX (Base: {base}, Tool: {tool}, DryRun: {dry}) =====")
    state = {
        "version": 1,
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "base": base,
        "npm": {},
        "conda": {},
        "path": None,
    }
    ok = True

    if tool in ("npm", "all"):
        npm_exe = which("npm")
        if not npm_exe:
            print("npm not found, skipped")
        else:
            np = os.path.join(base, "npm")
            nc = os.path.join(base, "npm-cache")
            ensure_dir(np, dry)
            ensure_dir(nc, dry)
            old_values = {}
            for key in ("prefix", "cache"):
                old_values[key] = run([npm_exe, "config", "get", key])
            for key, target in (("prefix", np), ("cache", nc)):
                if dry:
                    print(f"[DRYRUN] npm config set {key} {target}")
                    continue
                rc, out, err = run_check([npm_exe, "config", "set", key, target])
                if rc != 0:
                    print(f"ERROR: failed to set npm {key}: {err or out}")
                    ok = False
                    continue
                got = run([npm_exe, "config", "get", key])
                if got and norm_path(got) == norm_path(target):
                    print(f"npm {key} -> {target}  [verified]")
                else:
                    print(f"ERROR: npm {key} set but readback='{got}' (expected '{target}')")
                    ok = False
                state["npm"][key] = {"old": old_values[key], "new": target}
                save_state(state)
            if add_path:
                cur = get_user_path()
                if path_contains(cur, np):
                    print(f"{np} already in User PATH")
                elif dry:
                    print(f"[DRYRUN] add {np} to User PATH")
                else:
                    new = (cur.rstrip(";") + ";" + np) if cur.strip() else np
                    if set_user_path(new):
                        state["path"] = {"old": cur, "new": new}
                        save_state(state)
                        print(f"added {np} to User PATH (restart terminal to apply)")
                    else:
                        print(f"ERROR: could not modify User PATH; add '{np}' manually")
                        ok = False
            else:
                print(f"REMINDER: add '{np}' to PATH so global npm CLIs are found (or pass -AddToPath).")

    if tool in ("conda", "all"):
        conda_exe = which("conda")
        if not conda_exe:
            print("conda not found, skipped")
        else:
            envs = os.path.join(base, "conda-envs")
            pkgs = os.path.join(base, "conda-pkgs")
            ensure_dir(envs, dry)
            ensure_dir(pkgs, dry)
            old_lists = {}
            for key in ("envs_dirs", "pkgs_dirs"):
                old_lists[key] = None if dry else _conda_get_list(conda_exe, key)
            for key, target in (("envs_dirs", envs), ("pkgs_dirs", pkgs)):
                if dry:
                    print(f"[DRYRUN] conda config --add {key} {target}")
                    continue
                rc, out, err = run_check([conda_exe, "config", "--add", key, target])
                if rc != 0:
                    print(f"ERROR: failed to add conda {key}: {err or out}")
                    ok = False
                    continue
                current = _conda_get_list(conda_exe, key)
                if current is None:
                    print(f"WARN: conda {key} command succeeded but could not be read back")
                elif any(norm_path(p) == norm_path(target) for p in current):
                    print(f"conda {key} -> added {target}  [verified]")
                else:
                    print(f"ERROR: conda {key} set but readback did not contain '{target}'")
                    ok = False
                old = old_lists.get(key)
                existed = bool(old) and any(norm_path(p) == norm_path(target) for p in old)
                state["conda"][key] = {"old": old, "new": target,
                                       "added": [] if existed else [target]}
                save_state(state)

    print("===== " + ("DONE" if ok else "DONE WITH ERRORS") + " =====")
    if not dry and (state["npm"] or state["conda"] or state["path"]):
        print(f"rollback state saved to: {_state_path()}")
        print("undo the last applied change with: python fix.py -Rollback")
    return 0 if ok else 1


def _rollback(dry):
    print(f"===== CN-PATH ROLLBACK (DryRun: {dry}) =====")
    state = load_state()
    if not state:
        print(f"ERROR: no rollback state found at {_state_path()}. Nothing to roll back.")
        print("===== INCOMPLETE =====")
        return 1
    ok = True
    npm_state = state.get("npm") or {}
    if npm_state:
        npm_exe = which("npm")
        if not npm_exe:
            print("ERROR: npm not found; cannot restore npm settings")
            ok = False
        else:
            for key in ("prefix", "cache"):
                item = npm_state.get(key)
                if not item:
                    continue
                old = item.get("old")
                if old is None:
                    print(f"WARN: no previous npm {key} was recorded; skipping")
                    continue
                if dry:
                    print(f"[DRYRUN] npm config set {key} {old}")
                    continue
                rc, out, err = run_check([npm_exe, "config", "set", key, old])
                if rc != 0:
                    print(f"ERROR: failed to restore npm {key}: {err or out}")
                    ok = False
                    continue
                got = run([npm_exe, "config", "get", key])
                if got and norm_path(got) == norm_path(old):
                    print(f"npm {key} -> {old}  [restored]")
                else:
                    print(f"ERROR: npm {key} restore readback='{got}' (expected '{old}')")
                    ok = False
    conda_state = state.get("conda") or {}
    if conda_state:
        conda_exe = which("conda")
        if not conda_exe:
            print("ERROR: conda not found; cannot restore conda settings")
            ok = False
        else:
            for key in ("envs_dirs", "pkgs_dirs"):
                item = conda_state.get(key)
                if not item:
                    continue
                added = item.get("added") or []
                if dry:
                    for val in added:
                        print(f"[DRYRUN] conda config --remove {key} {val}")
                    continue
                for val in added:
                    rc, out, err = run_check([conda_exe, "config", "--remove", key, val])
                    if rc != 0:
                        print(f"ERROR: failed to remove conda {key} '{val}': {err or out}")
                        ok = False
                    else:
                        print(f"conda {key} -> removed {val}")
                current = _conda_get_list(conda_exe, key)
                if current is None:
                    print(f"WARN: could not read back conda {key} after rollback")
                    continue
                current_norm = {norm_path(p) for p in current}
                leftover = [val for val in added if norm_path(val) in current_norm]
                missing = [val for val in (item.get("old") or [])
                           if norm_path(val) not in current_norm]
                if leftover:
                    print(f"ERROR: conda {key} still contains {leftover}")
                    ok = False
                elif missing:
                    print(f"WARN: conda {key} no longer lists original entries {missing}")
                else:
                    print(f"conda {key}  [restored]")
    path_state = state.get("path")
    if path_state:
        old = path_state.get("old")
        if dry:
            print(f"[DRYRUN] restore User PATH to: {old}")
        else:
            if set_user_path(old):
                print("User PATH  [restored]")
            else:
                print("ERROR: could not restore User PATH")
                ok = False
    print("===== " + ("DONE" if ok else "INCOMPLETE") + " =====")
    if ok and not dry:
        clear_state()
        print(f"rollback complete; removed state file: {_state_path()}")
    elif not ok:
        print(f"some steps failed; state file kept: {_state_path()}")
    return 0 if ok else 1


def main():
    args = parse_args()
    if args.rollback:
        return _rollback(args.dry_run)
    tool, base, dry, add_path = args.tool, os.path.normpath(args.base), args.dry_run, args.add_to_path

    if non_ascii(base):
        print(f"ERROR: Base path '{base}' contains non-ASCII characters. "
              "Use a pure-ASCII path (e.g. C:\\tools or D:\\tools).")
        return 1
    if not os.path.isabs(base) or os.path.dirname(base) == base:
        print("ERROR: Base must be an absolute subdirectory such as C:\\tools.")
        return 1

    return _apply(tool, base, dry, add_path)


if __name__ == "__main__":
    raise SystemExit(main())
