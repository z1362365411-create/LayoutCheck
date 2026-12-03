"""Run JDV conversion in an owned KLayout batch process, separate from the GUI."""
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4
from . import cache
from .worker import staging_path

if "." in __package__:
    from .. import drc_workflow as workflow
else:
    import drc_workflow as workflow


class ConversionJob:
    def __init__(self, directory, process, manage_cache=False, export_to_jobdeck=False):
        self.directory = directory
        self.process = process
        self._cancel_at = None
        self._finished = None
        self._cleanup_errors = []
        self._manage_cache = manage_cache
        self._export_to_jobdeck = export_to_jobdeck
        self._status = {"state": "running", "message": "正在检查 JDV 目录…",
                        "log": str(directory / "conversion.log")}

    def cancel(self):
        """Request cancellation without waiting in the GUI event loop."""
        if self._cancel_at is not None or self.poll()["state"] != "running":
            return
        self._cancel_at = time.monotonic()
        try:
            self.process.terminate()
        except ProcessLookupError:
            pass

    def _remove_partial_output(self):
        paths = list(self.directory.glob("*.partial.*"))
        if self._export_to_jobdeck and self._status.get("staging_export"):
            try:
                paths.append(staging_path(self.directory, self._selected_jobdeck()))
            except (OSError, ValueError, KeyError) as exc:
                self._cleanup_errors.append(f"无法确认待清理的临时文件：{exc}")
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                self._cleanup_errors.append(f"未能清理 {path.name}：{exc}")

    def _selected_jobdeck(self):
        request = json.loads((self.directory / "request.json").read_text(encoding="utf-8"))
        source = Path(request["source"]).resolve()
        selected = Path(self._status["jobdeck"]).resolve()
        chosen = request.get("jobdeck")
        matches_source = (selected.parent == source if source.is_dir() else selected == source)
        if (not matches_source or selected.suffix.lower() != ".jb" or
                (chosen and Path(chosen).resolve() != selected)):
            raise ValueError("拼接结果与本次选择的 JB 不匹配")
        return selected

    def _verify_result(self):
        output = Path(self._status["output"]).resolve()
        report = Path(self._status["report"]).resolve()
        if report.parent != self.directory:
            raise ValueError("拼接报告不属于本次任务")
        if self._export_to_jobdeck:
            selected = self._selected_jobdeck()
            prefix = selected.stem + "_check"
            if (output.parent != selected.parent or
                    output.name != prefix + ".oas" or
                    report.name != prefix + ".report.json"):
                raise ValueError("输出文件不属于本次选择的 JB")
        elif output.parent != self.directory:
            raise ValueError("输出文件不属于本次拼接任务")
        size = output.stat().st_size
        data = json.loads(report.read_text(encoding="utf-8"))
        validation = data["validation"]
        if not output.is_file() or not size:
            raise ValueError("输出文件不完整")
        if self._export_to_jobdeck and (Path(data["output"]).resolve() != output or data["output_bytes"] != size):
            raise ValueError("拼接报告与输出文件不匹配")
        if data["status"] != "success" or not validation.get("passed", validation.get("round_trip_passed")):
            raise ValueError("拼接结果未通过验证")

    def _failure(self, message):
        try:
            with (self.directory / "conversion.log").open("rb") as stream:
                stream.seek(0, 2)
                stream.seek(max(0, stream.tell() - 6000))
                detail = stream.read().decode("utf-8", errors="replace").strip()
        except OSError:
            detail = ""
        detail = "\n".join([detail, *self._cleanup_errors]).strip()
        return dict(self._status, state="error", message=message, details=detail)

    def poll(self):
        """Return the current state. Success requires both publication and exit 0."""
        if self._finished is not None:
            return self._finished.copy()
        try:
            self._status.update(json.loads((self.directory / "status.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        code = self.process.poll()
        if self._cancel_at is not None:
            if code is None:
                if time.monotonic() - self._cancel_at >= 3:
                    self.process.kill()
                return dict(self._status, state="cancelling", message="正在停止拼接…")
            self._remove_partial_output()
            self._finished = dict(self._status, state="cancelled", message="已取消拼接",
                                  details="\n".join(self._cleanup_errors))
        elif code is None:
            # A worker may publish done before KLayout has finished exiting.
            return dict(self._status, state="running")
        elif code != 0 or self._status["state"] not in ("done", "choose_job"):
            self._remove_partial_output()
            message = self._status.get("message") if self._status["state"] == "error" else None
            self._finished = self._failure(message or f"KLayout 转换进程退出，代码 {code}。")
        else:
            try:
                if self._status["state"] == "done":
                    self._verify_result()
                self._finished = self._status.copy()
            except (OSError, ValueError, KeyError) as exc:
                self._finished = self._failure(f"无法确认拼接结果：{exc}")
        if self._manage_cache:
            cache.unpin(self.directory, owner="worker", pid=self.process.pid)
            try:
                pending = self.directory / "status.tmp"
                pending.write_text(json.dumps(self._finished, ensure_ascii=False), encoding="utf-8")
                pending.replace(self.directory / "status.json")
            except OSError:
                pass
            cache.cleanup(protected=(self.directory,))
        return self._finished.copy()


def start(source, jobdeck=None):
    """Start one conversion or enumerate a directory containing multiple decks."""
    source = str(source).strip().strip('"')
    if not source:
        raise ValueError("请选择 JDV 目录或 .JB 文件")
    cache_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "LayoutCheck" / "JDV"
    directory = (cache_root / uuid4().hex).resolve()
    directory.mkdir(parents=True)
    request = {"cache_schema": 1, "export_to_jobdeck": True,
               "source": str(Path(source).expanduser().absolute()),
               "jobdeck": str(Path(jobdeck).expanduser().absolute()) if jobdeck else None}
    (directory / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    worker = Path(__file__).with_name("worker.py")
    command = ["-b", "-nc", "-r", str(worker), "-rd", "jdv_job=" + str(directory)]
    options = {"cwd": str(directory), "stderr": subprocess.STDOUT}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    process = None
    try:
        if not cache.pin(directory):
            raise OSError("暂时无法保护本次缓存，请稍后重试。")
        cache.cleanup(protected=(directory,))
        with (directory / "conversion.log").open("wb") as stream:
            process = workflow._launch(workflow._klayout_executable(), command, stdout=stream, **options)
        # Preserve process ownership even if creating the worker pin fails.
        request["worker_pid"] = process.pid
        pending = directory / "request.tmp"
        pending.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        pending.replace(directory / "request.json")
        if not cache.pin(directory, owner="worker", pid=process.pid):
            raise OSError("暂时无法保护转换进程的缓存，请稍后重试。")
    except Exception as exc:
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=1)
            except OSError:
                pass
            except subprocess.TimeoutExpired:
                # Keep the UI pin if shutdown has not yet completed.
                raise
        try:
            (directory / "status.json").write_text(
                json.dumps({"state": "error", "message": str(exc)}), encoding="utf-8")
        except OSError:
            pass
        cache.unpin(directory)
        cache.cleanup()
        raise
    return ConversionJob(directory, process, manage_cache=True, export_to_jobdeck=True)
