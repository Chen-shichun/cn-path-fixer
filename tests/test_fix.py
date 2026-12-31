import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "scripts" / "fix.py"
DIAGNOSE = ROOT / "scripts" / "diagnose.py"


def decode(data):
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


def find_ascii_root():
    candidates = [tempfile.gettempdir(), os.environ.get("PUBLIC") or "", r"C:\Users\Public"]
    for cand in candidates:
        if cand and all(ord(ch) < 128 for ch in cand):
            try:
                root = Path(cand) / f"cn-path-fixer-test-{os.getpid()}-{time.time_ns()}"
                root.mkdir()
                return root
            except OSError:
                continue
    return None


FAKE_NPM = '''import json, os, sys
cfg = os.environ["FAKE_NPM_CONFIG"]
data = {}
if os.path.isfile(cfg):
    with open(cfg, encoding="utf-8") as fh:
        data = json.load(fh)
args = sys.argv[1:]
if args[:2] == ["config", "set"] and len(args) >= 4:
    data[args[2]] = args[3]
    with open(cfg, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
elif args[:2] == ["config", "get"] and len(args) >= 3:
    print(data.get(args[2], ""))
else:
    sys.stderr.write("unsupported npm args: %r\\n" % args)
    sys.exit(2)
'''

FAKE_CONDA = '''import json, os, sys
cfg = os.environ["FAKE_CONDA_CONFIG"]
data = {}
if os.path.isfile(cfg):
    with open(cfg, encoding="utf-8") as fh:
        data = json.load(fh)
args = sys.argv[1:]
if args[:2] == ["config", "--add"] and len(args) >= 4:
    key, val = args[2], args[3]
    data.setdefault(key, [])
    if val not in data[key]:
        data[key].insert(0, val)
    with open(cfg, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
elif args[:2] == ["config", "--remove"] and len(args) >= 4:
    key, val = args[2], args[3]
    if val in data.get(key, []):
        data[key].remove(val)
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    else:
        sys.stderr.write("not found\\n")
        sys.exit(1)
elif args[:2] == ["config", "--show"] and len(args) >= 3:
    key = args[2]
    print(json.dumps({key: data.get(key, [])}))
else:
    sys.stderr.write("unsupported conda args: %r\\n" % args)
    sys.exit(2)
'''


class FixCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("Windows-specific tests")
        cls.root = find_ascii_root()
        if cls.root is None:
            raise unittest.SkipTest("no writable pure-ASCII test directory available")
        cls.bin_dir = cls.root / "bin"
        cls.bin_dir.mkdir()
        (cls.bin_dir / "fake_npm.py").write_text(FAKE_NPM, encoding="utf-8")
        (cls.bin_dir / "fake_conda.py").write_text(FAKE_CONDA, encoding="utf-8")
        (cls.bin_dir / "npm.cmd").write_text(
            '@echo off\r\n"%PYTHON_EXE%" "%~dp0fake_npm.py" %*\r\n', encoding="ascii")
        (cls.bin_dir / "conda.cmd").write_text(
            '@echo off\r\n"%PYTHON_EXE%" "%~dp0fake_conda.py" %*\r\n', encoding="ascii")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'root', None):
            shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.case_dir = self.root / f"case-{self._testMethodName}-{time.time_ns()}"
        self.case_dir.mkdir()
        self.base = self.case_dir / "base"
        self.state_dir = self.case_dir / "state"
        self.npm_cfg = self.case_dir / "npm.json"
        self.conda_cfg = self.case_dir / "conda.json"
        self.npm_cfg.write_text(json.dumps({
            "prefix": r"C:\old\npm",
            "cache": r"C:\old\npm-cache",
        }), encoding="utf-8")
        self.conda_cfg.write_text(json.dumps({
            "envs_dirs": [r"C:\old\envs"],
            "pkgs_dirs": [r"C:\old\pkgs"],
        }), encoding="utf-8")
        env = os.environ.copy()
        env["PATH"] = str(self.bin_dir) + os.pathsep + env.get("PATH", "")
        env["PYTHON_EXE"] = sys.executable
        env["FAKE_NPM_CONFIG"] = str(self.npm_cfg)
        env["FAKE_CONDA_CONFIG"] = str(self.conda_cfg)
        env["CN_PATH_FIXER_STATE_DIR"] = str(self.state_dir)
        env["PYTHONUTF8"] = "1"
        self.env = env

    def tearDown(self):
        shutil.rmtree(self.case_dir, ignore_errors=True)

    def run_fix(self, *args):
        proc = subprocess.run([sys.executable, str(FIX)] + list(args), env=self.env,
                              capture_output=True, timeout=120)
        return proc.returncode, decode(proc.stdout), decode(proc.stderr)

    def read_npm_cfg(self):
        return json.loads(self.npm_cfg.read_text(encoding="utf-8"))

    def read_conda_cfg(self):
        return json.loads(self.conda_cfg.read_text(encoding="utf-8"))

    def test_dry_run_previews_without_writing(self):
        rc, out, err = self.run_fix("-Tool", "npm", "-Base", str(self.base),
                                    "-DryRun", "-AddToPath")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("[DRYRUN] npm config set prefix", out)
        self.assertIn("[DRYRUN] add", out)
        self.assertEqual(self.read_npm_cfg()["prefix"], r"C:\old\npm")
        self.assertFalse((self.state_dir / "last-run.json").exists())

    def test_apply_and_rollback_npm(self):
        rc, out, err = self.run_fix("-Tool", "npm", "-Base", str(self.base))
        self.assertEqual(rc, 0, out + err)
        self.assertIn("[verified]", out)
        self.assertEqual(self.read_npm_cfg()["prefix"], str(self.base / "npm"))
        self.assertEqual(self.read_npm_cfg()["cache"], str(self.base / "npm-cache"))
        self.assertTrue((self.state_dir / "last-run.json").exists())
        rc, out, err = self.run_fix("-Rollback")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("[restored]", out)
        self.assertEqual(self.read_npm_cfg()["prefix"], r"C:\old\npm")
        self.assertEqual(self.read_npm_cfg()["cache"], r"C:\old\npm-cache")
        self.assertFalse((self.state_dir / "last-run.json").exists())

    def test_apply_and_rollback_conda(self):
        rc, out, err = self.run_fix("-Tool", "conda", "-Base", str(self.base))
        self.assertEqual(rc, 0, out + err)
        self.assertIn("[verified]", out)
        self.assertEqual(self.read_conda_cfg()["envs_dirs"][0], str(self.base / "conda-envs"))
        self.assertEqual(self.read_conda_cfg()["pkgs_dirs"][0], str(self.base / "conda-pkgs"))
        rc, out, err = self.run_fix("-Rollback")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.read_conda_cfg()["envs_dirs"], [r"C:\old\envs"])
        self.assertEqual(self.read_conda_cfg()["pkgs_dirs"], [r"C:\old\pkgs"])

    def test_rejects_non_ascii_base(self):
        rc, out, err = self.run_fix("-Tool", "npm", "-Base", str(self.base / "张三"), "-DryRun")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("non-ASCII", out)

    def test_rejects_relative_base(self):
        rc, out, err = self.run_fix("-Tool", "npm", "-Base", "tools", "-DryRun")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("absolute", out)

    def test_rollback_without_state_fails_cleanly(self):
        rc, out, err = self.run_fix("-Rollback")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("no rollback state", out)

    def test_path_contains_is_case_insensitive(self):
        spec = importlib.util.spec_from_file_location('cn_path_fix', str(FIX))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertTrue(mod.path_contains(r"C:\Tools\npm;D:\bin", r"c:\tools\npm"))
        self.assertFalse(mod.path_contains(r"C:\tools\npm-cache", r"C:\tools\npm"))

    def test_diagnose_runs(self):
        proc = subprocess.run([sys.executable, str(DIAGNOSE)], env=self.env,
                              capture_output=True, timeout=120)
        out = decode(proc.stdout)
        self.assertEqual(proc.returncode, 0, out + decode(proc.stderr))
        self.assertIn("CN-PATH DIAGNOSTIC REPORT", out)


if __name__ == "__main__":
    unittest.main()
