"""JDV jobdeck conversion page for the shared LayoutCheck workbench."""
import json
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QLineEdit, QPushButton, QComboBox, QTreeWidget,
    QTreeWidgetItem, QProgressBar, QVBoxLayout, QHBoxLayout, QHeaderView,
    QFileDialog, QSizePolicy,
)

from . import cache, runner


_STYLE = """
QWidget { color: #23353d; font-size: 15px; }
QFrame#jdvSource, QFrame#jdvFiles, QFrame#jdvRun {
    background: white; border: 1px solid #cdd9da; border-radius: 6px;
}
QLabel#jdvTitle { color: #23484b; font-weight: 600; }
QLabel#jdvHint { color: #536970; font-size: 14px; }
QLabel#jdvStatus { padding: 3px 0; }
QLabel#jdvStatus[error="true"] { color: #a13131; }
QLineEdit, QComboBox { background: white; border: 1px solid #becdd0;
    border-radius: 4px; padding: 5px; min-height: 22px; }
QLineEdit:focus, QComboBox:focus { border-color: #16807b; }
QPushButton { background: white; border: 1px solid #c4d0d2; min-height: 21px;
    padding: 6px 10px; border-radius: 4px; }
QPushButton:hover { background: #edf5f3; border-color: #739c96; }
QPushButton:disabled { color: #8d9c9f; border-color: #dce4e5; }
QPushButton#jdvPrimary { background: #006e66; color: white; border-color: #006e66; font-weight: 600; }
QPushButton#jdvPrimary:disabled { background: #86a6a2; border-color: #86a6a2; }
QTreeWidget { border: 0; alternate-background-color: #f6f9f8; background: white; }
QTreeWidget::item { padding: 5px 3px; }
QTreeWidget::item:selected { background: #d9eeea; color: #174b46; }
QHeaderView::section { background: #edf4f3; border: 0; padding: 7px 5px;
    border-bottom: 1px solid #cdd9da; color: #39565c; }
QProgressBar { border: 0; background: #e1eae9; border-radius: 3px; min-height: 6px; max-height: 6px; }
QProgressBar::chunk { background: #16877b; border-radius: 3px; }
"""


def _source_text(text):
    text = str(text).strip().strip('"').strip("'")
    if text.lower().startswith("file:"):
        url = QUrl(text)
        if url.isLocalFile():
            return url.toLocalFile()
    return text


def _drop_source(mime):
    urls = mime.urls()
    if len(urls) != 1 or not urls[0].isLocalFile():
        return None
    return urls[0].toLocalFile()


def _size_text(size):
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024


class _PathEdit(QLineEdit):
    source_dropped = pyqtSignal(str)
    invalid_drop = pyqtSignal()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        source = _drop_source(event.mimeData())
        if source is None:
            self.invalid_drop.emit()
            event.ignore()
        else:
            event.acceptProposedAction()
            self.source_dropped.emit(source)


class JDVPage(QWidget):
    """Convert in a child process and open the complete mask in KLayout."""

    busy_changed = pyqtSignal(bool)

    def __init__(self, parent=None, bridge=None, open_layout=None):
        super().__init__(parent)
        self.bridge = bridge
        self.open_layout = open_layout
        self._job = None
        self._busy = False
        self._output = None
        self._source = ""
        self._inspection = None
        self._chooser = None
        self._directory = None
        self._view_job = None
        self.setAcceptDrops(True)
        self.setStyleSheet(_STYLE)
        self._setup_ui()
        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.setInterval(500)
        self._typing_timer.timeout.connect(self._submit)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(300)
        self._poll_timer.timeout.connect(self._poll)
        self._view_timer = QTimer(self)
        self._view_timer.setInterval(500)
        self._view_timer.timeout.connect(self._poll_view)
        self.path_input.textEdited.connect(self._path_edited)
        self.path_input.returnPressed.connect(self._submit)

    @property
    def busy(self):
        return self._busy or self._view_job is not None

    def _setup_ui(self):
        page = QVBoxLayout(self)
        page.setContentsMargins(12, 12, 12, 12)
        page.setSpacing(10)
        source = QFrame()
        source.setObjectName("jdvSource")
        source_box = QVBoxLayout(source)
        source_box.setContentsMargins(12, 10, 12, 10)
        title = QLabel("JDV 文件或目录")
        title.setObjectName("jdvTitle")
        source_box.addWidget(title)
        source_row = QHBoxLayout()
        self.path_input = _PathEdit()
        self.path_input.setAccessibleName("JDV 文件或目录路径")
        self.path_input.setPlaceholderText("粘贴路径或拖入目录，自动识别 JB 并拼接完整 mask")
        self.path_input.setClearButtonEnabled(True)
        self.path_input.source_dropped.connect(self.set_source)
        self.path_input.invalid_drop.connect(self._invalid_drop)
        source_row.addWidget(self.path_input, 1)
        self.file_button = QPushButton("选择文件…")
        self.file_button.clicked.connect(lambda: self._browse(False))
        source_row.addWidget(self.file_button)
        self.folder_button = QPushButton("选择目录…")
        self.folder_button.clicked.connect(lambda: self._browse(True))
        source_row.addWidget(self.folder_button)
        source_box.addLayout(source_row)
        hint = QLabel("按 JB 的放置、阵列和变换拼接，结果默认保存到 JB 所在文件夹，完成后自动在 KLayout 打开。同名结果自动覆盖。")
        hint.setObjectName("jdvHint")
        hint.setWordWrap(True)
        source_box.addWidget(hint)
        page.addWidget(source)

        self.job_picker = QWidget()
        choose_row = QHBoxLayout(self.job_picker)
        choose_row.setContentsMargins(0, 0, 0, 0)
        choose_row.addWidget(QLabel("选择 JB"))
        self.job_combo = QComboBox()
        self.job_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.job_combo.setMinimumContentsLength(12)
        self.job_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.job_combo.currentIndexChanged.connect(
            lambda: self.job_combo.setToolTip(self.job_combo.currentData() or ""))
        choose_row.addWidget(self.job_combo, 1)
        self.choose_button = QPushButton("拼接所选 JB")
        self.choose_button.setObjectName("jdvPrimary")
        self.choose_button.clicked.connect(self._choose_job)
        choose_row.addWidget(self.choose_button)
        self.job_picker.hide()
        page.addWidget(self.job_picker)

        files = QFrame()
        files.setObjectName("jdvFiles")
        files_box = QVBoxLayout(files)
        files_box.setContentsMargins(10, 10, 10, 8)
        self.summary = QLabel("等待选择 JDV 数据")
        self.summary.setObjectName("jdvTitle")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        files_box.addWidget(self.summary)
        self.file_list = QTreeWidget()
        self.file_list.setAccessibleName("JB 引用的分片")
        self.file_list.setColumnCount(3)
        self.file_list.setHeaderLabels(["JB 引用", "分片文件", "大小"])
        self.file_list.setRootIsDecorated(False)
        self.file_list.setAlternatingRowColors(True)
        self.file_list.setUniformRowHeights(True)
        self.file_list.setMinimumHeight(70)
        header = self.file_list.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setStretchLastSection(False)
        files_box.addWidget(self.file_list, 1)
        self.boundary_note = QLabel("按 mask 尺度显示曝光图形，标题为检查注释。放置依据分片声明的 BORDER，轮廓线用于定位。")
        self.boundary_note.setObjectName("jdvHint")
        self.boundary_note.setWordWrap(True)
        self.boundary_note.hide()
        files_box.addWidget(self.boundary_note)
        self.result_label = QLabel()
        self.result_label.setObjectName("jdvHint")
        self.result_label.setTextFormat(Qt.PlainText)
        self.result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_label.setWordWrap(True)
        self.result_label.hide()
        files_box.addWidget(self.result_label)
        page.addWidget(files, 1)

        footer = QFrame()
        footer.setObjectName("jdvRun")
        footer_box = QVBoxLayout(footer)
        footer_box.setContentsMargins(12, 8, 12, 10)
        self.status = QLabel("粘贴路径后自动开始，也可按 Enter。")
        self.status.setObjectName("jdvStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        footer_box.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        footer_box.addWidget(self.progress)
        actions = QHBoxLayout()
        actions.addStretch()
        self.retry_button = QPushButton("重新拼接")
        self.retry_button.clicked.connect(self._retry)
        self.retry_button.setEnabled(False)
        actions.addWidget(self.retry_button)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        actions.addWidget(self.cancel_button)
        self.output_folder_button = QPushButton("任务文件夹")
        self.output_folder_button.setToolTip("查看本次任务的日志和诊断文件")
        self.output_folder_button.clicked.connect(self._open_directory)
        self.output_folder_button.setEnabled(False)
        actions.addWidget(self.output_folder_button)
        self.open_button = QPushButton("在 KLayout 打开")
        self.open_button.setObjectName("jdvPrimary")
        self.open_button.clicked.connect(self._open_output)
        self.open_button.setEnabled(False)
        actions.addWidget(self.open_button)
        footer_box.addLayout(actions)
        page.addWidget(footer)

    def _set_message(self, text, error=False):
        self.status.setText(str(text))
        self.status.setProperty("error", error)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _set_busy(self, busy):
        changed = busy != self._busy
        self._busy = busy
        self.path_input.setReadOnly(busy)
        self.path_input.setEnabled(not busy)
        self.file_button.setEnabled(not busy)
        self.folder_button.setEnabled(not busy)
        self.choose_button.setEnabled(not busy)
        self.job_combo.setEnabled(not busy)
        self.cancel_button.setVisible(busy and self._view_job is None)
        self.cancel_button.setEnabled(busy and self._view_job is None)
        self.progress.setVisible(busy)
        self.retry_button.setEnabled(not busy and bool(self._source))
        self.open_button.setEnabled(not busy and self._view_job is None and self._output is not None)
        if changed:
            self.busy_changed.emit(busy)

    def _path_edited(self):
        self._typing_timer.start()

    def set_source(self, path):
        if self.busy:
            self._set_message("正在打开完整 mask，请等待 KLayout 确认。"
                              if self._view_job is not None else
                              "正在拼接，请先取消当前任务再选择其他数据。")
            return
        self.path_input.setText(_source_text(path))
        self._submit()

    def _submit(self):
        self._typing_timer.stop()
        if self.busy:
            return
        source = _source_text(self.path_input.text())
        if not source:
            return
        self.path_input.setText(source)
        self._source = source
        self.job_picker.hide()
        self.job_combo.clear()
        self._start()

    def _choose_job(self):
        if self.job_combo.currentData():
            self._start(self.job_combo.currentData())

    def _retry(self):
        if self.job_picker.isVisible() and self.job_combo.currentData():
            self._choose_job()
        else:
            self._submit()

    def _start(self, jobdeck=None):
        if self.busy:
            return
        if self._directory is not None:
            cache.unpin(self._directory, owner="ui")
            cache.cleanup()
        self._output = None
        self._inspection = None
        self._view_timer.stop()
        self._view_job = None
        self._directory = None
        self.output_folder_button.setText("任务文件夹")
        self.output_folder_button.setToolTip("查看本次任务的日志和诊断文件")
        self.output_folder_button.setEnabled(False)
        self.file_list.clear()
        self.result_label.hide()
        self.boundary_note.hide()
        self.summary.setText("正在识别 JB 与分片文件")
        self.summary.setToolTip("")
        self.progress.setRange(0, 0)
        self._set_message("正在读取 JDV 数据…")
        self._set_busy(True)
        try:
            self._job = runner.start(self._source, jobdeck=jobdeck)
            self._directory = Path(self._job.directory)
            self.output_folder_button.setEnabled(True)
        except Exception as exc:
            self._set_busy(False)
            self.summary.setText("JDV 任务未启动")
            self._set_message(str(exc), error=True)
            return
        self._poll_timer.start()

    def _show_inspection(self, inspection):
        if inspection == self._inspection:
            return
        self._inspection = inspection
        self.file_list.clear()
        for pattern in inspection.get("patterns", []):
            file = str(pattern.get("file") or "")
            item = QTreeWidgetItem([
                str(pattern.get("reference") or ""), Path(file).name,
                _size_text(pattern.get("bytes")),
            ])
            item.setToolTip(1, file)
            self.file_list.addTopLevelItem(item)
        self._render_summary()
        note = "按 mask 尺度显示曝光图形，标题为检查注释。放置依据分片声明的 BORDER，轮廓线用于定位。"
        levels = inspection.get("available_levels", [])
        if len(levels) > 1:
            cells = "、".join(f"MASK_L{level}" for level in levels)
            note += f" 在 KLayout 单元列表中右键 {cells}，选择“设为顶层”切换。"
        self.boundary_note.setText(note)
        self.boundary_note.setToolTip("设为顶层 · Show as Top" if len(levels) > 1 else "")
        self.boundary_note.setVisible(bool(inspection.get("warnings")) or len(levels) > 1)

    def _render_summary(self, completed=False):
        inspection = self._inspection
        if inspection is None:
            return
        jobdeck = Path(inspection.get("jobdeck") or self._source).name
        fragments = len(inspection.get("patterns", []))
        placements = inspection.get("placements", 0)
        size = _size_text(inspection.get("total_bytes"))
        text = f"{jobdeck}  ·  {fragments} 个分片  ·  {placements} 次放置  ·  {size}"
        titles = inspection.get("level_titles", {})
        available = []
        for level in inspection.get("available_levels", []):
            names = titles.get(str(level), [])
            available.append(f"L{level}" + (f"（{'、'.join(names)}）" if names else ""))
        scope = [(("已拼接 " if completed else "将拼接 ") + "、".join(available))] if available else []
        missing = []
        for excluded in inspection.get("excluded_levels", []):
            level = excluded["level"]
            references = excluded.get("missing_references", [])
            scope.append(f"L{level} 缺 {len(references)} 个文件，未生成")
            missing.append(f"L{level} 缺少文件\n" + "\n".join(references))
        if scope:
            text += "\n" + "；".join(scope)
        self.summary.setText(text)
        self.summary.setToolTip("\n\n".join(missing))

    def _poll(self):
        try:
            result = self._job.poll()
        except Exception as exc:
            self._set_message(str(exc), error=True)
            self.cancel()
            return
        if result.get("inspection"):
            self._show_inspection(result["inspection"])
        state = result.get("state", "running")
        self._set_message(result.get("message", "正在拼接…"), error=state == "error")
        self.status.setToolTip(str(result.get("details") or ""))
        value = result.get("progress")
        if isinstance(value, (float, int)):
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, int(value))))
        if state in ("running", "cancelling"):
            self.cancel_button.setEnabled(state != "cancelling")
            return
        self._poll_timer.stop()
        self._job = None
        self._set_busy(False)
        if state == "choose_job":
            self.job_combo.clear()
            for path in result.get("jobdecks", []):
                self.job_combo.addItem(Path(path).name, str(path))
            self.job_picker.show()
            self.summary.setText(f"找到 {self.job_combo.count()} 个 JB，请选择本次需要拼接的作业。")
            self.choose_button.setEnabled(self.job_combo.count() > 0)
        elif state == "done":
            self._complete(result)
        elif state == "error" and self._inspection is None:
            self.summary.setText("JDV 识别失败")
        elif state == "cancelled":
            self._set_message("已取消。")

    def _complete(self, result):
        output = result.get("output")
        if not output or not Path(output).is_file():
            self._set_message("拼接进程已结束，但结果文件不存在。", error=True)
            return
        self._output = Path(output)
        self.output_folder_button.setText("输出文件夹")
        self.output_folder_button.setToolTip(str(self._output.parent))
        self.output_folder_button.setEnabled(True)
        self._render_summary(completed=True)
        self.result_label.setText(f"完整 mask  ·  {self._output.name}")
        self.result_label.setToolTip(str(self._output))
        self.result_label.show()
        self.open_button.setEnabled(True)
        self._set_message("拼接完成，正在 KLayout 打开完整 mask。")
        self._open_output()

    def _open_output(self):
        if self._output is None or self._view_job is not None:
            return
        try:
            if self.open_layout is not None:
                self.open_layout(self._output)
                self._set_message("完整 mask 已在 KLayout 打开。")
            else:
                if "." in __package__:
                    from .. import drc_workflow as workflow
                else:
                    import drc_workflow as workflow
                self._view_job = Path(workflow.show_layout(self._output, self.bridge, readonly=True))
                self.progress.setRange(0, 0)
                self._set_busy(True)
                self._set_message("拼接完成，等待 KLayout 打开完整 mask…")
                self._view_timer.start()
        except Exception as exc:
            self._set_message(f"拼接完成，打开 KLayout 失败。{exc}", error=True)

    def _poll_view(self):
        if self._view_job is None:
            return
        try:
            result = json.loads((self._view_job / "status.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        state = result.get("state")
        if state not in ("done", "error"):
            return
        self._view_timer.stop()
        self._view_job = None
        self._set_busy(False)
        if state == "error":
            self._set_message("打开 KLayout 失败。" + str(result.get("message") or "请重试。"), error=True)
        else:
            self._set_message("完整 mask 已在 KLayout 打开。")

    def _open_directory(self):
        directory = self._output.parent if self._output is not None else self._directory
        if directory is not None:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
                self._set_message("无法打开文件夹。" + str(directory), error=True)

    def cancel(self):
        self._typing_timer.stop()
        if self._job is not None and self.busy:
            try:
                self._job.cancel()
            except Exception as exc:
                self._set_message(f"取消失败。{exc}", error=True)
            else:
                self.cancel_button.setEnabled(False)
                self._set_message("正在取消，等待后台进程退出…")

    def shutdown(self):
        self._typing_timer.stop()
        if self.busy:
            self.cancel()
            return False
        if self._chooser is not None:
            self._chooser.reject()
        self._view_timer.stop()
        return True

    def closeEvent(self, event):
        if self.shutdown():
            event.accept()
        else:
            event.ignore()

    def _browse(self, folder):
        if self.busy:
            return
        self._typing_timer.stop()
        if self._chooser is not None:
            self._chooser.raise_()
            return
        chooser = QFileDialog(self, "选择 JDV 目录" if folder else "选择 JB 文件")
        chooser.setOption(QFileDialog.DontUseNativeDialog)
        chooser.setFileMode(QFileDialog.Directory if folder else QFileDialog.ExistingFile)
        if folder:
            chooser.setOption(QFileDialog.ShowDirsOnly)
        else:
            chooser.setNameFilter("JB 作业文件 (*.JB *.jb);;所有文件 (*)")
        self._chooser = chooser
        chooser.fileSelected.connect(self.set_source)
        chooser.finished.connect(self._chooser_closed)
        chooser.open()

    def _chooser_closed(self):
        chooser = self._chooser
        self._chooser = None
        if chooser is not None:
            chooser.deleteLater()

    def _invalid_drop(self):
        self._set_message("请一次拖入一个本地文件或目录。", error=True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        source = _drop_source(event.mimeData())
        if source is None:
            self._invalid_drop()
            event.ignore()
        else:
            event.acceptProposedAction()
            self.set_source(source)
