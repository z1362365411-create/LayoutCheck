"""Run and export the same Ruby DRC deck from the desktop rule editor."""
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
from pathlib import PureWindowsPath
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4
from xml.etree import ElementTree as ET

if __package__:
    from .rules import LYDrcGenerator
else:
    from rules import LYDrcGenerator


def default_salt():
    home = os.environ.get("KLAYOUT_HOME")
    return (Path(home) if home else Path.home() / "KLayout") / "salt"


def _ruby(value):
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _deck(body, title, report=None, log=None):
    if report is None:
        inputs = '''
if defined?($input) && !$input.to_s.empty?
  layout_path = File.expand_path($input)
  source(layout_path)
else
  cv = RBA::CellView::active
  layout_path = cv && cv.filename
  raise "Open a saved GDS or specify -rd input=..." if layout_path.to_s.empty?
end
stem = File.basename(layout_path, File.extname(layout_path))
stamp = Time.now.strftime("%Y%m%d_%H%M%S_%6N")
base = File.join(File.dirname(layout_path), "#{stem}_drc_#{stamp}_#{Process.pid}")
report_path = base + ".lyrdb"
log_path = base + ".log"
'''
    else:
        inputs = f"report_path = {_ruby(report.as_posix())}\nlog_path = {_ruby(log.as_posix())}\n"
    return ("# encoding: UTF-8\n" + inputs.lstrip() + "\n"
            + "log_file(log_path)\nverbose(true)\n"
            + f"report({_ruby(title)}, report_path)\n"
            + 'log("Report: #{report_path}")\n\n' + body.rstrip() + "\n")


def _xml(root_tag, fields):
    root = ET.Element(root_tag)
    for key, value in fields.items():
        ET.SubElement(root, key).text = value
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def _macro(title, script, menu=None):
    fields = {"description": title, "category": "drc", "autorun": "false",
              "show-in-menu": "true" if menu else "false",
              "interpreter": "dsl", "dsl-interpreter-name": "drc-dsl-xml"}
    if menu:
        fields["menu-path"] = f"tools_menu.{menu}.end"
    return _xml("klayout-macro", dict(fields, text=script))


def _write_atomic(path, data):
    tmp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def export_script(rules, path):
    path = Path(path)
    deck = _deck(LYDrcGenerator.generate(rules), path.stem)
    if path.suffix.lower() not in {".drc", ".lydrc"}:
        raise ValueError("请选择 .drc 或 .lydrc 文件。")
    _write_atomic(path, _macro(path.stem, deck) if path.suffix.lower() == ".lydrc" else deck.encode("utf-8"))
    return path


def _digest(name):
    return sha256(name.casefold().encode("utf-8")).hexdigest()[:20]


def _valid_name(value):
    return (isinstance(value, str) and bool(value.strip()) and
            all(ord(char) >= 32 for char in value))


def export_suite(rules, salt, package, title):
    if (not _valid_name(package) or package != package.strip() or package.endswith(".")
            or package.startswith(".") or any(c in package for c in '<>:"/\\|?*')
            or PureWindowsPath(package).is_reserved()):
        raise ValueError("套件名必须是有效的 Windows 文件夹名称。")
    if not _valid_name(title):
        raise ValueError("请输入菜单项名称。")
    deck = _deck(LYDrcGenerator.generate(rules), title)
    root = Path(salt) / package
    menu = "drcv2_" + _digest(package)
    filename = "rule_" + _digest(title) + ".lydrc"
    entry_data = _macro(title, deck)
    manifest = _xml("salt-grain", {"name": package, "title": package, "version": "1.0",
                                   "doc": "Ruby DRC suite exported by LayoutCheck"})
    root.parent.mkdir(parents=True, exist_ok=True)
    if not root.exists():
        stage = Path(tempfile.mkdtemp(prefix=".drc-suite-", dir=root.parent))
        try:
            macros = stage / "macros"
            macros.mkdir()
            decks = stage / "rules"
            decks.mkdir()
            (stage / "grain.xml").write_bytes(manifest)
            init = ("menu = RBA::Application.instance.main_window.menu\n"
                    f"unless menu.is_menu('tools_menu.{menu}')\n"
                    f"  menu.insert_menu('tools_menu.end', '{menu}', {_ruby(package)})\nend\n"
                    f"$layoutcheck_{menu}_actions ||= []\n"
                    "rules_dir = File.expand_path('../rules', File.dirname(__FILE__))\n"
                    "Dir.children(rules_dir).select { |name| name.end_with?('.lydrc') }.sort.each do |name|\n"
                    "  file = File.join(rules_dir, name)\n"
                    f"  next if menu.is_valid('tools_menu.{menu}.' + File.basename(file, '.lydrc'))\n"
                    "  deck = RBA::Macro.new(file)\n"
                    "  action = RBA::Action.new\n"
                    "  action.title = deck.description\n"
                    "  action.on_triggered { RBA::Macro.new(file).run }\n"
                    f"  $layoutcheck_{menu}_actions << action\n"
                    f"  menu.insert_item('tools_menu.{menu}.end', File.basename(file, '.lydrc'), action)\nend\n")
            (macros / "init_menu.lym").write_bytes(_xml("klayout-macro", {
                "description": package, "autorun": "true", "show-in-menu": "false",
                "interpreter": "ruby", "text": init}))
            (decks / filename).write_bytes(entry_data)
            stage.rename(root)
            _notify_suite(root)
            return root
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    if not (root / "grain.xml").is_file() or (root / "grain.xml").read_bytes() != manifest:
        raise FileExistsError(f"该目录已有其他套件，请换一个套件名。\n{root}")
    entry = root / "rules" / filename
    # Windows rename never overwrites an existing file. Publish the completed macro.
    tmp = entry.with_name(f".{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(entry_data)
        try:
            if os.name == "nt":
                tmp.rename(entry)
            else:
                os.link(tmp, entry)
        except FileExistsError:
            raise FileExistsError(f"套件中已有菜单项「{title}」，请使用其他菜单项名称。") from None
    finally:
        tmp.unlink(missing_ok=True)
    _notify_suite(root)
    return root


def _notify_suite(root):
    root = root.resolve()
    sessions = Path(tempfile.gettempdir()) / "layoutcheck" / "sessions"
    for session in sessions.glob("*"):
        try:
            if _fresh(session) and Path((session / "salt.txt").read_text(encoding="utf-8")).resolve() == root.parent:
                _write_atomic(session / (uuid4().hex + ".suite"),
                              json.dumps({"package": str(root)}).encode("utf-8"))
        except OSError:
            continue  # The package is installed even if a host is shutting down.


def _klayout_executable():
    configured = os.environ.get("KLAYOUT_EXE")
    if configured and Path(configured).is_file():
        return Path(configured)
    for name in ("klayout_app.exe", "klayout.exe", "klayout"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA", "APPDATA"):
        if base in os.environ:
            for sub in ("KLayout", "Programs/KLayout"):
                candidate = Path(os.environ[base]) / sub / "klayout_app.exe"
                if candidate.is_file():
                    return candidate
    raise FileNotFoundError("找不到 KLayout，请安装 KLayout，或在 KLAYOUT_EXE 环境变量中指定可执行文件路径。")


def _fresh(session):
    try:
        return time.time() - (session / "heartbeat").stat().st_mtime < 10
    except OSError:
        return False


def _launch(executable, args, **popen_options):
    env = os.environ.copy()
    for var in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH",
                "PYTHONHOME", "PYTHONPATH"):
        env.pop(var, None)
    if os.name == "nt" and getattr(sys, "frozen", False):
        # Let the child resolve its own Qt DLLs instead of the editor's bundled Qt.
        import ctypes
        bundle = Path(sys._MEIPASS)
        env["PATH"] = os.pathsep.join(part for part in env.get("PATH", "").split(os.pathsep)
                                      if part and not Path(part).is_relative_to(bundle))
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            return subprocess.Popen([str(executable), *args], env=env, **popen_options)
        finally:
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
    return subprocess.Popen([str(executable), *args], env=env, **popen_options)


def _watch(job, process, session):
    # Before the host picks up the job, detect a closed host or failed startup.
    deadline = time.monotonic() + 120
    status = job / "status.json"
    while not status.exists():
        if ((process and process.poll() is not None) or (session and not _fresh(session))
                or time.monotonic() > deadline):
            # A timed-out bridge request must never be picked up on a later run.
            if session:
                request = session / (job.name + ".request")
                try:
                    request.unlink()
                except FileNotFoundError:
                    return
            if not status.exists():
                _write_atomic(status, json.dumps({"state": "error", "message":
                              "KLayout 未接收任务。请检查 KLayout 启动窗口后重新运行。"}).encode())
            return
        time.sleep(1)


def run_drc(rules, gds, bridge=None, *, save_results=True):
    return _submit("drc", gds, bridge, LYDrcGenerator.generate(rules), save_results)


def open_analysis(tool, gds, bridge=None):
    if tool not in ("density", "area"):
        raise ValueError("未知的版图分析工具。")
    return _submit(tool, gds, bridge)


def show_layout(gds, bridge=None, *, readonly=False):
    return _submit("view", gds, bridge, readonly=readonly)


def _submit(tool, gds, bridge, body=None, save_results=True, *, readonly=False):
    gds = Path(gds).resolve()
    if not gds.is_file():
        raise FileNotFoundError(f"GDS 文件不存在：{gds}")
    shared = Path(tempfile.gettempdir()) / "layoutcheck"
    sessions = shared / "sessions"
    if bridge:
        session = Path(bridge)
        if not _fresh(session):
            raise RuntimeError("启动编辑器的 KLayout 会话已关闭或正忙，请稍后重试或重新打开编辑器。")
        if readonly and not (session / "jdv-export-view").is_file():
            raise RuntimeError("请重启 KLayout，以便从新版 LayoutCheck 打开已导出的 JDV 结果。")
    else:
        session = next((s for s in sessions.glob("*")
                        if _fresh(s) and (not readonly or (s / "jdv-export-view").is_file())), None)
    executable = None if session else _klayout_executable()
    job = shared / "jobs" / uuid4().hex
    job.mkdir(parents=True)
    try:
        payload = {"tool": tool, "gds": str(gds)}
        if readonly:
            payload["readonly"] = True
        if body is not None:
            title = "DRC · " + gds.name
            payload["save_results"] = save_results
            if save_results:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                stem = f"{gds.stem}_drc_{stamp}_{job.name[:8]}"
                report = gds.with_name(stem + ".lyrdb")
                log = gds.with_name(stem + ".log")
                script = _deck(body, title, report, log)
                payload.update(report=str(report), log=str(log))
            else:
                # With no filename, KLayout's report channel belongs to the view.
                script = f"# encoding: UTF-8\nreport({_ruby(title)})\n\n{body.rstrip()}\n"
            (job / "run.drc").write_text(script, encoding="utf-8")
        (job / "job.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        process = None
        if session:
            _write_atomic(session / (job.name + ".request"), json.dumps({"job": str(job)}).encode())
        else:
            assets = Path(__file__).resolve().parent
            for name in ("bootstrap.py", "host.py", "icon.svg"):
                shutil.copyfile(assets / name, job / name)
            shutil.copytree(assets / "density", job / "density", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(assets / "jdv", job / "jdv", ignore=shutil.ignore_patterns("__pycache__"))
            args = ["-rd", "drc_v2_job=" + str(job)]
            if getattr(sys, "frozen", False):
                args += ["-rd", "drc_v2_editor=" + sys.executable]
            process = _launch(executable, [*args, "-rr", str(job / "bootstrap.py")])
        threading.Thread(target=_watch, args=(job, process, session), daemon=True).start()
    except Exception:
        shutil.rmtree(job)
        raise
    return job
