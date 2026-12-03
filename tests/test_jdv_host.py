"""Exercise the JDV page and read-only host in a real, isolated KLayout GUI."""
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


def _check_host(root):
    import pya

    # A tiny GDS with the two reader layers exercises integer coordinates and
    # BORDER centering without distributing a customer's MEBES data.
    source = root / "input"
    source.mkdir()
    layout = pya.Layout()
    layout.dbu = .001
    cell = layout.create_cell("PATTERN")
    cell.shapes(layout.layer(1, 0)).insert(pya.Box(100, 300, 200, 600))
    cell.shapes(layout.layer(65000, 0)).insert(pya.Box(0, 0, 1000, 2000))
    pattern = source / "fixture.gds"
    layout.write(str(pattern))
    pattern.rename(source / "fixture.00")
    jobdeck = source / "mask.JB"
    jobdeck.write_text(
        "SLICE TEST,17\nOPTION PA,M\nCHIP ONE,(1,fixture.00,AD=.001)\n"
        "ROWS 76200/76200\nEND\n", encoding="utf-8")
    previous_output = source / "mask_check.oas"
    previous_output.write_bytes(b"existing export")
    original = root / "original.gds"
    layout.write(str(original))

    app = pya.Application.instance()
    main = pya.MainWindow.instance()
    old_cv = main.load_layout(str(original), 1)
    assert old_cv.layout().is_editable()
    main.menu().action("@toolbar.layoutcheck").trigger()
    host = sys.modules["_qoretek_layoutcheck_host"]
    window = host._window
    window.tool_nav.button(3).click()
    page = window.jdv_page
    page.set_source(str(source))
    assert page.busy
    deadline = time.monotonic() + 30
    while page.busy and time.monotonic() < deadline:
        app.process_events()
        time.sleep(.02)
    assert not page.busy, page.status.text()
    assert page._output is not None, page.status.text()
    assert page._output == previous_output, page._output
    with previous_output.open("rb") as stream:
        assert stream.read(13) == b"%SEMI-OASIS\r\n"
    assert page.file_list.topLevelItemCount() == 1
    assert page.open_button.isEnabled()
    assert main.views() == 2
    cv = main.current_view().active_cellview()
    assert not cv.layout().is_editable()
    assert old_cv.layout().is_editable()
    assert cv.cell.name == "MASK_L1"
    data = cv.layout().find_layer(1, 0)
    bbox = cv.cell.dbbox(data)
    actual = [bbox.left, bbox.bottom, bbox.right, bbox.top]
    expected = [76200.3, 76199.3, 76200.4, 76199.6]
    assert all(abs(a - b) < 1e-8 for a, b in zip(actual, expected)), actual
    page.open_button.click()
    assert main.views() == 2

    # The standalone application's bridge must use the same read-only opener.
    from importlib import import_module
    workflow = import_module(host.__name__ + ".drc_workflow")
    job = workflow.show_layout(page._output, host._session, readonly=True)
    status = {}
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        app.process_events()
        if (job / "status.json").exists():
            status = json.loads((job / "status.json").read_text(encoding="utf-8"))
            if status["state"] in ("done", "error"):
                break
        time.sleep(.02)
    assert status.get("state") == "done", status
    assert main.views() == 2
    assert not main.current_view().active_cellview().layout().is_editable()
    assert old_cv.layout().is_editable()

    # Replacing the same file must refresh the existing tab instead of
    # returning its old in-memory layout.
    jobdeck.write_text(jobdeck.read_text(encoding="utf-8").replace("76200/76200", "76205/76200"),
                       encoding="utf-8")
    page.retry_button.click()
    assert page.busy
    deadline = time.monotonic() + 30
    while page.busy and time.monotonic() < deadline:
        app.process_events()
        time.sleep(.02)
    assert not page.busy, page.status.text()
    assert page._output == previous_output
    assert main.views() == 2
    current = main.current_view().active_cellview()
    assert not current.layout().is_editable()
    data = current.layout().find_layer(1, 0)
    assert abs(current.cell.dbbox(data).bottom - (expected[1] + 5)) < 1e-8

    # Permanent exports remain available even after the task cache is gone.
    cache = import_module(host.__name__ + ".jdv.cache")
    directory = page._directory
    cache.unpin(directory, owner="ui")
    cache.cleanup()
    assert not directory.exists(), list(directory.iterdir()) if directory.exists() else []
    assert page._output.is_file()
    main.close_current_view()
    assert page._output.is_file()
    assert main.views() == 1
    assert old_cv.layout().is_editable()
    assert old_cv.cell.name == "PATTERN"


class JdvHost(unittest.TestCase):
    def test_page_conversion_and_readonly_view_in_editable_session(self):
        sys.path.insert(0, str(PROJECT))
        self.addCleanup(sys.path.remove, str(PROJECT))
        from drc_workflow import _klayout_executable

        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("KLayout GUI with MEBES reader required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            shutil.copytree(PROJECT, root / "profile" / "salt" / "LayoutCheck",
                            ignore=shutil.ignore_patterns(".git", "*.exe", "__pycache__", "tests", "docs"))
            (root / "temp").mkdir()
            env = dict(os.environ, KLAYOUT_HOME=str(root / "profile"), QT_QPA_PLATFORM="offscreen",
                       LOCALAPPDATA=str(root / "local"), APPDATA=str(root / "roaming"),
                       TMPDIR=str(root / "temp"), TMP=str(root / "temp"), TEMP=str(root / "temp"),
                       KLAYOUT_EXE=str(executable))
            macro = root / "check.py"
            result = root / "result.txt"
            macro.write_text(
                "from pathlib import Path\nimport pya, runpy, traceback\n"
                f"result = Path({str(result)!r})\ntry:\n"
                "    if not hasattr(pya.LoadLayoutOptions(), 'mebes_produce_boundary'):\n"
                "        result.write_text('skip', encoding='utf-8')\n"
                "    else:\n"
                f"        runpy.run_path({str(Path(__file__).resolve())!r})['_check_host'](result.parent)\n"
                "        result.write_text('ok', encoding='utf-8')\n"
                "except BaseException:\n"
                "    result.write_text(traceback.format_exc(), encoding='utf-8')\n", encoding="utf-8")
            completed = subprocess.run([str(executable), "-e", "-nc", "-z", "-r", str(macro)],
                                       env=env, cwd=root, capture_output=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertTrue(result.is_file(), completed.stderr)
            outcome = result.read_text(encoding="utf-8")
            if outcome == "skip":
                self.skipTest("This KLayout build has no MEBES reader")
            self.assertTrue(outcome == "ok", outcome)


if __name__ == "__main__":
    unittest.main()
