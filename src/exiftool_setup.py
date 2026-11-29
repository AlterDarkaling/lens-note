"""ExifTool discovery and cross-platform automatic installation."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from .app_paths import get_tools_search_dirs, get_user_tools_dir
from .i18n import t

SIBLING_TOOLKIT_EXIFTOOL = Path(r"E:\Code\lightroom-raw-toolkit\tools\exiftool.exe")


def _is_windows() -> bool:
    return sys.platform == "win32"


def _subprocess_run_kwargs() -> dict[str, Any]:
    """Return platform-specific subprocess.run kwargs (suppress console flash on Windows)."""
    if _is_windows():
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def resolve_exiftool(explicit_path: Optional[str] = None, project_root: Optional[Path] = None) -> Optional[str]:
    """Locate exiftool across explicit path, bundled/user tools dirs, PATH, and OS standard locations."""
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))

    is_win = _is_windows()
    exe_name = "exiftool.exe" if is_win else "exiftool"
    for tools_dir in get_tools_search_dirs(project_root):
        candidates.append(tools_dir / exe_name)
        if is_win:
            candidates.append(tools_dir / "exiftool")

    if is_win:
        candidates.append(SIBLING_TOOLKIT_EXIFTOOL)

    for cand in candidates:
        if cand.is_file():
            return str(cand.resolve())

    which_et = (
        (shutil.which("exiftool.exe") or shutil.which("exiftool"))
        if is_win
        else shutil.which("exiftool")
    )
    if which_et:
        return str(Path(which_et).resolve())

    if is_win:
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            win_default = Path(local_app) / "Programs" / "ExifTool" / "ExifTool.exe"
            if win_default.is_file():
                return str(win_default.resolve())
    else:
        for mac_cand in (
            Path("/opt/homebrew/bin/exiftool"),
            Path("/usr/local/bin/exiftool"),
            Path("/usr/bin/exiftool"),
        ):
            if mac_cand.is_file():
                return str(mac_cand)

    return None


def _fetch_latest_exiftool_version() -> str:
    with urllib.request.urlopen("https://exiftool.org/ver.txt", timeout=20) as resp:
        ver = resp.read().decode("utf-8", errors="ignore").strip()
    if not ver:
        raise RuntimeError("Empty version from exiftool.org/ver.txt")
    return ver


def _download_file(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out_f:
        shutil.copyfileobj(resp, out_f)
    if not dest.is_file() or dest.stat().st_size < 102400:
        raise RuntimeError("Downloaded archive is invalid or too small")


def _safe_extract_tar(tf: tarfile.TarFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    for member in tf.getmembers():
        member_path = (dest_resolved / member.name).resolve()
        if member_path != dest_resolved and dest_resolved not in member_path.parents:
            raise RuntimeError(f"Unsafe tar member path: {member.name}")
    tf.extractall(dest_resolved)


def install_exiftool(
    target_dir: Optional[Path] = None,
    zip_path: Optional[str] = None,
    lang: str = "zh",
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Download/extract official ExifTool into target_dir (Windows 64-bit zip or POSIX tar.gz)."""

    def _emit(msg: str) -> None:
        print(msg)
        if progress_callback:
            progress_callback(msg)

    print()
    _emit(t(lang, "et_inst_banner"))
    resolved_target = Path(target_dir) if target_dir is not None else get_user_tools_dir()
    is_win = _is_windows()

    with tempfile.TemporaryDirectory(prefix="lens_note_et_") as tmp_str:
        tmp_dir = Path(tmp_str)
        use_archive: Path
        if zip_path:
            use_archive = Path(zip_path)
            if not use_archive.is_file():
                _emit(t(lang, "et_inst_fail", f"Archive not found: {zip_path}"))
                return None
        else:
            try:
                _emit(t(lang, "et_inst_check"))
                dl_url: Optional[str] = None
                if is_win:
                    try:
                        req = urllib.request.Request(
                            "https://exiftool.org/",
                            headers={"User-Agent": "Mozilla/5.0"},
                        )
                        with urllib.request.urlopen(req, timeout=20) as resp:
                            html = resp.read().decode("utf-8", errors="ignore")
                        m = re.search(r'href="(https?://[^"]*exiftool[^"]*64\.zip[^"]*)"', html, re.I)
                        if m:
                            dl_url = m.group(1)
                    except Exception:
                        dl_url = None
                    if not dl_url:
                        ver = _fetch_latest_exiftool_version()
                        dl_url = f"https://sourceforge.net/projects/exiftool/files/exiftool-{ver}_64.zip/download"
                    archive_name = "exiftool_64.zip"
                else:
                    ver = _fetch_latest_exiftool_version()
                    dl_url = f"https://exiftool.org/Image-ExifTool-{ver}.tar.gz"
                    archive_name = f"Image-ExifTool-{ver}.tar.gz"

                _emit(t(lang, "et_inst_dl", dl_url))
                dl_archive = tmp_dir / archive_name
                try:
                    _download_file(dl_url, dl_archive)
                except Exception:
                    if not is_win:
                        ver = _fetch_latest_exiftool_version()
                        sf_url = f"https://sourceforge.net/projects/exiftool/files/Image-ExifTool-{ver}.tar.gz/download"
                        _emit(t(lang, "et_inst_dl", sf_url))
                        _download_file(sf_url, dl_archive)
                    else:
                        raise
                use_archive = dl_archive
            except Exception as exc:
                _emit(t(lang, "et_inst_fail", str(exc)))
                _emit(t(lang, "et_inst_manual"))
                return None

        try:
            _emit(t(lang, "et_inst_extract", str(resolved_target)))
            extract_dir = tmp_dir / "extract"
            extract_dir.mkdir(parents=True, exist_ok=True)
            resolved_target.mkdir(parents=True, exist_ok=True)

            if is_win and use_archive.suffix.lower() == ".zip":
                with zipfile.ZipFile(use_archive, "r") as zf:
                    zf.extractall(extract_dir)

                exe_file = next(extract_dir.rglob("exiftool(-k).exe"), None)
                if exe_file is None:
                    exe_file = next(extract_dir.rglob("exiftool.exe"), None)
                if exe_file is None:
                    raise RuntimeError("exiftool.exe not found inside archive")

                target_exe = resolved_target / "exiftool.exe"
                shutil.copy2(exe_file, target_exe)

                src_files = exe_file.parent / "exiftool_files"
                if src_files.is_dir():
                    dst_files = resolved_target / "exiftool_files"
                    if dst_files.exists():
                        shutil.rmtree(dst_files)
                    shutil.copytree(src_files, dst_files)
            else:
                with tarfile.open(use_archive, "r:*") as tf:
                    _safe_extract_tar(tf, extract_dir)

                script_file = next(
                    (p for p in extract_dir.rglob("exiftool") if p.is_file() and (p.parent / "lib").is_dir()),
                    None,
                )
                if script_file is None:
                    raise RuntimeError("exiftool script + lib/ not found inside archive")

                target_exe = resolved_target / "exiftool"
                shutil.copy2(script_file, target_exe)
                os.chmod(target_exe, 0o755)

                dst_lib = resolved_target / "lib"
                if dst_lib.exists():
                    shutil.rmtree(dst_lib)
                shutil.copytree(script_file.parent / "lib", dst_lib)

            proc = subprocess.run(
                [str(target_exe), "-ver"],
                capture_output=True,
                text=True,
                timeout=15,
                **_subprocess_run_kwargs(),
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
                raise RuntimeError(f"exiftool -ver failed: {detail}")
            ver_out = proc.stdout.strip() or "ok"
            _emit(t(lang, "et_inst_ok", ver_out, str(target_exe)))
            return str(target_exe.resolve())
        except Exception as exc:
            _emit(t(lang, "et_inst_fail", str(exc)))
            _emit(t(lang, "et_inst_manual"))
            return None
