"""Best-effort cleanup of owned JDV jobs, with process-specific usage pins."""
import atexit
import ctypes
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4


_JOB_NAME = re.compile(r"[0-9a-f]{32}")
_OWNER = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_PIN_NAME = re.compile(r"\.pin-([a-z][a-z0-9_-]{0,31})-([1-9][0-9]*)\.json")
_OWN_PINS = set()
_EXIT_REGISTERED = False
_TERMINAL = {"done", "error", "cancelled", "choose_job"}


def _root():
    return (Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache")
            / "LayoutCheck" / "JDV").absolute()


def _is_reparse(path):
    info = path.lstat()
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & 0x400))


@contextmanager
def _root_lock(root):
    if not root.is_absolute() or any(_is_reparse(p) for p in (root, *root.parents)):
        raise ValueError("Invalid cache root")
    lock = root / ".cleanup.lock"
    if lock.exists() and (_is_reparse(lock) or not lock.is_file()):
        raise ValueError("Invalid cache lock")
    with lock.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _directory(path, root):
    path, root = Path(path), Path(root)
    if not path.is_absolute() or not root.is_absolute():
        return None
    if not _JOB_NAME.fullmatch(path.name):
        return None
    for parent in (path, *path.parents, root, *root.parents):
        if _is_reparse(parent):
            return None
    resolved_root, resolved = root.resolve(), path.resolve()
    if resolved.parent != resolved_root or not resolved.is_dir():
        return None
    return resolved


def is_job_directory(path):
    """Identify cache paths that need a live-view pin."""
    try:
        return _directory(path, _root()) is not None
    except OSError:
        return False


def _json(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _request(directory):
    path = directory / "request.json"
    if _is_reparse(path) or not path.is_file():
        raise ValueError("Unrecognized cache request")
    request = _json(path)
    if not isinstance(request.get("source"), str) or not request["source"]:
        raise ValueError("Unrecognized cache source")
    if request.get("jobdeck") is not None and not isinstance(request["jobdeck"], str):
        raise ValueError("Unrecognized selected jobdeck")
    schema = request.get("cache_schema")
    if schema is not None and (type(schema) is not int or schema != 1):
        raise ValueError("Unrecognized cache schema")
    if schema is None:
        status = directory / "status.json"
        if _is_reparse(status) or not isinstance(_json(status).get("state"), str):
            raise ValueError("Unrecognized legacy cache")
    return request


def _pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            # Invalid PID is definitive. Access denied and other failures retain
            # the pin rather than risking deletion of an active process's data.
            return ctypes.get_last_error() != 87
        try:
            result = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(result)):
                return True
            return result.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def pin(directory, owner="ui", pid=None):
    """Keep a cache while this owner/process uses it. Return False on failure."""
    global _EXIT_REGISTERED
    pending = None
    try:
        pid = os.getpid() if pid is None else pid
        if not _OWNER.fullmatch(owner) or type(pid) is not int or pid <= 0:
            return False
        root = _root()
        with _root_lock(root):
            directory = _directory(directory, root)
            if directory is None:
                return False
            _request(directory)
            marker = directory / f".pin-{owner}-{pid}.json"
            if marker.exists() and (_is_reparse(marker) or not marker.is_file()):
                return False
            pending = directory / f".pin-{owner}-{pid}.{uuid4().hex}.tmp"
            pending.write_text(json.dumps({"owner": owner, "pid": pid}), encoding="utf-8")
            pending.replace(marker)
        if pid == os.getpid():
            _OWN_PINS.add((str(directory), owner, pid, str(root.resolve())))
            if not _EXIT_REGISTERED:
                atexit.register(_release_owned)
                _EXIT_REGISTERED = True
        return True
    except Exception:
        return False
    finally:
        if pending is not None:
            try:
                pending.unlink(missing_ok=True)
            except OSError:
                pass


def _unpin(directory, owner, pid, root):
    directory = _directory(directory, root)
    if directory is None or not _OWNER.fullmatch(owner):
        return
    marker = directory / f".pin-{owner}-{pid}.json"
    if marker.exists() and not _is_reparse(marker) and marker.is_file():
        data = _json(marker)
        if data.get("owner") == owner and data.get("pid") == pid:
            marker.unlink()
    _OWN_PINS.discard((str(directory), owner, pid, str(root.resolve())))


def unpin(directory, owner="ui", pid=None):
    """Release only the named owner's pin, leaving other owners intact."""
    try:
        root = _root()
        with _root_lock(root):
            _unpin(directory, owner, os.getpid() if pid is None else pid, root)
    except Exception:
        pass


def _candidate_files(directory, request, status):
    worker_pid = request.get("worker_pid")
    if worker_pid is not None and (type(worker_pid) is not int or _pid_alive(worker_pid)):
        return None
    selected = status.get("jobdeck") or request.get("jobdeck") or request["source"]
    output_name = Path(selected).stem + "_check.oas" if Path(selected).suffix.lower() == ".jb" else None
    known = {"request.json", "request.tmp", "status.json", "status.tmp", "conversion.log"}
    if output_name:
        known.update((output_name, str(Path(output_name).with_suffix(".report.json"))))
    files = list(directory.iterdir())
    for path in files:
        if _is_reparse(path) or not path.is_file():
            return None
        match = _PIN_NAME.fullmatch(path.name)
        if match:
            data = _json(path)
            owner, pid = match[1], int(match[2])
            if data.get("owner") != owner or data.get("pid") != pid or _pid_alive(pid):
                return None
        elif path.name not in known:
            if not output_name or not re.fullmatch(
                    re.escape(Path(output_name).stem) + r"\.[0-9a-f]{32}\.partial\.oas", path.name):
                return None
    return files


def _cleanup_locked(root, protected=()):
    removed = []
    try:
        protected = {Path(p).resolve() for p in protected}
        children = list(root.iterdir())
    except Exception:
        return removed
    for child in children:
        try:
            directory = _directory(child, root)
            if directory is None or directory in protected:
                continue
            request = _request(directory)
            status_path = directory / "status.json"
            status = _json(status_path) if status_path.is_file() else {}
            files = _candidate_files(directory, request, status)
            if files is None:
                continue
            state = status.get("state")
            age = time.time() - max([directory.stat().st_mtime, *(p.stat().st_mtime for p in files)])
            if request.get("cache_schema") == 1:
                if state not in _TERMINAL and not (state in (None, "running", "cancelling") and age > 86400):
                    continue
            elif state not in _TERMINAL or (state == "done" and age <= 7 * 86400):
                continue
            # Recheck the complete flat directory immediately before deletion.
            # Any new marker, subdirectory, or unknown file makes this a no-op.
            if set(directory.iterdir()) != set(files) or _candidate_files(directory, request, status) is None:
                continue
            # Keep the identifying request until the rest has been removed,
            # allowing a later cleanup to retry a temporarily locked file.
            for path in sorted(files, key=lambda p: p.name == "request.json"):
                if _directory(directory, root) is None or path.parent != directory or _is_reparse(path):
                    break
                path.unlink()
            else:
                directory.rmdir()
                removed.append(directory)
        except Exception:
            continue
    return removed


def _cleanup_at_root(root, protected=()):
    try:
        with _root_lock(root):
            return _cleanup_locked(root, protected)
    except Exception:
        return []


def cleanup(protected=()):
    """Remove unpinned finished JDV jobs only. Filesystem failures are skipped."""
    try:
        return _cleanup_at_root(_root(), protected)
    except Exception:
        return []


def _release_owned():
    # Each pin remembers its actual root. Tests or embedding applications may
    # change LOCALAPPDATA before exit; never scan a newly selected environment.
    roots = set()
    for directory, owner, pid, root in tuple(_OWN_PINS):
        if pid != os.getpid():
            continue
        roots.add(Path(root))
        try:
            with _root_lock(Path(root)):
                _unpin(directory, owner, pid, Path(root))
        except Exception:
            pass
    for root in roots:
        _cleanup_at_root(root)
