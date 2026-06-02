#!/usr/bin/env python3
"""
PNG → JPG Converter GUI
=======================
PySide6-based GUI for batch-converting PNG files to JPG while preserving
ComfyUI workflow metadata. Reuses core conversion logic from png2jpg.py.
Supports English and Chinese (中文) interface.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    Qt, QThread, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QIcon, QPixmap, QPainter, QBrush, QPen,
    QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListView, QListWidget, QListWidgetItem, QPushButton, QGroupBox,
    QSlider, QLabel, QSpinBox, QCheckBox, QComboBox, QProgressBar,
    QPlainTextEdit, QFileDialog, QSplitter, QMessageBox, QStyle,
    QStyleFactory,
)

from png2jpg import convert_png_to_jpg, read_png_metadata, format_size

# ── Constants ──────────────────────────────────────────────────────────────
ESTIMATED_COMPRESSION_RATIO = 0.7
STATUS_PENDING = "pending"
STATUS_OK = "ok"
STATUS_SKIP = "skip"
STATUS_ERROR = "error"

STATUS_COLORS = {
    STATUS_OK: QColor("#2e7d32"),
    STATUS_SKIP: QColor("#9e9e9e"),
    STATUS_ERROR: QColor("#c62828"),
}

STATUS_SYMBOLS = {
    STATUS_OK: "✓",
    STATUS_SKIP: "⊘",
    STATUS_ERROR: "✗",
}

# ── Translation ────────────────────────────────────────────────────────────
LANG = {
    "en": {
        "window_title": "PNG → JPG Converter",
        "clear_list": "Clear List",
        "settings": "Settings",
        "quality": "Quality:",
        "min_size": "Min size:",
        "min_size_suffix": " MB",
        "only_meta": "Only with metadata",
        "delete_original": "Delete original",
        "auto_start": "Auto-start on drop",
        "clear_after": "Clear list after conversion",
        "output": "Output:",
        "same_as_source": "Same as source",
        "custom": "Custom...",
        "threads": "Threads:",
        "language": "Language:",
        "start": "Start",
        "cancel": "Cancel",
        "preview_hint": "Drop PNG files or folders to begin",
        "preview_fmt": "Scanned %d PNGs, %d will be converted (~ %s estimated savings)",
        "added_files": "Added %d PNG file(s)",
        "no_new_files": "No new PNG files to add",
        "no_files_to_convert": "No files to convert (check filters)",
        "conversion_started": "Conversion started (%d files, %d threads)",
        "cancelling": "Cancelling...",
        "conversion_complete": "Conversion complete",
        "conversion_cancelled": "Conversion cancelled",
        "done_title": "Done",
        "done_msg": "Batch conversion finished.",
        "done_summary_fmt": "Converted: %d  |  Saved: %s  |  Errors: %d",
        "select_output_dir": "Select Output Directory",
        "skip_jpg_exists": "JPG already exists",
        "log_saved_fmt": "%s \u2192 %s (saved %.0f%%)",
        "log_skip_fmt": "%s \u2014 %s",
        "log_error_fmt": "%s \u2014 %s",
        "en": "English",
        "zh": "中文",
    },
    "zh": {
        "window_title": "PNG → JPG 转换器",
        "clear_list": "清空列表",
        "settings": "设置",
        "quality": "质量：",
        "min_size": "最小大小：",
        "min_size_suffix": " MB",
        "only_meta": "仅含元数据的文件",
        "delete_original": "删除原文件",
        "auto_start": "拖入后自动开始",
        "clear_after": "转换完成后清空列表",
        "output": "输出目录：",
        "same_as_source": "与源文件相同",
        "custom": "自定义...",
        "threads": "线程数：",
        "language": "语言：",
        "start": "开始转换",
        "cancel": "取消",
        "preview_hint": "拖入 PNG 文件或文件夹以开始",
        "preview_fmt": "扫描到 %d 个 PNG，%d 个将被转换（预计节省 %s）",
        "added_files": "已添加 %d 个 PNG 文件",
        "no_new_files": "没有新的 PNG 文件可添加",
        "no_files_to_convert": "没有符合条件文件（请检查过滤条件）",
        "conversion_started": "开始转换（%d 个文件，%d 个线程）",
        "cancelling": "正在取消...",
        "conversion_complete": "转换完成",
        "conversion_cancelled": "转换已取消",
        "done_title": "完成",
        "done_msg": "批量转换已完成。",
        "done_summary_fmt": "已转换：%d  |  节省：%s  |  错误：%d",
        "select_output_dir": "选择输出目录",
        "skip_jpg_exists": "JPG 已存在",
        "log_saved_fmt": "%s → %s（节省 %.0f%%）",
        "log_skip_fmt": "%s — %s",
        "log_error_fmt": "%s — %s",
        "en": "English",
        "zh": "中文",
    },
}


# ── Helpers ────────────────────────────────────────────────────────────────

def _make_status_icon(status: str, size: int = 20) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    color = STATUS_COLORS.get(status, QColor("#757575"))
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(color))
    p.setPen(QPen(color, 1))
    p.drawEllipse(2, 2, size - 4, size - 4)
    p.end()
    return QIcon(pix)


def _now_str() -> str:
    return time.strftime("%H:%M:%S")


def _parent_lang(widget) -> str:
    p = widget.parent()
    while p:
        if hasattr(p, "_lang"):
            return p._lang
        p = p.parent()
    return "zh"


# ── File List Model ────────────────────────────────────────────────────────

class FileItem:
    def __init__(self, path: Path, file_size: int = 0, status: str = STATUS_PENDING):
        self.path = path
        self.resolved = str(path.resolve())
        self.file_size = file_size
        self.status = status
        self.has_metadata = False


# ── Drop Zone Widget ──────────────────────────────────────────────────────

class DropZoneWidget(QWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._list = QListWidget()
        self._list.setSelectionMode(QListWidget.ExtendedSelection)
        self._list.setAlternatingRowColors(True)
        layout.addWidget(self._list)

    def _widget_at_global(self) -> QWidget:
        """Return the child list widget (non-drag-aware) or self if hit on empty area."""
        return self

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        paths = []
        for url in urls:
            if url.isLocalFile():
                paths.append(Path(url.toLocalFile()))
        if paths:
            event.accept()
            self.files_dropped.emit(paths)
        else:
            event.ignore()

    @property
    def model(self):
        return None  # compatibility

    @model.setter
    def model(self, m):
        pass  # we use QListWidget directly

    def add_item(self, text: str, tooltip: str = "", icon=None):
        item = QListWidgetItem(text)
        if tooltip:
            item.setToolTip(tooltip)
        if icon:
            item.setIcon(icon)
        self._list.addItem(item)

    def clear(self):
        self._list.clear()

    def count(self) -> int:
        return self._list.count()

    def item_at(self, row: int) -> QListWidgetItem:
        return self._list.item(row)

    def set_item_icon(self, row: int, icon: QIcon):
        item = self._list.item(row)
        if item:
            item.setIcon(icon)

    def set_item_text(self, row: int, text: str):
        item = self._list.item(row)
        if item:
            item.setText(text)

    def remove_item_widget(self):
        self._list.clear()


# ── Scan Worker ────────────────────────────────────────────────────────────

class ScanWorker(QThread):
    file_checked = Signal(str, bool)
    finished = Signal(int, int)

    def __init__(self, paths: list[Path], parent=None):
        super().__init__(parent)
        self._paths = paths

    def run(self):
        total_with_meta = 0
        total_size = 0
        for p in self._paths:
            try:
                meta = read_png_metadata(p)
                has = bool(meta)
            except Exception:
                has = False
            self.file_checked.emit(str(p), has)
            if has:
                total_with_meta += 1
                try:
                    total_size += p.stat().st_size
                except OSError:
                    pass
        self.finished.emit(total_with_meta, total_size)


# ── Convert Worker ─────────────────────────────────────────────────────────

class ConvertWorker(QThread):
    progress = Signal(int, int)
    file_done = Signal(str, dict)
    finished = Signal()
    cancelled = Signal()

    def __init__(self, items: list, quality: int, output_dir: str,
                 delete_original: bool, thread_count: int,
                 require_metadata: bool = True, parent=None):
        super().__init__(parent)
        self._items = items
        self._quality = quality
        self._output_dir = output_dir
        self._delete_original = delete_original
        self._thread_count = thread_count
        self._require_metadata = require_metadata
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()

    def run(self):
        total = len(self._items)
        done_count = 0

        def process_one(item) -> tuple:
            if self._cancel_event.is_set():
                return None, None

            png_path = item.path
            if self._output_dir == "same":
                jpg_path = png_path.with_suffix(".jpg")
            else:
                out = Path(self._output_dir)
                out.mkdir(parents=True, exist_ok=True)
                jpg_path = out / (png_path.stem + ".jpg")

            if jpg_path.exists():
                return str(png_path), {
                    "status": "skipped",
                    "message": self._tr_skip_jpg(),
                }

            try:
                result = convert_png_to_jpg(png_path, jpg_path, self._quality, require_metadata=self._require_metadata)
                if result["status"] == "converted" and self._delete_original:
                    try:
                        png_path.unlink()
                    except OSError:
                        pass
                return str(png_path), result
            except Exception as e:
                return str(png_path), {
                    "status": "error",
                    "message": str(e),
                }

        with ThreadPoolExecutor(max_workers=self._thread_count) as pool:
            futures = [pool.submit(process_one, item) for item in self._items]
            for future in as_completed(futures):
                if self._cancel_event.is_set():
                    break
                path_str, result = future.result()
                done_count += 1
                self.progress.emit(done_count, total)
                if path_str is not None:
                    self.file_done.emit(path_str, result)

        if self._cancel_event.is_set():
            self.cancelled.emit()
        else:
            self.finished.emit()

    @staticmethod
    def _tr_skip_jpg():
        lang = "zh"
        return LANG[lang]["skip_jpg_exists"]


# ── Main Window ────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._lang = "zh"
        self._scan_worker = None
        self._convert_worker = None
        self._file_items: list[FileItem] = []
        self._status_icons = {
            STATUS_PENDING: _make_status_icon(STATUS_PENDING),
            STATUS_OK: _make_status_icon(STATUS_OK),
            STATUS_SKIP: _make_status_icon(STATUS_SKIP),
            STATUS_ERROR: _make_status_icon(STATUS_ERROR),
        }

        self._setup_logger()
        self._setup_ui()
        self._connect_signals()
        self._retranslate()
        self.resize(1100, 680)

    def _tr(self, key: str) -> str:
        return LANG[self._lang].get(key, key)

    def _setup_logger(self):
        log_dir = Path(__file__).resolve().parent / "logs"
        log_dir.mkdir(exist_ok=True)
        log_file = log_dir / ("convert_%s.log" % datetime.now().strftime("%Y%m%d_%H%M%S"))
        self._file_logger = logging.getLogger("png2jpg_gui")
        self._file_logger.setLevel(logging.DEBUG)
        if not self._file_logger.handlers:
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setLevel(logging.DEBUG)
            fh.setFormatter(logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S",
            ))
            self._file_logger.addHandler(fh)

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        top_splitter = QSplitter(Qt.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.drop_zone = DropZoneWidget(self)
        left_layout.addWidget(self.drop_zone)
        self._clear_btn = QPushButton()
        left_layout.addWidget(self._clear_btn)
        top_splitter.addWidget(left_widget)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self._settings_group = QGroupBox()
        settings_layout = QVBoxLayout(self._settings_group)

        qual_layout = QHBoxLayout()
        self._quality_label_widget = QLabel()
        qual_layout.addWidget(self._quality_label_widget)
        self._quality_slider = QSlider(Qt.Horizontal)
        self._quality_slider.setRange(1, 100)
        self._quality_slider.setValue(95)
        self._quality_value_label = QLabel("95")
        qual_layout.addWidget(self._quality_slider)
        qual_layout.addWidget(self._quality_value_label)
        settings_layout.addLayout(qual_layout)

        min_layout = QHBoxLayout()
        self._min_size_label = QLabel()
        min_layout.addWidget(self._min_size_label)
        self._min_size_spin = QSpinBox()
        self._min_size_spin.setRange(0, 100)
        self._min_size_spin.setValue(4)
        self._min_size_spin.setSuffix(" MB")
        min_layout.addWidget(self._min_size_spin)
        self._min_zero_btn = QPushButton("0")
        self._min_zero_btn.setFixedWidth(24)
        self._min_add2_btn = QPushButton("+2")
        self._min_add2_btn.setFixedWidth(28)
        min_layout.addWidget(self._min_zero_btn)
        min_layout.addWidget(self._min_add2_btn)
        min_layout.addStretch()
        settings_layout.addLayout(min_layout)

        self._only_meta_check = QCheckBox()
        self._only_meta_check.setChecked(True)
        settings_layout.addWidget(self._only_meta_check)

        self._delete_orig_check = QCheckBox()
        self._delete_orig_check.setChecked(False)
        settings_layout.addWidget(self._delete_orig_check)

        self._auto_start_check = QCheckBox()
        self._auto_start_check.setChecked(False)
        settings_layout.addWidget(self._auto_start_check)

        self._clear_after_check = QCheckBox()
        self._clear_after_check.setChecked(False)
        settings_layout.addWidget(self._clear_after_check)

        out_layout = QHBoxLayout()
        self._output_label = QLabel()
        out_layout.addWidget(self._output_label)
        self._output_combo = QComboBox()
        self._output_combo.addItem("same", "same")
        self._output_combo.addItem("custom", "custom")
        self._output_combo.setEditable(False)
        out_layout.addWidget(self._output_combo)
        self._output_browse_btn = QPushButton("...")
        self._output_browse_btn.setFixedWidth(30)
        out_layout.addWidget(self._output_browse_btn)
        settings_layout.addLayout(out_layout)

        thread_layout = QHBoxLayout()
        self._thread_label = QLabel()
        thread_layout.addWidget(self._thread_label)
        self._thread_spin = QSpinBox()
        self._thread_spin.setRange(1, 16)
        self._thread_spin.setValue(4)
        thread_layout.addWidget(self._thread_spin)
        thread_layout.addStretch()
        settings_layout.addLayout(thread_layout)

        lang_layout = QHBoxLayout()
        self._lang_label = QLabel()
        lang_layout.addWidget(self._lang_label)
        self._lang_combo = QComboBox()
        self._lang_combo.addItem("中文", "zh")
        self._lang_combo.addItem("English", "en")
        lang_layout.addWidget(self._lang_combo)
        lang_layout.addStretch()
        settings_layout.addLayout(lang_layout)

        settings_layout.addStretch()
        right_layout.addWidget(self._settings_group)

        top_splitter.addWidget(right_widget)
        top_splitter.setStretchFactor(0, 4)
        top_splitter.setStretchFactor(1, 6)
        main_layout.addWidget(top_splitter)

        # ── Preview bar ──
        self._preview_label = QLabel()
        main_layout.addWidget(self._preview_label)

        # ── Progress bar + buttons ──
        progress_layout = QHBoxLayout()
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        progress_layout.addWidget(self._progress_bar)
        self._start_btn = QPushButton()
        self._cancel_btn = QPushButton()
        self._cancel_btn.setEnabled(False)
        progress_layout.addWidget(self._start_btn)
        progress_layout.addWidget(self._cancel_btn)
        main_layout.addLayout(progress_layout)

        # ── Log area ──
        self._log_area = QPlainTextEdit()
        self._log_area.setReadOnly(True)
        self._log_area.setMaximumBlockCount(1000)
        font = QFont("Consolas, Courier New, monospace")
        font.setStyleHint(QFont.Monospace)
        font.setPointSize(9)
        self._log_area.setFont(font)
        self._log_area.setLineWrapMode(QPlainTextEdit.NoWrap)
        main_layout.addWidget(self._log_area)

    def _connect_signals(self):
        self.drop_zone.files_dropped.connect(self.handle_dropped_paths)
        self._clear_btn.clicked.connect(self._on_clear)
        self._start_btn.clicked.connect(self._on_start)
        self._cancel_btn.clicked.connect(self._on_cancel)

        self._quality_slider.valueChanged.connect(self._on_settings_changed)
        self._min_size_spin.valueChanged.connect(self._on_settings_changed)
        self._only_meta_check.stateChanged.connect(self._on_settings_changed)
        self._output_combo.currentIndexChanged.connect(self._on_output_combo_changed)
        self._output_browse_btn.clicked.connect(self._on_browse_output)
        self._lang_combo.currentIndexChanged.connect(self._on_language_changed)
        self._min_zero_btn.clicked.connect(lambda: self._min_size_spin.setValue(0))
        self._min_add2_btn.clicked.connect(
            lambda: self._min_size_spin.setValue(min(100, self._min_size_spin.value() + 2))
        )

    def _retranslate(self):
        self.setWindowTitle(self._tr("window_title"))
        self._clear_btn.setText(self._tr("clear_list"))
        self._settings_group.setTitle(self._tr("settings"))
        self._quality_label_widget.setText(self._tr("quality"))
        self._min_size_label.setText(self._tr("min_size"))
        self._only_meta_check.setText(self._tr("only_meta"))
        self._delete_orig_check.setText(self._tr("delete_original"))
        self._auto_start_check.setText(self._tr("auto_start"))
        self._clear_after_check.setText(self._tr("clear_after"))
        self._output_label.setText(self._tr("output"))
        self._thread_label.setText(self._tr("threads"))
        self._lang_label.setText(self._tr("language"))
        self._start_btn.setText(self._tr("start"))
        self._cancel_btn.setText(self._tr("cancel"))
        self._update_preview()

        # Refresh output combo items text
        self._refresh_output_combo()

    def _refresh_output_combo(self):
        current_data = self._output_combo.currentData()
        self._output_combo.blockSignals(True)
        idx_same = self._output_combo.findData("same")
        if idx_same >= 0:
            self._output_combo.setItemText(idx_same, self._tr("same_as_source"))
        idx_custom = self._output_combo.findData("custom")
        if idx_custom >= 0:
            self._output_combo.setItemText(idx_custom, self._tr("custom"))
        if current_data is not None:
            idx = self._output_combo.findData(current_data)
            if idx >= 0:
                self._output_combo.setCurrentIndex(idx)
        self._output_combo.blockSignals(False)

    def _on_language_changed(self, idx: int):
        lang = self._lang_combo.itemData(idx)
        if lang and lang != self._lang:
            self._lang = lang
            self._retranslate()

    def _on_settings_changed(self):
        self._quality_value_label.setText(str(self._quality_slider.value()))
        self._update_preview()

    def _on_output_combo_changed(self):
        self._update_preview()

    def _on_browse_output(self):
        d = QFileDialog.getExistingDirectory(self, self._tr("select_output_dir"))
        if d:
            idx = self._output_combo.findData(d)
            if idx < 0:
                self._output_combo.insertItem(1, d, d)
                idx = 1
            self._output_combo.setCurrentIndex(idx)

    def _find_item(self, path: Path) -> int:
        resolved = str(path.resolve())
        for i, item in enumerate(self._file_items):
            if item.resolved == resolved:
                return i
        return -1

    def _rebuild_list_ui(self):
        self.drop_zone.clear()
        for item in self._file_items:
            text = "%s  (%s)" % (item.path.name, format_size(item.file_size))
            self.drop_zone.add_item(text, tooltip=item.resolved,
                                    icon=self._status_icons[item.status])

    def _on_clear(self):
        self._file_items.clear()
        self.drop_zone.clear()
        self._progress_bar.setValue(0)
        self._update_preview()

    # ── Drop handling ──

    def handle_dropped_paths(self, paths: list[Path]):
        png_paths = []
        for p in paths:
            if p.is_dir():
                png_paths.extend(sorted(p.rglob("*.png")))
            elif p.suffix.lower() == ".png":
                png_paths.append(p)

        if not png_paths:
            return

        existing = {item.resolved for item in self._file_items}
        new_items = []
        for p in png_paths:
            resolved = str(p.resolve())
            if resolved in existing:
                continue
            existing.add(resolved)
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            new_items.append(FileItem(p, size, STATUS_PENDING))

        if not new_items:
            self._log("info", self._tr("no_new_files"))
            return

        self._file_items.extend(new_items)
        self._rebuild_list_ui()
        self._log("info", self._tr("added_files") % len(new_items))
        self._start_scan()
        if self._auto_start_check.isChecked():
            self._on_start()

    def _start_scan(self):
        paths = [item.path for item in self._file_items if item.status == STATUS_PENDING]

        if not paths:
            return

        self._scan_worker = ScanWorker(paths, self)
        self._scan_worker.file_checked.connect(self._on_file_checked)
        self._scan_worker.finished.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _on_file_checked(self, path_str: str, has_meta: bool):
        path = Path(path_str)
        idx = self._find_item(path)
        if idx >= 0:
            self._file_items[idx].has_metadata = has_meta

    def _on_scan_finished(self, total_with_meta: int, total_size: int):
        self._update_preview()

    # ── Preview bar ──

    def _reapply_filters(self, min_size_mb: int, only_meta: bool) -> list[FileItem]:
        min_bytes = min_size_mb * 1024 * 1024
        result = []
        for item in self._file_items:
            if item.status == STATUS_OK:
                continue
            if item.file_size < min_bytes:
                continue
            if only_meta and not item.has_metadata:
                continue
            result.append(item)
        return result

    def _update_preview(self):
        min_mb = self._min_size_spin.value()
        only_meta = self._only_meta_check.isChecked()
        candidates = self._reapply_filters(min_mb, only_meta)

        if not self._file_items:
            self._preview_label.setText(self._tr("preview_hint"))
            return

        total_pngs = len(self._file_items)
        will_convert = len(candidates)
        est_savings = sum(
            item.file_size * ESTIMATED_COMPRESSION_RATIO
            for item in candidates
        )

        self._preview_label.setText(
            self._tr("preview_fmt") % (
                total_pngs, will_convert, format_size(int(est_savings))
            )
        )

    # ── Conversion ──

    def _on_start(self):
        min_mb = self._min_size_spin.value()
        only_meta = self._only_meta_check.isChecked()
        candidates = self._reapply_filters(min_mb, only_meta)

        if not candidates:
            self._log("info", self._tr("no_files_to_convert"))
            return

        out_data = self._output_combo.currentData()
        if out_data == "same":
            output_dir = "same"
        else:
            output_dir = out_data

        quality = self._quality_slider.value()
        delete_orig = self._delete_orig_check.isChecked()
        threads = self._thread_spin.value()

        self._start_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress_bar.setValue(0)

        self._convert_stats = {"converted": 0, "errors": 0, "saved_bytes": 0}
        self._log_area.clear()
        require_meta = self._only_meta_check.isChecked()
        self._convert_worker = ConvertWorker(
            candidates, quality, output_dir, delete_orig, threads,
            require_metadata=require_meta, parent=self,
        )
        self._convert_worker.progress.connect(self._on_progress)
        self._convert_worker.file_done.connect(self._on_file_done)
        self._convert_worker.finished.connect(self._on_convert_finished)
        self._convert_worker.cancelled.connect(self._on_convert_cancelled)
        self._convert_worker.start()

        self._log("info", self._tr("conversion_started") % (len(candidates), threads))

    def _on_cancel(self):
        if self._convert_worker and self._convert_worker.isRunning():
            self._convert_worker.cancel()
            self._log("info", self._tr("cancelling"))

    def _on_progress(self, current: int, total: int):
        pct = int((current / total) * 100) if total > 0 else 0
        self._progress_bar.setValue(pct)
        self._progress_bar.setFormat("%d / %d  (%d%%)" % (current, total, pct))

    def _update_item_status(self, path: Path, status: str):
        idx = self._find_item(path)
        if idx < 0:
            return
        self._file_items[idx].status = status
        item = self.drop_zone.item_at(idx)
        if item:
            item.setIcon(self._status_icons[status])

    def _on_file_done(self, path_str: str, result: dict):
        path = Path(path_str)
        status = result.get("status", STATUS_ERROR)
        msg = result.get("message", "")

        if status == "converted":
            orig = result.get("original_size", 0)
            conv = result.get("converted_size", 0)
            saved = orig - conv
            pct = (saved / orig) * 100 if orig > 0 else 0
            self._log(
                "ok",
                self._tr("log_saved_fmt") % (path.name, format_size(conv), pct),
            )
            self._update_item_status(path, STATUS_OK)
            self._convert_stats["converted"] += 1
            self._convert_stats["saved_bytes"] += saved
        elif status == "skipped":
            self._log("skip", self._tr("log_skip_fmt") % (path.name, msg))
            self._update_item_status(path, STATUS_SKIP)
        else:
            self._log("error", self._tr("log_error_fmt") % (path.name, msg))
            self._update_item_status(path, STATUS_ERROR)
            self._convert_stats["errors"] += 1

    def _on_convert_finished(self):
        self._start_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)
        self._progress_bar.setValue(100)
        self._update_preview()

        stats = self._convert_stats
        saved_str = format_size(stats["saved_bytes"]) if stats["saved_bytes"] else "0 B"
        summary = self._tr("done_summary_fmt") % (stats["converted"], saved_str, stats["errors"])
        self._log("info", self._tr("conversion_complete") + " — " + summary)
        QMessageBox.information(self, self._tr("done_title"), summary)

        if self._clear_after_check.isChecked():
            self._on_clear()

    def _on_convert_cancelled(self):
        self._start_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)
        self._progress_bar.setValue(0)
        self._update_preview()
        self._log("info", self._tr("conversion_cancelled"))

    # ── Logging ──

    def _log(self, level: str, message: str):
        timestamp = _now_str()
        if level == "ok":
            color = QColor("#2e7d32")
            prefix = "✓"
            log_method = self._file_logger.info
        elif level == "skip":
            color = QColor("#9e9e9e")
            prefix = "⊘"
            log_method = self._file_logger.info
        elif level == "error":
            color = QColor("#c62828")
            prefix = "✗"
            log_method = self._file_logger.error
        else:
            color = QColor("#000000")
            prefix = "·"
            log_method = self._file_logger.info

        log_method("%s %s", prefix, message)

        cursor = self._log_area.textCursor()
        cursor.movePosition(QTextCursor.End)

        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#888888"))
        cursor.insertText("[%s] " % timestamp, fmt)

        fmt2 = QTextCharFormat()
        fmt2.setForeground(color)
        cursor.insertText("%s " % prefix, fmt2)

        fmt3 = QTextCharFormat()
        fmt3.setForeground(QColor("#000000"))
        cursor.insertText("%s\n" % message, fmt3)

        self._log_area.setTextCursor(cursor)
        self._log_area.ensureCursorVisible()


# ── Entry Point ────────────────────────────────────────────────────────────

def main():
    import sys
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
