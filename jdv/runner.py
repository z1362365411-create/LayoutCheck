"""Run JDV conversion in an owned KLayout batch process, separate from the GUI."""
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

if "." in __package__:
    from .. import drc_workflow as workflow
else:
    import drc_workflow as workflow


class ConversionJob:
    def __init__(self, directory, process):
        self.directory = directory
        self.process = process
        self._cancel_at = None
        self._finished = None
        self._cleanup_errors = []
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
        for path in self.directory.glob("*.partial.*"):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                self._cleanup_errors.append(f"未能清理 {path.name}：{exc}")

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
                    output = Path(self._status["output"])
                    report = Path(self._status["report"])
                    if (output.resolve().parent != self.directory or
                            report.resolve().parent != self.directory or not output.stat().st_size):
                        raise ValueError("输出文件不完整或不属于本次拼接任务")
                    data = json.loads(report.read_text(encoding="utf-8"))
                    if data["status"] != "success" or not data["validation"]["round_trip_passed"]:
                        raise ValueError("拼接结果未通过回读验证")
                self._finished = self._status.copy()
            except (OSError, ValueError, KeyError) as exc:
                self._finished = self._failure(f"无法确认拼接结果：{exc}")
        return self._finished.copy()


def start(source, jobdeck=None):
    """Start one conversion or enumerate a directory containing multiple decks."""
    source = str(source).strip().strip('"')
    if not source:
        raise ValueError("请选择 JDV 目录或 .JB 文件")
    cache = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "LayoutCheck" / "JDV"
    directory = (cache / uuid4().hex).resolve()
    directory.mkdir(parents=True)
    request = {"source": str(Path(source).expanduser().absolute()),
               "jobdeck": str(Path(jobdeck).expanduser().absolute()) if jobdeck else None}
    (directory / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    worker = Path(__file__).with_name("worker.py")
    command = ["-b", "-nc", "-r", str(worker), "-rd", "jdv_job=" + str(directory)]
    options = {"cwd": str(directory), "stderr": subprocess.STDOUT}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    with (directory / "conversion.log").open("wb") as stream:
        process = workflow._launch(workflow._klayout_executable(), command, stdout=stream, **options)
    return ConversionJob(directory, process)
