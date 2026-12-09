"""Native desktop application (Qt / PySide6)."""
from __future__ import annotations

from collections.abc import Iterator
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence,
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
                               QTextBrowser, QStyle, QToolButton, QVBoxLayout, QWidget)

from . import __version__
from .cli import _init_worker, _plan, _work, _worker_count
from .control import ConversionControl
from .converter import Options
from .ocr import (AUTO_LANGUAGE, FORCE_DETECT, available_ocr_languages, detection_language,
                  find_tessdata, missing_ocr_languages)
from .tour import TourStep, Walkthrough

APP_NAME = "PDF to Markdown"
ORG_NAME = "pdf2md"
COL_FILE, COL_PAGES, COL_STATUS, COL_FIDELITY, COL_OUTPUT = range(5)

OK_COLOR = QColor("#12805c")
WARN_COLOR = QColor("#a15c00")
BAD_COLOR = QColor("#c4312b")
OCR_LANGUAGE_LABELS = {
    AUTO_LANGUAGE: "Detect automatically",
    "eng": "English",
    "hin": "Hindi (हिन्दी)",
    "kan": "Kannada (ಕನ್ನಡ)",
    "eng+hin": "English + Hindi",
    "eng+kan": "English + Kannada",
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def render_icon(size: int = 256) -> QPixmap:
    """Draw a folded PDF page with the Markdown mark."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256, size / 256)
    p.setPen(Qt.NoPen)

    page = QPainterPath(QPointF(55, 18))
    page.lineTo(160, 18)
    page.lineTo(218, 76)
    page.lineTo(218, 219)
    page.quadTo(218, 238, 199, 238)
    page.lineTo(55, 238)
    page.quadTo(36, 238, 36, 219)
    page.lineTo(36, 37)
    page.quadTo(36, 18, 55, 18)
    page.closeSubpath()
    p.fillPath(page, QColor("#b91f40"))

    p.setBrush(QColor("#fca5af"))
    p.drawPolygon(QPolygonF([QPointF(160, 18), QPointF(160, 76), QPointF(218, 76)]))

    p.setBrush(QColor("#172554"))
    p.drawRoundedRect(QRectF(20, 103, 216, 101), 21, 21)
    p.setPen(QPen(QColor("#ffffff"), 12, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline(QPolygonF([
        QPointF(50, 176), QPointF(50, 131), QPointF(76, 156),
        QPointF(102, 131), QPointF(102, 176),
    ]))
    p.drawLine(QPointF(172, 130), QPointF(172, 177))
    p.drawPolyline(QPolygonF([QPointF(149, 155), QPointF(172, 177), QPointF(195, 155)]))
    p.end()
    return pm


def collect_pdfs(paths: list[Path]) -> list[Path]:
    out = []
    for p in paths:
        if p.is_dir():
            out.extend(sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() == ".pdf"))
        elif p.is_file() and p.suffix.lower() == ".pdf":
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# Background conversion
# --------------------------------------------------------------------------- #
class ConvertWorker(QThread):
    """Runs conversions in a process pool so the UI never freezes."""

    file_done = Signal(int, object)        # row, result dict

    def __init__(self, jobs: list[tuple[int, tuple]], workers: int, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.workers = workers
        self.control = ConversionControl()

    def run(self) -> None:
        cancelled = {"ok": False, "cancelled": True, "error": "Cancelled"}
        remaining = dict(self.jobs)
        try:
            for row, result in self._run_jobs(cancelled):
                self.file_done.emit(row, result)
                del remaining[row]
        except Exception as exc:  # pool startup or submission could fail
            result = cancelled if self.control.cancelled else {
                "ok": False, "error": f"{type(exc).__name__}: {exc}",
            }
            for row in remaining:
                self.file_done.emit(row, result)

    def _run_jobs(self, cancelled: dict) -> Iterator[tuple[int, dict]]:
        if self.workers <= 1:
            for row, job in self.jobs:
                yield row, _work(job, self.control)
            return
        with ProcessPoolExecutor(max_workers=self.workers, initializer=_init_worker,
                                 initargs=(self.control,)) as pool:
            futures = {}
            for row, job in self.jobs:
                if self.control.cancelled:
                    yield row, cancelled
                    continue
                try:
                    futures[pool.submit(_work, job)] = row
                except Exception as exc:
                    yield row, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            for fut in as_completed(futures):
                try:
                    result = fut.result()
                except Exception as exc:  # worker crashed
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                yield futures[fut], result


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(render_icon()))
        self.setAcceptDrops(True)
        self.resize(1100, 720)

        self.settings = QSettings(ORG_NAME, APP_NAME)
        self.files: list[Path] = []
        self.results: list[dict | None] = []
        self.worker: ConvertWorker | None = None
        self.started_at = 0.0
        self.close_when_finished = False
        self.walkthrough: Walkthrough | None = None

        self._build_ui()
        self._build_menu()
        self._load_settings()
        self._update_buttons()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        # File list -----------------------------------------------------------
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Pages", "Status", "Fidelity", "Output"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(COL_FILE, QHeaderView.Stretch)
        for c in (COL_PAGES, COL_STATUS, COL_FIDELITY):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(COL_OUTPUT, QHeaderView.Interactive)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open_result(r))

        self.hint = QLabel("Drag & drop PDF files or folders anywhere in this window, or use Add files.")
        self.hint.setStyleSheet("color: gray; padding: 2px 0;")

        self.btn_add = QPushButton("Add files…")
        self.btn_add_dir = QPushButton("Add folder…")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton("Clear")
        self.btn_add.clicked.connect(self.add_files_dialog)
        self.btn_add_dir.clicked.connect(self.add_folder_dialog)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear.clicked.connect(self.clear_files)
        self.file_controls = QWidget()
        file_btns = QHBoxLayout(self.file_controls)
        file_btns.setContentsMargins(0, 0, 0, 0)
        for b in (self.btn_add, self.btn_add_dir, self.btn_remove, self.btn_clear):
            file_btns.addWidget(b)
        file_btns.addStretch()

        # Output -------------------------------------------------------------
        self.rb_same = QRadioButton("Same folder as each PDF")
        self.rb_custom = QRadioButton("Custom folder:")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_same)
        grp.addButton(self.rb_custom)
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("Choose an output folder")
        self.btn_out = QPushButton("Browse…")
        self.btn_out.clicked.connect(self.choose_output)
        self.rb_same.toggled.connect(self._update_buttons)
        out_row = QHBoxLayout()
        out_row.addWidget(self.rb_custom)
        out_row.addWidget(self.out_edit, 1)
        out_row.addWidget(self.btn_out)
        out_row.addWidget(self._info_button(
            "Output folder", "Save each Markdown file next to its PDF, or choose one folder for the entire batch.",
        ))
        self.out_box = QGroupBox("Output")
        out_lay = QVBoxLayout(self.out_box)
        out_lay.addWidget(self.rb_same)
        out_lay.addLayout(out_row)

        # Options ------------------------------------------------------------
        self.cb_ocr = QComboBox()
        self.cb_ocr.addItem("Auto – reread scans and unreadable pages", "auto")
        self.cb_ocr.addItem("Off", "off")
        self.cb_ocr.addItem("Force – OCR every page", "force")
        self.ocr_quality = QComboBox()
        self.ocr_quality.addItem("Quick Scan", "quick")
        self.ocr_quality.addItem("Deep Scan", "deep")
        self.ocr_quality.setToolTip("Deep Scan compares a standard and a higher-resolution OCR pass.")
        self.ocr_lang = QComboBox()
        self.ocr_lang.setEditable(True)
        self.ocr_lang.setInsertPolicy(QComboBox.NoInsert)
        for code, label in OCR_LANGUAGE_LABELS.items():
            self.ocr_lang.addItem(label, code)
        for code in available_ocr_languages():
            if code not in OCR_LANGUAGE_LABELS:
                self.ocr_lang.addItem(code, code)
        self.ocr_lang.setToolTip("Detect languages automatically or choose a language for OCR.")
        self.chk_headers = QCheckBox("Remove running headers, footers and page numbers")
        self.chk_tables = QCheckBox("Detect tables")
        self.chk_columns = QCheckBox("Detect multi-column layout")
        self.chk_images = QCheckBox("Export images (to <name>_assets folder)")
        self.chk_markers = QCheckBox("Insert page markers (<!-- page N -->)")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("Only for encrypted PDFs")

        self.opt_box = QGroupBox("Options")
        form = QFormLayout(self.opt_box)
        self._add_help_row(
            form, "Document language", self.ocr_lang,
            "Detect automatically recognizes English, Hindi, and Kannada on the same page using the installed models. "
            "Choose a language or combination if you want to guide OCR.",
        )
        self._add_help_row(
            form, "OCR mode", self.cb_ocr,
            "Auto rereads scans and unreadable pages. Off uses the PDF's embedded text. "
            "Force rereads every page. Document language controls what OCR tries to recognize.",
        )
        self._add_help_row(
            form, "Scan quality", self.ocr_quality,
            "Quick Scan runs one pass. Deep Scan compares a second, higher-resolution pass and favors complete, "
            "confident results. Deep Scan takes longer, and the output may still need proofreading.",
        )
        self.ocr_note = QLabel()
        self.ocr_note.setWordWrap(True)
        self.ocr_note.setStyleSheet(f"color: {WARN_COLOR.name()};")
        form.addRow("", self.ocr_note)
        self.cb_ocr.currentIndexChanged.connect(self._update_ocr_language)
        self.ocr_lang.currentTextChanged.connect(self._update_ocr_language)
        for chk in (self.chk_headers, self.chk_tables, self.chk_columns, self.chk_images, self.chk_markers):
            form.addRow("", chk)
        form.addRow("Password:", self.password)

        # Actions ------------------------------------------------------------
        self.btn_convert = QPushButton("Convert")
        self.btn_convert.setDefault(True)
        self.btn_convert.setMinimumHeight(34)
        f = self.btn_convert.font()
        f.setBold(True)
        self.btn_convert.setFont(f)
        self.btn_pause = QPushButton("Pause")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_open_dir = QPushButton("Open output folder")
        self.btn_convert.clicked.connect(self.start_conversion)
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_cancel.clicked.connect(self.cancel_conversion)
        self.btn_open_dir.clicked.connect(self.open_output_folder)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFormat("%v / %m")
        self.conversion_controls = QWidget()
        act_row = QHBoxLayout(self.conversion_controls)
        act_row.setContentsMargins(0, 0, 0, 0)
        act_row.addWidget(self.btn_convert, 1)
        act_row.addWidget(self.btn_pause)
        act_row.addWidget(self.btn_cancel)
        act_row.addWidget(self.btn_open_dir)

        # Preview ------------------------------------------------------------
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)
        self.source = QPlainTextEdit()
        self.source.setReadOnly(True)
        self.source.setFont(QFont("Consolas", 10))
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.preview, "Preview")
        self.tabs.addTab(self.source, "Markdown")
        self.tabs.addTab(self.details, "Report")
        self.tabs.setCornerWidget(self._info_button(
            "Conversion results", "Select a file to see its preview, editable Markdown output, and conversion report. "
            "Fidelity measures how much extracted text reached the output. Check OCR against the PDF for exact wording.",
        ))

        # Layout -------------------------------------------------------------
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.file_controls)
        ll.addWidget(self.hint)
        ll.addWidget(self.table, 1)
        ll.addWidget(self.out_box)
        ll.addWidget(self.opt_box)
        ll.addWidget(self.conversion_controls)
        ll.addWidget(self.progress)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(left)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(10, 10, 10, 6)
        cl.addWidget(self.splitter)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready")

    def _info_button(self, topic: str, description: str) -> QToolButton:
        button = QToolButton()
        button.setAutoRaise(True)
        button.setIcon(self.style().standardIcon(QStyle.SP_MessageBoxInformation))
        button.setIconSize(QSize(16, 16))
        button.setAccessibleName(f"Help with {topic}")
        button.setToolTip(f"Help with {topic}")
        button.clicked.connect(lambda: QMessageBox.information(self, topic, description))
        return button

    def _add_help_row(self, form: QFormLayout, title: str, field: QWidget, description: str) -> None:
        label = QLabel(f"{title}:")
        label.setBuddy(field)
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(self._info_button(title, description))
        form.addRow(label, row)

    def _build_menu(self) -> None:
        m_file = self.menuBar().addMenu("&File")
        a_add = QAction("&Add files…", self, shortcut=QKeySequence(QKeySequence.StandardKey.Open), triggered=self.add_files_dialog)
        a_dir = QAction("Add &folder…", self, shortcut=QKeySequence("Ctrl+Shift+O"), triggered=self.add_folder_dialog)
        a_conv = QAction("&Convert", self, shortcut=QKeySequence("Ctrl+Return"), triggered=self.start_conversion)
        a_quit = QAction("E&xit", self, shortcut=QKeySequence(QKeySequence.StandardKey.Quit), triggered=self.close)
        for a in (a_add, a_dir, a_conv):
            m_file.addAction(a)
        m_file.addSeparator()
        m_file.addAction(a_quit)
        a_del = QAction("Remove", self, shortcut=QKeySequence(QKeySequence.StandardKey.Delete), triggered=self.remove_selected)
        self.table.addAction(a_del)
        self.table.setContextMenuPolicy(Qt.ActionsContextMenu)
        m_help = self.menuBar().addMenu("&Help")
        m_help.addAction(QAction("&Getting started…", self, triggered=self.start_walkthrough))
        m_help.addAction(QAction("&About", self, triggered=self.about))

    def maybe_start_walkthrough(self) -> None:
        if not self.settings.value("help/walkthrough_seen", False, type=bool):
            self.start_walkthrough()

    def start_walkthrough(self) -> None:
        if self.walkthrough is not None:
            return
        steps = [
            TourStep(self.file_controls, "Add your PDFs",
                     "Add individual files or an entire folder. You can also drag PDFs onto the window."),
            TourStep(self.out_box, "Choose where to save",
                     "Save each Markdown file beside its PDF, or choose a custom folder for the batch."),
            TourStep(self.opt_box, "Set up OCR",
                     "Keep Detect automatically for English, Hindi, and Kannada. Set OCR mode to Force if text "
                     "is missing, or choose Deep Scan for a hard-to-read scan."),
            TourStep(self.conversion_controls, "Convert and control the batch",
                     "Click Convert. While the batch runs, you can pause, resume, or cancel it."),
            TourStep(self.tabs.tabBar(), "Review your results",
                     "Select a file to see its Preview, Markdown, and Report. Double-click the file to open "
                     "the Markdown in your default editor."),
        ]
        self.walkthrough = Walkthrough(self, self.centralWidget(), steps)
        self.walkthrough.finished.connect(self._finish_walkthrough)
        self.walkthrough.show()

    def _finish_walkthrough(self) -> None:
        self.settings.setValue("help/walkthrough_seen", True)
        self.settings.sync()
        self.walkthrough.deleteLater()
        self.walkthrough = None

    # ------------------------------------------------------------ settings
    def _load_settings(self) -> None:
        s = self.settings
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        split = s.value("splitter")
        if split is not None:
            self.splitter.restoreState(split)
        custom = s.value("output/custom", False, type=bool)
        (self.rb_custom if custom else self.rb_same).setChecked(True)
        self.out_edit.setText(s.value("output/dir", "", type=str))
        mode = s.value("opt/ocr", "auto", type=str)
        idx = self.cb_ocr.findData("force" if mode == FORCE_DETECT else mode)
        self.cb_ocr.setCurrentIndex(max(idx, 0))
        idx = self.ocr_quality.findData(s.value("opt/ocr_quality", "quick", type=str))
        self.ocr_quality.setCurrentIndex(max(idx, 0))
        legacy_code = s.value("opt/ocr_lang", "eng", type=str)
        code = s.value("opt/document_language", AUTO_LANGUAGE if legacy_code == "eng" else legacy_code, type=str)
        if mode == FORCE_DETECT:
            code = AUTO_LANGUAGE
        idx = self.ocr_lang.findData(code)
        if idx >= 0:
            self.ocr_lang.setCurrentIndex(idx)
        else:
            self.ocr_lang.setEditText(code)
        self.chk_headers.setChecked(s.value("opt/headers", True, type=bool))
        self.chk_tables.setChecked(s.value("opt/tables", True, type=bool))
        self.chk_columns.setChecked(s.value("opt/columns", True, type=bool))
        self.chk_images.setChecked(s.value("opt/images", False, type=bool))
        self.chk_markers.setChecked(s.value("opt/markers", False, type=bool))

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("geometry", self.saveGeometry())
        s.setValue("splitter", self.splitter.saveState())
        s.setValue("output/custom", self.rb_custom.isChecked())
        s.setValue("output/dir", self.out_edit.text())
        s.setValue("opt/ocr", self.cb_ocr.currentData())
        s.setValue("opt/ocr_quality", self.ocr_quality.currentData())
        s.setValue("opt/document_language", self._ocr_language_code())
        s.setValue("opt/headers", self.chk_headers.isChecked())
        s.setValue("opt/tables", self.chk_tables.isChecked())
        s.setValue("opt/columns", self.chk_columns.isChecked())
        s.setValue("opt/images", self.chk_images.isChecked())
        s.setValue("opt/markers", self.chk_markers.isChecked())

    # --------------------------------------------------------------- files
    def add_paths(self, paths: list[Path]) -> None:
        if self.is_running():
            return
        known = {os.path.normcase(str(f.resolve())) for f in self.files}
        added = 0
        for f in collect_pdfs(paths):
            key = os.path.normcase(str(f.resolve()))
            if key in known:
                continue
            known.add(key)
            self.files.append(f)
            self.results.append(None)
            row = self.table.rowCount()
            self.table.insertRow(row)
            item = QTableWidgetItem(f.name)
            item.setToolTip(str(f))
            self.table.setItem(row, COL_FILE, item)
            for c in (COL_PAGES, COL_FIDELITY, COL_OUTPUT):
                self.table.setItem(row, c, QTableWidgetItem(""))
            self.table.setItem(row, COL_STATUS, QTableWidgetItem("Queued"))
            added += 1
        if paths and not added:
            self.statusBar().showMessage("No new PDF files found.", 4000)
        elif added:
            self.statusBar().showMessage(f"Added {added} file(s). {len(self.files)} in list.", 4000)
        self._update_buttons()

    def add_files_dialog(self) -> None:
        if self.is_running():
            return
        start = self.settings.value("last_dir", str(Path.home()), type=str)
        names, _ = QFileDialog.getOpenFileNames(self, "Add PDF files", start, "PDF files (*.pdf)")
        if names:
            self.settings.setValue("last_dir", str(Path(names[0]).parent))
            self.add_paths([Path(n) for n in names])

    def add_folder_dialog(self) -> None:
        if self.is_running():
            return
        start = self.settings.value("last_dir", str(Path.home()), type=str)
        d = QFileDialog.getExistingDirectory(self, "Add folder (searched recursively)", start)
        if d:
            self.settings.setValue("last_dir", d)
            self.add_paths([Path(d)])

    def remove_selected(self) -> None:
        if self.is_running():
            return
        for row in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)
            del self.files[row]
            del self.results[row]
        self._update_buttons()

    def clear_files(self) -> None:
        if self.is_running():
            return
        self.table.setRowCount(0)
        self.files.clear()
        self.results.clear()
        self._clear_preview()
        self.progress.reset()
        self._update_buttons()

    def choose_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out_edit.text() or str(Path.home()))
        if d:
            self.out_edit.setText(d)
            self.rb_custom.setChecked(True)

    # ------------------------------------------------------- drag and drop
    def dragEnterEvent(self, e) -> None:
        if not self.is_running() and e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        if self.is_running():
            e.ignore()
            return
        self.add_paths([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()

    # ---------------------------------------------------------- conversion
    def is_running(self) -> bool:
        return self.worker is not None

    def _ocr_language_code(self) -> str:
        text = self.ocr_lang.currentText().strip()
        idx = self.ocr_lang.findText(text)
        return self.ocr_lang.itemData(idx) if idx >= 0 else text or AUTO_LANGUAGE

    def _update_ocr_language(self) -> None:
        mode = self.cb_ocr.currentData()
        language = self._ocr_language_code()
        self.ocr_quality.setEnabled(mode != "off" and not self.is_running())
        self.ocr_lang.setEnabled(mode != "off" and not self.is_running())
        path = find_tessdata()
        if language == AUTO_LANGUAGE:
            self.ocr_note.setText("Automatic language recognition needs English, Hindi, or Kannada OCR data.")
            self.ocr_note.setVisible(mode != "off" and (not path or not detection_language(path)))
            return
        missing = missing_ocr_languages(path, language) if path else []
        self.ocr_note.setText(f"Missing OCR language data: {', '.join(missing)}" if missing else
                              "OCR language data not found in the configured or bundled folders.")
        self.ocr_note.setVisible(mode != "off" and (bool(missing) or not path))

    def _options(self) -> Options:
        return Options(
            ocr=self.cb_ocr.currentData(),
            ocr_language=self._ocr_language_code(),
            ocr_quality=self.ocr_quality.currentData(),
            remove_headers=self.chk_headers.isChecked(),
            tables=self.chk_tables.isChecked(),
            detect_columns=self.chk_columns.isChecked(),
            images=self.chk_images.isChecked(),
            page_markers=self.chk_markers.isChecked(),
            password=self.password.text() or None,
        )

    def start_conversion(self) -> None:
        if self.is_running() or not self.files:
            return
        out_dir = None
        if self.rb_custom.isChecked():
            out_dir = self.out_edit.text().strip()
            if not out_dir:
                QMessageBox.warning(self, APP_NAME, "Please choose an output folder.")
                return
            try:
                Path(out_dir).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.critical(self, APP_NAME, f"Cannot create output folder:\n{exc}")
                return

        opts = self._options()
        jobs = []
        for row, (src, folder, stem) in enumerate(_plan(self.files, out_dir)):
            jobs.append((row, (src, folder, stem, opts)))
            self.results[row] = None
            self._set_row(row, status="Converting…", color=None, pages="", fidelity="", output="")

        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self._on_selection()
        self.started_at = time.perf_counter()
        workers = _worker_count(len(jobs))
        self.worker = ConvertWorker(jobs, workers, self)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()
        self.statusBar().showMessage(f"Converting {len(jobs)} file(s) using {workers} worker(s)…")
        self._update_buttons()

    def toggle_pause(self) -> None:
        if self.worker is None or self.worker.control.cancelled:
            return
        control = self.worker.control
        if control.paused:
            control.resume()
            self.statusBar().showMessage("Conversion resumed.")
        else:
            control.pause()
            self.statusBar().showMessage("Paused. Active steps stop at their next checkpoint.")
        self._update_buttons()

    def cancel_conversion(self) -> None:
        if self.worker is not None:
            self.worker.control.cancel()
            self.statusBar().showMessage("Cancelling at the next checkpoint…")
            self._update_buttons()

    def _on_file_done(self, row: int, r: dict) -> None:
        if row >= len(self.results):
            return
        self.results[row] = r
        self.progress.setValue(self.progress.value() + 1)
        if r.get("cancelled"):
            self._set_row(row, status="Cancelled", color=WARN_COLOR)
        elif not r["ok"]:
            self._set_row(row, status="Failed", color=BAD_COLOR, tooltip=r["error"])
        else:
            rep = r["report"]
            warn = bool(rep["warnings"])
            self._set_row(
                row,
                status="Done – see report" if warn else "Done",
                color=WARN_COLOR if warn else OK_COLOR,
                pages=str(rep["pages"]),
                fidelity=f"{rep['fidelity']:.1f}%",
                output=r["out"],
                tooltip="\n".join(rep["warnings"]) or None,
            )
        if self.table.currentRow() == row:
            self._on_selection()

    def _on_finished(self) -> None:
        done = [r for r in self.results if r]
        ok = sum(1 for r in done if r.get("ok"))
        failed = sum(1 for r in done if not r.get("ok") and not r.get("cancelled"))
        cancelled = sum(1 for r in done if r.get("cancelled"))
        secs = time.perf_counter() - self.started_at
        msg = f"Converted {ok}/{len(self.files)} file(s) in {secs:.1f}s"
        if failed:
            msg += f" – {failed} failed (select a row to see why)"
        if cancelled:
            msg += f" – {cancelled} cancelled"
        self.statusBar().showMessage(msg)
        self.worker.deleteLater()
        self.worker = None
        self._update_buttons()
        if self.close_when_finished:
            self.close()
            return
        if self.table.currentRow() < 0 and self.table.rowCount():
            self.table.selectRow(0)

    def _set_row(self, row: int, *, status: str, color: QColor | None, pages: str | None = None,
                 fidelity: str | None = None, output: str | None = None, tooltip: str | None = None) -> None:
        st = self.table.item(row, COL_STATUS)
        st.setText(status)
        st.setForeground(color if color is not None else self.palette().text().color())
        st.setToolTip(tooltip or "")
        if pages is not None:
            self.table.item(row, COL_PAGES).setText(pages)
        if fidelity is not None:
            self.table.item(row, COL_FIDELITY).setText(fidelity)
        if output is not None:
            it = self.table.item(row, COL_OUTPUT)
            it.setText(Path(output).name if output else "")
            it.setToolTip(output)

    # ------------------------------------------------------------- preview
    def _clear_preview(self) -> None:
        self.preview.clear()
        self.source.clear()
        self.details.clear()

    def _on_selection(self) -> None:
        self._update_buttons()
        row = self.table.currentRow()
        if row < 0 or row >= len(self.results):
            self._clear_preview()
            return
        r = self.results[row]
        if not r:
            self._clear_preview()
            self.details.setPlainText(f"{self.files[row]}\n\nNot converted yet.")
            return
        if not r["ok"]:
            self._clear_preview()
            self.details.setPlainText(f"{self.files[row]}\n\n{r.get('error', '')}")
            self.tabs.setCurrentWidget(self.details)
            return
        out = Path(r["out"]).resolve()
        output_error = None
        try:
            md = out.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            md = ""
            output_error = f"Cannot read the Markdown output: {exc}"
        self.preview.setSearchPaths([str(out.parent)])
        self.preview.setMarkdown(md)
        self.source.setPlainText(md)
        rep = r["report"]
        lines = [
            f"Source:    {self.files[row]}",
            f"Output:    {out}",
            f"Pages:     {rep['pages']}",
            f"Fidelity:  {rep['fidelity']:.2f}% of source characters present in output",
            f"Tables:    {rep['tables']}",
            f"Images:    {rep['images']}",
            f"OCR pages: {', '.join(map(str, rep['ocr_pages'])) or 'none'}",
            f"Time:      {r.get('secs', 0):.2f}s",
        ]
        if rep["warnings"]:
            lines += ["", "Warnings:"] + [f"  • {w}" for w in rep["warnings"]]
        if output_error:
            lines += ["", output_error]
            self.tabs.setCurrentWidget(self.details)
        self.details.setPlainText("\n".join(lines))

    def _open_result(self, row: int) -> None:
        r = self.results[row] if 0 <= row < len(self.results) else None
        if r and r.get("ok"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(r["out"]).resolve())))

    def open_output_folder(self) -> None:
        row = self.table.currentRow()
        r = self.results[row] if 0 <= row < len(self.results) else None
        if r and r.get("ok"):
            folder = str(Path(r["out"]).parent)
        elif self.rb_custom.isChecked() and self.out_edit.text():
            folder = self.out_edit.text()
        elif 0 <= row < len(self.files):
            folder = str(self.files[row].parent)
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(folder).resolve())))

    # --------------------------------------------------------------- misc
    def _update_buttons(self) -> None:
        running = self.is_running()
        has_files = bool(self.files)
        self.btn_convert.setEnabled(has_files and not running)
        control = self.worker.control if running else None
        can_control = control is not None and not control.cancelled
        self.btn_pause.setText("Resume" if can_control and control.paused else "Pause")
        self.btn_pause.setEnabled(can_control)
        self.btn_cancel.setEnabled(can_control)
        self.cb_ocr.setEnabled(not running)
        self._update_ocr_language()
        for w in (self.btn_add, self.btn_add_dir):
            w.setEnabled(not running)
        self.btn_remove.setEnabled(not running and bool(self.table.selectedIndexes()))
        self.btn_clear.setEnabled(not running and has_files)
        custom = self.rb_custom.isChecked()
        self.out_edit.setEnabled(custom)
        self.btn_out.setEnabled(custom)
        self.btn_open_dir.setEnabled(has_files)
        self.hint.setVisible(not has_files)

    def about(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(f"About {APP_NAME}")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(14)

        icon = QLabel()
        icon.setPixmap(render_icon(72))
        title = QLabel(APP_NAME)
        title_font = title.font()
        title_font.setPointSize(20)
        title_font.setBold(True)
        title.setFont(title_font)
        heading = QVBoxLayout()
        heading.setSpacing(3)
        heading.addWidget(title)
        heading.addWidget(QLabel(f"Version {__version__}"))
        header = QHBoxLayout()
        header.setSpacing(14)
        header.addWidget(icon)
        header.addLayout(heading)
        header.addStretch()
        layout.addLayout(header)

        description = QLabel(
            "Turn PDFs and scans into editable Markdown on your computer. "
            "Drop in a batch of files, then preview the output and check the conversion report."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        languages = ", ".join(available_ocr_languages()) or "None installed"
        details = QFormLayout()
        details.addRow("OCR languages", QLabel(languages))
        details.addRow("Built with", QLabel("PyMuPDF and Qt for Python"))
        layout.addLayout(details)

        links = QLabel(
            '<a href="https://github.com/JuliusDude/pdf2md">Source and support</a>'
            ' &nbsp;·&nbsp; <a href="https://github.com/JuliusDude/pdf2md/blob/main/LICENSE">AGPLv3 license</a>'
        )
        links.setOpenExternalLinks(True)
        links.setTextInteractionFlags(Qt.TextBrowserInteraction)
        layout.addWidget(links)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.setMinimumWidth(420)
        dialog.exec()

    def closeEvent(self, e) -> None:
        if self.worker is not None:
            if self.close_when_finished:
                e.ignore()
                return
            if QMessageBox.question(self, APP_NAME, "A conversion is running. Cancel it and quit?") != QMessageBox.Yes:
                e.ignore()
                return
            if self.worker is not None:
                self.close_when_finished = True
                self.cancel_conversion()
                e.ignore()
                return
        self._save_settings()
        e.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setWindowIcon(QIcon(render_icon()))
    win = MainWindow()
    win.show()
    # Files passed on the command line / dropped onto the .exe icon
    args = [Path(a) for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        win.add_paths(args)
    QTimer.singleShot(0, win.maybe_start_walkthrough)
    return app.exec()
