import contextlib
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentop import claude_setup


class StatusSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.path = self.root / "sample config" / "settings.json"
        self.path.parent.mkdir()
        self.output = io.StringIO()

    def configure(self, port=8790, remove=False):
        with contextlib.redirect_stdout(self.output):
            claude_setup.configure(port, path=self.path, lang="en", remove=remove)

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8-sig"))

    def test_round_trip_with_other_settings_and_changed_port(self):
        initial = {"theme": "dark", "env": {"COMMENT": "中文"}, "permissions": {"allow": ["Read"]}}
        self.path.write_text(json.dumps(initial), encoding="utf-8-sig")
        self.configure()
        installed = self.path.read_bytes()
        self.assertTrue(installed.startswith(b"\xef\xbb\xbf"))
        data = self.read()
        self.assertIn("--claude-status --port 8790", data["statusLine"]["command"])
        self.configure()
        with self.assertRaises(ValueError):
            self.configure(8787)
        self.assertEqual(self.path.read_bytes(), installed)
        data["theme"] = "light"
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.configure(8787, remove=True)
        self.assertEqual(self.read(), dict(initial, theme="light"))
        self.configure(remove=True)

    def test_absent_settings_and_invalid_ports(self):
        self.path.parent.rmdir()
        self.configure(remove=True)
        for port in (0, -1, 65536, True, "8790"):
            with self.assertRaises(ValueError):
                self.configure(port)
        self.assertFalse(self.path.parent.exists())
        self.configure()
        self.assertEqual(set(self.read()), {"statusLine"})

    def test_refuse_damaged_files_and_manual_settings_even_if_similar(self):
        self.configure()
        entry = self.read()["statusLine"]
        custom = [None, {}, {"type": "command", "command": "agentop --claude-status --port 8790"},
                  dict(entry, padding=1), dict(entry, command=entry["command"].replace("8790", "8787"))]
        damaged = [b"", b"[]", b'{"a":1, "a":2}', b'{"a": NaN}', b"not-json", b"\xff"]
        damaged.extend(json.dumps({"statusLine": value}).encode() for value in custom)
        for raw in damaged:
            self.path.write_bytes(raw)
            for remove in (True, False):
                with self.subTest(raw=raw, remove=remove), self.assertRaises(ValueError):
                    self.configure(remove=remove)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_links_rejected(self):
        target = self.root / "other.json"
        target.write_bytes(b"{}")
        try:
            self.path.symlink_to(target)
        except (NotImplementedError, OSError):
            # Windows sandboxes may not grant CreateSymbolicLink. Exercise the
            # same metadata checks for leaf symlinks and directory junctions.
            lstat = Path.lstat
            for path, mode, flags in [(self.path, stat.S_IFLNK, 0),
                                      (self.path.parent, stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
                def linked(p):
                    if p == path:
                        return SimpleNamespace(st_mode=mode, st_file_attributes=flags)
                    return lstat(p)
                with patch.object(Path, "lstat", linked), self.assertRaises(ValueError):
                    self.configure()
            return
        for remove in (True, False):
            with self.assertRaises(ValueError):
                self.configure(remove=remove)
        self.assertEqual(target.read_bytes(), b"{}")
        alias = self.root / "alias"
        alias.symlink_to(self.path.parent, target_is_directory=True)
        self.path = alias / "new.json"
        with self.assertRaises(ValueError):
            self.configure()
        self.assertFalse(self.path.exists())

    def test_atomic_failure_preserves_existing_file(self):
        self.path.write_bytes(b'{"theme":"dark"}')
        with patch.object(claude_setup.os, "replace", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                self.configure()
        self.assertEqual(self.path.read_bytes(), b'{"theme":"dark"}')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_explicit_cli_uses_configuration_directory(self):
        root = Path(claude_setup.__file__).resolve().parents[1]
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root),
                   CLAUDE_CONFIG_DIR=str(self.path.parent))
        for action in ("install", "remove"):
            subprocess.run([sys.executable, "-B", "-m", "agentop", f"--{action}-claude-status",
                            "--port", "8790", "--lang", "en"], env=env, cwd=root,
                           capture_output=True, timeout=10, check=True)
            self.assertEqual("statusLine" in self.read(), action == "install")
        self.assertFalse((self.root / ".claude").exists())

    def test_command_is_independent_of_cwd_in_source_and_zip(self):
        # A project-local agentop module must never intercept status line data.
        trap = self.root / "agentop.py"
        trap.write_text('raise RuntimeError("untrusted cwd")', encoding="utf-8")
        package = Path(claude_setup.__file__).resolve().parent
        bundle_root = self.root
        if os.name == "nt" and any(c in str(self.root) for c in '"$`%!'):
            # Some sandbox TEMP directories contain "!". Keep the untrusted
            # working directory there, but place the zip in a shell-safe path.
            safe_dir = tempfile.TemporaryDirectory(dir=Path.cwd())
            self.addCleanup(safe_dir.cleanup)
            bundle_root = Path(safe_dir.name).resolve()
        bundle = bundle_root / "bundle with spaces.pyz"
        with zipfile.ZipFile(bundle, "w") as archive:
            for module in package.glob("*.py"):
                archive.write(module, "agentop/" + module.name)
        with patch.dict(os.environ, {"PYTHONPATH": str(self.root)}):
            for root in (package.parent, bundle):
                with self.subTest(root=root), patch.object(
                        claude_setup, "__file__", str(root / "agentop" / "claude_setup.py")):
                    self.configure()
                    args = shlex.split(self.read()["statusLine"]["command"])
                    self.assertEqual(Path(args[0]), Path(sys.executable))
                    self.assertIn(root.as_posix(), args)
                    result = subprocess.run(args, cwd=self.root, input="{}", text=True,
                                            capture_output=True, timeout=10, check=True)
                    self.assertIn("quota unavailable", result.stdout)
                    self.configure(remove=True)

    def test_read_size_cap_and_windows_quote_chars(self):
        # Reject settings files larger than 1 MiB.
        self.path.write_bytes(b" " * (1024 * 1024 + 1))
        with self.assertRaises(ValueError):
            self.configure()

        # Reject !, \r, \n, \x00 in Windows _quote().
        for bad in ("bad!dir", "bad\rdir", "bad\ndir", "bad\x00dir"):
            path = self.root / bad / "python.exe"
            with patch.object(claude_setup.os, "name", "nt"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    claude_setup._quote(path)
