"""Minimalist cross-platform PySide6 darkroom desktop GUI for lens-note."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

from .app_paths import (
    get_aliases_path,
    get_cache_path,
    get_config_path,
    get_output_dir,
    get_template_path,
    get_user_tools_dir,
)
from .exif_scanner import scan_libraries
from .exiftool_setup import install_exiftool, resolve_exiftool
from .gear_normalizer import GearNormalizer
from .i18n import detect_default_lang, t
from .report_builder import build_html_report, make_output_filename
from .version import APP_VERSION


def merge_dropped_folders(existing: list[str], candidates: list[str]) -> tuple[list[str], int, int]:
    """Append valid unique directories to existing list; return (merged, added_count, skipped_count)."""
    merged = list(existing)
    seen = {os.path.normpath(x).lower() if sys.platform == "win32" else os.path.normpath(x) for x in merged}
    added = 0
    skipped = 0
    for raw in candidates:
        cleaned = (raw or "").strip().strip('"').strip("'")
        if not cleaned:
            continue
        p = Path(cleaned)
        if not p.is_dir():
            skipped += 1
            continue
        rp = str(p.resolve())
        key = os.path.normpath(rp).lower() if sys.platform == "win32" else os.path.normpath(rp)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        merged.append(rp)
        added += 1
    return merged, added, skipped


def parse_exclude_text(raw: str) -> list[str]:
    """Split comma-separated (ASCII or CJK comma) excluded directory keywords."""
    if not raw or not raw.strip():
        return []
    return [part.strip() for part in re.split(r"[,，]+", raw) if part.strip()]


def find_latest_report(output_dir: Path, roots: list[Path]) -> Optional[Path]:
    """Return matching report for current roots if present, else most recent *_lens-note.html."""
    out_dir = Path(output_dir)
    if not out_dir.is_dir():
        return None
    if roots:
        preferred = out_dir / make_output_filename(roots)
        if preferred.is_file():
            return preferred
    candidates = [p for p in out_dir.glob("*_lens-note.html") if p.is_file()]
    if not candidates:
        candidates = [p for p in out_dir.glob("*.html") if p.is_file()]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def format_gui_summary(health: dict[str, Any], out_path: Path, lang: str) -> str:
    """Format concise multi-line scan summary for the GUI readout box."""
    total = int(health.get("logical_photos", 0))
    deduped = int(health.get("deduped_pairs", 0))
    rated = int(health.get("rated_photos", 0))
    pct = (rated / total * 100.0) if total else 0.0
    elapsed = float(health.get("elapsed_sec", 0.0))
    return t(lang, "gui_summary_tpl", total, deduped, rated, pct, elapsed, str(out_path))


def run_install_exiftool_task(
    install_fn: Callable[..., Optional[str]],
    target_dir: Path,
    lang: str,
    on_log: Callable[[str], None],
    on_done: Callable[[str], None],
) -> None:
    """Run ExifTool installer safely on a worker thread, guaranteeing on_done notification."""
    resolved = ""
    try:
        resolved = install_fn(target_dir=target_dir, lang=lang, progress_callback=on_log) or ""
    except Exception as exc:
        try:
            on_log(str(exc))
        except Exception:
            pass
        resolved = ""
    finally:
        on_done(resolved)


def open_path_in_os(target: Path) -> None:
    """Open a file or directory using the platform default application."""
    resolved = Path(target).resolve()
    try:
        if sys.platform == "win32":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(resolved)])
        else:
            subprocess.Popen(["xdg-open", str(resolved)])
    except Exception:
        webbrowser.open(resolved.as_uri())


def _default_config_loader(project_root: Optional[Path]) -> dict[str, Any]:
    cfg_path = get_config_path(project_root)
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _default_config_saver(
    project_root: Optional[Path],
    photo_roots: list[str],
    exclude_folders: list[str],
    lang: str,
) -> None:
    cfg_path = get_config_path(project_root)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "PhotoRoots": photo_roots,
        "ExcludeFolders": exclude_folders,
        "Lang": lang,
    }
    cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


_DARKROOM_QSS = """
QMainWindow {
    background-color: #121110;
    color: #EDE7DD;
}
QWidget {
    color: #EDE7DD;
    font-size: 13px;
}
QFrame#Card {
    background-color: #1C1A17;
    border: 1px solid #2E2A25;
    border-radius: 10px;
}
QLabel#TitleLabel {
    font-size: 19px;
    font-weight: 700;
    color: #F4EFE6;
}
QLabel#SubtitleLabel {
    font-size: 12px;
    color: #9C9284;
}
QLabel#VersionPill {
    background-color: #26221D;
    border: 1px solid #3B352D;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    color: #D4A359;
    font-weight: 600;
}
QLabel#SectionLabel {
    font-size: 12px;
    font-weight: 600;
    color: #CFC6B8;
}
QLabel#MutedLabel {
    font-size: 12px;
    color: #9C9284;
}
QListWidget {
    background-color: #151412;
    border: 1px dashed #3A342C;
    border-radius: 8px;
    padding: 6px;
    outline: none;
}
QListWidget::item {
    padding: 5px 8px;
    border-radius: 5px;
    color: #EDE7DD;
}
QListWidget::item:selected {
    background-color: #362C1E;
    color: #F7DEB1;
}
QLineEdit {
    background-color: #151412;
    border: 1px solid #2E2A25;
    border-radius: 7px;
    padding: 6px 10px;
    color: #EDE7DD;
    selection-background-color: #D4A359;
    selection-color: #121110;
}
QLineEdit:focus {
    border-color: #D4A359;
}
QPlainTextEdit#SummaryBox {
    background-color: #151412;
    border: 1px solid #2E2A25;
    border-radius: 8px;
    padding: 6px 8px;
    color: #D7CFC2;
    font-size: 12px;
}
QCheckBox {
    spacing: 7px;
    color: #DDD5C9;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #4A4339;
    background-color: #151412;
}
QCheckBox::indicator:checked {
    background-color: #D4A359;
    border-color: #D4A359;
}
QPushButton {
    background-color: #26221D;
    border: 1px solid #3A342C;
    border-radius: 7px;
    padding: 7px 13px;
    color: #EDE7DD;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #312B24;
    border-color: #544A3D;
}
QPushButton:pressed {
    background-color: #201C18;
}
QPushButton:disabled {
    color: #6B6359;
    background-color: #1A1815;
    border-color: #27231E;
}
QPushButton#PrimaryButton {
    background-color: #D4A359;
    border-color: #D4A359;
    color: #141210;
    padding: 8px 18px;
}
QPushButton#PrimaryButton:hover {
    background-color: #E0B26C;
    border-color: #E0B26C;
}
QPushButton#PrimaryButton:disabled {
    background-color: #5D4B31;
    border-color: #5D4B31;
    color: #9C9284;
}
QProgressBar {
    background-color: #151412;
    border: 1px solid #2E2A25;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #D4A359;
    border-radius: 3px;
}
"""


def _platform_font_family() -> str:
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _HAS_PYSIDE6 = True
except ImportError:
    QtCore = None  # type: ignore[assignment]
    QtGui = None  # type: ignore[assignment]
    QtWidgets = None  # type: ignore[assignment]
    _HAS_PYSIDE6 = False


if _HAS_PYSIDE6:

    class _WorkerBridge(QtCore.QObject):
        scan_progress = QtCore.Signal(dict)
        scan_done = QtCore.Signal(dict, str)
        scan_error = QtCore.Signal(str)
        install_log = QtCore.Signal(str)
        install_done = QtCore.Signal(str)

    class LensNoteMainWindow(QtWidgets.QMainWindow):
        """Minimalist darkroom Qt main window for configuring and running lens-note."""

        def __init__(
            self,
            initial_roots: Optional[list[str]] = None,
            project_root: Optional[Path] = None,
            open_browser_fn: Optional[Callable[[Path], None]] = None,
            config_loader: Optional[Callable[[], dict[str, Any]]] = None,
            config_saver: Optional[Callable[[list[str], list[str], str], None]] = None,
        ) -> None:
            super().__init__()
            self.project_root = project_root
            self.open_browser_fn = open_browser_fn or open_path_in_os
            self._config_loader = config_loader or (lambda: _default_config_loader(self.project_root))
            self._config_saver = config_saver or (
                lambda r, e, l: _default_config_saver(self.project_root, r, e, l)
            )
            self._busy = False
            self._last_report: Optional[Path] = None

            cfg = self._config_loader()
            raw_lang = cfg.get("Lang") or detect_default_lang()
            self.lang: str = raw_lang if raw_lang in ("zh", "en") else "zh"

            saved_roots = [str(Path(r).resolve()) for r in cfg.get("PhotoRoots", []) if Path(r).is_dir()]
            if initial_roots:
                merged, _, _ = merge_dropped_folders(saved_roots, initial_roots)
                self.photo_roots = merged
                if merged != saved_roots:
                    self._save_config(merged, list(cfg.get("ExcludeFolders", [])), self.lang)
            else:
                self.photo_roots = saved_roots
            self.exclude_folders: list[str] = list(cfg.get("ExcludeFolders", []))

            self._bridge = _WorkerBridge(self)
            self._bridge.scan_progress.connect(self._on_scan_progress)
            self._bridge.scan_done.connect(self._on_scan_done)
            self._bridge.scan_error.connect(self._on_scan_error)
            self._bridge.install_log.connect(self._on_install_log)
            self._bridge.install_done.connect(self._on_install_done)

            self.setAcceptDrops(True)
            self.setMinimumSize(600, 520)
            self.resize(680, 580)
            self._build_ui()
            self._apply_texts()
            self._refresh_folders_list()
            self._refresh_exiftool_status()
            self._refresh_last_report_state()

        def _save_config(self, roots: list[str], excludes: list[str], lang: str) -> None:
            try:
                self._config_saver(roots, excludes, lang)
            except Exception:
                pass

        def _persist_current_config(self) -> None:
            self.exclude_folders = parse_exclude_text(self.exclude_edit.text())
            self._save_config(self.photo_roots, self.exclude_folders, self.lang)

        def _build_ui(self) -> None:
            central = QtWidgets.QWidget(self)
            self.setCentralWidget(central)
            root_layout = QtWidgets.QVBoxLayout(central)
            root_layout.setContentsMargins(18, 16, 18, 16)
            root_layout.setSpacing(12)

            # Header
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(10)
            title_col = QtWidgets.QVBoxLayout()
            title_col.setSpacing(2)

            title_top = QtWidgets.QHBoxLayout()
            title_top.setSpacing(8)
            self.title_label = QtWidgets.QLabel()
            self.title_label.setObjectName("TitleLabel")
            self.version_label = QtWidgets.QLabel(APP_VERSION)
            self.version_label.setObjectName("VersionPill")
            title_top.addWidget(self.title_label)
            title_top.addWidget(self.version_label)
            title_top.addStretch(1)

            self.subtitle_label = QtWidgets.QLabel()
            self.subtitle_label.setObjectName("SubtitleLabel")
            title_col.addLayout(title_top)
            title_col.addWidget(self.subtitle_label)

            self.lang_btn = QtWidgets.QPushButton()
            self.lang_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.lang_btn.clicked.connect(self.toggle_language)

            header.addLayout(title_col, 1)
            header.addWidget(self.lang_btn, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            root_layout.addLayout(header)

            # Configuration card
            cfg_card = QtWidgets.QFrame()
            cfg_card.setObjectName("Card")
            cfg_lay = QtWidgets.QVBoxLayout(cfg_card)
            cfg_lay.setContentsMargins(14, 12, 14, 12)
            cfg_lay.setSpacing(10)

            self.folders_title = QtWidgets.QLabel()
            self.folders_title.setObjectName("SectionLabel")
            cfg_lay.addWidget(self.folders_title)

            self.folders_list = QtWidgets.QListWidget()
            self.folders_list.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
            self.folders_list.setMinimumHeight(110)
            cfg_lay.addWidget(self.folders_list, 1)

            folder_btns = QtWidgets.QHBoxLayout()
            folder_btns.setSpacing(8)
            self.add_btn = QtWidgets.QPushButton()
            self.remove_btn = QtWidgets.QPushButton()
            self.clear_btn = QtWidgets.QPushButton()
            self.drop_hint_label = QtWidgets.QLabel()
            self.drop_hint_label.setObjectName("MutedLabel")
            self.add_btn.clicked.connect(self._on_add_folder)
            self.remove_btn.clicked.connect(self._on_remove_selected)
            self.clear_btn.clicked.connect(self._on_clear_folders)
            folder_btns.addWidget(self.add_btn)
            folder_btns.addWidget(self.remove_btn)
            folder_btns.addWidget(self.clear_btn)
            folder_btns.addStretch(1)
            folder_btns.addWidget(self.drop_hint_label)
            cfg_lay.addLayout(folder_btns)

            excl_row = QtWidgets.QHBoxLayout()
            excl_row.setSpacing(10)
            self.exclude_label = QtWidgets.QLabel()
            self.exclude_label.setObjectName("SectionLabel")
            self.exclude_edit = QtWidgets.QLineEdit(", ".join(self.exclude_folders))
            self.exclude_edit.editingFinished.connect(self._persist_current_config)
            excl_row.addWidget(self.exclude_label)
            excl_row.addWidget(self.exclude_edit, 1)
            cfg_lay.addLayout(excl_row)

            opts_row = QtWidgets.QHBoxLayout()
            opts_row.setSpacing(16)
            self.cache_cb = QtWidgets.QCheckBox()
            self.cache_cb.setChecked(True)
            self.db_cb = QtWidgets.QCheckBox()
            self.db_cb.setChecked(True)
            opts_row.addWidget(self.cache_cb)
            opts_row.addWidget(self.db_cb)
            opts_row.addStretch(1)
            cfg_lay.addLayout(opts_row)

            et_row = QtWidgets.QHBoxLayout()
            et_row.setSpacing(8)
            self.et_status_label = QtWidgets.QLabel()
            self.et_path_label = QtWidgets.QLabel()
            self.et_path_label.setObjectName("MutedLabel")
            self.et_install_btn = QtWidgets.QPushButton()
            self.et_install_btn.clicked.connect(self._on_install_exiftool)
            et_row.addWidget(self.et_status_label)
            et_row.addWidget(self.et_path_label, 1)
            et_row.addWidget(self.et_install_btn)
            cfg_lay.addLayout(et_row)

            root_layout.addWidget(cfg_card, 1)

            # Progress & actions card
            act_card = QtWidgets.QFrame()
            act_card.setObjectName("Card")
            act_lay = QtWidgets.QVBoxLayout(act_card)
            act_lay.setContentsMargins(14, 12, 14, 12)
            act_lay.setSpacing(9)

            self.status_label = QtWidgets.QLabel()
            self.status_label.setObjectName("SectionLabel")
            self.progress_bar = QtWidgets.QProgressBar()
            self.progress_bar.setTextVisible(False)
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)

            self.summary_box = QtWidgets.QPlainTextEdit()
            self.summary_box.setObjectName("SummaryBox")
            self.summary_box.setReadOnly(True)
            self.summary_box.setMaximumHeight(74)

            act_lay.addWidget(self.status_label)
            act_lay.addWidget(self.progress_bar)
            act_lay.addWidget(self.summary_box)

            btn_row = QtWidgets.QHBoxLayout()
            btn_row.setSpacing(8)
            self.run_btn = QtWidgets.QPushButton()
            self.run_btn.setObjectName("PrimaryButton")
            self.rescan_btn = QtWidgets.QPushButton()
            self.open_last_btn = QtWidgets.QPushButton()
            self.open_dir_btn = QtWidgets.QPushButton()

            self.run_btn.clicked.connect(lambda: self._start_scan(force_rescan=False))
            self.rescan_btn.clicked.connect(lambda: self._start_scan(force_rescan=True))
            self.open_last_btn.clicked.connect(self._on_open_last_report)
            self.open_dir_btn.clicked.connect(self._on_open_output_dir)

            btn_row.addWidget(self.run_btn)
            btn_row.addWidget(self.rescan_btn)
            btn_row.addStretch(1)
            btn_row.addWidget(self.open_last_btn)
            btn_row.addWidget(self.open_dir_btn)
            act_lay.addLayout(btn_row)

            root_layout.addWidget(act_card)

        def _apply_texts(self) -> None:
            self.setWindowTitle(t(self.lang, "gui_win_title"))
            self.title_label.setText(t(self.lang, "gui_win_title"))
            self.subtitle_label.setText(t(self.lang, "gui_subtitle"))
            self.lang_btn.setText(t(self.lang, "gui_lang_btn"))
            self.folders_title.setText(t(self.lang, "gui_folders_title"))
            self.drop_hint_label.setText(t(self.lang, "gui_drop_hint"))
            self.add_btn.setText(t(self.lang, "gui_btn_add"))
            self.remove_btn.setText(t(self.lang, "gui_btn_remove"))
            self.clear_btn.setText(t(self.lang, "gui_btn_clear"))
            self.exclude_label.setText(t(self.lang, "gui_excludes_label"))
            self.exclude_edit.setPlaceholderText(t(self.lang, "gui_excludes_ph"))
            self.cache_cb.setText(t(self.lang, "gui_opt_cache"))
            self.db_cb.setText(t(self.lang, "gui_opt_db"))
            self.et_install_btn.setText(t(self.lang, "gui_btn_install_et"))
            self.run_btn.setText(t(self.lang, "gui_btn_run"))
            self.rescan_btn.setText(t(self.lang, "gui_btn_rescan"))
            self.open_last_btn.setText(t(self.lang, "gui_btn_open_last"))
            self.open_dir_btn.setText(t(self.lang, "gui_btn_open_dir"))
            if not self._busy:
                self.status_label.setText(t(self.lang, "gui_status_idle"))
            self._refresh_exiftool_status()

        def toggle_language(self) -> None:
            if self._busy:
                return
            self.lang = "en" if self.lang == "zh" else "zh"
            self._persist_current_config()
            self._apply_texts()

        def _refresh_folders_list(self) -> None:
            self.folders_list.clear()
            for r in self.photo_roots:
                self.folders_list.addItem(r)
            self.remove_btn.setEnabled(not self._busy and len(self.photo_roots) > 0)
            self.clear_btn.setEnabled(not self._busy and len(self.photo_roots) > 0)

        def _refresh_exiftool_status(self) -> Optional[str]:
            et = resolve_exiftool(project_root=self.project_root)
            if et:
                self.et_status_label.setText(t(self.lang, "gui_et_ready"))
                self.et_status_label.setStyleSheet("color: #4EA874; font-weight: 600;")
                self.et_path_label.setText(et)
                self.et_install_btn.setVisible(False)
            else:
                self.et_status_label.setText(t(self.lang, "gui_et_missing"))
                self.et_status_label.setStyleSheet("color: #D96B52; font-weight: 600;")
                self.et_path_label.setText("")
                self.et_install_btn.setVisible(True)
                self.et_install_btn.setEnabled(not self._busy)
            return et

        def _refresh_last_report_state(self) -> None:
            out_dir = get_output_dir(self.project_root)
            latest = find_latest_report(out_dir, [Path(r) for r in self.photo_roots])
            self._last_report = latest
            self.open_last_btn.setEnabled(not self._busy and latest is not None)

        def _set_busy(self, busy: bool) -> None:
            self._busy = busy
            for w in (
                self.lang_btn,
                self.add_btn,
                self.exclude_edit,
                self.cache_cb,
                self.db_cb,
                self.et_install_btn,
                self.run_btn,
                self.rescan_btn,
            ):
                w.setEnabled(not busy)
            self.remove_btn.setEnabled(not busy and len(self.photo_roots) > 0)
            self.clear_btn.setEnabled(not busy and len(self.photo_roots) > 0)
            self.open_last_btn.setEnabled(not busy and self._last_report is not None)

        def _add_candidate_folders(self, candidates: list[str], from_drop: bool = False) -> None:
            merged, added, skipped = merge_dropped_folders(self.photo_roots, candidates)
            self.photo_roots = merged
            self._refresh_folders_list()
            self._refresh_last_report_state()
            self._persist_current_config()
            if from_drop:
                if added > 0:
                    self.status_label.setText(t(self.lang, "gui_drop_added", added, skipped))
                else:
                    self.status_label.setText(t(self.lang, "gui_drop_ignored"))

        def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
            if not self._busy and event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                event.ignore()

        def dropEvent(self, event: QtGui.QDropEvent) -> None:
            if self._busy or not event.mimeData().hasUrls():
                event.ignore()
                return
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self._add_candidate_folders(paths, from_drop=True)
            event.acceptProposedAction()

        def _on_add_folder(self) -> None:
            chosen = QtWidgets.QFileDialog.getExistingDirectory(
                self,
                t(self.lang, "gui_pick_dir_title"),
                self.photo_roots[-1] if self.photo_roots else str(Path.home()),
            )
            if chosen:
                self._add_candidate_folders([chosen], from_drop=False)

        def _on_remove_selected(self) -> None:
            rows = sorted({idx.row() for idx in self.folders_list.selectedIndexes()}, reverse=True)
            if not rows:
                return
            for idx in rows:
                if 0 <= idx < len(self.photo_roots):
                    self.photo_roots.pop(idx)
            self._refresh_folders_list()
            self._refresh_last_report_state()
            self._persist_current_config()

        def _on_clear_folders(self) -> None:
            self.photo_roots.clear()
            self._refresh_folders_list()
            self._refresh_last_report_state()
            self._persist_current_config()

        def _on_install_exiftool(self) -> None:
            if self._busy:
                return
            self._set_busy(True)
            self.progress_bar.setRange(0, 0)
            lang_snapshot = self.lang
            self.status_label.setText(t(lang_snapshot, "gui_installing_et"))
            self.summary_box.clear()
            target_dir = get_user_tools_dir(self.project_root)

            def _worker() -> None:
                run_install_exiftool_task(
                    install_fn=install_exiftool,
                    target_dir=target_dir,
                    lang=lang_snapshot,
                    on_log=self._bridge.install_log.emit,
                    on_done=self._bridge.install_done.emit,
                )

            threading.Thread(target=_worker, daemon=True).start()

        def _on_install_log(self, line: str) -> None:
            self.summary_box.appendPlainText(line)

        def _on_install_done(self, resolved: str) -> None:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100 if resolved else 0)
            self._set_busy(False)
            self._refresh_exiftool_status()
            if resolved:
                self.status_label.setText(t(self.lang, "gui_status_idle"))
            else:
                self.status_label.setText(t(self.lang, "gui_et_missing"))
                QtWidgets.QMessageBox.warning(
                    self,
                    t(self.lang, "gui_err_title"),
                    t(self.lang, "gui_et_install_fail_msg"),
                )

        def _start_scan(self, force_rescan: bool = False) -> None:
            if self._busy:
                return
            if not self.photo_roots:
                QtWidgets.QMessageBox.information(
                    self,
                    t(self.lang, "gui_err_title"),
                    t(self.lang, "gui_no_roots"),
                )
                return

            et = self._refresh_exiftool_status()
            if not et:
                QtWidgets.QMessageBox.warning(
                    self,
                    t(self.lang, "gui_err_title"),
                    t(self.lang, "gui_et_missing"),
                )
                return

            self._persist_current_config()
            cache_path = get_cache_path(self.project_root)
            if force_rescan and cache_path.is_file():
                try:
                    cache_path.unlink()
                except OSError:
                    pass

            use_cache = True if force_rescan else self.cache_cb.isChecked()
            use_db = self.db_cb.isChecked()
            roots = [Path(r) for r in self.photo_roots]
            excludes = list(self.exclude_folders)
            aliases_path = get_aliases_path(self.project_root)
            template_path = get_template_path(self.project_root)
            out_dir = get_output_dir(self.project_root)
            out_path = out_dir / make_output_filename(roots)
            lang_snapshot = self.lang

            self._set_busy(True)
            self.progress_bar.setRange(0, 0)
            self.status_label.setText(t(lang_snapshot, "gui_stage_walk"))
            self.summary_box.clear()

            def _worker() -> None:
                try:
                    normalizer = GearNormalizer(aliases_path)
                    dataset = scan_libraries(
                        photo_roots=roots,
                        exiftool_path=et,
                        normalizer=normalizer,
                        cache_path=cache_path,
                        exclude_folders=excludes,
                        use_cache=use_cache,
                        use_db=use_db,
                        lang=lang_snapshot,
                        progress_callback=self._bridge.scan_progress.emit,
                    )
                    built = build_html_report(dataset, template_path, out_path, default_lang=lang_snapshot)
                    self._bridge.scan_done.emit(dataset.get("health", {}), str(built))
                except Exception as exc:
                    self._bridge.scan_error.emit(str(exc))

            threading.Thread(target=_worker, daemon=True).start()

        def _on_scan_progress(self, ev: dict[str, Any]) -> None:
            stage = ev.get("stage", "")
            if stage == "walk_start":
                self.progress_bar.setRange(0, 0)
                self.status_label.setText(t(self.lang, "gui_stage_walk"))
            elif stage == "walk_done":
                self.status_label.setText(
                    t(
                        self.lang,
                        "gui_stage_walk_done",
                        ev.get("total_files", 0),
                        ev.get("rendered", 0),
                        ev.get("raw", 0),
                        ev.get("skipped_videos", 0),
                    )
                )
            elif stage == "cache_hit":
                to_scan = int(ev.get("to_scan", 0))
                self.status_label.setText(
                    t(self.lang, "gui_stage_cache", ev.get("hits", 0), to_scan)
                )
                if to_scan > 0:
                    self.progress_bar.setRange(0, to_scan)
                    self.progress_bar.setValue(0)
            elif stage == "exif_progress":
                total = max(1, int(ev.get("total", 1)))
                done = min(total, int(ev.get("done", 0)))
                self.progress_bar.setRange(0, total)
                self.progress_bar.setValue(done)
                self.status_label.setText(t(self.lang, "gui_stage_exif", done, total))
            elif stage == "db_start":
                self.progress_bar.setRange(0, 0)
                self.status_label.setText(t(self.lang, "gui_stage_db"))

        def _on_scan_done(self, health: dict[str, Any], out_str: str) -> None:
            out_path = Path(out_str)
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self._last_report = out_path
            self._set_busy(False)
            self._refresh_last_report_state()
            self.status_label.setText(t(self.lang, "gui_stage_done", out_path.name))
            self.summary_box.setPlainText(format_gui_summary(health, out_path, self.lang))
            self.open_browser_fn(out_path)

        def _on_scan_error(self, err_msg: str) -> None:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self._set_busy(False)
            self.summary_box.setPlainText(err_msg)
            QtWidgets.QMessageBox.critical(self, t(self.lang, "gui_err_title"), err_msg)

        def _on_open_last_report(self) -> None:
            if self._last_report and self._last_report.is_file():
                self.open_browser_fn(self._last_report)

        def _on_open_output_dir(self) -> None:
            out_dir = get_output_dir(self.project_root)
            out_dir.mkdir(parents=True, exist_ok=True)
            open_path_in_os(out_dir)

else:
    LensNoteMainWindow = None  # type: ignore[assignment,misc]


def launch_qt_gui(
    initial_roots: Optional[list[str]] = None,
    project_root: Optional[Path] = None,
    open_browser_fn: Optional[Callable[[Path], None]] = None,
    config_loader: Optional[Callable[[], dict[str, Any]]] = None,
    config_saver: Optional[Callable[[list[str], list[str], str], None]] = None,
) -> int:
    """Launch the PySide6 desktop control window."""
    from PySide6 import QtGui as _QtGui
    from PySide6 import QtWidgets as _QtWidgets

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("com.alterdarkaling.lensnote")
        except Exception:
            pass

    app = _QtWidgets.QApplication.instance() or _QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("lens-note")
    app.setFont(_QtGui.QFont(_platform_font_family(), 10))
    app.setStyleSheet(_DARKROOM_QSS)

    win = LensNoteMainWindow(
        initial_roots=initial_roots,
        project_root=project_root,
        open_browser_fn=open_browser_fn,
        config_loader=config_loader,
        config_saver=config_saver,
    )
    win.show()
    return int(app.exec())
