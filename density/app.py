"""Open the integrated density or area panel on KLayout's active cellview."""
from pathlib import Path

_dialogs = []


def get_active_layout():
    import pya

    view = pya.MainWindow.instance().current_view()
    if view is None:
        return None
    cv = view.active_cellview()
    if not cv.is_valid() or cv.cell is None:
        return None
    cell = cv.cell
    layout = cv.layout()
    filename = cv.filename()
    label = str(Path(filename).resolve()) if filename else cell.name
    # A worker reopens the GDS from disk. Use the in-memory geometry while
    # the cellview has edits, or when the document has not been saved yet.
    disk_path = label if filename and Path(label).is_file() and not cv.is_dirty() else ""
    return layout, cell, layout.dbu, label, disk_path, cell.name


def open_tool(tool):
    from PyQt5.QtCore import Qt
    from .dialogs import DensityDialog, AreaDialog

    cls = {"density": DensityDialog, "area": AreaDialog}[tool]
    dialog = cls(get_active_layout)
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    _dialogs.append(dialog)
    dialog.destroyed.connect(lambda: _dialogs.remove(dialog) if dialog in _dialogs else None)
    dialog.show()
    return dialog
