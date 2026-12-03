# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from importlib.util import find_spec

root = Path(SPECPATH)
plugins = Path(find_spec('klayout').origin).parent / 'db_plugins'
analysis = Analysis(
    [str(root / 'launcher.py')],
    pathex=[str(root)],
    binaries=[(str(plugin), 'klayout/db_plugins') for plugin in plugins.glob('*.dll')],
    excludes=['PyQt6', 'PySide6', 'PySide2', 'pya'],
    hooksconfig={'matplotlib': {'backends': ['Agg']}},
    datas=[(str(root / filename), '.') for filename in ('host.py', 'bootstrap.py', 'icon.svg')] +
          [(str(path), 'examples') for path in (root / 'examples').iterdir()
           if path.suffix in ('.json', '.gds')] +
          [(str(path), 'density') for path in (root / 'density').glob('*.py')] +
          [(str(path), 'jdv') for path in (root / 'jdv').glob('*.py')],
)
# Qt calls Windows' ICU API. A Poppler ICU from the build machine's PATH
# has version-suffixed symbols and cannot substitute for Windows' icuuc.dll.
analysis.binaries = [item for item in analysis.binaries
                     if Path(item[0]).name.casefold() not in {'icuuc.dll', 'icudt78.dll'}]
archive = PYZ(analysis.pure)
exe = EXE(
    archive, analysis.scripts, analysis.binaries, analysis.datas, [],
    name='LayoutCheck', console=False, upx=False,
)
