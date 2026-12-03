"""Check owned-worker cancellation and publication without loading a large layout."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jdv.runner import ConversionJob
from jdv.worker import staging_path


class JdvRunner(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        (self.root / "conversion.log").write_text("worker diagnostic", encoding="utf-8")

    def job(self, code, export_to_jobdeck=False):
        worker = self.root / "test_worker.py"
        worker.write_text(code, encoding="utf-8")
        process = subprocess.Popen([sys.executable, str(worker)], cwd=self.root,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def reap():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        self.addCleanup(reap)
        return ConversionJob(self.root, process, export_to_jobdeck=export_to_jobdeck)

    def status(self, **values):
        (self.root / "status.json").write_text(json.dumps(values), encoding="utf-8")

    def test_cancel_returns_immediately_and_removes_only_partial_output(self):
        job = self.job("import time; time.sleep(30)")
        partial = self.root / "mask.123.partial.oas"
        partial.write_bytes(b"unfinished")
        began = time.monotonic()
        job.cancel()
        self.assertLess(time.monotonic() - began, 1)
        job.process.wait(timeout=5)
        self.assertEqual(job.poll()["state"], "cancelled")
        self.assertFalse(partial.exists())
        self.assertTrue((self.root / "conversion.log").is_file())
        self.assertEqual(job.poll()["state"], "cancelled")

    def test_done_requires_a_successful_exit_and_validated_report(self):
        job = self.job("import time; time.sleep(30)")
        output = self.root / "mask.oas"
        report = self.root / "mask.report.json"
        output.write_bytes(b"test result")
        report.write_text(json.dumps({"status": "success",
                                     "validation": {"round_trip_passed": True}}), encoding="utf-8")
        self.status(state="done", message="published", output=str(output), report=str(report))
        self.assertEqual(job.poll()["state"], "running")
        job.process.kill()
        job.process.wait(timeout=5)
        self.assertEqual(job.poll()["state"], "error")
        self.assertIn("worker diagnostic", job.poll()["details"])

    def test_cancel_cleans_only_this_jobs_external_stage(self):
        job = self.job("import time; time.sleep(30)", export_to_jobdeck=True)
        source = self.root / "input"
        source.mkdir()
        deck = source / "mask.JB"
        deck.touch()
        (self.root / "request.json").write_text(json.dumps({"source": str(source)}), encoding="utf-8")
        self.status(state="running", jobdeck=str(deck), staging_export=True)
        partial = staging_path(self.root, deck)
        partial.touch()
        other = source / ".layoutcheck-other.partial.oas"
        other.touch()
        published = source / "mask_check.oas"
        published.touch()
        job.cancel()
        job.process.wait(timeout=5)
        self.assertEqual(job.poll()["state"], "cancelled")
        self.assertFalse(partial.exists())
        self.assertTrue(other.is_file())
        self.assertTrue(published.is_file())

    def test_exit_zero_without_publication_is_a_failure(self):
        job = self.job("pass")
        job.process.wait(timeout=5)
        self.assertEqual(job.poll()["state"], "error")

    def test_partial_cleanup_failure_keeps_terminal_state(self):
        job = self.job("import time; time.sleep(30)")
        (self.root / "mask.partial.oas").write_bytes(b"unfinished")
        job.cancel()
        job.process.wait(timeout=5)
        with patch.object(Path, "unlink", side_effect=PermissionError("locked")):
            result = job.poll()
        self.assertEqual(result["state"], "cancelled")
        self.assertIn("locked", result["details"])
        self.assertEqual(job.poll()["state"], "cancelled")


if __name__ == "__main__":
    unittest.main()
