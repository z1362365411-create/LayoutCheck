"""Loaded either by the SALT macro or directly by klayout -rr on EXE startup."""
import importlib.util
from pathlib import Path
import sys


def load_host():
    key = "_qoretek_layoutcheck_host"
    if key not in sys.modules:
        directory = Path(__file__).resolve().parent
        spec = importlib.util.spec_from_file_location(
            key, directory / "host.py", submodule_search_locations=[str(directory)])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[key] = module
    return sys.modules[key]


host = load_host()
host.register(globals().get("drc_v2_editor"))
if globals().get("drc_v2_job"):
    host.run_job(Path(drc_v2_job))
