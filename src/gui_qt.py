"""Minimalist cross-platform PySide6 desktop GUI for lens-note with multi-theme & auto light/dark switching."""

from __future__ import annotations

import inspect
import json
import math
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

THEME_ORDER: tuple[str, ...] = (
    "auto",
    "bw_light",
    "bw_dark",
    "slate_blue",
    "daylight_blue",
    "amber_dark",
)

THEMES: dict[str, dict[str, Any]] = {
    "bw_light": {
        "key": "bw_light",
        "is_dark": False,
        "bg": "#F6F6F7",
        "card": "#FFFFFF",
        "card_border": "#E3E5E9",
        "surface_alt": "#F2F3F6",
        "row_bg": "#F9F9FB",
        "row_hover": "#F0F2F5",
        "row_border": "#E5E7EC",
        "drop_border": "#C6C9D2",
        "drop_active_bg": "#ECEEF3",
        "text": "#111214",
        "text_soft": "#3A3D45",
        "muted": "#6F7480",
        "accent": "#141416",
        "accent_hover": "#2B2D33",
        "accent_text": "#FFFFFF",
        "accent_disabled_bg": "#CFD2DA",
        "accent_disabled_text": "#FFFFFF",
        "pill_bg": "#EFF0F4",
        "pill_border": "#DCDFE6",
        "btn_bg": "#F4F5F7",
        "btn_border": "#DCDEE5",
        "btn_hover": "#E8EAEF",
        "ready_bg": "#EAF7EF",
        "ready_border": "#B8E3C8",
        "ready_text": "#167940",
        "warn_bg": "#FDF0EE",
        "warn_border": "#F5C2BA",
        "warn_text": "#C93B2B",
        "danger_hover_bg": "#FDECEC",
        "danger_text": "#D93829",
        "switch_off_bg": "#D5D8E0",
        "switch_off_border": "#C2C6D0",
        "switch_off_thumb": "#FFFFFF",
        "switch_on_thumb": "#FFFFFF",
        "scroll_handle": "#D0D3DC",
        "logo_ring_fill": "#FFFFFF",
        "logo_ring_inner": "#141416",
    },
    "bw_dark": {
        "key": "bw_dark",
        "is_dark": True,
        "bg": "#0B0B0D",
        "card": "#141417",
        "card_border": "#24242A",
        "surface_alt": "#0F0F12",
        "row_bg": "#1A1A1F",
        "row_hover": "#222229",
        "row_border": "#2B2B33",
        "drop_border": "#34343D",
        "drop_active_bg": "#1D1D24",
        "text": "#F5F5F7",
        "text_soft": "#D2D2D8",
        "muted": "#8C8C96",
        "accent": "#F5F5F7",
        "accent_hover": "#FFFFFF",
        "accent_text": "#0B0B0D",
        "accent_disabled_bg": "#3A3A42",
        "accent_disabled_text": "#7B7B85",
        "pill_bg": "#1D1D22",
        "pill_border": "#303038",
        "btn_bg": "#1D1D22",
        "btn_border": "#31313A",
        "btn_hover": "#28282F",
        "ready_bg": "#12231A",
        "ready_border": "#214632",
        "ready_text": "#52C984",
        "warn_bg": "#2B1615",
        "warn_border": "#5E2B28",
        "warn_text": "#F27A6E",
        "danger_hover_bg": "#341B19",
        "danger_text": "#F27A6E",
        "switch_off_bg": "#27272E",
        "switch_off_border": "#3A3A44",
        "switch_off_thumb": "#8E8E98",
        "switch_on_thumb": "#0B0B0D",
        "scroll_handle": "#34343D",
        "logo_ring_fill": "#141417",
        "logo_ring_inner": "#F5F5F7",
    },
    "slate_blue": {
        "key": "slate_blue",
        "is_dark": True,
        "bg": "#0E131A",
        "card": "#151C26",
        "card_border": "#243042",
        "surface_alt": "#111720",
        "row_bg": "#192230",
        "row_hover": "#202B3D",
        "row_border": "#2A384D",
        "drop_border": "#32435C",
        "drop_active_bg": "#192538",
        "text": "#EDF2F9",
        "text_soft": "#C4D0E0",
        "muted": "#7D8FA8",
        "accent": "#4C8DFF",
        "accent_hover": "#69A1FF",
        "accent_text": "#FFFFFF",
        "accent_disabled_bg": "#263B5E",
        "accent_disabled_text": "#7D95BD",
        "pill_bg": "#1B2432",
        "pill_border": "#2C3B52",
        "btn_bg": "#1B2432",
        "btn_border": "#2E3E56",
        "btn_hover": "#253144",
        "ready_bg": "#11251E",
        "ready_border": "#1F4A39",
        "ready_text": "#4CD08E",
        "warn_bg": "#2B181A",
        "warn_border": "#612F33",
        "warn_text": "#F28086",
        "danger_hover_bg": "#381E21",
        "danger_text": "#F28086",
        "switch_off_bg": "#243042",
        "switch_off_border": "#35455E",
        "switch_off_thumb": "#8FA1B9",
        "switch_on_thumb": "#FFFFFF",
        "scroll_handle": "#314056",
        "logo_ring_fill": "#151C26",
        "logo_ring_inner": "#4C8DFF",
    },
    "daylight_blue": {
        "key": "daylight_blue",
        "is_dark": False,
        "bg": "#F2F5FA",
        "card": "#FFFFFF",
        "card_border": "#DCE3EE",
        "surface_alt": "#F7F9FC",
        "row_bg": "#F8FAFD",
        "row_hover": "#EDF3FC",
        "row_border": "#E0E7F2",
        "drop_border": "#C0CEE0",
        "drop_active_bg": "#E9F1FD",
        "text": "#131B26",
        "text_soft": "#344256",
        "muted": "#66768D",
        "accent": "#2563EB",
        "accent_hover": "#3B76F6",
        "accent_text": "#FFFFFF",
        "accent_disabled_bg": "#B8CDF7",
        "accent_disabled_text": "#FFFFFF",
        "pill_bg": "#EDF3FB",
        "pill_border": "#D4E0F0",
        "btn_bg": "#F4F7FC",
        "btn_border": "#D7E1EE",
        "btn_hover": "#E8EFF9",
        "ready_bg": "#EAF8F0",
        "ready_border": "#BCE5CD",
        "ready_text": "#157F47",
        "warn_bg": "#FEF0EE",
        "warn_border": "#F6C5BF",
        "warn_text": "#C9372C",
        "danger_hover_bg": "#FDEBEB",
        "danger_text": "#D93829",
        "switch_off_bg": "#CFD8E6",
        "switch_off_border": "#BAC6D8",
        "switch_off_thumb": "#FFFFFF",
        "switch_on_thumb": "#FFFFFF",
        "scroll_handle": "#C7D2E2",
        "logo_ring_fill": "#FFFFFF",
        "logo_ring_inner": "#2563EB",
    },
    "amber_dark": {
        "key": "amber_dark",
        "is_dark": True,
        "bg": "#101012",
        "card": "#17171A",
        "card_border": "#29292F",
        "surface_alt": "#131316",
        "row_bg": "#1C1C21",
        "row_hover": "#24242A",
        "row_border": "#2E2E35",
        "drop_border": "#3A3730",
        "drop_active_bg": "#211C14",
        "text": "#F3EFE9",
        "text_soft": "#CFC9C0",
        "muted": "#8E8981",
        "accent": "#D4A359",
        "accent_hover": "#E2B56E",
        "accent_text": "#12100E",
        "accent_disabled_bg": "#473B28",
        "accent_disabled_text": "#857A6B",
        "pill_bg": "#1F1D19",
        "pill_border": "#383229",
        "btn_bg": "#1F1E22",
        "btn_border": "#333138",
        "btn_hover": "#2A282D",
        "ready_bg": "#14241B",
        "ready_border": "#254533",
        "ready_text": "#58C688",
        "warn_bg": "#2B1917",
        "warn_border": "#66362E",
        "warn_text": "#EE846C",
        "danger_hover_bg": "#36201D",
        "danger_text": "#EE846C",
        "switch_off_bg": "#2A292E",
        "switch_off_border": "#3D3B42",
        "switch_off_thumb": "#9A958E",
        "switch_on_thumb": "#12100E",
        "scroll_handle": "#37353C",
        "logo_ring_fill": "#17171A",
        "logo_ring_inner": "#D4A359",
    },
}


def detect_system_is_dark() -> bool:
    """Detect whether the current OS prefers Dark mode (Qt StyleHints + OS fallback)."""
    if QtWidgets is not None:
        try:
            app = QtWidgets.QApplication.instance()
            if app is not None and hasattr(app, "styleHints"):
                hints = app.styleHints()
                if hasattr(hints, "colorScheme"):
                    scheme = hints.colorScheme()
                    if scheme == QtCore.Qt.ColorScheme.Dark:
                        return True
                    if scheme == QtCore.Qt.ColorScheme.Light:
                        return False
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as k:
                val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
                return int(val) == 0
        except Exception:
            return False

    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            return "dark" in (proc.stdout or "").lower()
        except Exception:
            return False

    return False


def resolve_theme_palette(theme_key: str, system_is_dark: Optional[bool] = None) -> dict[str, Any]:
    """Resolve 'auto' or explicit theme key into a concrete color palette dict."""
    key = (theme_key or "auto").strip()
    if key not in THEMES:
        is_dark = detect_system_is_dark() if system_is_dark is None else bool(system_is_dark)
        return THEMES["bw_dark" if is_dark else "bw_light"]
    return THEMES[key]


def build_theme_qss(p: dict[str, Any]) -> str:
    """Build complete Qt stylesheet from a concrete theme palette dictionary."""
    return f"""
QMainWindow {{
    background-color: {p['bg']};
    color: {p['text']};
}}
QWidget {{
    color: {p['text']};
    font-size: 13px;
}}
QFrame#Card {{
    background-color: {p['card']};
    border: 1px solid {p['card_border']};
    border-radius: 12px;
}}
QFrame#DropFrame {{
    background-color: {p['surface_alt']};
    border: 1.5px dashed {p['drop_border']};
    border-radius: 10px;
}}
QFrame#DropFrame[dropActive="true"] {{
    background-color: {p['drop_active_bg']};
    border: 1.5px dashed {p['accent']};
}}
QFrame#FolderRow {{
    background-color: {p['row_bg']};
    border: 1px solid {p['row_border']};
    border-radius: 8px;
}}
QFrame#FolderRow:hover {{
    background-color: {p['row_hover']};
    border-color: {p['drop_border']};
}}
QFrame#StatCard {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['card_border']};
    border-radius: 9px;
}}
QLabel#TitleLabel {{
    font-size: 18px;
    font-weight: 700;
    color: {p['text']};
}}
QLabel#SubtitleLabel {{
    font-size: 12px;
    color: {p['muted']};
}}
QLabel#VersionPill {{
    background-color: {p['pill_bg']};
    border: 1px solid {p['pill_border']};
    border-radius: 6px;
    padding: 0px 8px;
    font-size: 11px;
    color: {p['text_soft']};
    font-weight: 600;
}}
QLabel#StatusPillReady {{
    background-color: {p['ready_bg']};
    border: 1px solid {p['ready_border']};
    border-radius: 13px;
    padding: 0px 11px;
    font-size: 11.5px;
    color: {p['ready_text']};
    font-weight: 600;
}}
QLabel#SectionLabel {{
    font-size: 12px;
    font-weight: 600;
    color: {p['text_soft']};
}}
QLabel#MutedLabel {{
    font-size: 11.5px;
    color: {p['muted']};
}}
QLabel#HeroTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {p['text']};
}}
QLabel#FolderName {{
    font-size: 13px;
    font-weight: 600;
    color: {p['text']};
}}
QLabel#FolderPath {{
    font-size: 11.5px;
    color: {p['muted']};
}}
QLabel#StatValue {{
    font-size: 17px;
    font-weight: 700;
    color: {p['text']};
}}
QLabel#StatValueAccent {{
    font-size: 17px;
    font-weight: 700;
    color: {p['accent']};
}}
QLabel#StatCaption {{
    font-size: 11px;
    color: {p['muted']};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['scroll_handle']};
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QLineEdit {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['card_border']};
    border-radius: 8px;
    padding: 7px 11px;
    color: {p['text']};
    selection-background-color: {p['accent']};
    selection-color: {p['accent_text']};
}}
QLineEdit:focus {{
    border-color: {p['accent']};
}}
QPlainTextEdit#SummaryBox {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['card_border']};
    border-radius: 8px;
    padding: 6px 8px;
    color: {p['text_soft']};
    font-size: 11.5px;
}}
QPushButton {{
    background-color: {p['btn_bg']};
    border: 1px solid {p['btn_border']};
    border-radius: 8px;
    padding: 7px 14px;
    color: {p['text']};
    font-weight: 600;
    font-size: 12.5px;
}}
QPushButton:hover {{
    background-color: {p['btn_hover']};
    border-color: {p['drop_border']};
}}
QPushButton:disabled {{
    color: {p['muted']};
    background-color: {p['surface_alt']};
    border-color: {p['card_border']};
}}
QPushButton#PrimaryButton {{
    background-color: {p['accent']};
    border: 1px solid {p['accent']};
    color: {p['accent_text']};
    padding: 9px 20px;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#PrimaryButton:hover {{
    background-color: {p['accent_hover']};
    border-color: {p['accent_hover']};
}}
QPushButton#PrimaryButton:disabled {{
    background-color: {p['accent_disabled_bg']};
    border-color: {p['accent_disabled_bg']};
    color: {p['accent_disabled_text']};
}}
QPushButton#GhostSmallBtn {{
    background-color: {p['pill_bg']};
    border: 1px solid {p['pill_border']};
    border-radius: 7px;
    padding: 4px 11px;
    font-size: 12px;
    color: {p['text']};
}}
QPushButton#GhostSmallBtn:hover {{
    background-color: {p['btn_hover']};
    border-color: {p['accent']};
}}
QPushButton#TextClearBtn {{
    background-color: transparent;
    border: none;
    padding: 4px 8px;
    font-size: 12px;
    color: {p['muted']};
}}
QPushButton#TextClearBtn:hover {{
    color: {p['danger_text']};
}}
QPushButton#RowRemoveBtn {{
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-width: 24px;
    max-width: 24px;
    min-height: 24px;
    max-height: 24px;
    font-size: 14px;
    color: {p['muted']};
}}
QPushButton#RowRemoveBtn:hover {{
    background-color: {p['danger_hover_bg']};
    color: {p['danger_text']};
}}
QPushButton#WarnPillBtn {{
    background-color: {p['warn_bg']};
    border: 1px solid {p['warn_border']};
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11.5px;
    color: {p['warn_text']};
}}
QPushButton#HeaderPillBtn {{
    background-color: {p['pill_bg']};
    border: 1px solid {p['pill_border']};
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11.5px;
    color: {p['text_soft']};
}}
QPushButton#HeaderPillBtn:hover {{
    border-color: {p['accent']};
    color: {p['text']};
}}
QPushButton#HeaderPillBtn::menu-indicator {{
    image: none;
    width: 0px;
}}
QMenu {{
    background-color: {p['card']};
    border: 1px solid {p['card_border']};
    border-radius: 8px;
    padding: 4px;
    color: {p['text']};
}}
QMenu::item {{
    padding: 6px 14px 6px 10px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background-color: {p['row_hover']};
    color: {p['text']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['card_border']};
    margin: 4px 8px;
}}
QProgressBar {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['card_border']};
    border-radius: 3px;
    height: 6px;
}}
QProgressBar::chunk {{
    background-color: {p['accent']};
    border-radius: 3px;
}}
"""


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
    theme: str = "auto",
) -> None:
    cfg_path = get_config_path(project_root)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "PhotoRoots": photo_roots,
        "ExcludeFolders": exclude_folders,
        "Lang": lang,
        "Theme": theme,
    }
    cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _hex_to_colorref_bgr(hex_color: str) -> int:
    s = hex_color.lstrip("#")
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return (b << 16) | (g << 8) | r


def _apply_windows_titlebar_theme(win_id: int, palette: dict[str, Any]) -> None:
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
        dark = ctypes.c_int(1 if palette.get("is_dark", True) else 0)
        for attr in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        caption_color = ctypes.c_int(_hex_to_colorref_bgr(palette["bg"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
    except Exception:
        pass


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

    def _draw_aperture_pixmap(size: int = 64, palette: Optional[dict[str, Any]] = None) -> QtGui.QPixmap:
        pal = palette or THEMES["bw_dark"]
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        cx = cy = size / 2.0
        r_outer = size * 0.45
        p.setBrush(QtGui.QColor(pal["logo_ring_fill"]))
        p.setPen(QtGui.QPen(QtGui.QColor(pal["accent"]), max(1.6, size * 0.055)))
        p.drawEllipse(QtCore.QPointF(cx, cy), r_outer, r_outer)

        inner_c = QtGui.QColor(pal["logo_ring_inner"])
        ring_soft = QtGui.QColor(inner_c.red(), inner_c.green(), inner_c.blue(), 95)
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(ring_soft, max(1.0, size * 0.028)))
        r_mid = size * 0.28
        p.drawEllipse(QtCore.QPointF(cx, cy), r_mid, r_mid)

        p.setPen(
            QtGui.QPen(
                inner_c,
                max(1.1, size * 0.032),
                QtCore.Qt.PenStyle.SolidLine,
                QtCore.Qt.PenCapStyle.RoundCap,
            )
        )
        for i in range(6):
            ang = math.radians(i * 60 + 15)
            ang2 = math.radians(i * 60 + 75)
            x1 = cx + math.cos(ang) * (r_mid * 0.45)
            y1 = cy + math.sin(ang) * (r_mid * 0.45)
            x2 = cx + math.cos(ang2) * (r_mid * 1.12)
            y2 = cy + math.sin(ang2) * (r_mid * 1.12)
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(x2, y2))

        p.setBrush(inner_c)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.drawEllipse(QtCore.QPointF(cx, cy), size * 0.075, size * 0.075)
        p.end()
        return pm

    def _draw_folder_pixmap(size: int = 24, palette: Optional[dict[str, Any]] = None) -> QtGui.QPixmap:
        pal = palette or THEMES["bw_dark"]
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

        acc = QtGui.QColor(pal["accent"])
        fill = QtGui.QColor(acc.red(), acc.green(), acc.blue(), 34)
        p.setBrush(fill)
        p.setPen(
            QtGui.QPen(
                acc,
                1.5,
                QtCore.Qt.PenStyle.SolidLine,
                QtCore.Qt.PenCapStyle.RoundCap,
                QtCore.Qt.PenJoinStyle.RoundJoin,
            )
        )
        p.drawPath(path)
        p.end()
        return pm

    class _ToggleSwitch(QtWidgets.QCheckBox):
        """Theme-aware custom-painted pill toggle switch keeping full QCheckBox API."""

        def __init__(self, text: str = "", parent: Optional[QtWidgets.QWidget] = None) -> None:
            super().__init__(text, parent)
            self._palette: dict[str, Any] = THEMES["bw_dark"]
            self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        def set_palette(self, palette: dict[str, Any]) -> None:
            self._palette = palette
            self.update()

        def sizeHint(self) -> QtCore.QSize:
            fm = self.fontMetrics()
            w = 42 + (fm.horizontalAdvance(self.text()) + 10 if self.text() else 0)
            return QtCore.QSize(w, max(24, fm.height() + 6))

        def hitButton(self, pos: QtCore.QPoint) -> bool:
            return self.rect().contains(pos)

        def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
            pal = self._palette
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

            track_w, track_h = 34, 18
            y0 = (self.height() - track_h) // 2
            track_rect = QtCore.QRectF(0.5, float(y0), float(track_w), float(track_h))

            checked = self.isChecked()
            enabled = self.isEnabled()
            if not enabled:
                track_color = QtGui.QColor(pal["switch_off_bg"])
                thumb_color = QtGui.QColor(pal["muted"])
            elif checked:
                track_color = QtGui.QColor(pal["accent"])
                thumb_color = QtGui.QColor(pal["switch_on_thumb"])
            else:
                track_color = QtGui.QColor(pal["switch_off_bg"])
                thumb_color = QtGui.QColor(pal["switch_off_thumb"])

            if checked:
                p.setPen(QtCore.Qt.PenStyle.NoPen)
            else:
                p.setPen(QtGui.QPen(QtGui.QColor(pal["switch_off_border"]), 1.0))
            p.setBrush(track_color)
            p.drawRoundedRect(track_rect, track_h / 2.0, track_h / 2.0)

            knob_d = 12.0
            kx = (track_w - knob_d - 3.0) if checked else 3.5
            ky = y0 + (track_h - knob_d) / 2.0
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(thumb_color)
            p.drawEllipse(QtCore.QRectF(kx, ky, knob_d, knob_d))

            if self.text():
                p.setPen(QtGui.QColor(pal["text"]) if enabled else QtGui.QColor(pal["muted"]))
                text_rect = QtCore.QRect(track_w + 10, 0, self.width() - track_w - 10, self.height())
                p.drawText(
                    text_rect,
                    QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft,
                    self.text(),
                )
            p.end()

    class _FolderRowWidget(QtWidgets.QFrame):
        """Single folder card with theme-reactive icon badge, title/path stack, and inline remove button."""

        def __init__(
            self,
            folder_path: str,
            on_remove: Callable[[str], None],
            palette: dict[str, Any],
            parent: Optional[QtWidgets.QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self.setObjectName("FolderRow")
            self.folder_path = folder_path
            self.setFixedHeight(46)

            lay = QtWidgets.QHBoxLayout(self)
            lay.setContentsMargins(10, 6, 8, 6)
            lay.setSpacing(10)

            self.icon_lbl = QtWidgets.QLabel()
            self.icon_lbl.setPixmap(_draw_folder_pixmap(22, palette))
            self.icon_lbl.setFixedSize(24, 24)
            lay.addWidget(self.icon_lbl)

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

        def set_palette(self, palette: dict[str, Any]) -> None:
            self.icon_lbl.setPixmap(_draw_folder_pixmap(22, palette))

        def set_controls_enabled(self, enabled: bool) -> None:
            self.rm_btn.setEnabled(enabled)

    class _WorkerBridge(QtCore.QObject):
        scan_progress = QtCore.Signal(dict)
        scan_done = QtCore.Signal(dict, str)
        scan_error = QtCore.Signal(str)
        install_log = QtCore.Signal(str)
        install_done = QtCore.Signal(str)

    class LensNoteMainWindow(QtWidgets.QMainWindow):
        """Minimalist multi-theme Qt main window with auto light/dark switching."""

        def __init__(
            self,
            initial_roots: Optional[list[str]] = None,
            project_root: Optional[Path] = None,
            open_browser_fn: Optional[Callable[[Path], None]] = None,
            config_loader: Optional[Callable[[], dict[str, Any]]] = None,
            config_saver: Optional[Callable[..., None]] = None,
        ) -> None:
            super().__init__()
            self.project_root = project_root
            self.open_browser_fn = open_browser_fn or open_path_in_os
            self._config_loader = config_loader or (lambda: _default_config_loader(self.project_root))
            self._config_saver = config_saver or (
                lambda r, e, l, th="auto": _default_config_saver(self.project_root, r, e, l, th)
            )
            self._busy = False
            self._last_report: Optional[Path] = None
            self._row_widgets: list[_FolderRowWidget] = []

            cfg = self._config_loader()
            raw_lang = cfg.get("Lang") or detect_default_lang()
            self.lang: str = raw_lang if raw_lang in ("zh", "en") else "zh"

            raw_theme = str(cfg.get("Theme") or "auto").strip()
            self.theme_key: str = raw_theme if raw_theme in THEME_ORDER else "auto"
            self._active_palette: dict[str, Any] = resolve_theme_palette(self.theme_key)

            saved_roots = [str(Path(r).resolve()) for r in (cfg.get("PhotoRoots") or []) if Path(r).is_dir()]
            raw_excludes = list(cfg.get("ExcludeFolders") or [])
            if initial_roots:
                merged, _, _ = merge_dropped_folders(saved_roots, initial_roots)
                self.photo_roots = merged
                if merged != saved_roots:
                    self._save_config(merged, raw_excludes, self.lang, self.theme_key)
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
            self.setMinimumSize(620, 540)
            self.resize(680, 600)
            self._build_ui()
            self._connect_system_theme_signal()
            self._apply_theme()
            self._apply_texts()
            self._refresh_folders_list()
            self._refresh_exiftool_status()
            self._refresh_last_report_state()

        def _connect_system_theme_signal(self) -> None:
            try:
                app = QtWidgets.QApplication.instance()
                if app is not None and hasattr(app, "styleHints"):
                    hints = app.styleHints()
                    if hasattr(hints, "colorSchemeChanged"):
                        hints.colorSchemeChanged.connect(self._on_system_color_scheme_changed)
            except Exception:
                pass

        def _on_system_color_scheme_changed(self, *_args: Any) -> None:
            if self.theme_key == "auto":
                self._apply_theme()

        def _save_config(
            self, roots: list[str], excludes: list[str], lang: str, theme: Optional[str] = None
        ) -> None:
            chosen_theme = theme or self.theme_key
            try:
                sig = inspect.signature(self._config_saver)
                params = list(sig.parameters.values())
                accepts_var = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
                if accepts_var or len(params) >= 4:
                    self._config_saver(roots, excludes, lang, chosen_theme)
                else:
                    self._config_saver(roots, excludes, lang)
            except Exception:
                pass

        def _persist_current_config(self) -> None:
            self.exclude_folders = parse_exclude_text(self.exclude_edit.text())
            self._save_config(self.photo_roots, self.exclude_folders, self.lang, self.theme_key)

        def set_theme(self, theme_key: str) -> None:
            if self._busy:
                return
            self.theme_key = theme_key if theme_key in THEME_ORDER else "auto"
            self._persist_current_config()
            self._apply_theme()
            self._refresh_theme_menu_labels()

        def _apply_theme(self) -> None:
            pal = resolve_theme_palette(self.theme_key)
            self._active_palette = pal
            self.setStyleSheet(build_theme_qss(pal))
            icon_pm = _draw_aperture_pixmap(64, pal)
            self.setWindowIcon(QtGui.QIcon(icon_pm))
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.setWindowIcon(QtGui.QIcon(icon_pm))
            self.logo_lbl.setPixmap(_draw_aperture_pixmap(38, pal))
            self.hero_icon.setPixmap(_draw_folder_pixmap(34, pal))
            self.cache_cb.set_palette(pal)
            self.db_cb.set_palette(pal)
            for row_w in self._row_widgets:
                row_w.set_palette(pal)
            _apply_windows_titlebar_theme(int(self.winId()), pal)

        def _build_ui(self) -> None:
            central = QtWidgets.QWidget(self)
            self.setCentralWidget(central)
            root_layout = QtWidgets.QVBoxLayout(central)
            root_layout.setContentsMargins(20, 16, 20, 18)
            root_layout.setSpacing(12)

            # Header
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(12)

            self.logo_lbl = QtWidgets.QLabel()
            self.logo_lbl.setFixedSize(38, 38)
            header.addWidget(self.logo_lbl)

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
            pills_col.setSpacing(6)
            self.et_status_label = QtWidgets.QLabel()
            self.et_status_label.setObjectName("StatusPillReady")
            self.et_status_label.setFixedHeight(26)
            self.et_status_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.et_install_btn = QtWidgets.QPushButton()
            self.et_install_btn.setObjectName("WarnPillBtn")
            self.et_install_btn.setFixedHeight(26)
            self.et_install_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.et_install_btn.clicked.connect(self._on_install_exiftool)

            self.theme_btn = QtWidgets.QPushButton()
            self.theme_btn.setObjectName("HeaderPillBtn")
            self.theme_btn.setFixedHeight(26)
            self.theme_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.theme_menu = QtWidgets.QMenu(self)
            self._theme_actions: dict[str, QtGui.QAction] = {}
            theme_group = QtGui.QActionGroup(self)
            theme_group.setExclusive(True)
            for idx, tkey in enumerate(THEME_ORDER):
                if idx == 1:
                    self.theme_menu.addSeparator()
                act = QtGui.QAction(self)
                act.setCheckable(True)
                act.triggered.connect(lambda _chk=False, k=tkey: self.set_theme(k))
                theme_group.addAction(act)
                self.theme_menu.addAction(act)
                self._theme_actions[tkey] = act
            self.theme_btn.setMenu(self.theme_menu)

            self.lang_btn = QtWidgets.QPushButton()
            self.lang_btn.setObjectName("HeaderPillBtn")
            self.lang_btn.setFixedHeight(26)
            self.lang_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.lang_btn.clicked.connect(self.toggle_language)

            pills_col.addWidget(self.et_status_label)
            pills_col.addWidget(self.et_install_btn)
            pills_col.addWidget(self.theme_btn)
            pills_col.addWidget(self.lang_btn)
            header.addLayout(pills_col, 0)
            root_layout.addLayout(header)

            # Card 1: Photo Folders + Drag & Drop Area
            folders_card = QtWidgets.QFrame()
            folders_card.setObjectName("Card")
            fc_lay = QtWidgets.QVBoxLayout(folders_card)
            fc_lay.setContentsMargins(15, 13, 15, 14)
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
            self.hero_icon = QtWidgets.QLabel()
            self.hero_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.hero_title = QtWidgets.QLabel()
            self.hero_title.setObjectName("HeroTitle")
            self.hero_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.hero_sub = QtWidgets.QLabel()
            self.hero_sub.setObjectName("MutedLabel")
            self.hero_sub.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            hero_lay.addWidget(self.hero_icon)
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

            # Log/error readout (hidden when idle)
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

        def _refresh_theme_menu_labels(self) -> None:
            for tkey, act in self._theme_actions.items():
                act.setText(t(self.lang, f"gui_theme_{tkey}"))
                act.setChecked(tkey == self.theme_key)
            cur_name = t(self.lang, f"gui_theme_{self.theme_key}")
            self.theme_btn.setText(f"{cur_name} ▾")

        def _apply_texts(self) -> None:
            self.setWindowTitle(t(self.lang, "gui_win_title"))
            self.title_label.setText(t(self.lang, "gui_win_title"))
            self.subtitle_label.setText(t(self.lang, "gui_subtitle"))
            self.lang_btn.setText(t(self.lang, "gui_lang_btn"))
            self._refresh_theme_menu_labels()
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
                row_w = _FolderRowWidget(r, self._remove_single_folder, self._active_palette)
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
                self.theme_btn,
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
    config_saver: Optional[Callable[..., None]] = None,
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

    win = LensNoteMainWindow(
        initial_roots=initial_roots,
        project_root=project_root,
        open_browser_fn=open_browser_fn,
        config_loader=config_loader,
        config_saver=config_saver,
    )
    win.show()
    return int(app.exec())
