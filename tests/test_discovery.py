"""Client discovery only visits synthetic installations. Never invoke a real CLI."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentop.discovery import _locations, _npm_dirs, discover_clients
from agentop.sources import Sources


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("AGENTOP_CODEX_BIN", "AGENTOP_CLAUDE_BIN", "AGENTOP_AGY_BIN"):
            os.environ.pop(key, None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "agentop" / "sources.json"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.cwd = self.root / "project"
        self.cwd.mkdir()
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        self.codex = self.enterContext(patch("agentop.sources.QuotaSync"))
        self.agy = self.enterContext(patch("agentop.sources.AgySync"))
        self.enterContext(patch("agentop.discovery.Path.home", return_value=self.root))
        self.enterContext(patch("agentop.discovery.Path.cwd", return_value=self.cwd))
        self.locations = self.enterContext(patch("agentop.discovery._locations",
                                          return_value=[Path("."), self.cwd, self.bin]))

    def install(self, name, directory=None):
        target = (directory or self.bin) / (name + (".exe" if os.name == "nt" else ""))
        target.write_bytes(b"synthetic executable")
        target.chmod(0o755)
        return str(target)

    def test_discovery_ignores_scripts_project_and_logs(self):
        self.install("codex", self.cwd)
        (self.bin / "codex.cmd").touch()
        (self.bin / "agy.bat").touch()
        (self.bin / "claude.ps1").touch()
        (self.bin / ".claude" / "projects").mkdir(parents=True)
        (self.bin / ".codex" / "sessions").mkdir(parents=True)
        (self.bin / ("claude.exe" if os.name == "nt" else "claude")).mkdir()
        nested = self.cwd / "node_modules/.bin"
        nested.mkdir(parents=True)
        self.install("agy", nested)
        self.locations.return_value.append(nested)
        self.assertEqual(discover_clients(), {})
        if os.name != "nt":
            Path(self.install("agy")).chmod(0o644)
            self.assertEqual(discover_clients(), {})

    def test_fixed_locations_considered_without_executing_them(self):
        with patch("agentop.discovery.os.get_exec_path", return_value=[str(self.bin)]), \
             patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            locations = list(_locations("antigravity"))
            self.assertEqual(locations[0], self.bin)
            self.assertIn(self.root / ".local/bin", locations)
            if os.name == "nt":
                self.assertIn(self.root / "agy/bin", locations)
                self.assertIn(self.root / "Microsoft/WinGet/Links", locations)
                self.assertIn(self.root / "scoop/shims", locations)
                self.assertIn(self.root / "Volta/bin", locations)
            else:
                self.assertIn(self.root / ".npm-global/bin", locations)
                self.assertIn(self.root / ".volta/bin", locations)
                self.assertIn(self.root / ".local/share/pnpm", locations)

    def test_explicit_paths_override_search_and_remain_private(self):
        folder = self.root / "trusted CLIs"
        folder.mkdir()
        codex = self.install("custom-code", folder)
        agy = self.install("custom-agy", folder)
        claude = self.install("custom-claude", folder)
        os.environ.update(AGENTOP_CODEX_BIN=codex, AGENTOP_AGY_BIN=agy, AGENTOP_CLAUDE_BIN=claude)
        self.locations.side_effect = AssertionError("an explicit override must skip PATH")
        self.assertEqual(discover_clients(), {"claude": claude, "antigravity": agy, "codex": codex})
        self.assertEqual(discover_clients(["codex"]), {"codex": codex})
        sources = Sources(self.path, discover=True)
        sources.start()
        self.addCleanup(sources.close)
        self.assertEqual(self.codex.call_args.args[0], codex)
        self.agy.assert_called_once_with(agy)
        sources.set_enabled("antigravity", False)
        state = {}
        sources.apply(state)
        self.assertNotIn(str(self.root), json.dumps(state))
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": [], "disabled": ["antigravity"]})
        self.assertEqual(Sources(self.path, discover=True).enabled, ["claude", "codex"])
        self.assertEqual(Sources(self.path, discover=False).enabled, [])

    def test_invalid_override_never_falls_back_to_path(self):
        codex = self.install("codex")
        self.assertEqual(discover_clients(["codex"]), {"codex": codex})
        unsafe = ["", "relative", str(self.bin), str(self.bin / "missing"),
                  self.install("codex", self.cwd)]
        if os.name == "nt":
            wrapper = self.bin / "codex.cmd"
            wrapper.touch()
            unsafe.append(str(wrapper))
        else:
            untrusted = Path(self.install("unsafe"))
            untrusted.chmod(0o777)
            unsafe.append(str(untrusted))
        for path in unsafe:
            with self.subTest(path=path), patch.dict(os.environ, AGENTOP_CODEX_BIN=path):
                self.assertEqual(discover_clients(["codex"]), {})
        self.assertEqual(discover_clients(["codex"]), {"codex": codex})

    def test_native_windows_npm_layouts(self):
        dirs = list(_npm_dirs("codex", self.bin, "x64")) + list(_npm_dirs("claude", self.bin, "arm64"))
        self.locations.return_value = dirs
        codex = self.bin / ("node_modules/@openai/codex/node_modules/@openai/"
                            "codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin")
        claude = self.bin / "node_modules/@anthropic-ai/claude-code-win32-arm64"
        codex.mkdir(parents=True)
        claude.mkdir(parents=True)
        self.assertEqual(discover_clients(), {})
        expected = {"codex": self.install("codex", codex), "claude": self.install("claude", claude)}
        self.assertEqual(discover_clients(), expected)

    def test_first_run_saves_ids_only_and_never_undoes_removal(self):
        self.install("claude")
        binary = self.install("agy")
        first = Sources(self.path, discover=True)
        self.assertEqual(first.enabled, ["claude", "antigravity"])
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": []})
        first.start()
        self.agy.assert_called_once_with(binary)
        first.set_enabled("antigravity", False)
        first.close()
        self.install("codex")
        again = Sources(self.path, discover=True)
        again.start()
        self.assertEqual(again.enabled, ["claude", "codex"])
        self.assertEqual(again.scan(), ["claude", "antigravity", "codex"])
        snap = {}
        again.apply(snap)
        self.assertEqual(snap["detected"], ["claude", "antigravity", "codex"])
        self.assertEqual(snap["enabled"], ["claude", "codex"])
        self.assertNotIn(str(self.root), json.dumps(snap))
        self.codex.assert_called_once()
        self.agy.assert_called_once()
        again.set_enabled("claude", False)
        again.set_enabled("codex", False)
        again.close()
        self.assertEqual(json.loads(self.path.read_text())["disabled"], ["claude", "antigravity", "codex"])
        with patch("agentop.sources.discover_clients", side_effect=AssertionError):
            self.assertEqual(Sources(self.path, discover=True).enabled, [])

    def test_new_install_uninstall_manual_override_and_no_discover(self):
        self.assertEqual(Sources(self.path, discover=True).enabled, [])
        binary = Path(self.install("codex"))
        self.assertEqual(Sources(self.path, discover=True).enabled, ["codex"])
        self.assertEqual(Sources(self.path, discover=False).enabled, [])
        binary.rename(binary.with_suffix(".removed"))
        session = Sources(self.path, discover=True)
        self.assertEqual(session.enabled, [])
        self.install("claude")
        self.assertEqual(session.scan(), ["claude"])
        self.assertEqual(session.enabled, [])
        session.set_enabled("claude", True)
        self.assertEqual(Sources(self.path, discover=False).enabled, ["claude"])
        session.set_enabled("claude", False)
        self.assertEqual(Sources(self.path, discover=True).enabled, [])
        session.set_enabled("claude", True)
        self.assertEqual(Sources(self.path, discover=True).enabled, ["claude"])

    def test_no_hits_and_explicit_initial_do_not_activate_services_on_scan(self):
        fresh = Sources(self.path, discover=True)
        self.assertEqual(fresh.enabled, [])
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": []})
        exe = self.install("codex")
        with patch("agentop.sources.discover_clients", side_effect=AssertionError):
            isolated = Sources(self.path, discover=True, initial=[])
            isolated.start()
        self.assertEqual(isolated.scan(), ["codex"])
        self.codex.assert_not_called()
        isolated.set_enabled("codex", True)
        self.assertEqual(self.codex.call_args.args[0], exe)
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": []})
        isolated.close()

    def test_readonly_first_run_uses_session_only(self):
        self.install("claude")
        with patch("agentop.sources._write", side_effect=PermissionError):
            active = Sources(self.path, discover=True)
            active.start()
            snap = {}
            active.apply(snap)
            self.assertTrue(snap["temporary"])
            self.assertEqual(snap["enabled"], ["claude"])
            active.set_enabled("claude", False)
            self.assertEqual(active.enabled, [])
            active.close()
        self.assertFalse(self.path.exists())

    def test_malformed_settings_are_not_first_run(self):
        self.path.parent.mkdir()
        self.path.write_text("invalid")
        with patch("agentop.sources.discover_clients", side_effect=AssertionError):
            self.assertEqual(Sources(self.path, discover=True).enabled, [])
