"""Standalone rule editor shared by the Windows launcher and KLayout menu."""
import argparse
import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

if __package__:
    from .rules import CHECK_TYPES, RuleModel, LYDrcGenerator, available_relations, default_relation, default_report_message
    from .diagrams import RuleDiagramWidget
    from .suite_dialog import PresetDialog, publish_suite
    from .example_library import open_example_files
    from . import drc_workflow as workflow
else:
    from rules import CHECK_TYPES, RuleModel, LYDrcGenerator, available_relations, default_relation, default_report_message
    from diagrams import RuleDiagramWidget
    from suite_dialog import PresetDialog, publish_suite
    from example_library import open_example_files
    import drc_workflow as workflow
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QListWidget, QListWidgetItem,
    QLineEdit, QComboBox, QCheckBox, QDoubleSpinBox,
    QFrame, QSplitter, QScrollArea, QMessageBox, QFileDialog,
    QGridLayout, QGroupBox, QPlainTextEdit, QDialog, QDialogButtonBox,
    QInputDialog, QMenu, QTabWidget, QBoxLayout, QSizePolicy, QButtonGroup, QShortcut,
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon, QKeySequence

APP_STYLESHEET = """
QMainWindow, QWidget#workspace, QWidget#drcPage { background: #f2f5f7; }
QWidget { font-family: "Segoe UI", "Microsoft YaHei UI"; font-size: 15px; color: #223540; }
QFrame#navigation { background: #ffffff; border-bottom: 1px solid #cdd9dd; }
QLabel#brand { color: #18334a; font-size: 22px; font-weight: bold; }
QFrame#navRule { background: #d6dfe3; border: none; }
QPushButton#toolNav { padding: 8px 18px; border: 1px solid transparent; background: transparent;
                      color: #425965; font-weight: bold; border-radius: 5px; }
QPushButton#toolNav:hover { background: #edf4f3; }
QPushButton#toolNav:checked { background: #daefea; color: #075b50; border-color: #bddbd3; }
QTabWidget::pane { border: 0; background: white; }
QTabWidget#pages::pane { border: 0; background: transparent; }
QTabBar::tab { padding: 10px 22px; margin: 0 3px 0 0; border-bottom: 3px solid transparent;
               color: #495c68; background: transparent; }
QTabBar::tab:selected { color: #006861; border-bottom: 3px solid #007e76; font-weight: bold; }
QTabBar::tab:hover { background: #e7f1f0; }
QLineEdit, QComboBox, QDoubleSpinBox, QPlainTextEdit, QListWidget {
    border: 1px solid #c3ced5; border-radius: 4px; background: white; padding: 4px; }
QListWidget#rules { border: none; padding: 0; }
QListWidget::item { padding: 6px 5px; }
QListWidget::item:selected { color: #144641; background: #dceeea; }
QPushButton { background: white; border: 1px solid #c3ced5; border-radius: 4px; padding: 6px 11px; }
QPushButton:hover { background: #eef5f4; border-color: #72958f; }
QPushButton#primaryBtn { color: white; background: #006e66; border-color: #006e66; font-weight: bold; padding: 6px 18px; }
QPushButton#primaryBtn:hover { background: #005951; }
QPushButton#primaryBtn:disabled { color: #eff3f4; background: #889b9e; border-color: #889b9e; }
QPushButton:disabled {color: #92a0aa; }
QLabel#sectionTitle { font-size: 19px; font-weight: bold; }
QLabel#minorTitle { color: #536b79; font-weight: bold; }
QLabel#smallNote { color: #536b79; }
QLabel#countChip { color: #176859; background: #e7f4ef; padding: 2px 6px; border-radius: 3px; }
QFrame#surface { background: white; border: 1px solid #cedae0; border-radius: 7px; }
QFrame#divider { background: #dfE6e9; border: none; }
QPlainTextEdit#rubyCode { color: #e4eff4; background: #203341; border: 0; padding: 10px;
                         font-family: Consolas, monospace; }
QLineEdit:focus, QComboBox:focus, QListWidget:focus { border-color: #428d82; }
QGroupBox { margin-top: 12px; padding: 10px 7px 6px; border: 1px solid #d3dce1; border-radius: 4px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
QSplitter::handle { background: transparent; }
QStatusBar { color: #425d69; background: #f2f5f7; }
QWidget#ruleForm { background: #ffffff; }
QLabel#ruleDescription { color: #536a75; }
QFrame#ruleDiagramCard { background: #f3f7f9; border: 1px solid #d8e2e7; border-radius: 6px; }
QFrame#reportCard { background: #eef6f4; border: 1px solid #c6dbd5; border-radius: 6px; }
QLabel#reportText { color: #164d42; padding: 2px 0; }
"""

class RuleListWidget(QListWidget):
    """Custom list widget with modern styling for rule cards"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSpacing(2)


class RuleEditPanel(QWidget):
    """Right panel — edit a single rule"""
    rule_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rule: Optional[RuleModel] = None
        self._building = False
        self._layer_inputs: list[QLineEdit] = []
        self._param_widgets: dict = {}  # key -> (QComboBox, QLineEdit)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.form_widget = QWidget()
        self.form_widget.setObjectName("ruleForm")
        form = QVBoxLayout(self.form_widget)
        form.setContentsMargins(14, 10, 14, 12)
        form.setSpacing(12)

        identity = QGridLayout()
        identity.setHorizontalSpacing(12)
        identity.setVerticalSpacing(3)
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("例如 WG_width_min")
        self.name_input.textChanged.connect(self._on_field_changed)
        self.type_combo = QComboBox()
        self.type_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.type_combo.setMinimumContentsLength(12)
        self.type_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for key, info in CHECK_TYPES.items():
            self.type_combo.addItem(info["name"], key)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        for col, (label, widget) in enumerate((("规则名称", self.name_input), ("检查类型", self.type_combo))):
            identity.addWidget(QLabel(label), 0, col)
            identity.addWidget(widget, 1, col)
            identity.setColumnStretch(col, 1)
        form.addLayout(identity)
        self.desc_label = QLabel()
        self.desc_label.setWordWrap(True)
        self.desc_label.setObjectName("ruleDescription")
        form.addWidget(self.desc_label)
        self.example_note = QLabel()
        self.example_note.setObjectName("smallNote")
        self.example_note.setTextFormat(Qt.PlainText)
        self.example_note.setWordWrap(True)
        self.example_note.hide()
        form.addWidget(self.example_note)

        # Below this width, stack the illustration and inputs so neither is squeezed.
        self.geometry_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.geometry_row.setSpacing(14)
        diagram_card = QFrame()
        diagram_card.setObjectName("ruleDiagramCard")
        figure = QVBoxLayout(diagram_card)
        figure.setContentsMargins(10, 8, 10, 8)
        figure.setSpacing(4)
        figure.addWidget(QLabel("几何示意"))
        self.diagram_widget = RuleDiagramWidget()
        figure.addWidget(self.diagram_widget, 1)
        self.settings_widget = QWidget()
        settings = QVBoxLayout(self.settings_widget)
        settings.setContentsMargins(0, 0, 0, 0)
        settings.setSpacing(7)
        self.layers_group = QGroupBox("图层")
        self.layers_layout = QGridLayout(self.layers_group)
        self.layers_layout.setColumnStretch(1, 1)
        settings.addWidget(self.layers_group)
        self.params_group = QGroupBox()
        self.params_layout = QGridLayout(self.params_group)
        self.params_layout.setColumnStretch(2, 1)
        settings.addWidget(self.params_group)
        self.geometry_row.addWidget(diagram_card, 5)
        self.geometry_row.addWidget(self.settings_widget, 6)
        form.addLayout(self.geometry_row)

        self.angle_group = QGroupBox("角度投影范围 (可选)")
        self.angle_group.setCheckable(True)
        self.angle_group.setChecked(False)
        self.angle_group.toggled.connect(self._on_angle_range_toggled)

        angle_layout = QHBoxLayout(self.angle_group)
        angle_layout.addWidget(QLabel("最小角度"))
        self.angle_min_spin = QDoubleSpinBox()
        self.angle_min_spin.setRange(0, 360)
        self.angle_min_spin.setValue(0)
        self.angle_min_spin.setSuffix("°")
        self.angle_min_spin.valueChanged.connect(self._on_field_changed)
        angle_layout.addWidget(self.angle_min_spin)

        angle_layout.addWidget(QLabel("最大角度"))
        self.angle_max_spin = QDoubleSpinBox()
        self.angle_max_spin.setRange(0, 360)
        self.angle_max_spin.setValue(180)
        self.angle_max_spin.setSuffix("°")
        self.angle_max_spin.valueChanged.connect(self._on_field_changed)
        angle_layout.addWidget(self.angle_max_spin)
        angle_layout.addStretch()
        form.addWidget(self.angle_group)

        report_box = QFrame()
        report_box.setObjectName("reportCard")
        report = QVBoxLayout(report_box)
        report.setContentsMargins(12, 9, 12, 10)
        report_head = QHBoxLayout()
        report_head.addWidget(QLabel("报告文字 · English"))
        report_head.addStretch()
        self.custom_toggle = QCheckBox("自定义")
        self.custom_toggle.toggled.connect(self._toggle_custom)
        report_head.addWidget(self.custom_toggle)
        report.addLayout(report_head)
        self.report_label = QLabel()
        self.report_label.setTextFormat(Qt.PlainText)
        self.report_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.report_label.setWordWrap(True)
        self.report_label.setObjectName("reportText")
        report.addWidget(self.report_label)
        self.output_input = QLineEdit()
        self.output_input.textEdited.connect(self._on_custom_edited)
        report.addWidget(self.output_input)
        form.addWidget(report_box)
        form.addStretch()
        scroll.setWidget(self.form_widget)
        layout.addWidget(scroll)
        self.empty_label = QLabel("选择或添加一条规则，以编辑检查条件。", self)
        self.empty_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty_label)
        self.scroll = scroll
        self.rule_changed.connect(self._sync_preview)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.geometry_row.setDirection(QBoxLayout.LeftToRight if event.size().width() >= 640
                                       else QBoxLayout.TopToBottom)

    def _sync_preview(self):
        if self.rule is None:
            return
        default = default_report_message(self.rule)
        self.report_label.setText(default)
        self.output_input.setPlaceholderText(default)
        self.diagram_widget.set_rule(self.rule)

    def _toggle_custom(self, checked):
        self.output_input.setVisible(checked)
        self.report_label.setVisible(not checked)
        if self._building or self.rule is None:
            return
        if checked:
            self.output_input.setText(self.rule.output_msg or default_report_message(self.rule))
            self.output_input.setFocus()
            self.output_input.selectAll()
            self.rule.output_msg = self.output_input.text()
        else:
            self.rule.output_msg = ""
            self.output_input.clear()
        self.rule_changed.emit()

    def _on_custom_edited(self, text):
        if self.rule is not None and not self._building:
            self.rule.output_msg = text
            self.rule_changed.emit()

    def set_rule(self, rule: Optional[RuleModel]):
        self._building = True
        self.rule = rule

        self.scroll.setVisible(rule is not None)
        self.empty_label.setVisible(rule is None)
        if rule is None:
            self._building = False
            return

        self.name_input.setText(rule.rule_name)
        self.custom_toggle.setChecked(bool(rule.output_msg))
        self._toggle_custom(bool(rule.output_msg))
        self.output_input.setText(rule.output_msg)

        # Set type combo
        idx = self.type_combo.findData(rule.check_type)
        if idx >= 0:
            self.type_combo.setCurrentIndex(idx)

        ct_info = CHECK_TYPES.get(rule.check_type, CHECK_TYPES["cd"])
        self.desc_label.setText(ct_info["desc"])
        self._sync_preview()

        # Rebuild layers
        self._rebuild_layers(ct_info, rule)

        # Rebuild params
        self._rebuild_params(ct_info, rule)

        # Angle range
        self.angle_group.setVisible(rule.check_type in ("angle_inner", "angle_outer"))
        self.angle_group.setChecked(rule.angle_range_enabled)
        self.angle_min_spin.setValue(0 if rule.angle_min is None else rule.angle_min)
        self.angle_max_spin.setValue(180 if rule.angle_max is None else rule.angle_max)

        self._building = False

    def _rebuild_layers(self, ct_info, rule):
        # Clear
        while self.layers_layout.count():
            item = self.layers_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._layer_inputs.clear()

        labels = ct_info.get("layer_labels", [])
        n = ct_info["layers"]
        for i in range(n):
            lbl = QLabel(labels[i] if i < len(labels) else f"图层 {i+1}")
            lbl.setStyleSheet("font-weight:500;")
            self.layers_layout.addWidget(lbl, i, 0)

            inp = QLineEdit()
            inp.setPlaceholderText("格式: 层号/数据类型 (如 1/0)")
            if i < len(rule.layers):
                inp.setText(rule.layers[i])
            inp.textChanged.connect(lambda text, idx=i: self._on_layer_changed(idx))
            self.layers_layout.addWidget(inp, i, 1)
            self._layer_inputs.append(inp)

    def _rebuild_params(self, ct_info, rule):
        # Clear
        while self.params_layout.count():
            item = self.params_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._param_widgets.clear()

        params = ct_info.get("params", [])
        is_angle = rule.check_type in ("angle_inner", "angle_outer")
        self.params_group.setTitle("合格条件" if is_angle else "违规条件")
        self.params_group.setVisible(bool(params))
        for i, p in enumerate(params):
            key = p["key"]
            lbl = QLabel(p["label"] + f" ({p['unit']})")
            lbl.setStyleSheet("font-weight:500;")
            self.params_layout.addWidget(lbl, i, 0)

            rel_combo = QComboBox()
            options = available_relations(rule.check_type, key)
            rel_combo.addItems(options)
            rel_combo.setCurrentText(rule.relations.get(key, default_relation(key, rule.check_type)))
            rel_combo.setVisible(bool(options))
            rel_combo.setFixedWidth(56)
            rel_combo.currentTextChanged.connect(lambda t, k=key: self._on_param_changed(k))
            self.params_layout.addWidget(rel_combo, i, 1)

            val_input = QLineEdit()
            val_input.setPlaceholderText("可留空" if p.get("default") is None else str(p["default"]))
            stored = rule.params.get(key)
            if stored is not None and stored != "":
                val_input.setText(str(stored))
            val_input.textChanged.connect(lambda t, k=key: self._on_param_changed(k))
            self.params_layout.addWidget(val_input, i, 2)

            self._param_widgets[key] = (rel_combo, val_input)

    def _on_type_changed(self):
        if self._building or not self.rule:
            return
        ct_key = self.type_combo.currentData()
        if not ct_key:
            return
        self.rule.check_type = ct_key
        ct_info = CHECK_TYPES.get(ct_key, CHECK_TYPES["cd"])
        self.desc_label.setText(ct_info["desc"])

        # Adjust layers
        while len(self.rule.layers) < ct_info["layers"]:
            self.rule.layers.append("")
        while len(self.rule.layers) > ct_info["layers"]:
            self.rule.layers.pop()

        # Adjust params
        new_params = {}
        new_relations = {}
        for p in ct_info.get("params", []):
            key = p["key"]
            value = p.get("default")
            new_params[key] = self.rule.params.get(key, "" if value is None else value)
            new_relations[key] = default_relation(key, ct_key)
        self.rule.params = new_params
        self.rule.relations = new_relations

        self._rebuild_layers(ct_info, self.rule)
        self._rebuild_params(ct_info, self.rule)
        self.angle_group.setVisible(ct_key in ("angle_inner", "angle_outer"))
        self.rule_changed.emit()

    def _on_layer_changed(self, idx):
        if self._building or not self.rule:
            return
        if idx < len(self._layer_inputs):
            if idx < len(self.rule.layers):
                self.rule.layers[idx] = self._layer_inputs[idx].text()
        self.rule_changed.emit()

    def _on_param_changed(self, key):
        if self._building or not self.rule:
            return
        if key in self._param_widgets:
            rel_combo, val_input = self._param_widgets[key]
            if rel_combo.count():
                self.rule.relations[key] = rel_combo.currentText()
            raw = val_input.text()
            try:
                self.rule.params[key] = float(raw) if raw else ""
            except ValueError:
                self.rule.params[key] = raw
        self.rule_changed.emit()

    def _on_field_changed(self):
        if self._building or not self.rule:
            return
        self.rule.rule_name = self.name_input.text()
        self.rule.angle_range_enabled = self.angle_group.isChecked()
        self.rule.angle_min = self.angle_min_spin.value()
        self.rule.angle_max = self.angle_max_spin.value()
        self.rule_changed.emit()

    def _on_angle_range_toggled(self, checked):
        if self._building or not self.rule:
            return
        self._on_field_changed()


# ═══════════════════════════════════════════════════════════
#  MAIN WINDOW
# ═══════════════════════════════════════════════════════════

class MainWindow(QMainWindow):
    def __init__(self, context=None, bridge=None, current_layout=None, open_layout=None,
                 open_jdv=None):
        super().__init__()
        self.setWindowTitle("LayoutCheck · 设计检查")
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.svg"))))
        # Logical pixels honor Windows display scaling. Leave room for the
        # title bar and taskbar even on compact laptop screens.
        screen = self.screen() or QApplication.primaryScreen()
        space = screen.availableGeometry().size() if screen else None
        width = min(1220, space.width() - 24) if space else 1220
        height = min(820, space.height() - 54) if space else 820
        self.setMinimumSize(min(820, width), min(540, height))
        self.resize(width, height)
        self.current_layout = current_layout
        self.open_layout = open_layout
        self.open_jdv = open_jdv
        self._example_path = ""
        self._example_notes = {}
        self._opening_example = None
        self.analysis_pages = {}
        self.jdv_page = None
        self._disk_source = None

        self.rules: list[RuleModel] = []
        self.context = str(context or "")
        self.bridge = bridge
        app_data = Path(os.environ.get("APPDATA") or Path.home()) / "QoreTek"
        self.preset_dir = app_data / "LayoutCheck" / "presets"
        self.legacy_preset_dir = app_data / "DRC Tool V2" / "presets"
        self.preset_name = ""
        self._preset_dialog = None
        self._refreshing = False

        self._setup_ui()
        self._load_examples()
        self.deck_label.setText("硅光示例预设")
        self.saved_rules = copy.deepcopy(self.rules)
        self.jobs = {}
        self.job_timer = QTimer(self)
        self.job_timer.setInterval(700)
        self.job_timer.timeout.connect(self._check_jobs)

    def _menu_button(self, title, entries, row):
        button = QPushButton(title)
        menu = QMenu(button)
        for text, slot in entries:
            menu.addAction(text).triggered.connect(slot)
        button.setMenu(menu)
        row.addWidget(button)
        return button

    def _setup_ui(self):
        shell = QWidget()
        shell.setObjectName("workspace")
        self.setCentralWidget(shell)
        workspace = QVBoxLayout(shell)
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(0)
        header = QFrame()
        header.setObjectName("navigation")
        nav = QGridLayout(header)
        nav.setContentsMargins(12, 9, 12, 9)
        nav.setSpacing(6)
        self._navigation_layout = nav
        brand_box = QWidget()
        brand_row = QHBoxLayout(brand_box)
        brand_row.setContentsMargins(0, 0, 8, 0)
        brand_row.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        brand_row.addWidget(logo)
        brand = QLabel("LayoutCheck")
        brand.setObjectName("brand")
        brand_row.addWidget(brand)
        nav.addWidget(brand_box, 0, 0)
        self._tool_strip = QWidget()
        tools_row = QHBoxLayout(self._tool_strip)
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(3)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("pages")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()
        drc = QWidget()
        drc.setObjectName("drcPage")
        self.tool_nav = QButtonGroup(self)
        for i, (text, item) in enumerate((("DRC 规则检查", drc), ("密度热图", QWidget()),
                                         ("面积占比", QWidget()), ("JDV Check", QWidget()))):
            self.tabs.addTab(item, text)
            button = QPushButton(text)
            button.setObjectName("toolNav")
            button.setCheckable(True)
            button.setToolTip(f"{text}  (Ctrl+{i+1})")
            self.tool_nav.addButton(button, i)
            button.clicked.connect(lambda _, index=i: self.tabs.setCurrentIndex(index))
            QShortcut(QKeySequence(f"Ctrl+{i+1}"), self, activated=lambda index=i: self.tabs.setCurrentIndex(index))
            tools_row.addWidget(button)
        self.tool_nav.button(0).setChecked(True)
        tools_row.addStretch()
        nav.addWidget(self._tool_strip, 0, 1)
        nav.setColumnStretch(1, 1)
        self.example_button = QPushButton("打开示例版图")
        self.example_button.setToolTip("打开当前工具的教学 GDS，并载入对应规则或分析场景")
        self.example_button.clicked.connect(self._open_example)
        nav.addWidget(self.example_button, 0, 2)
        self._compact_navigation = False
        self._resize_navigation()
        workspace.addWidget(header)
        workspace.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(self._tool_changed)
        self.tabs.currentChanged.connect(lambda i: self.tool_nav.button(i).setChecked(True))

        page = QVBoxLayout(drc)
        page.setContentsMargins(12, 12, 12, 6)
        page.setSpacing(10)
        source_card = QFrame()
        source_card.setObjectName("surface")
        source = QHBoxLayout(source_card)
        source.setContentsMargins(12, 8, 10, 8)
        label = QLabel("版图文件")
        label.setObjectName("minorTitle")
        source.addWidget(label)
        self.gds_input = QLineEdit(self.context)
        self.gds_input.textChanged.connect(self._sync_example_note)
        self.gds_input.setPlaceholderText("选择要检查的 GDS 文件")
        self.gds_input.setClearButtonEnabled(True)
        source.addWidget(self.gds_input, 1)
        browse = QPushButton("选择文件…")
        browse.clicked.connect(self._browse_gds)
        source.addWidget(browse)
        self.save_results = QCheckBox("保存 .log 和 .lyrdb")
        self.save_results.setToolTip("勾选后在 GDS 同目录保存运行日志和标记数据库。")
        source.addWidget(self.save_results)
        self.run_button = QPushButton("运行 DRC")
        self.run_button.setObjectName("primaryBtn")
        self.run_button.clicked.connect(lambda: self._run())
        source.addWidget(self.run_button)
        page.addWidget(source_card)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        page.addWidget(splitter, 1)
        left = QFrame()
        left.setObjectName("surface")
        left.setMinimumWidth(204)
        stack = QVBoxLayout(left)
        stack.setContentsMargins(12, 12, 12, 10)
        stack.setSpacing(8)
        preset_label = QLabel("当前预设")
        preset_label.setObjectName("minorTitle")
        stack.addWidget(preset_label)
        self.deck_label = QLabel()
        self.deck_label.setObjectName("sectionTitle")
        self.deck_label.setTextFormat(Qt.PlainText)
        self.deck_label.setWordWrap(True)
        stack.addWidget(self.deck_label)
        preset_row = QHBoxLayout()
        self._menu_button("预设", [
            ("打开应用预设…", self._open_preset), ("保存为应用预设…", self._save_preset),
            ("新建预设", self._file_new), ("从文件打开…", self._file_open),
            ("保存配置文件…", self._file_save)], preset_row)
        self._menu_button("导出", [("发布到 KLayout Tools 菜单…", self._export_suite),
                                  ("导出 Ruby DRC 脚本…", self._export_script)], preset_row)
        stack.addLayout(preset_row)
        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        stack.addWidget(line)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("运行规则"))
        heading.addStretch()
        self.enabled_count_label = QLabel()
        self.enabled_count_label.setObjectName("countChip")
        heading.addWidget(self.enabled_count_label)
        stack.addLayout(heading)
        self.rule_list = RuleListWidget()
        self.rule_list.setObjectName("rules")
        self.rule_list.setAccessibleName("预设规则，勾选后参与运行")
        self.rule_list.currentRowChanged.connect(self._on_list_selection_changed)
        self.rule_list.itemChanged.connect(self._on_check_changed)
        stack.addWidget(self.rule_list, 1)
        controls = QHBoxLayout()
        add = QPushButton("＋ 添加规则")
        add.clicked.connect(self._add_rule)
        controls.addWidget(add)
        self._menu_button("操作", [("复制当前规则", self._duplicate_rule),
            ("删除当前规则", self._remove_rule), ("上移", lambda: self._move_rule(-1)),
            ("下移", lambda: self._move_rule(1)), ("全部勾选", self._enable_all),
            ("取消全部勾选", self._disable_all)], controls)
        stack.addLayout(controls)
        splitter.addWidget(left)
        right = QFrame()
        right.setObjectName("surface")
        details = QVBoxLayout(right)
        details.setContentsMargins(5, 4, 5, 5)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setDocumentMode(True)
        self.edit_panel = RuleEditPanel()
        self.edit_panel.rule_changed.connect(self._on_rule_edited)
        self.detail_tabs.addTab(self.edit_panel, "规则设置")
        preview = QWidget()
        box = QVBoxLayout(preview)
        box.setContentsMargins(12, 8, 12, 10)
        preview_head = QHBoxLayout()
        script_title = QLabel("已勾选规则的 Ruby 脚本")
        script_title.setObjectName("minorTitle")
        preview_head.addWidget(script_title, 1)
        copy_button = QPushButton("复制脚本")
        copy_button.clicked.connect(self._copy_preview)
        preview_head.addWidget(copy_button)
        box.addLayout(preview_head)
        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setObjectName("rubyCode")
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        box.addWidget(self.preview_edit)
        self.detail_tabs.addTab(preview, "预设 Ruby 预览")
        details.addWidget(self.detail_tabs)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([268, 920])

    def _resize_navigation(self):
        compact = self.width() < 1060
        if compact != self._compact_navigation:
            self._navigation_layout.removeWidget(self._tool_strip)
            if compact:
                self._navigation_layout.addWidget(self._tool_strip, 1, 0, 1, 3)
            else:
                self._navigation_layout.addWidget(self._tool_strip, 0, 1)
            self._compact_navigation = compact

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_navigation_layout"):
            self._resize_navigation()

    def _analysis_source(self):
        if self.current_layout:
            return self.current_layout()
        filename = self.gds_input.text().strip()
        if not filename or not Path(filename).is_file():
            return None
        path = Path(filename).resolve()
        key = (path, path.stat().st_mtime_ns)
        if not self._disk_source or self._disk_source[0] != key:
            import klayout.db as db
            layout = db.Layout()
            layout.read(str(path))
            tops = layout.top_cells()
            if len(tops) != 1:
                raise ValueError("版图含多个顶层单元，请在 KLayout 选择目标单元后打开工具。")
            cell = tops[0]
            self._disk_source = (key, (layout, cell, layout.dbu, str(path), str(path), cell.name))
        return self._disk_source[1]

    def _tool_changed(self, index):
        self.example_button.setVisible(index != 3)
        if index == 3:
            if self.jdv_page is None:
                if __package__:
                    from .jdv.dialogs import JDVPage
                else:
                    from jdv.dialogs import JDVPage
                container = self.tabs.widget(index)
                self.jdv_page = JDVPage(parent=container, bridge=self.bridge,
                                        open_layout=self.open_jdv)
                layout = QVBoxLayout(container)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(self.jdv_page)
            return
        if index == 0:
            return
        if index in self.analysis_pages:
            panel = self.analysis_pages[index]
            if panel._source_is_current and not getattr(panel, "_computing", False):
                try:
                    src = self._analysis_source()
                except Exception as exc:
                    panel._set_source(None)
                    self.statusBar().showMessage(f"无法读取当前版图：{exc}")
                else:
                    previous = panel._src
                    if ((src is None) != (previous is None)
                            or src and (previous[3:] != src[3:]
                                        or (not self.current_layout and previous[0] is not src[0]))):
                        panel._set_source(src)
            return
        if __package__:
            from .density.dialogs import AreaDialog, DensityDialog
        else:
            from density.dialogs import AreaDialog, DensityDialog
        container = self.tabs.widget(index)
        cls = DensityDialog if index == 1 else AreaDialog
        panel = cls(self._analysis_source, parent=container, embedded=True)
        panel.setWindowFlags(Qt.Widget)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(panel)
        self.analysis_pages[index] = panel

    def _open_example(self):
        index = self.tabs.currentIndex()
        if index == 3:
            return
        tool = ("drc", "density", "area")[index]
        if index and getattr(self.analysis_pages[index], "_computing", False):
            self.statusBar().showMessage("请先完成或取消当前计算，再打开示例。", 5000)
            return
        if not index and not self._may_replace_rules():
            return
        try:
            path, manifest = open_example_files(tool)
            if index:
                panel = self.analysis_pages[index]
                panel.load_example(path, manifest["cases"])
            else:
                rules = [RuleModel.from_dict(entry) for entry in manifest["rules"]]
                self._example_path = str(path)
                self._example_notes = {c.get("rule_name", c.get("rule")): c for c in manifest.get("cases", [])}
                self.rules = rules
                self.saved_rules = copy.deepcopy(rules)
                self.preset_name = ""
                self.deck_label.setText("DRC 全规则示例")
                self.gds_input.setText(str(path))
                self._refresh_list()
                self.rule_list.setCurrentRow(0)
            if self.open_layout:
                self.open_layout(path)
            else:
                job = workflow.show_layout(path, self.bridge)
                if index == 0:
                    self._opening_example = Path(job)
                    self._update_enabled_count()
                self.jobs[Path(job)] = "示例版图"
                self.job_timer.start()
            self.statusBar().showMessage(f"已载入示例：{path}")
        except Exception as exc:
            QMessageBox.warning(self, "打开示例版图", str(exc))

    def _sync_example_note(self):
        idx = self.rule_list.currentRow()
        case = None
        if self.gds_input.text() == self._example_path and 0 <= idx < len(self.rules):
            case = self._example_notes.get(self.rules[idx].rule_name)
        note = self.edit_panel.example_note
        if case:
            note.setText(f"示例原始条件 · {case['cell']}：{case.get('expected') or case.get('comparison', '')}")
        note.setVisible(bool(case))

    # ── Rule CRUD ──
    def _add_rule(self):
        rule = RuleModel(
            check_type="cd",
            rule_name=f"rule_{len(self.rules)+1:03d}",
            enabled=True,
        )
        # Initialize layers based on check type
        ct_info = CHECK_TYPES["cd"]
        rule.layers = [""] * ct_info["layers"]
        for p in ct_info["params"]:
            value = p.get("default")
            rule.params[p["key"]] = "" if value is None else value
            rule.relations[p["key"]] = default_relation(p["key"], "cd")

        self.rules.append(rule)
        self._refresh_list()
        self.rule_list.setCurrentRow(len(self.rules) - 1)

    def _duplicate_rule(self):
        idx = self.rule_list.currentRow()
        if idx < 0:
            QMessageBox.information(self, "提示", "请先选中一条规则")
            return
        original = self.rules[idx]
        new_rule = copy.deepcopy(original)
        new_rule.rule_name = original.rule_name + "_copy"
        self.rules.insert(idx + 1, new_rule)
        self._refresh_list()
        self.rule_list.setCurrentRow(idx + 1)

    def _remove_rule(self):
        idx = self.rule_list.currentRow()
        if idx < 0:
            return
        name = self.rules[idx].rule_name or f"#{idx+1}"
        reply = QMessageBox.question(
            self, "确认删除",
            f"确定要删除规则「{name}」吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            del self.rules[idx]
            self._refresh_list()
            if self.rules:
                self.rule_list.setCurrentRow(min(idx, len(self.rules) - 1))
            else:
                self.edit_panel.set_rule(None)

    def _move_rule(self, direction):
        idx = self.rule_list.currentRow()
        if idx < 0:
            return
        new_idx = idx + direction
        if 0 <= new_idx < len(self.rules):
            self.rules.insert(new_idx, self.rules.pop(idx))
            self._refresh_list()
            self.rule_list.setCurrentRow(new_idx)

    def _enable_all(self):
        for r in self.rules:
            r.enabled = True
        self._refresh_selection()

    def _disable_all(self):
        for r in self.rules:
            r.enabled = False
        self._refresh_selection()

    def _refresh_selection(self):
        row = self.rule_list.currentRow()
        self._refresh_list()
        self.rule_list.setCurrentRow(row)

    # ── List ──
    def _on_list_selection_changed(self, row):
        if row < 0 or row >= len(self.rules):
            return
        self.edit_panel.set_rule(self.rules[row])
        self._sync_example_note()

    def _refresh_list(self):
        self._refreshing = True
        self.rule_list.blockSignals(True)
        self.rule_list.clear()

        for i, rule in enumerate(self.rules):
            ct_info = CHECK_TYPES.get(rule.check_type, {})
            ct_name = ct_info.get("name", rule.check_type).split("—")[0].strip()
            name = rule.rule_name or f"rule_{i+1:03d}"
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if rule.enabled else Qt.Unchecked)
            layers = ", ".join(l for l in rule.layers if l)
            item.setToolTip(f"{ct_name} · {layers}")
            self.rule_list.addItem(item)

        self.rule_list.blockSignals(False)
        self._update_enabled_count()
        self._refreshing = False
        self._update_preview()

    def _on_check_changed(self, item):
        index = self.rule_list.row(item)
        if self._refreshing or not 0 <= index < len(self.rules):
            return
        self.rules[index].enabled = item.checkState() == Qt.Checked
        self._update_enabled_count()
        self._update_preview()

    def _update_enabled_count(self):
        enabled = sum(rule.enabled for rule in self.rules)
        self.enabled_count_label.setText(f"已勾选 {enabled} / {len(self.rules)}")
        self.run_button.setEnabled(bool(enabled) and not self._opening_example)
        self.run_button.setToolTip(f"执行已勾选的 {enabled} 条规则")

    def _on_rule_edited(self):
        if self._refreshing:
            return
        idx = self.rule_list.currentRow()
        if 0 <= idx < len(self.rules):
            rule = self.rules[idx]
            item = self.rule_list.item(idx)
            note = CHECK_TYPES[rule.check_type]["name"].split("—")[0].strip()
            self.rule_list.blockSignals(True)
            item.setText(rule.rule_name or f"rule_{idx+1:03d}")
            item.setToolTip(f"{note} · {', '.join(filter(None, rule.layers))}")
            self.rule_list.blockSignals(False)
        self._sync_example_note()
        self._update_preview()

    # ── Preview ──
    def _update_preview(self):
        try:
            script = LYDrcGenerator.generate(self.rules)
        except ValueError as exc:
            script = f"# {exc}"
        self.preview_edit.setPlainText(script)

    def _copy_preview(self):
        QApplication.clipboard().setText(self.preview_edit.toPlainText())
        self.statusBar().showMessage("Ruby 脚本已复制到剪贴板", 3500)

    # ── File operations ──
    def _browse_gds(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择版图", self.gds_input.text(),
            "GDS 版图 (*.gds *.gds2 *.gdsii *.gds.gz);;所有文件 (*.*)",
        )
        if path:
            self.gds_input.setText(path)

    def _run(self, kind="drc"):
        path = self.gds_input.text().strip()
        if not path:
            self._browse_gds()
            path = self.gds_input.text().strip()
        if not path:
            return
        label = {"drc": "DRC", "density": "密度热图", "area": "面积占比"}[kind]
        try:
            if kind == "drc":
                job = workflow.run_drc(self.rules, path, self.bridge,
                                       save_results=self.save_results.isChecked())
            else:
                job = workflow.open_analysis(kind, path, self.bridge)
            self.jobs[Path(job)] = label
            self.job_timer.start()
            self.statusBar().showMessage(f"已提交{label}，等待 KLayout…")
        except Exception as exc:
            QMessageBox.warning(self, f"无法运行{label}", str(exc))

    def _check_jobs(self):
        for job, label in list(self.jobs.items()):
            try:
                status = json.loads((job / "status.json").read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            state = status.get("state")
            if state == "running":
                self.statusBar().showMessage(status.get("message") or f"KLayout 正在运行{label}…")
            if state not in ("done", "error"):
                continue
            self.jobs.pop(job)
            if job == self._opening_example:
                self._opening_example = None
                self._update_enabled_count()
            if state == "error":
                self.statusBar().showMessage(f"{label}运行失败")
                QMessageBox.warning(self, f"{label}运行失败", status.get("message") or "KLayout 未返回错误详情。")
            else:
                self.statusBar().showMessage(status.get("message") or f"{label}已完成。")
        if not self.jobs:
            self.job_timer.stop()

    def _may_replace_rules(self):
        if self.rules == self.saved_rules:
            return True
        choice = QMessageBox.question(
            self, "规则有改动", "继续将放弃尚未保存的规则改动。继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return choice == QMessageBox.StandardButton.Yes

    def closeEvent(self, event):
        if self.jdv_page is not None and self.jdv_page.busy:
            self.statusBar().showMessage("JDV 正在拼接，请等待完成或取消后关闭。")
            event.ignore()
            return
        if any(getattr(p, "_computing", False) for p in self.analysis_pages.values()):
            self.statusBar().showMessage("分析正在运行，请等待完成或取消后关闭。")
            event.ignore()
            return
        if self._may_replace_rules():
            event.accept()
        else:
            event.ignore()

    def _file_new(self):
        if not self._may_replace_rules():
            return
        self.rules.clear()
        self.saved_rules = []
        self.preset_name = ""
        self.deck_label.setText("未命名预设")
        self._refresh_list()
        self.edit_panel.set_rule(None)

    def _file_open(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开配置", "",
            "DRC 配置文件 (*.drc_cfg);;JSON 文件 (*.json);;所有文件 (*.*)"
        )
        if path:
            self._load_rules(Path(path))

    def _load_rules(self, path):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
                raise ValueError("文件缺少规则列表 rules。")
            rules = [RuleModel.from_dict(d) for d in data["rules"]]
            for rule in rules:
                if rule.check_type not in CHECK_TYPES:
                    raise ValueError(f"无法识别规则类型 {rule.check_type}")
                if not isinstance(rule.layers, list) or not all(isinstance(x, str) for x in rule.layers):
                    raise ValueError("图层应写成字符串列表，例如 [“1/0”]。")
                if not isinstance(rule.params, dict) or not isinstance(rule.relations, dict):
                    raise ValueError("规则参数与比较关系需要使用键值对。")
                if not all(isinstance(x, str) for x in (rule.rule_name, rule.output_msg)):
                    raise ValueError("规则名称与输出信息应为文本。")
                if any(x is not None and not isinstance(x, (float, int)) for x in (rule.angle_min, rule.angle_max)):
                    raise ValueError("角度必须填写数值。")
        except Exception as e:
            self._preset_notice("打开失败", f"无法读取文件:\n{e}")
            return
        if self.rules == self.saved_rules:
            self._apply_loaded_rules(path, rules)
            return
        self._preset_notice("规则有改动", "打开预设会放弃尚未保存的规则改动。继续吗？",
                            lambda: self._apply_loaded_rules(path, rules))

    def _preset_notice(self, title, message, on_confirm=None):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        label = QLabel(message)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        buttons = QDialogButtonBox(dialog)
        if on_confirm:
            buttons.addButton("放弃改动并打开", QDialogButtonBox.AcceptRole).setAutoDefault(False)
            buttons.addButton("保留改动", QDialogButtonBox.RejectRole).setDefault(True)
            dialog.accepted.connect(on_confirm)
        else:
            buttons.addButton("确定", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.setMinimumWidth(340)
        dialog.open()

    def _apply_loaded_rules(self, path, rules):
        self.rules = rules
        self.saved_rules = copy.deepcopy(rules)
        self.preset_name = path.stem if path.parent in (self.preset_dir, self.legacy_preset_dir) else ""
        self.deck_label.setText(path.stem)
        self._refresh_list()
        self.edit_panel.set_rule(None)
        if self.rules:
            self.rule_list.setCurrentRow(0)
        self.statusBar().showMessage(f"已打开 {path}")

    def _file_save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存配置", "drc_rules.drc_cfg",
            "DRC 配置文件 (*.drc_cfg);;JSON 文件 (*.json)"
        )
        if path:
            self._write_rules(Path(path))

    def _write_rules(self, path):
        temp = None
        try:
            data = {"rules": [r.to_dict() for r in self.rules], "version": "2.0"}
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8") as f:
                temp = Path(f.name)
                json.dump(data, f, ensure_ascii=False, indent=2)
            temp.replace(path)
            self.saved_rules = copy.deepcopy(self.rules)
            self.deck_label.setText(path.stem)
            self.preset_name = path.stem if path.parent == self.preset_dir else ""
            self.statusBar().showMessage(f"已保存 {path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"无法写入文件:\n{e}")
        finally:
            if temp:
                temp.unlink(missing_ok=True)

    def _save_preset(self):
        name, ok = QInputDialog.getText(self, "保存应用预设", "预设名称", text=self.preset_name)
        if not ok:
            return
        name = name.strip()
        if (not name or name.endswith(".") or Path(name).is_reserved()
                or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)):
            QMessageBox.warning(self, "预设名称无效", "请输入可用作文件名的预设名称。")
            return
        path = self.preset_dir / (name + ".json")
        if path.exists() and QMessageBox.question(
            self, "覆盖预设", f"替换已有的预设「{name}」吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._write_rules(path)

    def _open_preset(self):
        if self._preset_dialog is not None:
            self._preset_dialog.raise_()
            self._preset_dialog.activateWindow()
            return
        presets = {p.stem: p for folder in (self.legacy_preset_dir, self.preset_dir)
                   for p in folder.glob("*.json") if p.is_file()}
        dialog = PresetDialog(self, presets, self.preset_name)
        self._preset_dialog = dialog
        dialog.finished.connect(self._preset_finished)
        # Return to KLayout's event loop so its Python timers can run safely.
        dialog.open()

    def _preset_finished(self, result):
        dialog = self._preset_dialog
        self._preset_dialog = None
        path = dialog.path if result == QDialog.Accepted else None
        dialog.deleteLater()
        if path is not None:
            self._load_rules(path)

    def _export_script(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 Ruby DRC 脚本", str(workflow.default_salt() / (self.preset_name or "drc_rules")),
            "Ruby DRC 脚本 (*.drc);;KLayout DRC 宏 (*.lydrc)"
        )
        if not path:
            return
        try:
            workflow.export_script(self.rules, path)
            self.statusBar().showMessage(f"脚本已导出到 {path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"无法写入文件:\n{e}")

    def _export_suite(self):
        publish_suite(self, self.rules, self.preset_name or self.deck_label.text())

    # ── About ──
    def _show_about(self):
        QMessageBox.about(
            self, "关于",
            "<h2>LayoutCheck</h2>"
            "<p>编辑并运行 Ruby DRC 规则，在 KLayout 原生标记浏览器中查看结果。"
            "也支持密度热图、面积占比，以及从 Jobdeck 拼接 mask 的 JDV Check。</p>"
            "<p><b>支持的检查类型（共24种）：</b><br>"
            "CD、Gap、Overlap、Enclosure、Area、Density、<br>"
            "Separation、Notch、Angle Inner、Angle Outer、<br>"
            "Corner Radius、Inside、Outside、Connected、<br>"
            "Grid、Acute Angle、Hole、Min Edge、Extension、<br>"
            "Self-Intersect、BBox Size、Non-Rectangular、<br>"
            "Non-Rectilinear、Proximity</p>"
        )

    # ── Examples ──
    def _load_examples(self):
        examples = [
            RuleModel.from_dict({
                "check_type": "cd", "rule_name": "WG_width_min", "enabled": True,
                "layers": ["1/0"], "params": {"min_width": 0.15, "max_width": ""},
                "relations": {"min_width": "<", "max_width": ">"},
            }),
            RuleModel.from_dict({
                "check_type": "gap", "rule_name": "WG_spacing", "enabled": True,
                "layers": ["1/0", "1/0"], "params": {"min_gap": 0.20},
                "relations": {"min_gap": "<"},
            }),
            RuleModel.from_dict({
                "check_type": "overlap", "rule_name": "Via_overlap", "enabled": True,
                "layers": ["11/0", "10/0"], "params": {"min_overlap": 0.05, "max_overlap": ""},
                "relations": {"min_overlap": "<", "max_overlap": ">"},
            }),
            RuleModel.from_dict({
                "check_type": "enclosure", "rule_name": "SiN_enclosure", "enabled": True,
                "layers": ["2/0", "1/0"], "params": {"min_enclosure": 0.10},
                "relations": {"min_enclosure": "<"},
            }),
            RuleModel.from_dict({
                "check_type": "angle_inner", "rule_name": "WG_bend_inner_angle", "enabled": True,
                "layers": ["1/0"], "params": {"min_angle": 180, "max_angle": 270},
                "relations": {"min_angle": ">=", "max_angle": "<="},
            }),
            RuleModel.from_dict({
                "check_type": "angle_outer", "rule_name": "WG_bend_outer_angle", "enabled": True,
                "layers": ["1/0"], "params": {"min_angle": 90, "max_angle": 180},
                "relations": {"min_angle": ">=", "max_angle": "<="},
            }),
            RuleModel.from_dict({
                "check_type": "corner_radius", "rule_name": "WG_corner_angle", "enabled": True,
                "layers": ["1/0"], "params": {"min_radius": 90, "max_radius": ""},
                "relations": {"min_radius": "<", "max_radius": ">"},
            }),
            RuleModel.from_dict({
                "check_type": "grid", "rule_name": "Grid_10nm", "enabled": True,
                "layers": ["1/0"], "params": {"grid_size": 0.01},
                "relations": {"grid_size": "<"},
            }),
            RuleModel.from_dict({
                "check_type": "acute_angle", "rule_name": "No_sharp_corners", "enabled": True,
                "layers": ["1/0"], "params": {"max_acute_angle": 45},
                "relations": {"max_acute_angle": "<"},
            }),
            RuleModel.from_dict({
                "check_type": "self_intersect", "rule_name": "No_self_intersection", "enabled": True,
                "layers": ["1/0"], "params": {},
                "relations": {},
            }),
            RuleModel.from_dict({
                "check_type": "non_rectilinear", "rule_name": "Manhattan_only", "enabled": False,
                "layers": ["1/0"], "params": {},
                "relations": {},
            }),
        ]
        self.rules = examples
        self._refresh_list()
        if self.rules:
            self.rule_list.setCurrentRow(0)


# ═══════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="LayoutCheck")
    parser.add_argument("--context", help="插件当前打开的 GDS 路径")
    parser.add_argument("--bridge", help="调用此编辑器的 KLayout 会话目录")
    args = parser.parse_args()
    # Only set application attributes in the standalone process, before Qt
    # measures screens. The plugin uses the host's own display settings.
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")

    window = MainWindow(args.context, args.bridge)
    window.setStyleSheet(APP_STYLESHEET)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
