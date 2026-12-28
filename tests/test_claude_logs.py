import json
import os
import stat
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentop.claude_logs import ClaudeLogs, _MAX_FILES, _open_regular
from agentop.engine import Engine


def assistant_line(
    msg_id="msg_1",
    *,
    request_id="req_1",
    model="claude-sonnet-4-20250514",
    input_tokens=100,
    cache_read=0,
    cache_write=0,
    cache_write_5m=None,
    cache_write_1h=None,
    output_tokens=20,
    timestamp=None,
):
    usage = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    if cache_read is not None:
        usage["cache_read_input_tokens"] = cache_read
    if cache_write is not None:
        usage["cache_creation_input_tokens"] = cache_write
    if cache_write_5m is not None or cache_write_1h is not None:
        cc = {}
        if cache_write_5m is not None:
            cc["ephemeral_5m_input_tokens"] = cache_write_5m
        if cache_write_1h is not None:
            cc["ephemeral_1h_input_tokens"] = cache_write_1h
        usage["cache_creation"] = cc
    msg = {"role": "assistant", "model": model, "usage": usage}
    if msg_id is not None:
        msg["id"] = msg_id
    entry = {"type": "assistant", "message": msg}
    if request_id is not None:
        entry["requestId"] = request_id
    if timestamp is not None:
        entry["timestamp"] = datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
    return (json.dumps(entry) + "\n").encode()


def tool_result_line(tool_use_id, content, *, is_error=True, include_role=True):
    msg = {
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "is_error": is_error,
                "content": content,
            }
        ]
    }
    if include_role:
        msg["role"] = "user"
    return (json.dumps({"type": "user", "message": msg}) + "\n").encode()


class ClaudeLogsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "-Users-alice-private-secret-repo"
        self.project.mkdir()
        self.file = self.project / "session-private-name.jsonl"
        self.engine = Engine(error_limit=2, clock=lambda: 1000.0)
        self.watcher = ClaudeLogs(self.root, self.engine)

    def append(self, data, target=None):
        path = self.file if target is None else target
        with path.open("ab") as stream:
            stream.write(data)
        self.watcher.poll()

    def test_warm_metadata_and_anthropic_cache_accounting(self):
        # First poll warms model and usage watermark without charging.
        self.append(
            assistant_line(
                "msg_warm",
                input_tokens=1000,
                cache_read=5000,
                cache_write=500,
                output_tokens=100,
            )
        )
        self.assertEqual(self.engine.snapshot()["sessions"], [])

        # Duplicate of warm message is ignored.
        self.append(
            assistant_line(
                "msg_warm",
                input_tokens=1000,
                cache_read=5000,
                cache_write=500,
                output_tokens=100,
            )
        )
        self.assertEqual(self.engine.snapshot()["sessions"], [])

        # Live message: 100k plain + 200k cache_read + 50k cache_write = 350k total in, 10k out.
        # Built-in claude-sonnet-4 rates: (3.0, 0.3, 15.0, 3.75) => $0.6975.
        self.append(
            assistant_line(
                "msg_live",
                input_tokens=100_000,
                cache_read=200_000,
                cache_write=50_000,
                output_tokens=10_000,
            )
        )
        snapshot = self.engine.snapshot()
        session, = snapshot["sessions"]
        self.assertTrue(session["id"].startswith("claude-"))
        self.assertNotIn("private-name", json.dumps(snapshot))
        self.assertNotIn("secret-repo", json.dumps(snapshot))
        self.assertEqual(session["model"], "claude-sonnet-4-20250514")
        self.assertEqual((session["input"], session["cached"], session["output"]),
                         (350_000, 200_000, 10_000))
        self.assertAlmostEqual(session["cost"], 0.6975, places=6)
        self.assertFalse(session["sample_rate"])

    def test_streaming_duplicates_deltas_and_request_id_fallback(self):
        self.watcher.poll()
        # Same message.id emitted across multiple streaming chunks with growing output_tokens.
        chunks = (
            assistant_line("msg_stream", input_tokens=100, cache_read=500, cache_write=50, output_tokens=15)
            + assistant_line("msg_stream", input_tokens=100, cache_read=500, cache_write=50, output_tokens=15)
            + assistant_line("msg_stream", input_tokens=100, cache_read=500, cache_write=50, output_tokens=85)
            + assistant_line("msg_stream", input_tokens=100, cache_read=500, cache_write=50, output_tokens=40)
            + assistant_line("msg_stream", input_tokens=100, cache_read=500, cache_write=50, output_tokens=120)
        )
        self.append(chunks)
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual((session["input"], session["cached"], session["output"]), (650, 500, 120))

        # Deduplication via requestId when message.id is absent.
        req_only = (
            assistant_line(None, request_id="req_only", input_tokens=40, output_tokens=10)
            + assistant_line(None, request_id="req_only", input_tokens=40, output_tokens=10)
            + assistant_line(None, request_id="req_only", input_tokens=40, output_tokens=30)
        )
        self.append(req_only)
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual((session["input"], session["cached"], session["output"]), (690, 500, 150))

    def test_warm_continuation_partial_write_and_rewrite(self):
        # Warm chunk with output_tokens=15; live continuation grows to 65 (+50 only).
        self.append(assistant_line("msg_cont", input_tokens=200, output_tokens=15))
        self.assertEqual(self.engine.snapshot()["sessions"], [])

        cont = assistant_line("msg_cont", input_tokens=200, output_tokens=65)
        self.append(b"not-json\n[]\n" + cont[:-3])
        self.assertEqual(self.engine.snapshot()["sessions"], [])
        self.append(cont[-3:])
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual((session["input"], session["output"]), (0, 50))

        # Rewrite file containing old records plus a new message: old watermarks stay deduplicated.
        self.file.write_bytes(
            assistant_line("msg_cont", input_tokens=200, output_tokens=65)
            + assistant_line("msg_new", input_tokens=80, output_tokens=20)
        )
        self.watcher.poll()
        session, = self.engine.snapshot()["sessions"]
        # Only msg_new (80 in, 20 out) is added; msg_cont's watermark was already charged or re-checked.
        # Note: on rewrite from offset 0, msg_cont's first seen chunk is (200,0,65,0) which has the
        # SAME watermark event_id "claude:msg_cont:200:0:65:0" as the continuation above!
        self.assertEqual((session["input"], session["output"]), (80, 70))

    def test_tool_result_errors_observed_without_blocking(self):
        # Errors during warm-up are ignored.
        self.append(
            assistant_line("msg_w", input_tokens=10, output_tokens=5)
            + tool_result_line("toolu_warm", "error TS2322: warm secret", is_error=True)
        )
        self.assertEqual(self.engine.snapshot()["sessions"], [])

        # Live tool errors trip the breaker (error_limit=2) without blocking future usage.
        self.append(
            tool_result_line("toolu_ok", "Exit code: 0\nAll tests passed", is_error=False)
            + tool_result_line("toolu_1", "Exit code: 1\nerror TS2322: private text", is_error=True)
            + tool_result_line("toolu_1", "Exit code: 1\nerror TS2322: private text", is_error=True)
            + tool_result_line("toolu_2", "Exit code: 1\nerror TS2322: private text", is_error=True,
                               include_role=False)
            + assistant_line("msg_after", input_tokens=100, output_tokens=50)
        )
        snapshot = self.engine.snapshot()
        session, = snapshot["sessions"]
        self.assertEqual(session["status"], "tripped")
        self.assertIn("TS2322", session["reason"])
        self.assertEqual(session["blocked"], 0)
        self.assertEqual(session["tpm"], 150)
        self.assertNotIn("private text", json.dumps(snapshot))
        self.assertNotIn("warm secret", json.dumps(snapshot))

    def test_preload_uses_event_times_across_projects(self):
        other_project = self.root / "-Users-alice-other"
        other_project.mkdir()
        other_file = other_project / "session.jsonl"

        self.file.write_bytes(
            assistant_line("m_old", input_tokens=100, output_tokens=20, timestamp=800)
            + assistant_line("m_late", input_tokens=100, output_tokens=50, timestamp=980)
        )
        other_file.write_bytes(
            assistant_line("m_mid", input_tokens=100, output_tokens=30, timestamp=910)
        )
        os.utime(self.file, (time.time() - 30, time.time() - 30))

        self.watcher = ClaudeLogs(self.root, self.engine, since=900)
        self.watcher.poll()
        snapshot = self.engine.snapshot()
        self.assertEqual(len(snapshot["sessions"]), 2)
        self.assertEqual(sum(s["input"] for s in snapshot["sessions"]), 200)
        self.assertEqual(sum(s["spent"] for s in snapshot["sessions"]), 0)
        self.assertEqual(sum(s["tpm"] for s in snapshot["sessions"]), 150)
        self.assertEqual([e["time"] for e in snapshot["events"]], [980, 910])

        # Duplicate of preloaded message is skipped; new message is counted live.
        self.append(
            assistant_line("m_late", input_tokens=100, output_tokens=50, timestamp=985)
            + assistant_line("m_live", input_tokens=120, output_tokens=30, timestamp=1000)
        )
        self.assertEqual(sum(s["input"] for s in self.engine.snapshot()["sessions"]), 320)

    def test_depth_recency_file_cap_and_oversized_lines(self):
        self.watcher.poll()
        # Real depth-3 layout: root / project / <session-uuid> / subagents / agent-1.jsonl is included.
        sub = self.project / "session-uuid-123" / "subagents"
        sub.mkdir(parents=True)
        level3 = sub / "agent-1.jsonl"
        # Skipped directories (tool-results / memory / model-calls) are excluded.
        for skipped in ("tool-results", "memory", "model-calls"):
            skip_dir = self.project / skipped
            skip_dir.mkdir()
            (skip_dir / "ignored.jsonl").write_bytes(
                assistant_line(f"m_{skipped}", input_tokens=500, output_tokens=100)
            )
        # Beyond _MAX_DEPTH (depth 5) is excluded.
        too_deep = sub / "nested" / "extra"
        too_deep.mkdir(parents=True)
        level5 = too_deep / "deep.jsonl"
        level5.write_bytes(assistant_line("m_deep", input_tokens=500, output_tokens=100))

        # Stale (>24h old) file is excluded.
        stale = self.project / "stale.jsonl"
        stale.write_bytes(assistant_line("m_stale", input_tokens=500, output_tokens=100))
        past = time.time() - 2 * 86400
        os.utime(stale, (past, past))

        # Oversized line (>1 MiB) + malformed usage are safely skipped.
        malformed = (
            json.dumps({
                "type": "assistant",
                "message": {"id": "m_bad", "usage": {"input_tokens": -5, "output_tokens": "bad"}},
            }) + "\n"
        ).encode()
        bool_usage = (
            json.dumps({
                "type": "assistant",
                "message": {"id": "m_bool", "usage": {"input_tokens": True, "output_tokens": 10}},
            }) + "\n"
        ).encode()
        level3.write_bytes(
            b"x" * (1024 * 1024 + 16) + b"\n"
            + malformed + bool_usage
            + assistant_line("m_ok", input_tokens=90, output_tokens=10)
        )
        self.watcher.poll()
        sessions = self.engine.snapshot()["sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["tpm"], 100)
        self.assertTrue(sessions[0]["read_only"])

        # Cap at _MAX_FILES most recent files.
        for i in range(_MAX_FILES + 4):
            f = self.project / f"extra-{i:02d}.jsonl"
            f.write_bytes(assistant_line(f"m_{i}", input_tokens=10, output_tokens=5))
        self.watcher.poll()
        self.assertLessEqual(len(self.watcher._cursors), _MAX_FILES)

    def test_ephemeral_1h_cache_and_evicted_pre_startup_file(self):
        self.watcher.poll()
        # claude-sonnet-4: (3.0, 0.3, 15.0, 3.75), 1h = 6.0 / 1M.
        # 100k plain + 50k 5m + 50k 1h = 200k input, 10k out -> 0.3 + 0.1875 + 0.3 + 0.15 = 0.9375
        self.append(
            assistant_line(
                "msg_1h",
                input_tokens=100_000,
                cache_write=100_000,
                cache_write_5m=50_000,
                cache_write_1h=50_000,
                output_tokens=10_000,
                timestamp=1005,
            )
        )
        s, = self.engine.snapshot()["sessions"]
        self.assertAlmostEqual(s["cost"], 0.9375, places=6)
        self.assertEqual(s["cache_write"], 100_000)
        self.assertTrue(s["read_only"])

        # Newly-entering small file with pre-startup timestamp does not replay old spend.
        reentered = self.project / "reentered.jsonl"
        reentered.write_bytes(
            assistant_line("m_before", input_tokens=5000, output_tokens=1000, timestamp=500)
            + assistant_line("m_after", input_tokens=100, output_tokens=20, timestamp=1010)
        )
        self.watcher.poll()
        s2 = next(x for x in self.engine.snapshot()["sessions"] if x["id"] != s["id"])
        self.assertEqual((s2["input"], s2["output"]), (100, 20))

    def test_symlinks_and_junctions_are_ignored(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        secret_dir = Path(outside.name)
        secret_file = secret_dir / "secret.jsonl"
        secret_file.write_bytes(assistant_line("m_secret", input_tokens=999, output_tokens=111))

        link_file = self.project / "linked.jsonl"
        link_dir = self.root / "linked-dir"
        try:
            link_file.symlink_to(secret_file)
            link_dir.symlink_to(secret_dir, target_is_directory=True)
        except (NotImplementedError, OSError):
            # Windows sandboxes may not grant CreateSymbolicLink; verify _is_link / _open_regular.
            self.file.write_bytes(assistant_line("m_reg", input_tokens=50, output_tokens=10))
            real_lstat = Path.lstat
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            for mode, attrs in ((stat.S_IFLNK, 0), (stat.S_IFDIR, reparse)):
                def fake_lstat(p):
                    if p == self.file or p == self.project:
                        return SimpleNamespace(
                            st_mode=mode,
                            st_mtime=time.time(),
                            st_mtime_ns=time.time_ns(),
                            st_file_attributes=attrs,
                        )
                    return real_lstat(p)

                with patch.object(Path, "lstat", fake_lstat):
                    self.assertIsNone(_open_regular(self.file))
                    engine = Engine(clock=lambda: 1000.0)
                    watcher = ClaudeLogs(self.root, engine)
                    watcher.poll()
                    self.assertEqual(watcher._cursors, {})
                    self.assertEqual(engine.snapshot()["sessions"], [])
            return

        self.watcher.poll()
        self.assertEqual(self.watcher._cursors, {})
        # Append again after warm poll to confirm linked files are never tracked.
        secret_file.write_bytes(assistant_line("m_secret_2", input_tokens=999, output_tokens=111))
        self.watcher.poll()
        self.assertEqual(self.watcher._cursors, {})
        self.assertEqual(self.engine.snapshot()["sessions"], [])
