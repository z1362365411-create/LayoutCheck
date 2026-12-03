"""KLayout GUI-side DRC host. KLayout provides both pya and the Ruby DRC DSL."""
import atexit
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import traceback
import uuid
from xml.etree import ElementTree

import pya


_editor = Path(__file__).with_name("LayoutCheck.exe")
_session = None
_timer = None
_actions = []
_suite_entries = set()
_window = None
_running = False
_heartbeat_at = 0
_jdv_pins = set()
_jdv_loading = set()
_jdv_versions = {}


def _open_editor():
    global _window
    try:
        context = ""
        view = pya.MainWindow.instance().current_view()
        if view is not None:
            cv = view.active_cellview()
            if cv.is_valid() and cv.filename() and Path(cv.filename()).is_file():
                context = str(Path(cv.filename()).resolve())
        if not Path(__file__).with_name("editor.py").is_file():
            # A cold launch from a standalone EXE stages only KLayout-side
            # files. Its toolbar action reopens the standalone workbench.
            _launch_external(context)
            return
        if _window is None:
            from .editor import MainWindow, APP_STYLESHEET
            from .density.app import get_active_layout
            _window = MainWindow(context, str(_session), current_layout=get_active_layout,
                                 open_layout=_open_example_view, open_jdv=_open_jdv_view)
            _window.setStyleSheet(APP_STYLESHEET)
        elif _window.gds_input.text() != context:
            _window.gds_input.setText(context)
            for panel in _window.analysis_pages.values():
                if panel._source_is_current and not getattr(panel, "_computing", False):
                    panel._use_current()
        if _window.isMinimized():
            _window.showNormal()
        _window.show()
        _window.raise_()
        _window.activateWindow()
    except Exception as exc:
        pya.MessageBox.warning("LayoutCheck", str(exc), pya.MessageBox.Ok)


def _launch_external(context):
    if not _editor.is_file():
        raise FileNotFoundError(f"未找到 LayoutCheck 编辑器。\n{_editor}")
    command = [str(_editor), "--bridge", str(_session)]
    if context:
        command.extend(["--context", context])
    env = os.environ.copy()
    for name in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH",
                 "PYTHONHOME", "PYTHONPATH"):
        env.pop(name, None)
    subprocess.Popen(command, cwd=str(_editor.parent), env=env)


def _analysis(tool):
    from .density.app import open_tool
    return open_tool(tool)


def _select_gds(gds):
    """Prefer the active cellview, including its selected cell and unsaved edits."""
    mw = pya.MainWindow.instance()
    gds = Path(gds).resolve()
    if not gds.is_file():
        raise FileNotFoundError(f"找不到版图文件 {gds}")
    for view_index in sorted(range(mw.views()), key=lambda i: i != mw.current_view_index):
        view = mw.view(view_index)
        indices = sorted(range(view.cellviews()), key=lambda i: i != view.active_cellview_index)
        for index in indices:
            cv = view.cellview(index)
            if cv.is_valid() and cv.filename() and Path(cv.filename()).resolve() == gds:
                mw.current_view_index = view_index
                view.active_cellview_index = index
                return view, cv
    cv = mw.load_layout(str(gds), 1)
    return mw.current_view(), cv


def _select_jdv(path):
    """Keep OASIS shape arrays compressed even in an editable KLayout session."""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"找不到拼接版图 {path}")
    from .jdv import cache
    directory = path.parent
    cached = cache.is_job_directory(directory)
    if cached:
        if not cache.pin(directory, owner="view"):
            raise RuntimeError("暂时无法保护 JDV 缓存，请稍后重新打开。")
        _jdv_pins.add(directory)
        _jdv_loading.add(directory)
    name = "JDV · " + str(path)
    info = path.stat()
    version = (info.st_ino, info.st_mtime_ns, info.st_size)
    main = pya.MainWindow.instance()
    try:
        previous = None
        for index in range(main.views()):
            view = main.view(index)
            for cellview_index in range(view.cellviews()):
                cv = view.cellview(cellview_index)
                if (cv.is_valid() and not cv.layout().is_editable()
                        and cv.layout_handle().name == name):
                    if _jdv_versions.get(path) == version:
                        main.current_view_index = index
                        view.active_cellview_index = cellview_index
                        return view, cv
                    previous = (index, cellview_index)
                    break
            if previous:
                break
        layout = pya.Layout(False)
        layout.read(str(path))
        if previous is None:
            index = main.create_view()
            main.current_view_index = index
            view = main.view(index)
            view.enable_edits(False)
            cellview_index = view.show_layout(layout, False)
        else:
            index, old_index = previous
            main.current_view_index = index
            view = main.view(index)
            # Reload the overwritten result in its existing view and preserve
            # any other layouts the user has added to that view.
            cellview_index = view.show_layout(layout, True)
            view.erase_cellview(old_index)
            if old_index < cellview_index:
                cellview_index -= 1
        view.active_cellview_index = cellview_index
        cv = view.cellview(cellview_index)
        cv.layout_handle().name = name
        _jdv_versions[path] = version
        return view, cv
    finally:
        if cached:
            _jdv_loading.discard(directory)
            _refresh_jdv_pins()


def _refresh_jdv_pins():
    """Retain cached files while native views are loading or still open."""
    global _jdv_pins
    if not _jdv_pins and not _jdv_loading:
        return
    from .jdv import cache
    directories = set(_jdv_loading)
    main = pya.MainWindow.instance()
    for index in range(main.views()):
        view = main.view(index)
        for cv_index in range(view.cellviews()):
            cv = view.cellview(cv_index)
            if not cv.is_valid():
                continue
            name = cv.layout_handle().name
            if name.startswith("JDV · "):
                try:
                    directory = Path(name[len("JDV · "):]).resolve().parent
                    if directory in _jdv_pins:
                        directories.add(directory)
                except (OSError, ValueError):
                    continue
    released = _jdv_pins - directories
    for directory in released:
        cache.unpin(directory, owner="view")
    _jdv_pins = directories
    if released:
        cache.cleanup(protected=directories)


def _open_jdv_view(path):
    view, cv = _select_jdv(path)
    _fit_example(view, cv)


def _job_report(view, previous_names, path, title):
    # KLayout assigns unique names in each view. Inspect only databases added
    # by this run, including a partial database the Ruby engine may finalize.
    for index in reversed(range(view.num_rdbs())):
        db = view.rdb(index)
        if db.name() in previous_names:
            continue
        filename = db.filename()
        if filename:
            if path is not None and Path(filename).resolve() == path:
                return index
        elif db.description == title:
            return index
    return None


def _open_example_view(path):
    view, cv = _select_gds(path)
    _fit_example(view, cv)


def _fit_example(view, cv):
    tops = cv.layout().top_cells()
    if tops:
        cv.cell = tops[0]
    view.max_hier()
    view.zoom_fit()


def _run_deck(directory, job, view, cv):
    title = "DRC · " + Path(job["gds"]).name
    report = Path(job["report"]).resolve() if job.get("save_results", True) else None
    if report is not None and report.exists():
        raise FileExistsError(f"DRC 结果文件已存在 {report}")
    previous_names = {view.rdb(i).name() for i in range(view.num_rdbs())}
    try:
        result = pya.Macro(str(directory / "run.drc")).run()
        if result:
            raise RuntimeError(f"KLayout DRC 退出代码 {result}")
        if report is not None and not report.is_file():
            raise FileNotFoundError(f"DRC 没有生成结果文件 {report}")
    except Exception as exc:
        try:
            index = _job_report(view, previous_names, report, title)
            if index is not None:
                view.remove_rdb(index)
            if report is not None:
                report.unlink(missing_ok=True)
        except (OSError, RuntimeError) as cleanup_error:
            raise RuntimeError(f"{exc}\n清除未完成的结果失败：{cleanup_error}") from exc
        raise

    index = _job_report(view, previous_names, report, title)
    if report is not None:
        if index is None:
            db = pya.ReportDatabase(report.stem)
            db.load(str(report))
            index = view.add_rdb(db)
    elif index is None:
        raise RuntimeError("DRC 未在当前版图中生成标记数据库。")
    view.show_rdb(index, cv.index())
    return report


def _status(directory, state, message=""):
    pending = directory / "status.new"
    pending.write_text(json.dumps({"state": state, "message": message}, ensure_ascii=False),
                       encoding="utf-8")
    pending.replace(directory / "status.json")


def _salt():
    return (Path(pya.Application.instance().application_data_path()) / "salt").resolve()


def _digest(label):
    return sha256(label.casefold().encode("utf-8")).hexdigest()[:20]


def refresh_suite(package_path):
    """Attach newly exported decks using the same item IDs as the Ruby SALT loader."""
    root = Path(package_path).resolve()
    if root.parent != _salt():
        raise ValueError("导出的 DRC 套件不在当前 KLayout 的 SALT 目录")
    grain = ElementTree.parse(root / "grain.xml").getroot()
    if (grain.tag != "salt-grain" or grain.findtext("name") != root.name or
            grain.findtext("doc") != "Ruby DRC suite exported by LayoutCheck"):
        raise ValueError("当前目录不是 LayoutCheck 导出的 DRC 套件")
    menu = pya.MainWindow.instance().menu()
    key = "drcv2_" + _digest(root.name)
    folder = "tools_menu." + key
    for path in sorted((root / "rules").glob("rule_*.lydrc")):
        item = folder + "." + path.stem
        if path.resolve().parent != root / "rules" or (item in _suite_entries and menu.is_valid(item)):
            continue
        deck = pya.Macro(str(path))
        if (path.stem != "rule_" + _digest(deck.description) or
                deck.dsl_interpreter != "drc-dsl-xml"):
            raise ValueError(f"套件中的规则条目格式无效 {path.name}")
        if not menu.is_menu(folder):
            menu.insert_menu("tools_menu.end", key, root.name)
        action = pya.Action()
        action.title = deck.description
        # Read the current published file on click. A package can be updated
        # on disk while this KLayout session and its Tools action stay open.
        action.on_triggered = lambda target=str(path): pya.Macro(target).run()
        anchor = folder + ".end"
        if menu.is_valid(item):
            # A suite loaded during startup may have captured a Ruby Macro.
            # Replace it in place on the first refresh of this session.
            items = menu.items(folder)
            pos = items.index(item) + 1
            if pos < len(items):
                anchor = items[pos]
            menu.delete_item(item)
        menu.insert_item(anchor, path.stem, action)
        _suite_entries.add(item)
        _actions.append(action)


def run_job(directory):
    global _running
    directory = Path(directory)
    job = {}
    _running = True
    try:
        _status(directory, "running")
        job = json.loads((directory / "job.json").read_text(encoding="utf-8"))
        tool = job.get("tool", "drc")
        select = _select_jdv if tool == "view" and job.get("readonly") else _select_gds
        view, cv = select(Path(job["gds"]).resolve())
        if tool == "view":
            _fit_example(view, cv)
            _status(directory, "done", "KLayout 已打开版图")
            return
        if tool in ("density", "area"):
            _analysis(tool)
            label = "密度热图" if tool == "density" else "面积占比"
            _status(directory, "done", f"已打开{label}窗口")
            return
        if tool != "drc":
            raise ValueError(f"未知的 LayoutCheck 工具 {tool}")
        report = _run_deck(directory, job, view, cv)
        message = str(report) if report else "DRC 完成，结果已在 Marker Database Browser 中打开。"
        pya.MainWindow.instance().message(f"DRC 完成 · {report.name}" if report else message, 6000)
        _status(directory, "done", message)
    except Exception as exc:
        error_trace = traceback.format_exc()
        if "log" in job:
            try:
                with Path(job["log"]).open("a", encoding="utf-8") as stream:
                    stream.write("\n" + error_trace + "\n")
            except OSError:
                pass
        _status(directory, "error", str(exc))
        pya.MainWindow.instance().message(f"LayoutCheck 运行失败 · {exc}", 10000)
    finally:
        _running = False


def _poll():
    global _heartbeat_at
    if _running:
        return
    now = time.monotonic()
    if now - _heartbeat_at >= 2:
        (_session / "heartbeat").touch()
        _heartbeat_at = now
        _refresh_jdv_pins()
    for notification in _session.glob("*.suite"):
        try:
            refresh_suite(json.loads(notification.read_text(encoding="utf-8"))["package"])
        except (OSError, ValueError, KeyError, RuntimeError, ElementTree.ParseError) as exc:
            pya.MainWindow.instance().message(f"DRC 套件菜单刷新失败 · {exc}", 10000)
        finally:
            notification.unlink(missing_ok=True)
        break
    for request in sorted(_session.glob("*.request")):
        claimed = request.with_suffix(".processing")
        try:
            request.rename(claimed)
            directory = Path(json.loads(claimed.read_text(encoding="utf-8"))["job"])
            run_job(directory)
        except (OSError, ValueError, KeyError) as exc:
            pya.MainWindow.instance().message(f"DRC 请求读取失败 · {exc}", 10000)
        finally:
            claimed.unlink(missing_ok=True)
        break


def _end_session():
    try:
        (_session / "heartbeat").unlink(missing_ok=True)
        (_session / "salt.txt").unlink(missing_ok=True)
        (_session / "jdv-export-view").unlink(missing_ok=True)
        _session.rmdir()
    except OSError:
        pass


def register(editor=None):
    global _session, _timer, _editor
    if _session is not None:
        return
    if editor:
        _editor = Path(editor)
    _session = Path(tempfile.gettempdir()) / "layoutcheck" / "sessions" / uuid.uuid4().hex
    _session.mkdir(parents=True)
    (_session / "salt.txt").write_text(str(_salt()), encoding="utf-8")
    (_session / "jdv-export-view").touch()
    (_session / "heartbeat").write_text(str(os.getpid()), encoding="ascii")
    atexit.register(_end_session)
    try:
        from PyQt5.QtCore import QTimer
    except ImportError:
        # A host used only by the external EXE can run without PyQt5.
        _timer = pya.QTimer()
        _timer.timeout = _poll
    else:
        # A pya timeout can enter Python without the GIL while a PyQt dialog
        # is dispatching events. Use the same Qt binding as the workbench.
        _timer = QTimer()
        _timer.timeout.connect(_poll)
    _timer.start(500)
    menu = pya.MainWindow.instance().menu()
    action = pya.Action()
    action.title = "LayoutCheck"
    action.icon_text = "LayoutCheck"
    action.tool_tip = "LayoutCheck · DRC、密度热图、面积占比与 JDV"
    action.icon = str(Path(__file__).with_name("icon.svg"))
    action.on_triggered = _open_editor
    # The FabScope entry, when installed, is the visual anchor for our launcher.
    anchor = "@toolbar.fabscope" if menu.is_valid("@toolbar.fabscope") else "@toolbar.end"
    menu.insert_item(anchor, "layoutcheck", action)
    _actions.append(action)
