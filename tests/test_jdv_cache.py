"""JDV cache ownership, active-use protection, and bounded filesystem cleanup."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jdv import cache, runner


class JdvCache(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.base))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "LayoutCheck" / "JDV"
        self.root.mkdir(parents=True)
        pins = patch.object(cache, "_OWN_PINS", set())
        pins.start()
        self.addCleanup(pins.stop)

    def job(self, state="done", schema=True, days=0):
        directory = self.root / uuid4().hex
        directory.mkdir()
        request = {"source": str(self.base / "input.JB"), "jobdeck": None}
        if schema:
            request["cache_schema"] = 1
        (directory / "request.json").write_text(json.dumps(request), encoding="utf-8")
        (directory / "status.json").write_text(json.dumps({"state": state}), encoding="utf-8")
        (directory / "conversion.log").write_text("log", encoding="utf-8")
        if days:
            stamp = time.time() - days * 86400
            for path in [*directory.iterdir(), directory]:
                os.utime(path, (stamp, stamp))
        return directory

    def test_same_process_owners_and_foreign_live_worker_are_independent(self):
        directory = self.job()
        self.assertTrue(cache.pin(directory))
        self.assertTrue(cache.pin(directory, owner="view"))
        self.assertEqual(cache.cleanup(), [])
        cache.unpin(directory)
        self.assertEqual(cache.cleanup(), [])
        cache.unpin(directory, owner="view")
        self.assertTrue(cache.pin(directory, owner="worker", pid=987654))
        with patch.object(cache, "_pid_alive", return_value=True):
            self.assertEqual(cache.cleanup(), [])
        with patch.object(cache, "_pid_alive", return_value=False):
            self.assertEqual(cache.cleanup(), [directory])
        self.assertFalse(directory.exists())

    def test_protected_current_result_and_schema_age_rules(self):
        finished = self.job()
        new_running = self.job("running")
        abandoned = self.job("running", days=2)
        self.assertEqual(cache.cleanup(protected=(finished,)), [abandoned])
        self.assertTrue(finished.exists())
        self.assertTrue(new_running.exists())

    def test_legacy_running_and_recent_success_are_retained(self):
        current = self.job("running", schema=False, days=30)
        recent = self.job("done", schema=False, days=6)
        old = self.job("done", schema=False, days=8)
        failed = self.job("error", schema=False)
        self.assertEqual(set(cache.cleanup()), {old, failed})
        self.assertTrue(current.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(cache.pin(current, owner="view"))
        cache.unpin(current, owner="view")

    def test_unknown_files_subdirectories_and_reparse_points_are_skipped(self):
        unknown = self.job()
        (unknown / "user_notes.txt").write_text("keep", encoding="utf-8")
        nested = self.job()
        (nested / "subdirectory").mkdir()
        reparse = self.job()
        genuine = cache._is_reparse
        with patch.object(cache, "_is_reparse", side_effect=lambda p: p == reparse or genuine(p)):
            self.assertEqual(cache.cleanup(), [])
        self.assertTrue((unknown / "request.json").exists())
        self.assertTrue((nested / "request.json").exists())
        self.assertTrue(reparse.exists())

    def test_only_known_flat_files_are_removed(self):
        directory = self.job()
        for name in ("input_check.oas", "input_check.report.json",
                     "input_check." + uuid4().hex + ".partial.oas"):
            (directory / name).write_bytes(b"cache")
        outside = self.base / uuid4().hex
        outside.mkdir()
        (outside / "request.json").write_text('{"source":"input.JB","cache_schema":1}')
        self.assertFalse(cache.pin(outside))
        self.assertFalse(cache.pin(Path("relative")))
        cache.unpin(outside)
        self.assertEqual(cache.cleanup(), [directory])
        self.assertTrue(outside.exists())

    def test_permission_error_does_not_escape_or_remove_unknown_files(self):
        directory = self.job()
        with patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            self.assertEqual(cache.cleanup(), [])
            cache.unpin(directory)
        self.assertTrue((directory / "request.json").exists())

    def test_atexit_uses_recorded_root_after_environment_changes(self):
        pinned = self.job()
        self.assertTrue(cache.pin(pinned))
        other = self.base / "other"
        with patch.dict(os.environ, LOCALAPPDATA=str(other)):
            other_root = other / "LayoutCheck" / "JDV"
            other_root.mkdir(parents=True)
            untouched = other_root / uuid4().hex
            untouched.mkdir()
            (untouched / "request.json").write_text('{"source":"input.JB","cache_schema":1}')
            (untouched / "status.json").write_text('{"state":"error"}')
            cache._release_owned()
            self.assertTrue(untouched.exists())
        self.assertFalse(pinned.exists())

    def test_held_cleanup_lock_prevents_mutation(self):
        directory = self.job()
        with cache._root_lock(self.root):
            self.assertEqual(cache.cleanup(), [])
            self.assertFalse(cache.pin(directory))
        self.assertEqual(cache.cleanup(), [directory])

    def test_live_worker_request_protects_a_job_even_without_marker(self):
        directory = self.job("error")
        request = directory / "request.json"
        data = json.loads(request.read_text(encoding="utf-8"))
        data["worker_pid"] = os.getpid()
        request.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(cache.cleanup(), [])
        self.assertTrue(directory.exists())

    def test_start_failure_cleans_only_its_new_request(self):
        current = self.job("running", schema=False)
        with patch.object(runner.workflow, "_klayout_executable",
                          side_effect=FileNotFoundError("missing KLayout")):
            with self.assertRaises(FileNotFoundError):
                runner.start(self.base / "input.JB")
        self.assertEqual([p for p in self.root.iterdir() if p.is_dir()], [current])

    @unittest.skipUnless(os.name == "nt", "Windows PID liveness")
    def test_windows_pid_probe_does_not_call_os_kill(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with patch.object(os, "kill", side_effect=AssertionError("unsafe Windows probe")):
                self.assertTrue(cache._pid_alive(process.pid))
                process.terminate()
                process.wait(timeout=5)
                self.assertFalse(cache._pid_alive(process.pid))
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)

    @unittest.skipUnless(os.name == "nt", "Windows path aliases")
    def test_short_root_and_resolved_directory_are_equivalent(self):
        import ctypes
        directory = self.job()
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(self.base), buffer, len(buffer))
        self.assertGreater(length, 0)
        with patch.dict(os.environ, LOCALAPPDATA=buffer.value):
            self.assertTrue(cache.pin(directory.resolve()))
            self.assertEqual(cache.cleanup(), [])
            cache.unpin(directory.resolve())
            self.assertEqual(cache.cleanup(), [directory.resolve()])


if __name__ == "__main__":
    unittest.main()
