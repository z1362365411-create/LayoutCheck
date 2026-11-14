"""Find the shipped examples and create stable, writable GDS copies for KLayout."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile


def open_example_files(tool):
    if tool not in ("drc", "density", "area"):
        raise ValueError(f"未知的示例类型：{tool}")
    resources = Path(__file__).resolve().parent / "examples"
    manifest = json.loads((resources / f"{tool}.json").read_text(encoding="utf-8-sig"))
    data = (resources / f"{tool}.gds").read_bytes()
    # PyInstaller extracts resources into a short-lived directory. A GDS and
    # any reports written next to it must remain available after the EXE exits.
    directory = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LayoutCheck" / "Examples" / sha256(data).hexdigest()[:12]
    directory.mkdir(parents=True, exist_ok=True)
    for n in range(1000):
        target = directory / (f"{tool}.gds" if not n else f"{tool}-{n}.gds")
        if target.exists():
            if target.read_bytes() == data:
                return target, manifest
            continue  # Leave an edited example intact.
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
            temp = Path(f.name)
        try:
            temp.write_bytes(data)
            if os.name == "nt":
                temp.rename(target)  # Fails rather than replacing an existing file.
            else:
                os.link(temp, target)
        except FileExistsError:
            if target.read_bytes() != data:
                continue
        finally:
            temp.unlink(missing_ok=True)
        return target, manifest
    raise OSError(f"示例目录已满，请整理后重试：{directory}")
