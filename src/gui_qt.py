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


def _apply_windows_dark_titlebar(win_id: int) -> None:
    if sys.platform != "win32":
        return
    try:
        if QtWidgets is not None:
            app = QtWidgets.QApplication.instance()
            if app is None or app.platformName() != "windows":
                return
        import ctypes

        hwnd = ctypes.c_void_p(int(win_id))
        if not ctypes.windll.user32.IsWindow(hwnd):
            return
        dwmapi = ctypes.windll.dwmapi
        dark = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        caption_color = ctypes.c_int(0x000D0E0F)  # COLORREF BGR for #0F0E0D
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
    except Exception:
        pass


_DARKROOM_QSS = """
QMainWindow {
    background-color: #0F0E0D;
    color: #EDE7DD;
}
QWidget {
    color: #EDE7DD;
    font-size: 13px;
}
QFrame#Card {
    background-color: #181614;
    border: 1px solid #2A2520;
    border-radius: 12px;
}
QFrame#DropFrame {
    background-color: #131210;
    border: 1.5px dashed #3A3229;
    border-radius: 10px;
}
QFrame#DropFrame[dropActive="true"] {
    background-color: #1D1812;
    border: 1.5px dashed #D4A359;
}
QFrame#FolderRow {
    background-color: #1C1916;
    border: 1px solid #2C2721;
    border-radius: 8px;
}
QFrame#FolderRow:hover {
    background-color: #221E1A;
    border-color: #3D352C;
}
QFrame#StatCard {
    background-color: #131210;
    border: 1px solid #28231E;
    border-radius: 9px;
}
QLabel#TitleLabel {
    font-size: 18px;
    font-weight: 700;
    color: #F6F1E9;
    letter-spacing: 0.2px;
}
QLabel#SubtitleLabel {
    font-size: 12px;
    color: #8F8679;
}
QLabel#VersionPill {
    background-color: #241F19;
    border: 1px solid #3C3226;
    border-radius: 6px;
    padding: 0px 8px;
    font-size: 11px;
    color: #D4A359;
    font-weight: 600;
}
QLabel#StatusPillReady {
    background-color: #16241B;
    border: 1px solid #274432;
    border-radius: 13px;
    padding: 0px 11px;
    font-size: 11.5px;
    color: #5AC487;
    font-weight: 600;
}
QLabel#SectionLabel {
    font-size: 12px;
    font-weight: 600;
    color: #D8CFC2;
}
QLabel#MutedLabel {
    font-size: 11.5px;
    color: #8F8679;
}
QLabel#HeroTitle {
    font-size: 14px;
    font-weight: 600;
    color: #EDE7DD;
}
QLabel#FolderName {
    font-size: 13px;
    font-weight: 600;
    color: #F3ECE2;
}
QLabel#FolderPath {
    font-size: 11.5px;
    color: #8D8477;
}
QLabel#StatValue {
    font-size: 17px;
    font-weight: 700;
    color: #F5EFE6;
}
QLabel#StatValueAccent {
    font-size: 17px;
    font-weight: 700;
    color: #D4A359;
}
QLabel#StatCaption {
    font-size: 11px;
    color: #8F8679;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #38312A;
    border-radius: 3px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QLineEdit {
    background-color: #12110F;
    border: 1px solid #2C2721;
    border-radius: 8px;
    padding: 7px 11px;
    color: #EDE7DD;
    selection-background-color: #D4A359;
    selection-color: #121110;
}
QLineEdit:focus {
    border-color: #D4A359;
}
QPlainTextEdit#SummaryBox {
    background-color: #12110F;
    border: 1px solid #2A2520;
    border-radius: 8px;
    padding: 6px 8px;
    color: #D7CFC2;
    font-size: 11.5px;
}
QPushButton {
    background-color: #211D19;
    border: 1px solid #352F28;
    border-radius: 8px;
    padding: 7px 14px;
    color: #E7E0D5;
    font-weight: 600;
    font-size: 12.5px;
}
QPushButton:hover {
    background-color: #2B2520;
    border-color: #4D4338;
}
QPushButton:pressed {
    background-color: #1A1714;
}
QPushButton:disabled {
    color: #5D564D;
    background-color: #171513;
    border-color: #24201C;
}
QPushButton#PrimaryButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #E0B268, stop:1 #C99443);
    border: 1px solid #D9A75A;
    color: #14120F;
    padding: 9px 20px;
    font-size: 13px;
    font-weight: 700;
}
QPushButton#PrimaryButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #E9BE78, stop:1 #D49F4D);
}
QPushButton#PrimaryButton:disabled {
    background: #3F3424;
    border-color: #463A28;
    color: #7D7262;
}
QPushButton#GhostSmallBtn {
    background-color: #1E1A16;
    border: 1px solid #383129;
    border-radius: 7px;
    padding: 4px 11px;
    font-size: 12px;
    color: #D4A359;
}
QPushButton#GhostSmallBtn:hover {
    background-color: #29231C;
    border-color: #D4A359;
}
QPushButton#TextClearBtn {
    background-color: transparent;
    border: none;
    padding: 4px 8px;
    font-size: 12px;
    color: #8F8679;
}
QPushButton#TextClearBtn:hover {
    color: #E37961;
}
QPushButton#TextClearBtn:disabled {
    color: #4B453E;
}
QPushButton#RowRemoveBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-width: 24px;
    max-width: 24px;
    min-height: 24px;
    max-height: 24px;
    font-size: 14px;
    color: #7D7569;
}
QPushButton#RowRemoveBtn:hover {
    background-color: #33221F;
    color: #EC826A;
}
QPushButton#WarnPillBtn {
    background-color: #2B1D19;
    border: 1px solid #6E3A2E;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11.5px;
    color: #F08A72;
}
QPushButton#WarnPillBtn:hover {
    background-color: #3B2520;
    border-color: #D96B52;
}
QPushButton#LangPillBtn {
    background-color: #1A1714;
    border: 1px solid #302A23;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11.5px;
    color: #CFC6B8;
}
QPushButton#LangPillBtn:hover {
    border-color: #D4A359;
    color: #F3ECE2;
}
QProgressBar {
    background-color: #12110F;
    border: none;
    border-radius: 3px;
    height: 6px;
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

    def _draw_aperture_pixmap(size: int = 64) -> QtGui.QPixmap:
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        cx = cy = size / 2.0
        r_outer = size * 0.45
        grad = QtGui.QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QtGui.QColor("#2A241D"))
        grad.setColorAt(1.0, QtGui.QColor("#151310"))
        p.setBrush(grad)
        p.setPen(QtGui.QPen(QtGui.QColor("#D4A359"), max(1.6, size * 0.055)))
        p.drawEllipse(QtCore.QPointF(cx, cy), r_outer, r_outer)

        # Inner lens glass ring + 6 stylized aperture blades
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(212, 163, 89, 120), max(1.0, size * 0.028)))
        r_mid = size * 0.28
        p.drawEllipse(QtCore.QPointF(cx, cy), r_mid, r_mid)

        import math

        p.setPen(QtGui.QPen(QtGui.QColor("#E3B770"), max(1.1, size * 0.032), QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        for i in range(6):
            ang = math.radians(i * 60 + 15)
            ang2 = math.radians(i * 60 + 75)
            x1 = cx + math.cos(ang) * (r_mid * 0.45)
            y1 = cy + math.sin(ang) * (r_mid * 0.45)
            x2 = cx + math.cos(ang2) * (r_mid * 1.12)
            y2 = cy + math.sin(ang2) * (r_mid * 1.12)
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(x2, y2))

        p.setBrush(QtGui.QColor("#D4A359"))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawEllipse(QtCore.QPointF(cx, cy), size * 0.075, size * 0.075)
        p.end()
        return pm

    def _draw_folder_pixmap(size: int = 24) -> QtGui.QPixmap:
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        path = QtGui.QPainterPath()
        w, h = float(size), float(size)
        path.moveTo(w * 0.12, h * 0.25)
        path.lineTo(w * 0.42, h * 0.25)
        path.lineTo(w * 0.50, h * 0.35)
        path.lineTo(w * 0.88, h * 0.35)
        path.lineTo(w * 0.88, h * 0.80)
        path.lineTo(w * 0.12, h * 0.80)
        path.closeSubpath()

        p.setBrush(QtGui.QColor(212, 163, 89, 38))
        p.setPen(QtGui.QPen(QtGui.QColor("#D4A359"), 1.5, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap, QtCore.Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        p.end()
        return pm

    class _ToggleSwitch(QtWidgets.QCheckBox):
        """Crisp custom-painted pill toggle switch keeping full QCheckBox API."""

        def __init__(self, text: str = "", parent: Optional[QtWidgets.QWidget] = None) -> None:
            super().__init__(text, parent)
            self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        def sizeHint(self) -> QtCore.QSize:
            fm = self.fontMetrics()
            w = 40 + (fm.horizontalAdvance(self.text()) + 10 if self.text() else 0)
            return QtCore.QSize(w, max(24, fm.height() + 6))

        def hitButton(self, pos: QtCore.QPoint) -> bool:
            return self.rect().contains(pos)

        def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

            track_w, track_h = 34, 18
            y0 = (self.height() - track_h) // 2
            track_rect = QtCore.QRectF(0.5, float(y0), float(track_w), float(track_h))

            checked = self.isChecked()
            enabled = self.isEnabled()
            if not enabled:
                track_color = QtGui.QColor("#24201C")
                thumb_color = QtGui.QColor("#6E665C")
            elif checked:
                track_color = QtGui.QColor("#D4A359")
                thumb_color = QtGui.QColor("#141210")
            else:
                track_color = QtGui.QColor("#2C2620")
                thumb_color = QtGui.QColor("#9E9486")

            if checked:
                p.setPen(QtCore.Qt.PenStyle.NoPen)
            else:
                p.setPen(QtGui.QPen(QtGui.QColor("#40382F"), 1.0))
            p.setBrush(track_color)
            p.drawRoundedRect(track_rect, track_h / 2.0, track_h / 2.0)

            knob_d = 12.0
            kx = (track_w - knob_d - 3.0) if checked else 3.5
            ky = y0 + (track_h - knob_d) / 2.0
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(thumb_color)
            p.drawEllipse(QtCore.QRectF(kx, ky, knob_d, knob_d))

            if self.text():
                p.setPen(QtGui.QColor("#DCD4C8") if enabled else QtGui.QColor("#686056"))
                text_rect = QtCore.QRect(track_w + 10, 0, self.width() - track_w - 10, self.height())
                p.drawText(
                    text_rect,
                    QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft,
                    self.text(),
                )
            p.end()

    class _FolderRowWidget(QtWidgets.QFrame):
        """Single folder card with painted badge, title/path stack, and inline remove button."""

        def __init__(
            self,
            folder_path: str,
            on_remove: Callable[[str], None],
            parent: Optional[QtWidgets.QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self.setObjectName("FolderRow")
            self.folder_path = folder_path
            self.setFixedHeight(46)

            lay = QtWidgets.QHBoxLayout(self)
            lay.setContentsMargins(10, 6, 8, 6)
            lay.setSpacing(10)

            icon_lbl = QtWidgets.QLabel()
            icon_lbl.setPixmap(_draw_folder_pixmap(22))
            icon_lbl.setFixedSize(24, 24)
            lay.addWidget(icon_lbl)

            text_col = QtWidgets.QVBoxLayout()
            text_col.setContentsMargins(0, 0, 0, 0)
            text_col.setSpacing(1)
            p_obj = Path(folder_path)
            title_lbl = QtWidgets.QLabel(p_obj.name or folder_path)
            title_lbl.setObjectName("FolderName")
            path_lbl = QtWidgets.QLabel(folder_path)
            path_lbl.setObjectName("FolderPath")
            path_lbl.setToolTip(folder_path)
            text_col.addWidget(title_lbl)
            text_col.addWidget(path_lbl)
            lay.addLayout(text_col, 1)

            self.rm_btn = QtWidgets.QPushButton("×")
            self.rm_btn.setObjectName("RowRemoveBtn")
            self.rm_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.rm_btn.clicked.connect(lambda: on_remove(self.folder_path))
            lay.addWidget(self.rm_btn)

        def set_controls_enabled(self, enabled: bool) -> None:
            self.rm_btn.setEnabled(enabled)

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
            self._row_widgets: list[_FolderRowWidget] = []

            cfg = self._config_loader()
            raw_lang = cfg.get("Lang") or detect_default_lang()
            self.lang: str = raw_lang if raw_lang in ("zh", "en") else "zh"

            saved_roots = [str(Path(r).resolve()) for r in (cfg.get("PhotoRoots") or []) if Path(r).is_dir()]
            raw_excludes = list(cfg.get("ExcludeFolders") or [])
            if initial_roots:
                merged, _, _ = merge_dropped_folders(saved_roots, initial_roots)
                self.photo_roots = merged
                if merged != saved_roots:
                    self._save_config(merged, raw_excludes, self.lang)
            else:
                self.photo_roots = saved_roots
            self.exclude_folders: list[str] = raw_excludes

            self._bridge = _WorkerBridge(self)
            self._bridge.scan_progress.connect(self._on_scan_progress)
            self._bridge.scan_done.connect(self._on_scan_done)
            self._bridge.scan_error.connect(self._on_scan_error)
            self._bridge.install_log.connect(self._on_install_log)
            self._bridge.install_done.connect(self._on_install_done)

            self.setAcceptDrops(True)
            self.setStyleSheet(_DARKROOM_QSS)
            self.setWindowIcon(QtGui.QIcon(_draw_aperture_pixmap(64)))
            self.setMinimumSize(620, 540)
            self.resize(670, 595)
            self._build_ui()
            _apply_windows_dark_titlebar(int(self.winId()))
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
            root_layout.setContentsMargins(20, 16, 20, 18)
            root_layout.setSpacing(12)

            # Header with custom Aperture Logo + Environment Pill + Language Toggle
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(12)

            logo_lbl = QtWidgets.QLabel()
            logo_lbl.setPixmap(_draw_aperture_pixmap(38))
            logo_lbl.setFixedSize(38, 38)
            header.addWidget(logo_lbl)

            title_col = QtWidgets.QVBoxLayout()
            title_col.setSpacing(2)
            title_top = QtWidgets.QHBoxLayout()
            title_top.setSpacing(8)
            self.title_label = QtWidgets.QLabel()
            self.title_label.setObjectName("TitleLabel")
            self.version_label = QtWidgets.QLabel(APP_VERSION)
            self.version_label.setObjectName("VersionPill")
            self.version_label.setFixedHeight(20)
            title_top.addWidget(self.title_label)
            title_top.addWidget(self.version_label)
            title_top.addStretch(1)

            self.subtitle_label = QtWidgets.QLabel()
            self.subtitle_label.setObjectName("SubtitleLabel")
            title_col.addLayout(title_top)
            title_col.addWidget(self.subtitle_label)
            header.addLayout(title_col, 1)

            pills_col = QtWidgets.QHBoxLayout()
            pills_col.setSpacing(7)
            self.et_status_label = QtWidgets.QLabel()
            self.et_status_label.setObjectName("StatusPillReady")
            self.et_status_label.setFixedHeight(26)
            self.et_status_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.et_install_btn = QtWidgets.QPushButton()
            self.et_install_btn.setObjectName("WarnPillBtn")
            self.et_install_btn.setFixedHeight(26)
            self.et_install_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.et_install_btn.clicked.connect(self._on_install_exiftool)

            self.lang_btn = QtWidgets.QPushButton()
            self.lang_btn.setObjectName("LangPillBtn")
            self.lang_btn.setFixedHeight(26)
            self.lang_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.lang_btn.clicked.connect(self.toggle_language)

            pills_col.addWidget(self.et_status_label)
            pills_col.addWidget(self.et_install_btn)
            pills_col.addWidget(self.lang_btn)
            header.addLayout(pills_col, 0)
            root_layout.addLayout(header)

            # Card 1: Photo Folders + Drag & Drop Area
            folders_card = QtWidgets.QFrame()
            folders_card.setObjectName("Card")
            fc_lay = QtWidgets.QVBoxLayout(folders_card)
            fc_lay.setContentsMargins(15, 13, 15, 13)
            fc_lay.setSpacing(10)

            fc_head = QtWidgets.QHBoxLayout()
            fc_head.setSpacing(8)
            self.folders_title = QtWidgets.QLabel()
            self.folders_title.setObjectName("SectionLabel")
            self.drop_hint_label = QtWidgets.QLabel()
            self.drop_hint_label.setObjectName("MutedLabel")
            self.clear_btn = QtWidgets.QPushButton()
            self.clear_btn.setObjectName("TextClearBtn")
            self.clear_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.clear_btn.clicked.connect(self._on_clear_folders)
            self.add_btn = QtWidgets.QPushButton()
            self.add_btn.setObjectName("GhostSmallBtn")
            self.add_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.add_btn.clicked.connect(self._on_add_folder)

            fc_head.addWidget(self.folders_title)
            fc_head.addWidget(self.drop_hint_label)
            fc_head.addStretch(1)
            fc_head.addWidget(self.clear_btn)
            fc_head.addWidget(self.add_btn)
            fc_lay.addLayout(fc_head)

            self.drop_frame = QtWidgets.QFrame()
            self.drop_frame.setObjectName("DropFrame")
            self.drop_frame.setProperty("dropActive", False)
            df_lay = QtWidgets.QVBoxLayout(self.drop_frame)
            df_lay.setContentsMargins(8, 8, 8, 8)

            self.drop_stack = QtWidgets.QStackedWidget()
            df_lay.addWidget(self.drop_stack)

            # Page 0: Empty Dropzone Hero
            hero_page = QtWidgets.QWidget()
            hero_lay = QtWidgets.QVBoxLayout(hero_page)
            hero_lay.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            hero_lay.setSpacing(6)
            hero_icon = QtWidgets.QLabel()
            hero_icon.setPixmap(_draw_folder_pixmap(34))
            hero_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.hero_title = QtWidgets.QLabel()
            self.hero_title.setObjectName("HeroTitle")
            self.hero_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.hero_sub = QtWidgets.QLabel()
            self.hero_sub.setObjectName("MutedLabel")
            self.hero_sub.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            hero_lay.addWidget(hero_icon)
            hero_lay.addWidget(self.hero_title)
            hero_lay.addWidget(self.hero_sub)
            self.drop_stack.addWidget(hero_page)

            # Page 1: Scrollable Folder Row Cards
            self.folders_scroll = QtWidgets.QScrollArea()
            self.folders_scroll.setWidgetResizable(True)
            self.folders_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll_body = QtWidgets.QWidget()
            self.rows_layout = QtWidgets.QVBoxLayout(scroll_body)
            self.rows_layout.setContentsMargins(2, 2, 2, 2)
            self.rows_layout.setSpacing(6)
            self.rows_layout.addStretch(1)
            self.folders_scroll.setWidget(scroll_body)
            self.drop_stack.addWidget(self.folders_scroll)

            self.drop_frame.setMinimumHeight(130)
            fc_lay.addWidget(self.drop_frame, 1)
            root_layout.addWidget(folders_card, 1)

            # Card 2: Preferences (Excludes + Custom Toggle Switches)
            prefs_card = QtWidgets.QFrame()
            prefs_card.setObjectName("Card")
            pr_lay = QtWidgets.QVBoxLayout(prefs_card)
            pr_lay.setContentsMargins(15, 12, 15, 12)
            pr_lay.setSpacing(10)

            excl_row = QtWidgets.QHBoxLayout()
            excl_row.setSpacing(10)
            self.exclude_label = QtWidgets.QLabel()
            self.exclude_label.setObjectName("SectionLabel")
            self.exclude_edit = QtWidgets.QLineEdit(", ".join(self.exclude_folders))
            self.exclude_edit.setAcceptDrops(False)
            self.exclude_edit.editingFinished.connect(self._persist_current_config)
            excl_row.addWidget(self.exclude_label)
            excl_row.addWidget(self.exclude_edit, 1)
            pr_lay.addLayout(excl_row)

            opts_row = QtWidgets.QHBoxLayout()
            opts_row.setSpacing(20)
            self.cache_cb = _ToggleSwitch()
            self.cache_cb.setChecked(True)
            self.db_cb = _ToggleSwitch()
            self.db_cb.setChecked(True)
            opts_row.addWidget(self.cache_cb)
            opts_row.addWidget(self.db_cb)
            opts_row.addStretch(1)
            pr_lay.addLayout(opts_row)
            root_layout.addWidget(prefs_card)

            # Card 3: Progress + Collapsible Results/Logs + Action Buttons
            act_card = QtWidgets.QFrame()
            act_card.setObjectName("Card")
            act_lay = QtWidgets.QVBoxLayout(act_card)
            act_lay.setContentsMargins(15, 13, 15, 13)
            act_lay.setSpacing(10)

            self.status_label = QtWidgets.QLabel()
            self.status_label.setObjectName("SectionLabel")
            self.progress_bar = QtWidgets.QProgressBar()
            self.progress_bar.setTextVisible(False)
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            act_lay.addWidget(self.status_label)
            act_lay.addWidget(self.progress_bar)

            # Stat mini-cards (visible after scan completes)
            self.stats_frame = QtWidgets.QFrame()
            st_lay = QtWidgets.QHBoxLayout(self.stats_frame)
            st_lay.setContentsMargins(0, 2, 0, 0)
            st_lay.setSpacing(8)
            self._stat_cards: list[tuple[QtWidgets.QLabel, QtWidgets.QLabel]] = []
            for idx in range(3):
                sc = QtWidgets.QFrame()
                sc.setObjectName("StatCard")
                sc_v = QtWidgets.QVBoxLayout(sc)
                sc_v.setContentsMargins(10, 7, 10, 7)
                sc_v.setSpacing(1)
                val_lbl = QtWidgets.QLabel("-")
                val_lbl.setObjectName("StatValueAccent" if idx == 2 else "StatValue")
                cap_lbl = QtWidgets.QLabel()
                cap_lbl.setObjectName("StatCaption")
                sc_v.addWidget(val_lbl)
                sc_v.addWidget(cap_lbl)
                st_lay.addWidget(sc, 1)
                self._stat_cards.append((val_lbl, cap_lbl))
            self.stats_frame.setVisible(False)
            act_lay.addWidget(self.stats_frame)

            # Log/error readout (hidden when idle so there is zero empty box clutter)
            self.summary_box = QtWidgets.QPlainTextEdit()
            self.summary_box.setObjectName("SummaryBox")
            self.summary_box.setReadOnly(True)
            self.summary_box.setMaximumHeight(64)
            self.summary_box.setVisible(False)
            act_lay.addWidget(self.summary_box)

            btn_row = QtWidgets.QHBoxLayout()
            btn_row.setSpacing(8)
            self.run_btn = QtWidgets.QPushButton()
            self.run_btn.setObjectName("PrimaryButton")
            self.run_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.rescan_btn = QtWidgets.QPushButton()
            self.rescan_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.open_last_btn = QtWidgets.QPushButton()
            self.open_last_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.open_dir_btn = QtWidgets.QPushButton()
            self.open_dir_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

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
            self.hero_title.setText(t(self.lang, "gui_drop_hero_title"))
            self.hero_sub.setText(t(self.lang, "gui_drop_hero_sub"))
            self.add_btn.setText(t(self.lang, "gui_btn_add"))
            self.clear_btn.setText(t(self.lang, "gui_btn_clear"))
            self.exclude_label.setText(t(self.lang, "gui_excludes_label"))
            self.exclude_edit.setPlaceholderText(t(self.lang, "gui_excludes_ph"))
            self.cache_cb.setText(t(self.lang, "gui_opt_cache"))
            self.db_cb.setText(t(self.lang, "gui_opt_db"))
            self.et_install_btn.setText(t(self.lang, "gui_et_missing"))
            self.run_btn.setText(t(self.lang, "gui_btn_run"))
            self.rescan_btn.setText(t(self.lang, "gui_btn_rescan"))
            self.open_last_btn.setText(t(self.lang, "gui_btn_open_last"))
            self.open_dir_btn.setText(t(self.lang, "gui_btn_open_dir"))
            stat_keys = ("gui_stat_photos", "gui_stat_pairs", "gui_stat_keeper")
            for idx, (_, cap_lbl) in enumerate(self._stat_cards):
                cap_lbl.setText(t(self.lang, stat_keys[idx]))
            if not self._busy and not self.stats_frame.isVisible():
                self.status_label.setText(t(self.lang, "gui_status_idle"))
            self._refresh_exiftool_status()

        def toggle_language(self) -> None:
            if self._busy:
                return
            self.lang = "en" if self.lang == "zh" else "zh"
            self._persist_current_config()
            self._apply_texts()

        def _refresh_folders_list(self) -> None:
            for w in self._row_widgets:
                self.rows_layout.removeWidget(w)
                w.deleteLater()
            self._row_widgets.clear()

            for r in self.photo_roots:
                row_w = _FolderRowWidget(r, self._remove_single_folder)
                self.rows_layout.insertWidget(self.rows_layout.count() - 1, row_w)
                self._row_widgets.append(row_w)

            has_items = len(self.photo_roots) > 0
            self.drop_stack.setCurrentIndex(1 if has_items else 0)
            self.clear_btn.setVisible(has_items)
            self.clear_btn.setEnabled(not self._busy and has_items)

        def _remove_single_folder(self, folder_path: str) -> None:
            if self._busy:
                return
            self.photo_roots = [r for r in self.photo_roots if r != folder_path]
            self._refresh_folders_list()
            self._refresh_last_report_state()
            self._persist_current_config()

        def _refresh_exiftool_status(self) -> Optional[str]:
            et = resolve_exiftool(project_root=self.project_root)
            if et:
                self.et_status_label.setText(t(self.lang, "gui_et_ready"))
                self.et_status_label.setToolTip(et)
                self.et_status_label.setVisible(True)
                self.et_install_btn.setVisible(False)
            else:
                self.et_status_label.setVisible(False)
                self.et_install_btn.setText(t(self.lang, "gui_et_missing"))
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
            for row_w in self._row_widgets:
                row_w.set_controls_enabled(not busy)
            self.clear_btn.setEnabled(not busy and len(self.photo_roots) > 0)
            self.open_last_btn.setEnabled(not busy and self._last_report is not None)

        def _set_drop_highlight(self, active: bool) -> None:
            if self.drop_frame.property("dropActive") == active:
                return
            self.drop_frame.setProperty("dropActive", active)
            self.drop_frame.style().unpolish(self.drop_frame)
            self.drop_frame.style().polish(self.drop_frame)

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
                self._set_drop_highlight(True)
                event.acceptProposedAction()
            else:
                event.ignore()

        def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
            self._set_drop_highlight(False)
            super().dragLeaveEvent(event)

        def dropEvent(self, event: QtGui.QDropEvent) -> None:
            self._set_drop_highlight(False)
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
            self.stats_frame.setVisible(False)
            self.summary_box.clear()
            self.summary_box.setVisible(True)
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
                self.summary_box.setVisible(False)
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
            self.stats_frame.setVisible(False)
            self.summary_box.clear()
            self.summary_box.setVisible(False)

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

            total = int(health.get("logical_photos", 0))
            deduped = int(health.get("deduped_pairs", 0))
            rated = int(health.get("rated_photos", 0))
            pct = (rated / total * 100.0) if total else 0.0
            elapsed = float(health.get("elapsed_sec", 0.0))

            self._stat_cards[0][0].setText(f"{total:,}")
            self._stat_cards[1][0].setText(f"{deduped:,}")
            self._stat_cards[2][0].setText(f"{pct:.1f}%")
            self.stats_frame.setVisible(True)
            self.summary_box.setVisible(False)
            self.status_label.setText(f"{t(self.lang, 'gui_stage_done', out_path.name)} ({elapsed:.2f}s)")
            self.open_browser_fn(out_path)

        def _on_scan_error(self, err_msg: str) -> None:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self._set_busy(False)
            self.stats_frame.setVisible(False)
            self.summary_box.setVisible(True)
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
    app.setWindowIcon(_QtGui.QIcon(_draw_aperture_pixmap(64)))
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
