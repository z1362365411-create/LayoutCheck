# -*- coding: utf-8 -*-
"""Exact tile density and area analysis, drawn with Qt inside KLayout or on the desktop."""
import numpy as np

from PyQt5.QtCore import Qt, QRect, QRectF, QPointF, QSettings, pyqtSignal
from PyQt5.QtGui import (QImage, QPainter, QColor, QPen, QBrush, QFont, QFontMetrics,
                         QLinearGradient)
from PyQt5.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QLineEdit, QPushButton, QComboBox, QFileDialog,
    QMessageBox, QProgressBar, QFrame, QSplitter, QGridLayout, QScrollArea, QSizePolicy,
)


STYLES = """
QDialog { background: #f5f8f8; }
QWidget { color: #23353d; font-size: 15px; }
QFrame#SourceBar, QFrame#AnalysisPanel, QFrame#Figure {
    background: #ffffff; border: 1px solid #cdd9da; border-radius: 6px;
}
QWidget#FieldSheet { background: #ffffff; }
QFrame#Results { background: #edf6f3; border: 1px solid #c8dcd5; border-radius: 6px; }
QFrame#RunBar { background: #f4f8f7; border-top: 1px solid #d4dfdf; }
QLabel#SourceName { color: #294a4e; padding-left: 8px; }
QLabel#Section { color: #23484b; font-weight: 600; }
QLabel#H, QLabel#Readout, QLabel#MetricName { color: #536970; font-size: 14px; }
QLabel#Readout { border-top: 1px solid #e2e8e8; padding: 5px 3px 0; }
QLabel#Metric, QLabel#KeyMetric { font-family: "Segoe UI", "Microsoft YaHei UI"; font-size: 20px; font-weight: 600; }
QLabel#KeyMetric { color: #006d60; }
QLineEdit, QComboBox, QListWidget {
    background: #ffffff; border: 1px solid #becdd0; border-radius: 4px; padding: 3px 5px;
}
QLineEdit:focus, QComboBox:focus, QListWidget:focus { border-color: #16807b; }
QLineEdit, QComboBox { min-height: 22px; }
QListWidget { alternate-background-color: #f6f9f8; }
QListWidget::item { padding: 2px 1px; }
QListWidget::item:selected { background: #d9eeea; color: #174b46; }
QPushButton { background: #ffffff; border: 1px solid #c4d0d2; min-height: 21px; padding: 6px 10px; border-radius: 4px; }
QPushButton:hover { background: #edf5f3; border-color: #739c96; }
QPushButton:disabled { color: #8d9c9f; border-color: #dce4e5; }
QPushButton#Primary { background: #006e66; color: white; border-color: #006e66; font-weight: 600; padding: 7px 12px; }
QPushButton#Primary:hover { background: #005e57; }
QPushButton#Primary:disabled { background: #86a6a2; border-color: #86a6a2; color: white; }
QScrollArea { background: transparent; border: 0; }
QSplitter::handle { background: #f5f8f8; }
QProgressBar { border: 0; background: #d9e4e4; border-radius: 2px; }
QProgressBar::chunk { background: #16877b; }
"""


def _style(w):
    try:
        w.setStyleSheet(STYLES)
    except Exception:
        pass


def _numeric_parts(text):
    """Split a numeric list entered with Western or common Chinese punctuation."""
    value = str(text or "").strip()
    value = value.translate(str.maketrans({
        "，": ",", "、": ",", "；": ",", ";": ",",
        "（": " ", "）": " ", "(": " ", ")": " ",
        "【": " ", "】": " ", "[": " ", "]": " ",
    }))
    return [part.strip() for part in value.split(",") if part.strip()]


def _pair(text, default=None):
    """Parse a finite pair, accepting e.g. ``500,500`` or ``（500，500）``."""
    import math
    try:
        parts = _numeric_parts(text)
        if len(parts) != 2:
            raise ValueError("expected two numbers")
        values = float(parts[0]), float(parts[1])
        if not all(math.isfinite(value) for value in values):
            raise ValueError("values must be finite")
        return values
    except Exception as exc:
        if default is not None:
            return default
        raise ValueError("请按宽、高输入窗口尺寸，例如 500，500。") from exc


def _bbox(text):
    try:
        v = [float(x) for x in _numeric_parts(text)]
        if len(v) == 4:
            return tuple(v)
    except Exception:
        pass
    return None


def _input_bbox(edit, automatic):
    if edit.text().strip().lower() in ("", "auto", "自动"):
        return automatic
    bounds = _bbox(edit.text())
    if bounds and np.isfinite(bounds).all() and bounds[0] < bounds[2] and bounds[1] < bounds[3]:
        return bounds
    return None


def _update_bounds(edit, previous, current):
    """Follow a new layout's bounds when the current range was filled automatically."""
    text = edit.text().strip()
    formatted = lambda bounds: ", ".join(format(value, ".15g") for value in bounds)
    if text.lower() in ("", "auto", "自动") or (previous and text == formatted(previous)):
        edit.setText(formatted(current))


def _parameter_scroll(panel):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidget(panel)
    return scroll


def _layers_of(layout):
    out = []
    for li in layout.layer_infos():
        if li.layer >= 0 and li.datatype >= 0:
            out.append((li.name or "", li.layer, li.datatype))
    out.sort(key=lambda t: (t[1], t[2]))   # sort by (layer number, datatype)
    return out


import os as _os
import tempfile as _tempfile
_LOGFILE = (_os.path.join(_tempfile.gettempdir(), "layoutcheck_density_%s.log" % _os.getpid())
            if _os.environ.get("LAYOUTCHECK_DEBUG") == "1" else None)


def _log(msg):
    if not _LOGFILE:
        return
    try:
        with open(_LOGFILE, "a", encoding="utf-8") as f:
            f.write(str(msg).rstrip() + "\n")
    except Exception:
        pass


# --- colormap (matplotlib "Reds"-like) as a 256x3 LUT ---
_REDS = [(255, 247, 243), (254, 224, 210), (252, 187, 161), (252, 146, 114),
         (251, 106, 74), (239, 59, 44), (203, 24, 29), (165, 15, 21), (103, 0, 31)]


def _reds_lut():
    n = len(_REDS)
    lut = np.zeros((256, 3), np.uint8)
    for i in range(256):
        t = i / 255.0 * (n - 1)
        k = int(t)
        f = t - k
        c0 = _REDS[k]
        c1 = _REDS[min(k + 1, n - 1)]
        lut[i] = [int(c0[j] + (c1[j] - c0[j]) * f) for j in range(3)]
    return lut


_LUT = _reds_lut()


class StatCard(QFrame):
    """Persistent result strip. The first metric is the whole-domain result."""

    def __init__(self, metrics, parent=None):
        super().__init__(parent)
        self.setObjectName("Results")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(12, 9, 12, 10)
        self._grid.setSpacing(8)
        self._rows = {}
        self._cards = []
        self._columns = 0
        for key, label in metrics:
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(2)
            name = QLabel(label)
            name.setObjectName("MetricName")
            number = QLabel("—")
            number.setTextInteractionFlags(Qt.TextSelectableByMouse)
            number.setObjectName("KeyMetric" if not self._cards else "Metric")
            number.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            column.addWidget(name)
            column.addWidget(number)
            self._rows[key] = name, number
            self._cards.append(block)
        self._arrange()

    def _arrange(self):
        columns = len(self._cards) if self.width() >= 450 else 2
        if columns != self._columns:
            for i, card in enumerate(self._cards):
                self._grid.addWidget(card, i // columns, i % columns)
                self._grid.setColumnStretch(i % columns, 1)
            self._columns = columns

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def set_values(self, **values):
        for key, text in values.items():
            name, value = self._rows[key]
            value.setText(text)
            value.setToolTip(name.text() + " · " + text)

    def clear_values(self):
        self.set_values(**{key: "—" for key in self._rows})
        self.setToolTip("")


class _AnalysisPage(QDialog):
    """Share layout source, parameter sidebar, chart workspace, and execution controls."""

    def __init__(self, source_fn, parent, embedded, title, metrics):
        super().__init__(parent)
        if embedded:
            self.setWindowFlags(Qt.Widget)
        self.setWindowTitle("LayoutCheck · " + title)
        self.resize(1140, 740)
        _style(self)
        self.source_fn = source_fn
        self._src = None
        self._source_is_current = False
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(10)

        source = QFrame()
        source.setObjectName("SourceBar")
        strip = QHBoxLayout(source)
        strip.setContentsMargins(12, 7, 9, 7)
        strip.setSpacing(8)
        strip.addWidget(_section("版图来源"))
        self.src_label = QLabel("尚未选择版图")
        self.src_label.setObjectName("SourceName")
        self.src_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.src_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        strip.addWidget(self.src_label, 1)
        self.use_current_btn = QPushButton("使用当前版图")
        self.use_current_btn.clicked.connect(self._use_current)
        self.open_file_btn = QPushButton("选择文件…")
        self.open_file_btn.clicked.connect(self._open_file)
        strip.addWidget(self.use_current_btn)
        strip.addWidget(self.open_file_btn)
        root.addWidget(source)
        self.example_bar = QFrame()
        self.example_bar.setObjectName("SourceBar")
        example = QHBoxLayout(self.example_bar)
        example.setContentsMargins(12, 6, 12, 6)
        example.addWidget(_section("示例场景"))
        self.case_combo = QComboBox()
        self.case_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.case_combo.currentIndexChanged.connect(self._apply_example_case)
        example.addWidget(self.case_combo)
        self.case_expect = QLabel()
        self.case_expect.setWordWrap(True)
        self.case_expect.setTextFormat(Qt.PlainText)
        self.case_expect.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        example.addWidget(self.case_expect, 1)
        self.example_bar.hide()
        root.addWidget(self.example_bar)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(5)
        root.addWidget(split, 1)
        sidebar = QFrame()
        sidebar.setObjectName("AnalysisPanel")
        sidebar.setMinimumWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        fields = QWidget()
        fields.setObjectName("FieldSheet")
        self.fields = QVBoxLayout(fields)
        self.field_sheet = fields
        self.fields.setContentsMargins(12, 10, 12, 12)
        self.fields.setSpacing(7)
        scroll = _parameter_scroll(fields)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.addWidget(scroll, 1)

        runbar = QFrame()
        runbar.setObjectName("RunBar")
        run_layout = QVBoxLayout(runbar)
        run_layout.setContentsMargins(12, 9, 12, 10)
        run_layout.setSpacing(5)
        self.phase_label = QLabel()
        self.phase_label.setObjectName("H")
        self.phase_label.hide()
        self.prog = QProgressBar()
        self.prog.setTextVisible(False)
        self.prog.setFixedHeight(4)
        self.prog.hide()
        run_layout.addWidget(self.phase_label)
        run_layout.addWidget(self.prog)
        row = QHBoxLayout()
        self.calc_btn = QPushButton("计算" + title)
        self.calc_btn.setObjectName("Primary")
        self.calc_btn.clicked.connect(self._calculate)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self._do_cancel)
        self.cancel_btn.hide()
        row.addWidget(self.calc_btn, 1)
        row.addWidget(self.cancel_btn)
        run_layout.addLayout(row)
        side.addWidget(runbar)
        split.addWidget(sidebar)

        workspace = QWidget()
        self.chart_column = QVBoxLayout(workspace)
        self.chart_column.setContentsMargins(2, 0, 0, 0)
        self.chart_column.setSpacing(8)
        self.statcard = StatCard(metrics)
        self.chart_column.addWidget(self.statcard)
        self.figure_frame = QFrame()
        self.figure_frame.setObjectName("Figure")
        self.figure = QVBoxLayout(self.figure_frame)
        self.figure.setContentsMargins(9, 7, 9, 7)
        self.figure.setSpacing(4)
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(5)
        self.figure.addLayout(self.toolbar)
        self.chart_column.addWidget(self.figure_frame, 1)
        split.addWidget(workspace)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([306, 840])

    def _set_source_label(self, path, label, cellname):
        full = str(path or label)
        text = _os.path.basename(full) or str(label)
        self.src_label.setText(f"{text}  ·  {cellname}" if cellname and cellname != text else text)
        self.src_label.setToolTip(full)

    def _lock_inputs(self, busy):
        for widget in (self.field_sheet, self.use_current_btn, self.open_file_btn, self.case_combo):
            widget.setEnabled(not busy)

    def load_example(self, path, cases):
        """Open the teaching layout and apply the selected scenario's actual inputs."""
        if not cases:
            raise ValueError("示例缺少分析场景。")
        try:
            import pya as db
        except ImportError:
            import klayout.db as db
        ly = db.Layout()
        ly.read(str(path))
        cell = ly.top_cell()
        self._set_source((ly, cell, ly.dbu, path.name, str(path), cell.name))
        self._source_is_current = False
        self.case_combo.blockSignals(True)
        self.case_combo.clear()
        for c in cases:
            self.case_combo.addItem(f"{c['id']}  {c['name']}", c)
        self.case_combo.blockSignals(False)
        self._apply_example_case(0)
        self.example_bar.show()

    def _apply_example_case(self, index):
        case = self.case_combo.itemData(index) if index >= 0 else None
        if not case:
            return
        self._reset_result()
        pair = lambda numbers: ", ".join(format(n, ".12g") for n in numbers)
        self.bbox_e.setText(pair(case["bbox"]))
        self.bias_e.setText(format(case["bias"], ".12g"))
        if "base_layers" in case and hasattr(self, "bl"):
            self.tl.select_layers(case["layers"])
            self.bl.select_layers(case["base_layers"])
        else:
            self.layers.select_layers(case["layers"])
            self.tile_e.setEditText(pair(case["tile"]))
        self.case_expect.setText("默认条件下：" + case["expected"])
        self.case_combo.setToolTip(self.case_combo.currentText())
        self.case_expect.setToolTip(self.case_expect.text())

    def _clear_readout(self):
        self.statcard.clear_values()
        self.phase_label.hide()

    def _layer_field(self, title, height):
        title_row = QHBoxLayout()
        title_row.addWidget(_section(title), 1)
        count = QLabel("已选 0")
        count.setObjectName("H")
        title_row.addWidget(count)
        self.fields.addLayout(title_row)
        layers = LayerList()
        layers.setMinimumHeight(height)
        layers.setMaximumHeight(height + 18)
        layers.setAlternatingRowColors(True)
        layers.setUniformItemSizes(True)
        layers.count_changed.connect(lambda number: count.setText("已选 %d" % number))
        self.fields.addWidget(layers)
        return layers

    def _range_fields(self):
        self.fields.addSpacing(3)
        self.fields.addWidget(_section("分析范围"))
        bounds = QLabel("Xmin，Ymin，Xmax，Ymax（µm）")
        bounds.setObjectName("H")
        self.fields.addWidget(bounds)
        self.bbox_e = QLineEdit()
        self.bbox_e.setPlaceholderText("自动使用版图边界")
        self.fields.addWidget(self.bbox_e)
        bias_row = QHBoxLayout()
        bias_row.addWidget(QLabel("单边偏置（µm）"), 1)
        self.bias_e = QLineEdit("0.0")
        self.bias_e.setMaximumWidth(100)
        bias_row.addWidget(self.bias_e)
        self.fields.addLayout(bias_row)
        self.fields.addStretch(1)

    def _export_button(self, label, slot):
        button = QPushButton(label)
        button.setEnabled(False)
        button.clicked.connect(slot)
        self.toolbar.addWidget(button)
        return button


def _fmt_list(layers):
    return ", ".join("(%d,%d)" % (l, d) for l, d in layers)


# Below this many tiles the parallel-subprocess overhead isn't worth it; use the
# single-process worker thread instead.
PARALLEL_THRESHOLD = 4000


def _status(msg):
    """Post a short message to the KLayout status bar (best-effort)."""
    try:
        import pya
        pya.MainWindow.instance().message(msg, 8000)
    except Exception:
        pass


def _coverage_from_matrix(m, bbox, tile_w, tile_h):
    from . import engines
    return engines.coverage_from_matrix(m, bbox, tile_w, tile_h)


def _section(text):
    l = QLabel(text)
    l.setObjectName("Section")
    return l


class LayerList(QListWidget):
    count_changed = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.itemChanged.connect(lambda _item: self.count_changed.emit(len(self.checked())))

    def populate(self, layers):
        self.clear()
        self.count_changed.emit(0)
        for nm, l, d in layers:
            txt = ("(%d,%d) - %s" % (l, d, nm)) if nm else ("(%d,%d)" % (l, d))
            item = QListWidgetItem(txt)
            item.setData(Qt.UserRole, (l, d))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.addItem(item)

    def checked(self):
        return [self.item(i).data(Qt.UserRole)
                for i in range(self.count())
                if self.item(i).checkState() == Qt.Checked]

    def select_layers(self, layers):
        layers = {tuple(key) for key in layers}
        for i in range(self.count()):
            item = self.item(i)
            item.setCheckState(Qt.Checked if tuple(item.data(Qt.UserRole)) in layers else Qt.Unchecked)


def _map_edges(shape, extent, edges):
    if edges is None:
        xmin, xmax, ymin, ymax = extent
        return np.linspace(xmin, xmax, shape[1] + 1), np.linspace(ymin, ymax, shape[0] + 1)
    if len(edges[0]) != shape[1] + 1 or len(edges[1]) != shape[0] + 1:
        raise ValueError("Tile boundaries must match the map dimensions")
    return edges


def _tile_indices(edges, x, y):
    return tuple(int(np.clip(np.searchsorted(axis, value, side="right") - 1, 0, len(axis) - 2))
                 for axis, value in zip(edges, (x, y)))


def _draw_tile_image(painter, rect, image, edges, view):
    """The last row/column can be smaller. Draw up to four image patches at their physical sizes."""
    xs, ys = edges
    xmin, xmax, ymin, ymax = view
    def segments(axis):
        n = len(axis) - 1
        return [(0, n)] if n == 1 else [(0, n - 1), (n - 1, n)]
    painter.save()
    painter.setClipRect(rect)
    for x0, x1 in segments(xs):
        for y0, y1 in segments(ys):
            left = rect.left() + (xs[x0] - xmin) * rect.width() / (xmax - xmin)
            top = rect.top() + (ymax - ys[y1]) * rect.height() / (ymax - ymin)
            width = (xs[x1] - xs[x0]) * rect.width() / (xmax - xmin)
            height = (ys[y1] - ys[y0]) * rect.height() / (ymax - ymin)
            source = QRectF(x0, image.height() - y1, x1 - x0, y1 - y0)
            painter.drawImage(QRectF(left, top, width, height), image, source)
    painter.restore()


def _chart_fonts(widget):
    axis = QFont(widget.font())
    axis.setPixelSize(15)
    title = QFont(axis)
    title.setBold(True)
    return axis, title


def _y_margin(font_metrics, ymin, ymax):
    return 11 + max(font_metrics.horizontalAdvance(text)
                    for text in ("Y (µm)", "%.7g" % ymin, "%.7g" % ymax))


def _draw_y_axis(painter, rect, ymin, ymax, font):
    painter.setFont(font)
    painter.setPen(QColor("#475569"))
    line = painter.fontMetrics().height()
    right = rect.left() - 6
    labels = [("Y (µm)", rect.top() - line - 4),
              ("%.7g" % ymax, rect.top() - 1),
              ("%.7g" % ymin, max(rect.bottom() - line + 1, rect.top() + line))]
    for text, y in labels:
        painter.drawText(QRectF(2, y, max(1, right - 2), line), Qt.AlignRight | Qt.AlignVCenter, text)


def _draw_x_axis(painter, width, center, top, xmin, xmax, font):
    painter.setFont(font)
    painter.setPen(QColor("#475569"))
    fm = painter.fontMetrics()
    text = "X (µm)   %.7g → %.7g" % (xmin, xmax)
    span = min(width - 4, fm.horizontalAdvance(text) + 4)
    left = max(2, min(center - span / 2, width - span - 2))
    painter.drawText(QRectF(left, top, span, fm.height()), Qt.AlignCenter, text)


class HeatmapWidget(QWidget):
    """QPainter-painted density heatmap (no matplotlib)."""

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setMouseTracking(True)
        self.setMinimumSize(220, 85)
        self.matrix = None
        self.extent = None        # (xmin, xmax, ymin, ymax)
        self.vmin = 0.0
        self.vmax = 1.0
        self._img = None          # QImage of colormap (row0 = ymax top)
        self._title = ""
        self._view = None         # zoom rect (xmin,xmax,ymin,ymax) or None
        self._drag = None         # (mode, x0, y0, x1, y1) in data coords
        self._hover = None        # (x,y,value)
        self._marks = []          # [(x0,y0,x1,y1,density)] persistent green boxes (drag)
        self._points = []         # [(x,y,density)] persistent point markers (click)
        self.local_density_fn = None
        self.status_cb = None     # callable(str) for hover/mark readouts

    # ---- public ----
    def set_density(self, matrix, extent, title="", edges=None):
        self.matrix = np.asarray(matrix, dtype=np.float32)
        self.extent = tuple(extent)   # (xmin,xmax,ymin,ymax)
        self.edges = _map_edges(self.matrix.shape, self.extent, edges)
        self.vmin = float(self.matrix.min())
        self.vmax = float(self.matrix.max())
        if self.vmax - self.vmin < 1e-9:
            self.vmin, self.vmax = 0.0, 1.0
        rows, cols = self.matrix.shape
        norm = (self.matrix - self.vmin) / (self.vmax - self.vmin)
        idx = np.clip((norm * 255.0).astype(np.int32), 0, 255)
        rgb = _LUT[idx]                       # (rows, cols, 3) row0 = ymin
        rgb_display = np.ascontiguousarray(rgb[::-1])   # row0 = ymax (top)
        # bytes() is the most robust buffer source for QImage (memoryview can
        # crash on paint in some PyQt5 builds). Keep the bytes alive; .copy()
        # detaches so Qt owns the pixels.
        self._img_bytes = bytes(rgb_display.tobytes())
        self._img = QImage(self._img_bytes, cols, rows, 3 * cols,
                           QImage.Format_RGB888).copy()
        self._title = title
        self._view = None
        self._points = []
        self._marks = []
        self._hover = None
        self.update()

    def clear_marks(self):
        self._marks = []
        self._points = []
        self.update()

    # ---- geometry helpers ----
    def _plot_rect(self):
        fm = QFontMetrics(_chart_fonts(self)[0])
        _, _, ymin, ymax = self._view_or_ext() or (0, 1, 0, 1)
        m_left = _y_margin(fm, ymin, ymax)
        m_right = 31 + fm.horizontalAdvance("100.0%")
        m_top = fm.height() + 6 if self.height() < 190 else 2 * fm.height() + 9
        m_bottom = fm.height() + 9
        return QRect(m_left, m_top, max(10, self.width() - m_left - m_right),
                     max(10, self.height() - m_top - m_bottom))

    def _view_or_ext(self):
        return self._view if self._view else self.extent

    def _draw_rect(self):
        """Aspect-corrected rect (equal X/Y scale) inside _plot_rect where the
        data image is drawn -- a square layout (e.g. 1100x1100) renders square,
        not stretched to fill the panel."""
        pr = self._plot_rect()
        vw = self._view_or_ext()
        if not vw:
            return QRectF(pr)
        dw = vw[1] - vw[0]
        dh = vw[3] - vw[2]
        if dw <= 0 or dh <= 0:
            return QRectF(pr)
        scale = min(pr.width() / dw, pr.height() / dh)
        fw = dw * scale
        fh = dh * scale
        fx = pr.x() + (pr.width() - fw) / 2.0
        fy = pr.y() + (pr.height() - fh) / 2.0
        return QRectF(fx, fy, fw, fh)

    def _d2p(self, x, y):
        vw = self._view_or_ext()
        r = self._draw_rect()
        px = r.x() + (x - vw[0]) / (vw[1] - vw[0]) * r.width()
        py = r.y() + (vw[3] - y) / (vw[3] - vw[2]) * r.height()
        return px, py

    def _p2d(self, px, py):
        vw = self._view_or_ext()
        r = self._draw_rect()
        x = vw[0] + (px - r.x()) / r.width() * (vw[1] - vw[0])
        y = vw[3] - (py - r.y()) / r.height() * (vw[3] - vw[2])
        return x, y

    def _cell_value(self, x, y):
        if self.matrix is None:
            return None
        xmin, xmax, ymin, ymax = self.extent
        if not (xmin <= x <= xmax and ymin <= y <= ymax):
            return None
        c, r = _tile_indices(self.edges, x, y)
        return float(self.matrix[r, c])

    def _matrix_average(self, x0, y0, x1, y1):
        """Area-weighted average density over a box, straight from the tile
        matrix (instant). Tile-granularity, so approximate for sub-tile boxes."""
        if self.matrix is None or self.extent is None:
            return None
        xe, ye = self.edges
        wx = np.clip(np.clip(xe[1:], x0, x1) - np.clip(xe[:-1], x0, x1), 0.0, None)
        wy = np.clip(np.clip(ye[1:], y0, y1) - np.clip(ye[:-1], y0, y1), 0.0, None)
        weight = np.outer(wy, wx)
        tot = float(weight.sum())
        if tot <= 0:
            return None
        return float((self.matrix * weight).sum() / tot)

    # ---- paint ----
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.fillRect(self.rect(), QColor("#ffffff"))
        if self._img is None or self.extent is None:
            p.setPen(QColor("#94a3b8"))
            p.drawText(self.rect(), Qt.AlignCenter, "计算后显示密度热图")
            return
        r = self._draw_rect()
        vw = self._view_or_ext()
        _draw_tile_image(p, r, self._img, self.edges, vw)
        p.setPen(QPen(QColor("#334155"), 1))
        p.drawRect(r)

        # axis range labels (placed in the margins so they don't collide with
        # the image or each other): X range centered below, Y min/max at left.
        axis_font, title_font = _chart_fonts(self)
        _draw_y_axis(p, r, vw[2], vw[3], axis_font)
        _draw_x_axis(p, self.width(), r.center().x(), r.bottom() + 5, vw[0], vw[1], axis_font)
        fm = p.fontMetrics()

        # persistent drag marks (green boxes) + average label
        for (x0, y0, x1, y1, dens) in self._marks:
            px0, py0 = self._d2p(x0, y1); px1, py1 = self._d2p(x1, y0)
            p.setPen(QPen(QColor("#16a34a"), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(min(px0, px1), min(py0, py1), abs(px1 - px0), abs(py0 - py1)))
            cx, cy = (px0 + px1) / 2, (py0 + py1) / 2
            p.setPen(QColor("#15803d"))
            p.drawText(QRectF(cx - 60, cy - 10, 120, 20), Qt.AlignCenter, "约 %.2f%%" % (dens * 100))

        # persistent click marks (blue crosshair + point density)
        for (mx, my, dens) in self._points:
            cx, cy = self._d2p(mx, my)
            p.setPen(QPen(QColor("#1d4ed8"), 1.6))
            p.drawLine(QPointF(cx - 6, cy), QPointF(cx + 6, cy))
            p.drawLine(QPointF(cx, cy - 6), QPointF(cx, cy + 6))
            p.setPen(QColor("#1d4ed8"))
            p.drawText(QRectF(cx + 8, cy - fm.height(), 110, fm.height()), Qt.AlignLeft, "%.2f%%" % (dens * 100))

        # rubber-band during drag
        if self._drag is not None:
            mode, x0, y0, x1, y1 = self._drag
            col = QColor("#2563eb") if mode == "zoom" else QColor("#16a34a")
            px0, py0 = self._d2p(x0, y1); px1, py1 = self._d2p(x1, y0)
            p.setPen(QPen(col, 1.4, Qt.DashLine)); p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 40)))
            p.drawRect(QRectF(min(px0, px1), min(py0, py1), abs(px1 - px0), abs(py0 - py1)))

        # title (own line, top-left; hover readout is in the status bar)
        if self.height() >= 190:
            p.setPen(QColor("#0f172a"))
            p.setFont(title_font)
            title_rect = QRectF(5, 0, self.width() - 10, p.fontMetrics().height())
            p.drawText(title_rect, Qt.AlignCenter,
                       p.fontMetrics().elidedText(self._title, Qt.ElideRight, int(title_rect.width())))

        # colorbar
        cb = QRectF(r.right() + 9, r.top(), 14, max(1, r.height()))
        grad = QLinearGradient(cb.left(), cb.bottom(), cb.left(), cb.top())
        for i, c in enumerate(_REDS):
            grad.setColorAt(i / (len(_REDS) - 1), QColor(*c))
        p.fillRect(cb, QBrush(grad))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#334155"), 1)); p.drawRect(cb)
        p.setPen(QColor("#475569")); p.setFont(axis_font)
        label_x = cb.right() + 4
        for value, y in ((self.vmax, cb.top() - 1),
                         (self.vmin, max(cb.bottom() - fm.height() + 1, cb.top() + fm.height()))):
            p.drawText(QRectF(label_x, y, self.width() - label_x, fm.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       "%.1f%%" % (value * 100))
        p.end()

    # ---- mouse ----
    def mouseMoveEvent(self, ev):
        if self.matrix is None:
            return
        x, y = self._p2d(ev.x(), ev.y())
        if self._drag is not None:
            self._drag = (self._drag[0], self._drag[1], self._drag[2], x, y)
            self.update()
            return
        # hover readout goes to the status bar (no on-canvas text -> no overlap)
        v = self._cell_value(x, y)
        if v is not None:
            self._report("X %.7g  Y %.7g    窗口密度 %.6g%%" % (x, y, v * 100))

    def mousePressEvent(self, ev):
        if self.matrix is None:
            return
        x, y = self._p2d(ev.x(), ev.y())
        if ev.button() == Qt.LeftButton:
            self._drag = ("local", x, y, x, y)
        elif ev.button() == Qt.RightButton:
            self._drag = ("zoom", x, y, x, y)

    def mouseReleaseEvent(self, ev):
        if self._drag is None or self.matrix is None:
            return
        mode, x0, y0, x1, y1 = self._drag
        self._drag = None
        x0, x1 = sorted((x0, x1)); y0, y1 = sorted((y0, y1))
        small = (x1 - x0) < 1e-6 or (y1 - y0) < 1e-6
        if mode == "zoom":
            if small:
                self.update(); return
            self._view = (x0, x1, y0, y1)
            self._report("缩放范围 X[%.7g, %.7g] Y[%.7g, %.7g]" % (x0, x1, y0, y1))
        elif mode == "local":
            if small:
                # left-CLICK: density at that point (instant matrix lookup)
                cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                v = self._cell_value(cx, cy)
                if v is not None:
                    self._points.append((cx, cy, v))
                    self._report("（%.7g，%.7g）窗口密度 %.6g%%" % (cx, cy, v * 100))
            else:
                # left-DRAG: area-weighted average over the box (instant, from matrix)
                dens = self._matrix_average(x0, y0, x1, y1)
                if dens is not None:
                    self._marks.append((x0, y0, x1, y1, dens))
                    self._report("框选范围 X[%.7g,%.7g] Y[%.7g,%.7g]（%.7g × %.7g µm）    窗口加权估算 %.6g%%"
                                 % (x0, x1, y0, y1, x1 - x0, y1 - y0, dens * 100))
        self.update()

    def mouseDoubleClickEvent(self, ev):
        self._view = None
        self._report("已恢复全图")
        self.update()

    def leaveEvent(self, _ev):
        self._hover = None
        self.update()

    def _report(self, msg):
        if self.status_cb:
            try:
                self.status_cb(msg)
            except Exception:
                pass


class AreaCoverageWidget(QWidget):
    """Exact per-tile target/base coverage maps painted without matplotlib.

    Unlike the old polygon preview, this view has no polygon cap and does not
    lose holes.  Every displayed cell comes directly from the same exact area
    totals used to calculate the reported ratio.
    """

    TARGET_COLOR = np.asarray((234, 88, 12), dtype=np.float32)
    BASE_COLOR = np.asarray((30, 58, 138), dtype=np.float32)

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setMouseTracking(True)
        self.setMinimumSize(240, 100)
        self.target_matrix = None
        self.base_matrix = None
        self.extent = None
        self.mode = "compare"
        self._target_img = None
        self._base_img = None
        self.status_cb = None

    @staticmethod
    def _image(matrix, color):
        values = np.clip(np.asarray(matrix, dtype=np.float32), 0.0, 1.0)
        rgb = 255.0 + (color.reshape((1, 1, 3)) - 255.0) * values[:, :, None]
        rgb = np.ascontiguousarray(np.clip(rgb[::-1], 0, 255).astype(np.uint8))
        rows, cols = values.shape
        data = bytes(rgb.tobytes())
        return QImage(data, cols, rows, 3 * cols, QImage.Format_RGB888).copy()

    def set_coverage(self, target_matrix, base_matrix, extent, edges=None):
        target = np.asarray(target_matrix, dtype=np.float32)
        base = np.asarray(base_matrix, dtype=np.float32)
        if target.ndim != 2 or base.shape != target.shape or target.size == 0:
            raise ValueError("Target/base area maps must be equal non-empty 2-D matrices")
        self.target_matrix = target
        self.base_matrix = base
        self.extent = tuple(extent)
        self.edges = _map_edges(target.shape, self.extent, edges)
        self._target_img = self._image(target, self.TARGET_COLOR)
        self._base_img = self._image(base, self.BASE_COLOR)
        self.update()

    def set_mode(self, index):
        self.mode = ("compare", "target", "base")[max(0, min(int(index), 2))]
        self.update()

    def _fit(self, box):
        xmin, xmax, ymin, ymax = self.extent
        data_w = max(1e-30, xmax - xmin)
        data_h = max(1e-30, ymax - ymin)
        scale = min(box.width() / data_w, box.height() / data_h)
        width = data_w * scale; height = data_h * scale
        return QRectF(box.x() + (box.width() - width) / 2.0,
                      box.y() + (box.height() - height) / 2.0,
                      width, height)

    def _panels(self):
        if self.extent is None:
            return []
        fm = QFontMetrics(_chart_fonts(self)[0])
        left = _y_margin(fm, self.extent[2], self.extent[3])
        top = fm.height() + 7 if self.height() < 190 else 2 * fm.height() + 15
        right, bottom = 10, 2 * fm.height() + 17
        width = max(20.0, self.width() - left - right)
        height = max(20.0, self.height() - top - bottom)
        if self.mode == "compare":
            gap = 24.0
            panel_w = max(10.0, (width - gap) / 2.0)
            boxes = [QRectF(left, top, panel_w, height),
                     QRectF(left + panel_w + gap, top, panel_w, height)]
            return [("目标", self._target_img, self._fit(boxes[0])),
                    ("基准", self._base_img, self._fit(boxes[1]))]
        box = QRectF(left, top, width, height)
        if self.mode == "target":
            return [("目标", self._target_img, self._fit(box))]
        return [("基准", self._base_img, self._fit(box))]

    def paintEvent(self, _ev):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        if self.extent is None or self._target_img is None:
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "计算后显示各窗口的覆盖率")
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        font, title_font = _chart_fonts(self)
        painter.setFont(title_font); painter.setPen(QColor("#0f172a"))
        line = painter.fontMetrics().height()
        if self.height() >= 190:
            painter.drawText(QRectF(4, 0, self.width() - 8, line), Qt.AlignCenter,
                             "各窗口面积覆盖率")
        xmin, xmax, ymin, ymax = self.extent
        panels = self._panels()
        for panel_index, (name, image, rect) in enumerate(panels):
            _draw_tile_image(painter, rect, image, self.edges, self.extent)
            painter.setPen(QPen(QColor("#334155"), 1)); painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)
            painter.setPen(QColor("#334155")); painter.setFont(title_font)
            painter.drawText(QRectF(rect.center().x() - 30, rect.top() - line - 4, 60, line),
                             Qt.AlignCenter, name)
            if panel_index == 0:
                _draw_y_axis(painter, rect, ymin, ymax, font)
        center = (panels[0][2].left() + panels[-1][2].right()) / 2
        _draw_x_axis(painter, self.width(), center, panels[0][2].bottom() + 4, xmin, xmax, font)

        # Both maps use the same fixed 0..100% scale, so comparisons remain
        # meaningful even when one layer group is much sparser than the other.
        painter.setPen(QColor("#475569")); painter.setFont(font)
        fm = painter.fontMetrics()
        keys = [("目标", self.TARGET_COLOR), ("基准", self.BASE_COLOR)]
        scale = "覆盖率 0–100%"
        width = sum(18 + fm.horizontalAdvance(label) + 13 for label, _ in keys) + fm.horizontalAdvance(scale)
        x, y = (self.width() - width) / 2, self.height() - line - 2
        for label, rgb in keys:
            painter.fillRect(QRectF(x, y + (line - 12) / 2, 12, 12),
                             QColor(*[int(v) for v in rgb]))
            x += 18
            span = fm.horizontalAdvance(label)
            painter.drawText(QRectF(x, y, span + 1, line), Qt.AlignVCenter, label)
            x += span + 13
        painter.drawText(QRectF(x, y, fm.horizontalAdvance(scale) + 2, line), Qt.AlignVCenter, scale)
        painter.end()

    def mouseMoveEvent(self, ev):
        if self.extent is None or self.target_matrix is None:
            return
        for _name, _image, rect in self._panels():
            if not rect.contains(QPointF(ev.x(), ev.y())):
                continue
            xmin, xmax, ymin, ymax = self.extent
            x = xmin + (ev.x() - rect.left()) / rect.width() * (xmax - xmin)
            y = ymax - (ev.y() - rect.top()) / rect.height() * (ymax - ymin)
            ci, ri = _tile_indices(self.edges, x, y)
            tv = float(self.target_matrix[ri, ci]) * 100.0
            bv = float(self.base_matrix[ri, ci]) * 100.0
            local_ratio = ("%.7g%%" % (tv / bv * 100.0)) if bv > 0 else "n/a"
            if self.status_cb:
                self.status_cb("X %.7g  Y %.7g    目标 %.7g%%    基准 %.7g%%    占比 %s"
                               % (x, y, tv, bv, local_ratio))
            return


class DensityDialog(_AnalysisPage):
    def __init__(self, source_fn, parent=None, embedded=False):
        metrics = [("cov", "总覆盖率"), ("avg", "各窗口平均"), ("min", "最低密度"), ("max", "最高密度")]
        super().__init__(source_fn, parent, embedded, "密度热图", metrics)
        self._last = None
        self._par_timer = None
        self._par_cancel = False
        self.layers = self._layer_field("分析图层", 126)
        self.fields.addSpacing(3)
        self.fields.addWidget(_section("采样窗口"))
        tile_label = QLabel("宽，高（µm）")
        tile_label.setObjectName("H")
        self.fields.addWidget(tile_label)
        tile_row = QHBoxLayout()
        self.tile_e = QComboBox()
        self.tile_e.setEditable(True)
        self.tile_e.setMinimumContentsLength(7)
        self.tile_e.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._tile_settings = QSettings("SiPhTools", "DensityAnalysis")
        tile_options = ["50, 50", "127, 127", "270, 270"]
        saved_options = self._tile_settings.value("tile_presets", [])
        if isinstance(saved_options, str):
            saved_options = [saved_options]
        for saved in saved_options or []:
            try:
                normalized = self._tile_text(_pair(saved))
            except ValueError:
                continue
            if normalized not in tile_options:
                tile_options.append(normalized)
        self.tile_e.addItems(tile_options)
        self.tile_e.setInsertPolicy(QComboBox.InsertAtBottom)
        self.tile_e.setDuplicatesEnabled(False)
        self.tile_e.setToolTip("输入宽度和高度，以逗号分隔，也可选用已存尺寸。")
        self.add_tile_btn = QPushButton("存为预设")
        self.add_tile_btn.setToolTip("保存当前窗口尺寸")
        self.add_tile_btn.clicked.connect(self._add_tile_option)
        tile_row.addWidget(self.tile_e, 1)
        tile_row.addWidget(self.add_tile_btn)
        self.fields.addLayout(tile_row)
        self._range_fields()

        self.toolbar.addWidget(_section("窗口密度"), 1)
        self.clear_btn = QPushButton("清除标记")
        self.clear_btn.clicked.connect(self._clear_marks)
        self.toolbar.addWidget(self.clear_btn)
        self.save_btn = self._export_button("导出 PNG", self._save_image)
        self.pdf_btn = self._export_button("导出 PDF", self._export_pdf)
        self.canvas = HeatmapWidget()
        self.canvas.status_cb = self._set_status
        self.figure.addWidget(self.canvas, 1)
        self.status = QLabel("单击读取窗口密度，左键拖动估算框内密度；右键拖动缩放，双击恢复全图。")
        self.status.setWordWrap(True)
        self.status.setObjectName("Readout")
        self.figure.addWidget(self.status)
        self._use_current()

    def _set_status(self, msg):
        self.status.setText(msg)

    @staticmethod
    def _tile_text(tile):
        return "%g, %g" % (tile[0], tile[1])

    def _remember_tile_option(self, tile):
        text = self._tile_text(tile)
        index = self.tile_e.findText(text, Qt.MatchFixedString)
        if index < 0:
            self.tile_e.addItem(text)
            index = self.tile_e.count() - 1
        self.tile_e.setCurrentIndex(index)
        self._tile_settings.setValue(
            "tile_presets", [self.tile_e.itemText(i) for i in range(self.tile_e.count())])
        self._tile_settings.sync()

    def _add_tile_option(self):
        try:
            tile = _pair(self.tile_e.currentText())
            if tile[0] <= 0 or tile[1] <= 0:
                raise ValueError("窗口宽度和高度必须大于零。")
        except ValueError as exc:
            QMessageBox.warning(self, "密度热图", str(exc))
            return
        self._remember_tile_option(tile)
        self.phase_label.setText("已保存窗口尺寸 %s µm" % self._tile_text(tile))

    def _clear_marks(self):
        self.canvas.clear_marks()

    def _reset_result(self):
        self._last = None
        self.canvas.matrix = self.canvas.extent = self.canvas._img = None
        self.canvas._img_bytes = None
        self.canvas.clear_marks()
        self._clear_readout()
        self._set_busy(False)
        self.status.setText("单击读取窗口密度，左键拖动估算框内密度；右键拖动缩放，双击恢复全图。")

    def _set_source(self, src):
        self.example_bar.hide()
        self._src = src
        self._reset_result()
        if not src:
            self.src_label.setText("尚未选择版图")
            self.src_label.setToolTip("")
            self.layers.populate([])
            self.bbox_e.clear()
            self._auto = None
            return
        layout, cell, dbu, label, path, cellname = src
        self._path = path or ""
        self._cellname = cellname or ""
        self._set_source_label(path, label, cellname)
        self.layers.populate(_layers_of(layout))
        bb = cell.bbox()
        previous = getattr(self, "_auto", None)
        self._auto = (bb.left * dbu, bb.bottom * dbu, bb.right * dbu, bb.top * dbu)
        _update_bounds(self.bbox_e, previous, self._auto)

    def _use_current(self):
        try:
            self._set_source(self.source_fn())
            self._source_is_current = True
        except Exception as e:
            QMessageBox.warning(self, "KLayout", "无法读取当前版图。\n%s" % e)

    def _open_file(self):
        try:
            import pya
        except Exception:
            import klayout.db as pya
        path, _ = QFileDialog.getOpenFileName(self, "选择版图", "", "版图 (*.gds *.gds2 *.gdsii *.gds.gz *.oas *.oasis);;所有文件 (*.*)")
        if not path:
            return
        try:
            lay = pya.Layout(); lay.read(path)
            import os
            tc = lay.top_cell()
            self._set_source((lay, tc, lay.dbu, os.path.basename(path), path, tc.name))
            self._source_is_current = False
        except Exception as e:
            QMessageBox.critical(self, "分析失败", "读取版图失败。\n%s" % e)

    def _refresh_current_source(self):
        """Refresh wrappers owned by the active CellView before live access.

        KLayout may invalidate older Python wrappers after a view reload even
        though the dialog is still open. Keeping the user's layer checks and
        range, but refreshing Layout/Cell here, prevents single-process jobs
        from calling Layout.layer on an already-destroyed wrapper.
        """
        if not self._source_is_current:
            return self._src
        try:
            src = self.source_fn()
        except Exception:
            src = None
        if not src:
            return None
        self._src = src
        _layout, _cell, _dbu, label, path, cellname = src
        self._path = path or ""
        self._cellname = cellname or ""
        self._set_source_label(path, label, cellname)
        return src

    def _calculate(self):
        from . import engines
        import math as _m
        _log("calc start")
        if getattr(self, "_computing", False):
            return
        if not self._src:
            QMessageBox.warning(self, "密度热图", "请先选择版图。"); return
        src = self._refresh_current_source()
        if not src:
            QMessageBox.warning(self, "密度热图", "当前版图已关闭，请重新选择。")
            return
        layout, cell, dbu, label, path, cellname = src
        ls = self.layers.checked()
        if not ls:
            QMessageBox.warning(self, "密度热图", "请至少勾选一个图层。"); return
        bbox = _input_bbox(self.bbox_e, getattr(self, "_auto", None))
        if bbox is None:
            QMessageBox.warning(self, "密度热图", "分析范围无效，请检查坐标。"); return
        try:
            tile = _pair(self.tile_e.currentText())
            if tile[0] <= 0 or tile[1] <= 0:
                raise ValueError("窗口宽度和高度必须大于零。")
        except ValueError as exc:
            QMessageBox.warning(self, "密度热图", str(exc))
            return
        self._remember_tile_option(tile)
        try:
            bias = float(self.bias_e.text())
            if not _m.isfinite(bias):
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "密度热图", "单边偏置需要填写有限数值。")
            return
        _log("params: layers=%s bbox=%s tile=%s bias=%s" % (ls, bbox, tile, bias))

        # Exact per-tile density only.
        tw, th = tile[0], tile[1]
        nx = max(1, int(_m.ceil((bbox[2] - bbox[0]) / tw - 1e-9)))
        ny = max(1, int(_m.ceil((bbox[3] - bbox[1]) / th - 1e-9)))
        mode_note = "EXACT (ground truth)"

        py = None
        if path and (nx * ny) >= PARALLEL_THRESHOLD:
            try:
                py = engines.find_klayout_python()
            except Exception:
                py = None
        _log("exact: parallel=%s (nx*ny=%d, path=%s)" % (bool(py), nx * ny, bool(path)))

        if py:
            # Parallel: subprocesses do the CPU work; the MAIN thread drives them
            # via a QTimer so the window stays operable (event loop runs between
            # ticks) and subprocess spawning stays on the main thread (reliable).
            try:
                self._calculate_parallel(path, cellname, ls, bbox, tw, th, bias, py,
                                         mode_note, label, layout, cell, dbu, tile, nx, ny)
                return
            except Exception as e:
                _log("parallel launch failed (%r) -> single fallback" % e)
        # Fallback (no path, no klayout-python, small job, or parallel failed):
        # safe main-thread compute with a paint-event pump.
        self._calculate_single(layout, cell, dbu, ls, bbox, tw, th, bias,
                               mode_note, label, tile)

    def _calculate_single(self, layout, cell, dbu, ls, bbox, tw, th, bias,
                          mode_note, label, tile):
        """Run on the owning thread and repaint progress without dispatching nested Qt events."""
        from . import engines

        def prog(p, lbl=None):
            try:
                if lbl:
                    self.phase_label.setText(lbl)
                self.prog.setValue(int(p)); self.prog.repaint()
                self.phase_label.repaint()
            except Exception:
                pass
        self._set_busy(True, "正在计算…")
        try:
            # Re-read the active cellview before acquiring geometry.
            if self._source_is_current:
                src = self._refresh_current_source()
                if not src:
                    raise RuntimeError("The current layout is no longer available")
                layout, cell, dbu, label, _path, _cellname = src
            m = engines.compute_density_tiles_exact_from_layout(
                layout, cell, dbu, ls, bbox, tw, th, bias_um=bias,
                progress_callback=prog)
        except Exception as e:
            _log("single EXCEPTION: %r" % e)
            self._set_busy(False)
            QMessageBox.critical(self, "分析失败", "计算失败。\n%s" % e)
            return
        self._finish(dict(matrix=m, mode_note=mode_note, label=label, bias=bias,
                          layers=ls, bbox=bbox, tw=tw, th=th, tile=tile, exact=True,
                          layout=layout, cell=cell, dbu=dbu))

    def _calculate_parallel(self, path, cellname, ls, bbox, tw, th, bias, py,
                            mode_note, label, layout, cell, dbu, tile, nx, ny):
        """Parallel Exact: launch one subprocess per row-slab on the MAIN thread,
        then poll them with a QTimer. Heavy Region math runs in the worker
        PROCESSES (other cores); the main thread is free between timer ticks ->
        window fully operable + CPU maxed. Uses temp FILES for slab I/O (robust
        when spawned from inside KLayout; stdin/stdout pipes gave empty output)."""
        from . import engines
        from PyQt5.QtCore import QTimer
        import numpy as np
        import os as _os
        import tempfile as _tempfile
        self._set_busy(True, "正在启动计算进程…")     # show 0% + label before launch
        edges = [e for e in engines._row_slab_edges(ny, engines._default_workers())
                 if e[1] > e[0]]
        tmp = _tempfile.mkdtemp(prefix="siph_par_")
        procs = []
        try:
            worker_py = engines._write_worker_script(tmp)
            out = np.zeros((ny, nx), np.float32)
            for i, (r0, r1) in enumerate(edges):
                spec = engines._make_slab_spec(path, cellname, ls, bbox, tw, th,
                                               bias, r0, r1)
                sp = _os.path.join(tmp, "s%d.json" % i)
                rp = _os.path.join(tmp, "r%d.json" % i)
                p = engines._launch_slab(py, worker_py, spec, sp, rp)
                procs.append((p, r0, r1, rp))
        except Exception:
            engines._clean_density_workers(procs, tmp)
            raise
        self._par = dict(
            procs=procs, nx=nx, ny=ny, tmp=tmp,
            out=out, n=len(procs),
            ctx=dict(mode_note=mode_note, label=label, bias=bias, layers=ls,
                     bbox=bbox, tw=tw, th=th, tile=tile, exact=True,
                     layout=layout, cell=cell, dbu=dbu))
        self._par_cancel = False
        self._par_timer = QTimer(self)
        self._par_timer.timeout.connect(self._poll_parallel)
        self._par_timer.start(100)

    def _end_parallel(self):
        from . import engines
        if self._par_timer is not None:
            self._par_timer.stop()
            self._par_timer.deleteLater()
            self._par_timer = None
        if self._par is not None:
            engines._clean_density_workers(self._par["procs"], self._par["tmp"])
            self._par = None

    def _poll_parallel(self):
        from . import engines
        try:
            par = self._par
            if self._par_cancel:
                self._end_parallel()
                self._set_busy(False)
                self.phase_label.setText("已取消")
                _status("LayoutCheck Density: cancelled.")
                return
            remaining = []
            for (p, r0, r1, rp) in par["procs"]:
                if p.poll() is None:
                    remaining.append((p, r0, r1, rp))
                    continue
                engines._store_density_slab(par["out"], p, r0, r1, rp)
                if p.stderr is not None:
                    p.stderr.close()
            par["procs"] = remaining
            done = par["n"] - len(remaining)
            self.prog.setValue(int(100 * done / max(1, par["n"])))
            self.phase_label.setText("完成分区 %d / %d" % (done, par["n"]))
            if not remaining:
                self._end_parallel()
                ctx = par["ctx"]; ctx["matrix"] = par["out"]
                self._finish(ctx)
        except Exception as e:
            _log("poll EXCEPTION: %r" % e)
            self._end_parallel()
            self._set_busy(False)
            QMessageBox.critical(self, "分析失败", "计算失败。\n%s" % e)

    def _do_cancel(self):
        # parallel: cooperative flag (picked up on next poll). single/fast run
        # on the main thread and can't be interrupted.
        if getattr(self, "_par_timer", None) is not None and self._par_timer.isActive():
            self._par_cancel = True
            self.phase_label.setText("正在取消…")
        else:
            self.phase_label.setText("当前计算模式无法中途取消。")

    def _set_busy(self, busy, phase=""):
        self._computing = busy
        self._lock_inputs(busy)
        self.calc_btn.setEnabled(not busy)
        self.save_btn.setEnabled(not busy and self._last is not None)
        self.pdf_btn.setEnabled(not busy and self._last is not None)
        self.cancel_btn.setVisible(busy)
        self.prog.setVisible(busy)
        if busy:
            self.prog.setValue(0)
        self.phase_label.setVisible(busy or bool(phase))
        if phase:
            self.phase_label.setText(phase)

    def _finish(self, payload):
        from . import engines
        m = payload["matrix"]
        bbox = payload["bbox"]; ls = payload["layers"]; bias = payload["bias"]
        label = payload["label"]; mode_note = payload["mode_note"]
        tile = payload["tile"]
        extent = (bbox[0], bbox[2], bbox[1], bbox[3])
        title = "窗口 %g × %g µm    单边偏置 %g µm" % (tile[0], tile[1], bias)
        edges = engines.tile_edges(bbox, *tile)
        self.canvas.set_density(m, extent, title, edges)
        # click/drag readouts now come from the matrix (instant); no slow region build.
        self.canvas.local_density_fn = None
        avg = float(np.mean(m)) * 100.0
        mx = float(np.max(m)) * 100.0
        mn = float(np.min(m)) * 100.0
        ls_str = _fmt_list(ls)
        cov = _coverage_from_matrix(m, bbox, payload["tw"], payload["th"])
        self.statcard.set_values(cov="%.9g%%" % cov, avg="%.6g%%" % avg,
                                 min="%.6g%%" % mn, max="%.6g%%" % mx)
        self.statcard.setToolTip("分析图层 %s · 单边偏置 %g µm" % (ls_str, bias))
        # _last keeps window/step keys (= tile) only so PNG/PDF export still works
        self._last = dict(matrix=m, extent=extent, layers=ls, window=tile,
                          step=tile, bbox=bbox, bias=bias,
                          avg=avg, mx=mx, mn=mn, cov=cov, mode_note=mode_note, label=label)
        self._set_busy(False, "计算完成")
        _status("LayoutCheck Density: done — avg %.2f%%, peak %.2f%% (exact)" % (avg, mx))
        _log("calc done OK")

    def closeEvent(self, ev):
        if getattr(self, "_computing", False):
            ev.ignore()
            return
        try:
            t = getattr(self, "_par_timer", None)
            if t is not None and t.isActive():
                self._par_cancel = True
                t.stop()
        except Exception:
            pass
        QDialog.closeEvent(self, ev)

    def _save_image(self):
        from . import report
        if not self._last:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出密度热图", "density.png",
                                              "PNG (*.png)")
        if not path:
            return
        d = self._last
        try:
            report.save_density_png(
                path, d["matrix"], d["extent"], d["label"], d["layers"],
                d["window"], d["step"], d["bbox"], bias_um=d["bias"],
                avg=d["avg"], mx=d["mx"], mn=d["mn"], cov=d["cov"],
                mode_note=d["mode_note"])
            QMessageBox.information(self, "已保存", "图像已保存到\n%s" % path)
        except Exception as e:
            _log("save image failed: %r" % e)
            QMessageBox.critical(self, "分析失败", "保存失败。\n%s" % e)

    def _export_pdf(self):
        from . import report
        if not self._last:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出密度报告", "density_report.pdf",
                                              "PDF (*.pdf)")
        if not path:
            return
        d = self._last
        try:
            report.export_density_pdf(
                path, d["matrix"], d["extent"], d["label"], d["layers"],
                d["window"], d["step"], d["bbox"], bias_um=d["bias"],
                avg=d["avg"], mx=d["mx"], mn=d["mn"], cov=d["cov"],
                mode_note=d["mode_note"])
            QMessageBox.information(self, "已导出", "报告已导出到\n%s" % path)
        except Exception as e:
            _log("export pdf failed: %r" % e)
            QMessageBox.critical(self, "分析失败", "导出失败。\n%s" % e)


class AreaDialog(_AnalysisPage):
    def __init__(self, source_fn, parent=None, embedded=False):
        metrics = [("ratio", "目标 / 基准"), ("ta", "目标面积"), ("ba", "基准面积")]
        super().__init__(source_fn, parent, embedded, "面积占比", metrics)
        self._last_area = None
        self._area_timer = None
        self._area_par = None
        self._area_cancel = False
        self.tl = self._layer_field("目标图层 · 分子", 97)
        self.bl = self._layer_field("基准图层 · 分母", 97)
        self._range_fields()

        self.toolbar.addWidget(_section("覆盖率对照"), 1)
        self.area_view = QComboBox()
        self.area_view.addItems(["目标与基准", "仅目标图层", "仅基准图层"])
        self.area_view.setAccessibleName("覆盖率图显示模式")
        self.toolbar.addWidget(self.area_view)
        self.apdf_btn = self._export_button("导出 PDF", self._export_pdf)
        self.area_canvas = AreaCoverageWidget()
        self.figure.addWidget(self.area_canvas, 1)
        self.area_status = QLabel("移动鼠标可读取所在窗口的目标、基准覆盖率和面积占比。")
        self.area_status.setWordWrap(True)
        self.area_status.setObjectName("Readout")
        self.figure.addWidget(self.area_status)
        self.area_canvas.status_cb = self.area_status.setText
        self.area_view.currentIndexChanged.connect(self.area_canvas.set_mode)
        self._use_current()

    def _reset_result(self):
        self._last_area = None
        self.area_canvas.target_matrix = self.area_canvas.base_matrix = self.area_canvas.extent = None
        self.area_canvas._target_img = self.area_canvas._base_img = None
        self.area_canvas.update()
        self._clear_readout()
        self._set_busy(False)
        self.area_status.setText("移动鼠标可读取所在窗口的目标、基准覆盖率和面积占比。")

    def _set_source(self, src):
        self.example_bar.hide()
        self._src = src
        self._reset_result()
        if not src:
            self.src_label.setText("尚未选择版图")
            self.src_label.setToolTip("")
            self.tl.populate([])
            self.bl.populate([])
            self.bbox_e.clear()
            self._auto = None
            return
        layout, cell, dbu, label, path, cellname = src
        self._path = path or ""
        self._cellname = cellname or ""
        self._set_source_label(path, label, cellname)
        layers = _layers_of(layout)
        self.tl.populate(layers); self.bl.populate(layers)
        bb = cell.bbox()
        previous = getattr(self, "_auto", None)
        self._auto = (bb.left * dbu, bb.bottom * dbu, bb.right * dbu, bb.top * dbu)
        _update_bounds(self.bbox_e, previous, self._auto)

    def _use_current(self):
        try:
            self._set_source(self.source_fn())
            self._source_is_current = True
        except Exception as e:
            QMessageBox.warning(self, "KLayout", "无法读取当前版图。\n%s" % e)

    def _open_file(self):
        try:
            import pya
        except Exception:
            import klayout.db as pya
        path, _ = QFileDialog.getOpenFileName(self, "选择版图", "", "版图 (*.gds *.gds2 *.gdsii *.gds.gz *.oas *.oasis);;所有文件 (*.*)")
        if not path:
            return
        try:
            lay = pya.Layout(); lay.read(path)
            import os
            tc = lay.top_cell()
            self._set_source((lay, tc, lay.dbu, os.path.basename(path), path, tc.name))
            self._source_is_current = False
        except Exception as e:
            QMessageBox.critical(self, "分析失败", "读取版图失败。\n%s" % e)

    def _calculate(self):
        from . import engines
        if getattr(self, "_computing", False):
            return
        if self._source_is_current:
            self._src = self.source_fn()
        if not self._src:
            QMessageBox.warning(self, "面积占比", "请先选择版图。"); return
        layout, cell, dbu, label, path, cellname = self._src
        t = self.tl.checked(); bs = self.bl.checked()
        if not t or not bs:
            QMessageBox.warning(self, "面积占比", "请分别勾选目标图层和基准图层。"); return
        bbox = _input_bbox(self.bbox_e, getattr(self, "_auto", None))
        if bbox is None or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
            QMessageBox.warning(self, "面积占比", "分析范围无效，请检查坐标。"); return
        try:
            bias = float(self.bias_e.text())
            if not np.isfinite(bias):
                raise ValueError
        except Exception:
            QMessageBox.warning(self, "面积占比", "单边偏置需要填写数值。"); return

        tile_w, tile_h, nx, ny = engines.area_visual_tile_size(bbox, dbu)
        py = None
        if path and (nx * ny) >= PARALLEL_THRESHOLD:
            try:
                py = engines.find_klayout_python()
            except Exception:
                py = None
        _log("area params: target=%s base=%s bbox=%s tile=(%s,%s) bias=%s parallel=%s" %
             (t, bs, bbox, tile_w, tile_h, bias, bool(py)))
        if py:
            try:
                self._calculate_area_parallel(
                    path, cellname, t, bs, bbox, bias, tile_w, tile_h,
                    nx, ny, py, label, layout, cell, dbu)
                return
            except Exception as exc:
                _log("area parallel launch failed (%r) -> single fallback" % exc)
        self._calculate_area_single(layout, cell, dbu, t, bs, bbox, bias,
                                    tile_w, tile_h, label)

    def _area_progress(self, progress, label=None):
        try:
            if label:
                self.phase_label.setText(label)
            self.prog.setValue(int(progress)); self.prog.repaint()
            self.phase_label.repaint()
        except Exception:
            pass

    def _calculate_area_single(self, layout, cell, dbu, target_layers,
                               base_layers, bbox, bias, tile_w, tile_h, label):
        from . import engines
        self._set_busy(True, "正在计算面积…")
        try:
            result = engines.compute_area_tiles_from_layout(
                layout, cell, dbu, target_layers, base_layers, bbox=bbox,
                bias_um=bias, tile_w=tile_w, tile_h=tile_h,
                progress_callback=self._area_progress)
        except Exception as exc:
            _log("area single EXCEPTION: %r" % exc)
            self._set_busy(False)
            QMessageBox.critical(self, "分析失败", "计算失败。\n%s" % exc)
            return
        result.update(t=target_layers, bs=base_layers, bbox=bbox,
                      bias=bias, label=label, dbu=dbu)
        self._finish_area(result)

    def _calculate_area_parallel(self, path, cellname, target_layers,
                                 base_layers, bbox, bias, tile_w, tile_h,
                                 nx, ny, python_exe, label, layout, cell, dbu):
        """Launch area row-slabs and let Qt's event loop poll their results."""
        from . import engines
        from PyQt5.QtCore import QTimer
        import numpy as np
        import os as _os
        import tempfile as _tempfile
        import shutil as _shutil

        self._set_busy(True, "正在启动面积计算进程…")
        edges = [edge for edge in
                 engines._row_slab_edges(ny, engines._default_workers())
                 if edge[1] > edge[0]]
        tmp = _tempfile.mkdtemp(prefix="siph_area_par_")
        worker_py = engines._write_area_worker_script(tmp)
        procs = []
        try:
            for i, (r0, r1) in enumerate(edges):
                spec = engines._make_area_slab_spec(
                    path, cellname, target_layers, base_layers, bbox,
                    tile_w, tile_h, bias, r0, r1)
                spec_path = _os.path.join(tmp, "s%d.json" % i)
                result_path = _os.path.join(tmp, "r%d.json" % i)
                proc = engines._launch_slab(
                    python_exe, worker_py, spec, spec_path, result_path)
                procs.append((proc, r0, r1, result_path))
        except Exception:
            for proc, _r0, _r1, _rp in procs:
                try:
                    proc.terminate()
                except Exception:
                    pass
            _shutil.rmtree(tmp, ignore_errors=True)
            raise

        self._area_par = dict(
            procs=procs, n=len(procs), nx=nx, ny=ny, tmp=tmp,
            target=np.zeros((ny, nx), np.float32),
            base=np.zeros((ny, nx), np.float32),
            target_area_dbu2=0, base_area_dbu2=0, worker_dbu=None, errors=[],
            ctx=dict(t=target_layers, bs=base_layers, bbox=bbox, bias=bias,
                     tile_w=tile_w, tile_h=tile_h, label=label,
                     layout=layout, cell=cell, dbu=dbu))
        self._area_cancel = False
        self._area_timer = QTimer(self)
        self._area_timer.timeout.connect(self._poll_area_parallel)
        self._area_timer.start(100)

    def _end_area_parallel(self):
        try:
            if self._area_timer is not None:
                self._area_timer.stop()
        except Exception:
            pass
        if self._area_par:
            for proc, _r0, _r1, _rp in self._area_par.get("procs", []):
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=1)
                except Exception:
                    pass
                try:
                    if proc.stderr is not None:
                        proc.stderr.close()
                except Exception:
                    pass
        tmp = self._area_par.get("tmp") if self._area_par else None
        if tmp:
            try:
                import shutil as _shutil
                _shutil.rmtree(tmp, ignore_errors=True)
            except Exception:
                pass

    def _poll_area_parallel(self):
        from . import engines
        import numpy as np
        try:
            par = self._area_par
            if not par:
                return
            if self._area_cancel:
                for proc, _r0, _r1, _rp in par["procs"]:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                self._end_area_parallel()
                self._set_busy(False, "已取消")
                _status("LayoutCheck Area: cancelled.")
                return

            remaining = []
            for proc, r0, r1, result_path in par["procs"]:
                if proc.poll() is None:
                    remaining.append((proc, r0, r1, result_path))
                    continue
                stderr = engines._read_stderr(proc)
                try:
                    if proc.stderr is not None:
                        proc.stderr.close()
                except Exception:
                    pass
                kind, payload = engines._read_slab_result(result_path)
                if kind != "OK":
                    detail = (payload or "").strip()
                    if not detail or detail == "ALIVE":
                        detail = "worker did not finish (rc=%s). stderr: %s" % (
                            proc.returncode, (stderr or "(empty)")[:400])
                    elif stderr:
                        detail += " | stderr: " + stderr[:200]
                    par["errors"].append("rows %d-%d: %s" %
                                         (r0, r1, detail[:500]))
                    continue
                try:
                    obj = engines._decode_slab(payload.strip())
                    target = np.asarray(obj["target"], dtype=np.float32)
                    base = np.asarray(obj["base"], dtype=np.float32)
                    expected = (r1 - r0, par["nx"])
                    if target.shape != expected or base.shape != expected:
                        raise ValueError("unexpected result shape %s / %s" %
                                         (target.shape, base.shape))
                    par["target"][r0:r1, :] = target
                    par["base"][r0:r1, :] = base
                    worker_dbu = float(obj["dbu"])
                    if par["worker_dbu"] is None:
                        par["worker_dbu"] = worker_dbu
                    elif abs(par["worker_dbu"] - worker_dbu) > 1e-15:
                        raise ValueError("worker DBU mismatch")
                    par["target_area_dbu2"] += float(obj["target_area_dbu2"])
                    par["base_area_dbu2"] += float(obj["base_area_dbu2"])
                except Exception as exc:
                    par["errors"].append("rows %d-%d decode: %s" %
                                         (r0, r1, exc))

            par["procs"] = remaining
            done = par["n"] - len(remaining)
            self.prog.setValue(int(100 * done / max(1, par["n"])))
            self.phase_label.setText("完成面积分区 %d / %d" %
                                     (done, par["n"]))
            if remaining:
                return

            self._end_area_parallel()
            ctx = par["ctx"]
            if par["errors"]:
                # Never present a partial matrix as a valid area result.
                _log("area workers failed -> single fallback: %s" %
                     " | ".join(par["errors"][:3]))
                self.phase_label.setText("并行任务失败，正在重试…")
                self._calculate_area_single(
                    ctx["layout"], ctx["cell"], ctx["dbu"], ctx["t"], ctx["bs"],
                    ctx["bbox"], ctx["bias"], ctx["tile_w"], ctx["tile_h"],
                    ctx["label"])
                return

            if par["worker_dbu"] is None:
                raise RuntimeError("Area workers returned no DBU")
            factor = par["worker_dbu"] * par["worker_dbu"]
            target_area = par["target_area_dbu2"] * factor
            base_area = par["base_area_dbu2"] * factor
            ratio = (target_area / base_area * 100.0) if base_area > 0 else 0.0
            self._finish_area(dict(
                t=ctx["t"], bs=ctx["bs"], bbox=ctx["bbox"], bias=ctx["bias"],
                label=ctx["label"], dbu=ctx["dbu"], tile_w=ctx["tile_w"],
                tile_h=ctx["tile_h"], target_matrix=par["target"],
                base_matrix=par["base"], target_area=target_area,
                base_area=base_area, ratio=ratio))
        except Exception as exc:
            _log("area poll EXCEPTION: %r" % exc)
            self._end_area_parallel()
            self._set_busy(False)
            QMessageBox.critical(self, "分析失败", "计算失败。\n%s" % exc)

    def _do_cancel(self):
        if self._area_timer is not None and self._area_timer.isActive():
            self._area_cancel = True
            self.phase_label.setText("正在取消…")
        else:
            self.phase_label.setText("当前计算模式无法中途取消。")

    def _set_busy(self, busy, phase=""):
        self._computing = busy
        self._lock_inputs(busy)
        self.calc_btn.setEnabled(not busy)
        self.apdf_btn.setEnabled(not busy and self._last_area is not None)
        self.cancel_btn.setVisible(busy)
        self.prog.setVisible(busy)
        if busy:
            self.prog.setValue(0)
        self.phase_label.setVisible(busy or bool(phase))
        if phase:
            self.phase_label.setText(phase)

    def _finish_area(self, payload):
        target_layers = payload["t"]; base_layers = payload["bs"]
        bbox = payload["bbox"]; bias = payload["bias"]; label = payload["label"]
        target_area = payload["target_area"]; base_area = payload["base_area"]
        ratio = payload["ratio"]
        target_matrix = payload["target_matrix"]
        base_matrix = payload["base_matrix"]
        target_text = _fmt_list(target_layers); base_text = _fmt_list(base_layers)
        ratio_text = ("%.10g%%" % ratio) if base_area else "n/a"
        self.statcard.set_values(ratio=ratio_text, ta="%.12g µm²" % target_area, ba="%.12g µm²" % base_area)
        self.statcard.setToolTip("目标 %s · 基准 %s · 单边偏置 %g µm" % (target_text, base_text, bias))
        extent = (bbox[0], bbox[2], bbox[1], bbox[3])
        from .engines import tile_edges
        edges = tile_edges(bbox, payload["tile_w"], payload["tile_h"])
        self.area_canvas.set_coverage(target_matrix, base_matrix, extent, edges)
        self._last_area = dict(
            gds=label, t_layers=target_layers, b_layers=base_layers,
            ta=target_area, ba=base_area, ratio=ratio, bbox=bbox, bias=bias,
            extent=extent, target_matrix=target_matrix, base_matrix=base_matrix,
            tile_w=payload["tile_w"], tile_h=payload["tile_h"])
        self._set_busy(False, "计算完成")
        _status("LayoutCheck Area: ratio %s (target %.12g µm² / base %.12g µm²)" %
                (ratio_text, target_area, base_area))
        _log("area calc done OK")

    def closeEvent(self, ev):
        if getattr(self, "_computing", False):
            ev.ignore()
            return
        try:
            if self._area_timer is not None and self._area_timer.isActive():
                self._area_cancel = True
                self._area_timer.stop()
        except Exception:
            pass
        QDialog.closeEvent(self, ev)

    def _export_pdf(self):
        from . import report
        if not getattr(self, "_last_area", None):
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出面积报告", "area_report.pdf",
                                              "PDF (*.pdf)")
        if not path:
            return
        data = self._last_area
        try:
            report.export_area_pdf(
                path, data["gds"], data["t_layers"], data["b_layers"],
                data["ta"], data["ba"], data["ratio"], data["bbox"],
                bias_um=data["bias"], extent=data["extent"],
                target_matrix=data["target_matrix"],
                base_matrix=data["base_matrix"],
                tile_size=(data["tile_w"], data["tile_h"]))
            QMessageBox.information(self, "已导出", "报告已导出到\n%s" % path)
        except Exception as exc:
            QMessageBox.critical(self, "分析失败", "导出失败。\n%s" % exc)
