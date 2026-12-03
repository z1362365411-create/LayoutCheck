"""KLayout -b worker. Read, assemble and verify a JDV away from the UI process."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback


def staging_path(directory, jobdeck):
    return jobdeck.parent / (".layoutcheck-" + directory.name + ".partial.oas")


def _publish_export(temporary, output):
    """Replace the previous result only after the new stream is complete."""
    return temporary.replace(output)


def run(directory):
    directory = Path(directory).resolve()
    status = {"state": "running", "message": "正在检查 JDV 目录…",
              "log": str(directory / "conversion.log")}

    def update(**changes):
        status.update(changes)
        pending = directory / "status.tmp"
        pending.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
        pending.replace(directory / "status.json")

    def progress(message):
        print(message, flush=True)
        update(message=str(message))

    try:
        update()
        request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        source = Path(request["source"]).expanduser().resolve()
        if source.is_dir():
            decks = sorted((p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".jb"),
                           key=lambda p: p.name.casefold())
        elif source.is_file() and source.suffix.lower() == ".jb":
            decks = [source]
        else:
            raise ValueError("输入应为 JDV 目录或 .JB 文件")
        if not decks:
            raise ValueError("所选目录中没有 .JB 文件")
        if request.get("jobdeck"):
            selected = Path(request["jobdeck"]).resolve()
            if selected not in decks:
                raise ValueError("所选 .JB 不属于当前 JDV 目录")
        elif len(decks) > 1:
            update(state="choose_job", message="目录包含多个 JB，请选择要拼接的文件。",
                   jobdecks=[str(p) for p in decks])
            return
        else:
            selected = decks[0]
        spec = importlib.util.spec_from_file_location("_layoutcheck_jdv_engine",
                                                      Path(__file__).with_name("engine.py"))
        engine = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = engine
        spec.loader.exec_module(engine)
        inspection = engine.inspect_input(selected)
        output_name = selected.stem + "_check.oas"
        # The progress file is rewritten frequently. Keep the expanded ROWS
        # and internal reference map in the converter and its final report.
        summary = {key: inspection[key] for key in
                   ("jobdeck", "patterns", "placements", "total_bytes", "available_levels",
                    "excluded_levels", "level_titles", "warnings")}
        update(jobdeck=str(selected), inspection=summary,
               message="正在读取图形文件并拼接完整 mask…")
        output = directory / output_name
        report = output.with_suffix(".report.json")
        export = {}
        if request.get("export_to_jobdeck"):
            output = selected.parent / output_name
            # Detect a read-only delivery folder before loading large patterns.
            try:
                with tempfile.TemporaryFile(dir=selected.parent):
                    pass
            except OSError as exc:
                raise OSError(f"无法写入 JB 所在文件夹，请检查目录权限和可用空间：{selected.parent}") from exc
            temporary = staging_path(directory, selected)
            if os.path.lexists(temporary):
                raise FileExistsError(f"本次拼接的临时文件已存在：{temporary}")
            update(staging_export=True)
            export = {"temporary_path": temporary, "publish": _publish_export}
        result = engine.convert(selected, output, progress=progress, inspection=inspection,
                                report_path=report, **export)
        update(state="done", message="拼接并保存完成。",
               output=result["output"], report=str(report))
    except Exception as exc:
        traceback.print_exc()
        update(state="error", message=str(exc))


if "jdv_job" in globals():
    run(globals()["jdv_job"])
