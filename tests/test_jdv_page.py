"""Exercise JDV page inputs and asynchronous conversion states."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from PyQt5.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jdv import dialogs


class JDVPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication(["jdv-page-test"])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "JDV source"
        self.source.mkdir()
        self.open_layout = Mock()
        self.page = dialogs.JDVPage(open_layout=self.open_layout)
        self.page.resize(800, 440)
        self.page.show()
        self.addCleanup(self.dispose)
        self.job = Mock()
        self.job.directory = self.source.parent
        self.job.poll.return_value = {"state": "running", "message": "Reading mask"}
        start = patch.object(dialogs.runner, "start", return_value=self.job)
        self.start = start.start()
        self.addCleanup(start.stop)
        for name in ("unpin", "cleanup"):
            guard = patch.object(dialogs.cache, name)
            setattr(self, name, guard.start())
            self.addCleanup(guard.stop)

    def dispose(self):
        self.page._poll_timer.stop()
        self.page._view_timer.stop()
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def finish(self, **state):
        self.job.poll.return_value = state
        self.page._poll()

    def test_paste_path_then_complete_opens_mask(self):
        self.app.clipboard().setText('"' + str(self.source) + '"')
        QTest.keyClick(self.page.path_input, Qt.Key_V, Qt.ControlModifier)
        QTest.qWait(650)
        self.start.assert_called_once_with(str(self.source), jobdeck=None)
        self.assertTrue(self.page.busy)
        output = self.source.parent / "cached-mask.oas"
        output.write_bytes(b"test output")
        inspection = {"jobdeck": str(self.source / "A.JB"),
                      "patterns": [{"reference": "PART", "file": str(self.source / "PART.00"), "bytes": 2048}],
                      "placements": 3, "total_bytes": 2048}
        self.finish(state="done", output=str(output), inspection=inspection)
        self.assertFalse(self.page.busy)
        self.assertEqual(self.page.file_list.topLevelItem(0).text(1), "PART.00")
        self.assertIn("3 次放置", self.page.summary.text())
        self.open_layout.assert_called_once_with(output)
        self.assertTrue(self.page.open_button.isEnabled())

    def test_local_drop_on_page_and_path_input(self):
        for target in (self.page, self.page.path_input):
            with self.subTest(target=type(target).__name__):
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(str(self.source))])
                enter = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                self.app.sendEvent(target, enter)
                self.assertTrue(enter.isAccepted())
                drop = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                self.app.sendEvent(target, drop)
                self.assertTrue(drop.isAccepted())
                self.assertEqual(Path(self.start.call_args.args[0]), self.source)
                self.assertEqual(self.start.call_args.kwargs, {"jobdeck": None})
                self.assertTrue(self.page.busy)
                self.finish(state="cancelled")
        self.assertEqual(self.start.call_count, 2)

    def test_multiple_jobdecks_require_explicit_selection(self):
        self.page.set_source(self.source)
        decks = [str(self.source / name) for name in ("A.JB", "B.JB")]
        self.finish(state="choose_job", jobdecks=decks)
        self.assertFalse(self.page.busy)
        self.assertTrue(self.page.job_picker.isVisible())
        self.assertEqual(self.page.job_combo.count(), 2)
        self.assertEqual(self.start.call_count, 1)
        self.page.job_combo.setCurrentIndex(1)
        self.page.choose_button.click()
        self.start.assert_called_with(str(self.source), jobdeck=decks[1])
        self.assertTrue(self.page.busy)

    def test_cancel_waits_for_worker_before_shutdown(self):
        changes = []
        self.page.busy_changed.connect(changes.append)
        self.page.set_source(self.source)
        self.assertFalse(self.page.shutdown())
        self.job.cancel.assert_called_once()
        self.assertTrue(self.page.busy)
        self.finish(state="cancelling")
        self.assertTrue(self.page.busy)
        self.assertFalse(self.page.cancel_button.isEnabled())
        self.finish(state="cancelled")
        self.assertFalse(self.page.busy)
        self.assertTrue(self.page.shutdown())
        self.assertEqual(changes, [True, False])
        self.open_layout.assert_not_called()

    def test_missing_fragment_error_and_retry(self):
        self.page.set_source(self.source)
        self.finish(state="error", message="Missing PART.00", details="File not found")
        self.assertIn("Missing PART.00", self.page.status.text())
        self.assertEqual(self.page.status.toolTip(), "File not found")
        self.assertFalse(self.page.busy)
        self.assertFalse(self.page.open_button.isEnabled())
        self.page.retry_button.click()
        self.assertTrue(self.page.busy)
        self.assertEqual(self.start.call_count, 2)
        self.open_layout.assert_not_called()

    def test_multiple_drop_does_not_start(self):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.source / name)) for name in ("A.JB", "B.JB")])
        event = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.page.dropEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertIn("一次拖入一个", self.page.status.text())
        self.start.assert_not_called()

    def test_external_view_waits_for_confirmation_and_exposes_error(self):
        import drc_workflow
        output = self.source.parent / "mask.oas"
        output.write_bytes(b"test output")
        view_job = self.source.parent / "view"
        view_job.mkdir()
        self.page.open_layout = None
        self.page._output = output
        with patch.object(drc_workflow, "show_layout", return_value=view_job) as show:
            self.page._open_output()
            self.page._open_output()
            show.assert_called_once_with(output, None, readonly=True)
            self.assertIn("等待 KLayout", self.page.status.text())
            self.assertFalse(self.page.open_button.isEnabled())
            (view_job / "status.json").write_text('{"state": "error", "message": "Open failed"}', encoding="utf-8")
            self.page._poll_view()
            self.assertIn("Open failed", self.page.status.text())
            self.assertTrue(self.page.open_button.isEnabled())
            self.page.open_button.click()
            self.assertEqual(show.call_count, 2)
            (view_job / "status.json").write_text('{"state": "done"}', encoding="utf-8")
            self.page._poll_view()
            self.assertIn("已在 KLayout 打开", self.page.status.text())

    def test_pending_view_blocks_new_conversion_until_terminal_status(self):
        import drc_workflow
        output = self.source.parent / "mask.oas"
        output.write_bytes(b"test output")
        view_job = self.source.parent / "view"
        view_job.mkdir()
        self.page.open_layout = None
        self.page.set_source(self.source)
        with patch.object(drc_workflow, "show_layout", return_value=view_job) as show:
            self.finish(state="done", output=str(output))
            self.assertTrue(self.page.busy)
            self.assertFalse(self.page.shutdown())
            self.assertFalse(self.page.cancel_button.isVisible())
            for widget in (self.page.path_input, self.page.file_button, self.page.folder_button,
                           self.page.retry_button, self.page.open_button, self.page.job_combo):
                self.assertFalse(widget.isEnabled())
            self.page.set_source(self.source / "another")
            self.page._retry()
            self.page._start()
            self.page._open_output()
            self.assertEqual(self.start.call_count, 1)
            show.assert_called_once_with(output, None, readonly=True)
            self.assertEqual(self.page._view_job, view_job)
            self.job.cancel.assert_not_called()
            self.unpin.assert_not_called()
            self.cleanup.assert_not_called()
            for state in ("error", "done"):
                (view_job / "status.json").write_text(
                    '{"state": "' + state + '"}', encoding="utf-8")
                self.page._poll_view()
                self.assertFalse(self.page.busy)
                self.assertTrue(self.page.path_input.isEnabled())
                self.assertTrue(self.page.retry_button.isEnabled())
                self.assertTrue(self.page.open_button.isEnabled())
                if state == "error":
                    self.page.open_button.click()
                    self.assertTrue(self.page.busy)
            self.page.set_source(self.source / "another")
            self.assertEqual(self.start.call_count, 2)
            self.unpin.assert_called_once_with(self.job.directory, owner="ui")
            self.page._poll_view()
            self.assertTrue(self.page.busy)
            self.assertIn("正在读取", self.page.status.text())

    def test_output_folder_uses_owned_cache_directory(self):
        self.assertFalse(self.page.output_folder_button.isEnabled())
        self.page.set_source(self.source)
        self.assertTrue(self.page.output_folder_button.isEnabled())
        with patch.object(dialogs.QDesktopServices, "openUrl", return_value=True) as open_url:
            self.page.output_folder_button.click()
            self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), self.job.directory)

    def test_current_result_cache_is_retained_until_next_task(self):
        output = self.source.parent / "mask.oas"
        output.write_bytes(b"test output")
        self.page.set_source(self.source)
        self.finish(state="done", output=str(output))
        self.assertTrue(self.page.shutdown())
        self.unpin.assert_not_called()
        self.cleanup.assert_not_called()
        self.assertEqual(self.page._output, output)

        next_job = Mock(directory=self.source.parent / "next-cache")
        self.start.return_value = next_job
        order = Mock()
        order.attach_mock(self.unpin, "unpin")
        order.attach_mock(self.cleanup, "cleanup")
        order.attach_mock(self.start, "start")
        order.reset_mock()
        self.page.set_source(self.source / "next")
        self.assertEqual(order.mock_calls, [
            call.unpin(self.job.directory, owner="ui"), call.cleanup(),
            call.start(str(self.source / "next"), jobdeck=None),
        ])
        self.assertEqual(self.page._directory, next_job.directory)
        self.assertTrue(self.page.busy)

    def test_cancelled_and_failed_logs_remain_until_retry(self):
        self.page.set_source(self.source)
        for state in ("cancelled", "error"):
            with self.subTest(state=state):
                self.finish(state=state, message="Cancelled or failed")
                self.assertTrue(self.page.shutdown())
                self.assertEqual(self.page._directory, self.job.directory)
                self.assertTrue(self.page.output_folder_button.isEnabled())
                self.unpin.assert_not_called()
                self.cleanup.assert_not_called()
                self.page.retry_button.click()
                self.unpin.assert_called_once_with(self.job.directory, owner="ui")
                self.cleanup.assert_called_once_with()
                self.unpin.reset_mock()
                self.cleanup.reset_mock()
