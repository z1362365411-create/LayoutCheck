"""Exercise the preset menu without entering a nested Qt event loop."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PyQt5.QtCore import QCoreApplication, QEvent, QTimer
from PyQt5.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QMessageBox, QPushButton,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from editor import MainWindow
from suite_dialog import PresetDialog


class PresetPicker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication(["preset-picker-test"])

    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        with patch.dict(os.environ, APPDATA=data.name):
            self.window = MainWindow()
        self.addCleanup(self.dispose_window)
        self.window.show()
        self.app.processEvents()
        self.window.preset_dir.mkdir(parents=True)

        # Return harmlessly from a regression in a Qt signal handler. An
        # assertion raised inside a PyQt slot can abort the entire test process.
        self.blocking = []
        for cls, name, answer in (
            (QDialog, "exec", QDialog.Rejected),
            (QDialog, "exec_", QDialog.Rejected),
            (QMessageBox, "question", QMessageBox.No),
        ):
            guard = patch.object(cls, name, return_value=answer)
            self.blocking.append(guard.start())
            self.addCleanup(guard.stop)

        button = next(b for b in self.window.findChildren(QPushButton)
                      if b.text() == "预设" and b.menu())
        self.action = next(a for a in button.menu().actions() if a.text().startswith("打开应用预设"))

    def dispose_window(self):
        for dialog in self.window.findChildren(QDialog):
            if dialog.isVisible():
                dialog.reject()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def trigger(self, callback):
        processed = []
        QTimer.singleShot(0, lambda: processed.append(True))
        callback()
        self.assertFalse(processed, "The menu or dialog callback entered the Qt event loop")
        for blocked in self.blocking:
            blocked.assert_not_called()
        self.app.processEvents()
        self.assertTrue(processed)

    def picker(self):
        self.trigger(self.action.trigger)
        dialog = self.window._preset_dialog
        self.assertIsInstance(dialog, PresetDialog)
        self.assertTrue(dialog.isVisible())
        return dialog

    def add_preset(self, name):
        path = self.window.preset_dir / (name + ".json")
        rule = {"check_type": "cd", "rule_name": name + "_width",
                "layers": ["7/0"], "params": {"min_width": 0.2}}
        path.write_text(json.dumps({"rules": [rule]}), encoding="utf-8")

    def assert_loaded(self, name):
        self.assertEqual(self.window.preset_name, name)
        self.assertEqual(self.window.deck_label.text(), name)
        self.assertEqual([r.rule_name for r in self.window.rules], [name + "_width"])
        self.assertEqual(self.window.saved_rules, self.window.rules)
        self.assertEqual(self.window.rule_list.currentRow(), 0)

    def test_empty_cancel_and_reopen(self):
        original = copy.deepcopy(self.window.rules)
        first = self.picker()
        self.assertEqual(first.items.count(), 0)
        self.assertFalse(first.open_button.isEnabled())
        self.assertIs(self.picker(), first)
        open_pickers = [d for d in self.window.findChildren(PresetDialog) if d.isVisible()]
        self.assertEqual(open_pickers, [first])
        cancel = first.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel)
        self.trigger(cancel.click)
        self.assertEqual(self.window.rules, original)
        self.assertIsNone(self.app.activeModalWidget())
        self.add_preset("AddedAfterCancel")
        second = self.picker()
        self.assertEqual(second.items.count(), 1)
        self.assertTrue(second.open_button.isEnabled())

    def test_search_and_accept(self):
        self.add_preset("Bulk")
        self.add_preset("Waveguide")
        dialog = self.picker()
        dialog.search.setText("missing")
        self.assertFalse(dialog.open_button.isEnabled())
        dialog.search.setText("WAVE")
        names = [dialog.items.item(i).text() for i in range(dialog.items.count())
                 if not dialog.items.item(i).isHidden()]
        self.assertEqual(names, ["Waveguide"])
        self.assertTrue(dialog.open_button.isEnabled())
        self.trigger(dialog.open_button.click)
        self.assert_loaded("Waveguide")
        self.assertIsNone(self.app.activeModalWidget())

    def test_dirty_deck_decline_then_confirm_replacement(self):
        self.add_preset("Replacement")
        self.window.rules[0].rule_name = "unsaved local name"
        original = copy.deepcopy(self.window.rules)
        saved = copy.deepcopy(self.window.saved_rules)
        for role in (QDialogButtonBox.RejectRole, QDialogButtonBox.AcceptRole):
            dialog = self.picker()
            self.trigger(dialog.open_button.click)
            question = self.app.activeModalWidget()
            self.assertIsInstance(question, QDialog)
            self.assertEqual(self.window.rules, original)
            buttons = question.findChild(QDialogButtonBox)
            choice = next(button for button in buttons.buttons() if buttons.buttonRole(button) == role)
            self.trigger(choice.click)
            if role == QDialogButtonBox.RejectRole:
                self.assertEqual(self.window.rules, original)
                self.assertEqual(self.window.saved_rules, saved)
            else:
                self.assert_loaded("Replacement")
        self.assertIsNone(self.app.activeModalWidget())
