"""Cross-platform resource, user-data, cache, tools, and output path resolution."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

APP_DIR_NAME = "lens-note"
DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller frozen executable."""
    return bool(getattr(sys, "frozen", False))


def _effective_project_root(project_root: Optional[Path] = None) -> Path:
    return Path(project_root).resolve() if project_root is not None else DEFAULT_PROJECT_ROOT


def _executable_dir() -> Path:
    return Path(sys.executable).resolve().parent


def get_resource_dir(project_root: Optional[Path] = None) -> Path:
    """Return directory containing read-only bundled assets (templates, gear_aliases)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        exe_dir = _executable_dir()
        mac_res = exe_dir.parent / "Resources"
        if (mac_res / "templates").is_dir():
            return mac_res.resolve()
        return exe_dir
    return _effective_project_root(project_root)


def get_app_data_dir(project_root: Optional[Path] = None) -> Path:
    """Return writable directory for persistent config and EXIF cache."""
    if not is_frozen():
        return _effective_project_root(project_root)

    plat = sys.platform
    if plat == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return (base / APP_DIR_NAME).resolve()
    if plat == "darwin":
        return (Path.home() / "Library" / "Application Support" / APP_DIR_NAME).resolve()
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return (base / APP_DIR_NAME).resolve()


def _resolve_user_documents_dir() -> Optional[Path]:
    """Resolve user Documents dir; honor ~/Documents first, then Windows Shell Folders / Linux XDG."""
    docs_dir = Path.home() / "Documents"
    if docs_dir.is_dir():
        return docs_dir
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                raw, _ = winreg.QueryValueEx(key, "Personal")
            if raw:
                expanded = Path(os.path.expandvars(str(raw)))
                if expanded.is_dir():
                    return expanded
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        xdg_docs = os.environ.get("XDG_DOCUMENTS_DIR", "").strip()
        if xdg_docs:
            p = Path(os.path.expandvars(xdg_docs))
            if p.is_dir():
                return p
        user_dirs = Path.home() / ".config" / "user-dirs.dirs"
        if user_dirs.is_file():
            try:
                for line in user_dirs.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DOCUMENTS_DIR="):
                        val = line.split("=", 1)[1].strip().strip('"').replace("$HOME", str(Path.home()))
                        p = Path(val)
                        if p.is_dir():
                            return p
            except Exception:
                pass
    return None


def get_output_dir(project_root: Optional[Path] = None) -> Path:
    """Return writable directory for generated HTML reports."""
    if not is_frozen():
        return (_effective_project_root(project_root) / "output").resolve()

    docs_dir = _resolve_user_documents_dir()
    if docs_dir is not None:
        return (docs_dir / APP_DIR_NAME).resolve()
    return (get_app_data_dir(project_root) / "output").resolve()


def get_tools_search_dirs(project_root: Optional[Path] = None) -> list[Path]:
    """Return deduplicated candidate tools directories in priority order."""
    candidates: list[Path] = []
    if is_frozen():
        exe_dir = _executable_dir()
        candidates.append(exe_dir / "tools")
        candidates.append(exe_dir.parent / "Resources" / "tools")
        candidates.append(get_resource_dir(project_root) / "tools")
    candidates.append(get_app_data_dir(project_root) / "tools")
    candidates.append(_effective_project_root(project_root) / "tools")

    seen: set[str] = set()
    ordered: list[Path] = []
    for cand in candidates:
        resolved = cand.resolve()
        key = str(resolved).lower()
        if key not in seen:
            seen.add(key)
            ordered.append(resolved)
    return ordered


def get_user_tools_dir(project_root: Optional[Path] = None) -> Path:
    """Return writable directory for user-installed external tools such as ExifTool."""
    return (get_app_data_dir(project_root) / "tools").resolve()


def get_config_path(project_root: Optional[Path] = None) -> Path:
    """Return path to config.local.json."""
    return (get_app_data_dir(project_root) / "config.local.json").resolve()


def get_cache_path(project_root: Optional[Path] = None) -> Path:
    """Return path to incremental EXIF cache JSON."""
    return (get_app_data_dir(project_root) / "cache" / "exif_cache.json").resolve()


def get_aliases_path(project_root: Optional[Path] = None) -> Path:
    """Return path to bundled gear_aliases.json."""
    return (get_resource_dir(project_root) / "gear_aliases.json").resolve()


def get_user_aliases_path(project_root: Optional[Path] = None) -> Path:
    """Return writable path to user-level gear alias overrides (user_aliases.json)."""
    return (get_app_data_dir(project_root) / "user_aliases.json").resolve()


def get_template_path(project_root: Optional[Path] = None) -> Path:
    """Return path to bundled report_template.html."""
    return (get_resource_dir(project_root) / "templates" / "report_template.html").resolve()


def get_gear_template_path(project_root: Optional[Path] = None) -> Path:
    """Return path to bundled gear_report_template.html."""
    return (get_resource_dir(project_root) / "templates" / "gear_report_template.html").resolve()


def get_gear_ledger_path(project_root: Optional[Path] = None) -> Path:
    """Return writable path to user gear asset ledger (gear_ledger.json)."""
    return (get_app_data_dir(project_root) / "gear_ledger.json").resolve()


def get_gear_snapshot_path(project_root: Optional[Path] = None) -> Path:
    """Return writable path to aggregated gear usage snapshot (gear_usage_snapshot.json)."""
    return (get_app_data_dir(project_root) / "gear_usage_snapshot.json").resolve()
