"""Run the workbench inside an isolated KLayout GUI with a real marker browser."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


PROJECT = Path(__file__).resolve().parents[1]


def _check_workbench(root):
    import pya
    from PyQt5.QtWidgets import QApplication, QComboBox

    app = pya.Application.instance()
    main = pya.MainWindow.instance()
    gds_dir = root / "gds"
    gds_dir.mkdir()
    gds = gds_dir / "width.gds"
    ly = pya.Layout()
    ly.dbu = .001
    top = ly.create_cell("TOP")
    top.shapes(ly.layer(1, 0)).insert(pya.Box(0, 0, 100, 1000))
    ly.write(str(gds))
    main.load_layout(str(gds), 1)
    main.menu().action("@toolbar.layoutcheck").trigger()
    host = sys.modules["_qoretek_layoutcheck_host"]
    editor = sys.modules[host.__name__ + ".editor"]
    window = host._window
    assert Path(window.gds_input.text()).samefile(gds)
    assert not window.save_results.isChecked()

    def snapshot():
        return {p.name: p.read_bytes() for p in gds_dir.iterdir()}

    def run(name, threshold, save, count):
        rule = editor.RuleModel(rule_name=name, layers=["1/0"], params={"min_width": threshold})
        window._apply_loaded_rules(root / (name + ".json"), [rule])
        if window.save_results.isChecked() != save:
            window.save_results.click()
        window.run_button.click()
        job, = window.jobs
        deadline = time.monotonic() + 15
        while window.jobs and time.monotonic() < deadline:
            app.process_events()
            time.sleep(.02)
        assert not window.jobs, f"{name}: KLayout did not complete within 15 seconds"
        status = json.loads((job / "status.json").read_text(encoding="utf-8"))
        assert status["state"] == "done", status
        browser = next(w for w in QApplication.topLevelWidgets()
                       if w.metaObject().className() == "rdb::MarkerBrowserDialog" and w.isVisible())
        selector = browser.findChild(QComboBox, "rdb_cb")
        current = selector.currentIndex()
        assert current >= 0
        database = main.current_view().rdb(current)
        names = [category.name() for category in database.each_category()]
        assert any(n.startswith(name) for n in names), (name, names)
        assert database.num_items() == count, (name, database.num_items())
        # The user can close the browser between runs. Each run must reopen it.
        browser.close()
        app.process_events()

    original = snapshot()
    run("first", .2, False, 1)
    assert snapshot() == original
    run("repeat", .2, False, 1)
    assert snapshot() == original
    run("save", .2, True, 1)
    saved = snapshot()
    new = [gds_dir / n for n in saved.keys() - original.keys()]
    assert sorted(p.suffix for p in new) == [".log", ".lyrdb"], new
    log, report = sorted(new, key=lambda p: p.suffix)
    assert log.stem == report.stem and log.stat().st_size
    disk = pya.ReportDatabase("saved")
    disk.load(str(report))
    assert disk.num_items() == 1
    run("clean", .05, False, 0)
    assert snapshot() == saved
    run("after_clean", .2, False, 1)
    assert snapshot() == saved

    # Exported Ruby still produces the two named files with the box unchecked.
    deck = editor.workflow.export_script(window.rules, root / "portable.drc")
    assert pya.Macro(str(deck)).run() == 0
    exported = [gds_dir / n for n in snapshot().keys() - saved.keys()]
    assert sorted(p.suffix for p in exported) == [".log", ".lyrdb"], exported
    parsed = pya.ReportDatabase("exported")
    parsed.load(str(next(p for p in exported if p.suffix == ".lyrdb")))
    assert parsed.num_items() == 1


class DrcOutput(unittest.TestCase):
    def test_interactive_output_and_portable_deck(self):
        sys.path.insert(0, str(PROJECT))
        self.addCleanup(sys.path.remove, str(PROJECT))
        from drc_workflow import _klayout_executable

        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("KLayout GUI required for marker browser integration")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            profile = root / "profile"
            shutil.copytree(PROJECT, profile / "salt" / "LayoutCheck",
                            ignore=shutil.ignore_patterns(".git", "*.exe", "__pycache__", "tests", "docs"))
            for folder in ("temp", "local", "roaming"):
                (root / folder).mkdir()
            env = dict(os.environ, KLAYOUT_HOME=str(profile), QT_QPA_PLATFORM="offscreen",
                       TMPDIR=str(root / "temp"), TEMP=str(root / "temp"), TMP=str(root / "temp"),
                       LOCALAPPDATA=str(root / "local"), APPDATA=str(root / "roaming"))
            # A Python macro error can leave KLayout running or return exit code 0.
            # Write an explicit result after checking all controls and files.
            macro = root / "check.py"
            result = root / "result.txt"
            macro.write_text(
                "from pathlib import Path\nimport runpy, traceback\n"
                f"out = Path({str(result)!r})\ntry:\n"
                f"    runpy.run_path({str(Path(__file__).resolve())!r})['_check_workbench'](out.parent)\n"
                "except BaseException:\n    out.write_text(traceback.format_exc(), encoding='utf-8')\n"
                "else:\n    out.write_text('ok', encoding='utf-8')\n", encoding="utf-8")
            completed = subprocess.run([str(executable), "-nc", "-z", "-r", str(macro)],
                                       env=env, cwd=root, capture_output=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(result.is_file(), completed.stderr)
            outcome = result.read_text(encoding="utf-8")
            self.assertTrue(outcome == "ok", outcome)


if __name__ == "__main__":
    unittest.main()
