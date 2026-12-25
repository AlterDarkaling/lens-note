"""lens-note (镜头笔记) CLI, Qt desktop GUI, and CI smoke-test entrypoint."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import traceback
import webbrowser
from pathlib import Path
from typing import Optional

from src.app_paths import (
    get_aliases_path,
    get_cache_path,
    get_config_path,
    get_gear_snapshot_path,
    get_gear_template_path,
    get_output_dir,
    get_template_path,
    get_user_aliases_path,
    get_user_tools_dir,
    is_frozen,
)
from src.exif_scanner import DEFAULT_EXCLUDE_DIRS, aggregate_gear_usage_snapshot, scan_libraries
from src.exiftool_setup import _subprocess_run_kwargs, install_exiftool, resolve_exiftool
from src.gear_normalizer import GearNormalizer
from src.gear_web_server import GearWebServer
from src.gui_qt import launch_qt_gui
from src.i18n import detect_default_lang, t
from src.report_builder import build_html_report, make_output_filename
from src.version import APP_VERSION

PROJECT_ROOT = Path(__file__).resolve().parent


def _ensure_stdio() -> None:
    """Guard against None stdio streams in Windows --windowed frozen executables."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def load_local_config() -> dict:
    cfg_path = get_config_path(PROJECT_ROOT)
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _normalize_cli_path(raw: str) -> str:
    """Strip surrounding quotes and normalize bare Windows drive letter 'D:' to 'D:\\'."""
    s = (raw or "").strip().strip('"')
    if sys.platform == "win32" and re.fullmatch(r"[A-Za-z]:", s):
        s += "\\"
    return s


def _as_str_list(val: object) -> list[str]:
    if not isinstance(val, list):
        return []
    return [str(x).strip() for x in val if isinstance(x, (str, Path)) and str(x).strip()]


def save_local_config(photo_roots: list[str], exclude_folders: list[str], lang: str) -> None:
    cfg_path = get_config_path(PROJECT_ROOT)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(load_local_config())
    payload["PhotoRoots"] = photo_roots
    payload["ExcludeFolders"] = exclude_folders
    payload["Lang"] = lang
    tmp = cfg_path.with_name(f".{cfg_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, cfg_path)


def open_in_browser(html_path: Path) -> None:
    uri = html_path.resolve().as_uri()
    try:
        if sys.platform == "win32":
            os.startfile(str(html_path.resolve()))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(html_path.resolve())])
        else:
            webbrowser.open(uri)
    except Exception:
        webbrowser.open(uri)


def should_update_gear_snapshot(
    scanned_roots: list[Path],
    config_roots: list[str],
    snapshot_path: Path,
    force_update: bool = False,
) -> bool:
    """Protect existing library-wide gear snapshot from ad-hoc sub-folder CLI scans."""
    if force_update or not Path(snapshot_path).is_file():
        return True
    cleaned_cfg = [str(r).strip() for r in (config_roots or []) if str(r).strip()]
    if not cleaned_cfg:
        return True
    scanned_set = {os.path.normpath(str(Path(r).resolve())).lower() for r in scanned_roots}
    config_set = {os.path.normpath(str(Path(r).resolve())).lower() for r in cleaned_cfg}
    return bool(scanned_set) and scanned_set == config_set


def run_build(
    roots: list[Path],
    lang: str,
    explicit_exiftool: Optional[str] = None,
    explicit_catalog: Optional[str] = None,
    output_path: Optional[Path] = None,
    exclude_folders: Optional[list[str]] = None,
    use_cache: bool = True,
    use_db: bool = True,
    auto_open: bool = True,
    extra_catalogs: Optional[list[str]] = None,
    update_gear_snapshot: Optional[bool] = None,
) -> int:
    if not roots:
        print(t(lang, "no_roots_err"))
        return 1

    et = resolve_exiftool(explicit_exiftool, PROJECT_ROOT)
    if not et:
        print(t(lang, "et_missing_startup"))
        return 1

    if extra_catalogs is None:
        raw_extra = load_local_config().get("CustomCatalogs") or []
        extra_catalogs = [str(x) for x in raw_extra if str(x).strip()]

    normalizer = GearNormalizer(get_aliases_path(PROJECT_ROOT), get_user_aliases_path(PROJECT_ROOT))
    dataset = scan_libraries(
        photo_roots=roots,
        exiftool_path=et,
        normalizer=normalizer,
        cache_path=get_cache_path(PROJECT_ROOT),
        exclude_folders=exclude_folders,
        use_cache=use_cache,
        use_db=use_db,
        explicit_catalog=explicit_catalog,
        lang=lang,
        extra_catalogs=extra_catalogs,
    )

    out = output_path if output_path else (get_output_dir(PROJECT_ROOT) / make_output_filename(roots))
    built = build_html_report(dataset, get_template_path(PROJECT_ROOT), out, default_lang=lang)
    snap_path = get_gear_snapshot_path(PROJECT_ROOT)
    cfg_roots = _as_str_list(load_local_config().get("PhotoRoots"))
    should_snap = False
    if update_gear_snapshot is True:
        should_snap = True
    elif update_gear_snapshot is None and use_db:
        should_snap = should_update_gear_snapshot(roots, cfg_roots, snap_path, force_update=False)
    if should_snap and dataset.get("photos"):
        snap = aggregate_gear_usage_snapshot(dataset.get("photos", []), [str(r.resolve()) for r in roots])
        snap_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_snap = snap_path.with_name(f".{snap_path.name}.{os.getpid()}.tmp")
        tmp_snap.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_snap, snap_path)
    print(t(lang, "build_done", str(built)))
    if auto_open:
        print(t(lang, "opening_browser"))
        open_in_browser(built)
    return 0


def run_smoke_test(out_json: Path, explicit_exiftool: Optional[str] = None) -> int:
    """Verify bundled resources and ExifTool without launching GUI or needing a console."""
    tpl_ok = get_template_path(PROJECT_ROOT).is_file()
    gear_tpl_ok = get_gear_template_path(PROJECT_ROOT).is_file()
    aliases_ok = get_aliases_path(PROJECT_ROOT).is_file()
    et_path = resolve_exiftool(explicit_exiftool, PROJECT_ROOT)
    et_ok = False
    et_ver = ""
    if et_path:
        try:
            proc = subprocess.run(
                [et_path, "-ver"],
                capture_output=True,
                text=True,
                timeout=15,
                **_subprocess_run_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                et_ok = True
                et_ver = proc.stdout.strip()
        except Exception:
            et_ok = False

    wb_ok = False
    try:
        srv = GearWebServer(project_root=PROJECT_ROOT, default_lang="zh")
        url = srv.start()
        try:
            import urllib.request

            with urllib.request.urlopen(url, timeout=5) as resp:
                wb_ok = resp.status == 200
        finally:
            srv.stop()
    except Exception:
        wb_ok = False

    pyside_ok = False
    try:
        import PySide6  # noqa: F401

        pyside_ok = True
    except Exception:
        pyside_ok = False

    payload = {
        "version": APP_VERSION,
        "frozen": is_frozen(),
        "template_exists": tpl_ok,
        "gear_template_exists": gear_tpl_ok,
        "aliases_exists": aliases_ok,
        "exiftool_ok": et_ok,
        "exiftool_path": et_path or "",
        "exiftool_version": et_ver,
        "pyside6_ok": pyside_ok,
        "workbench_ok": wb_ok,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if (tpl_ok and gear_tpl_ok and aliases_ok and et_ok and pyside_ok and wb_ok) else 1


def interactive_menu(args: argparse.Namespace) -> int:
    cfg = load_local_config()
    lang = args.lang if args.lang in ("zh", "en") else cfg.get("Lang") or detect_default_lang()
    if lang not in ("zh", "en"):
        lang = "zh"

    photo_roots: list[str] = [str(Path(r).resolve()) for r in _as_str_list(cfg.get("PhotoRoots")) if Path(r).is_dir()]
    exclude_folders: list[str] = _as_str_list(cfg.get("ExcludeFolders"))

    et = resolve_exiftool(args.exiftool, PROJECT_ROOT)
    if not et:
        print()
        print(t(lang, "et_missing_startup"))
        try:
            ans = input(t(lang, "et_install_prompt") + " ").strip()
        except (EOFError, KeyboardInterrupt):
            ans = "n"
        if ans == "" or ans.lower() == "y":
            install_exiftool(get_user_tools_dir(PROJECT_ROOT), lang=lang)

    while True:
        et = resolve_exiftool(args.exiftool, PROJECT_ROOT)
        print()
        print(t(lang, "app_title"))
        if photo_roots:
            print(t(lang, "menu_roots", len(photo_roots)))
            for idx, r in enumerate(photo_roots, 1):
                print(f"    [{idx}] {r}")
        else:
            print(t(lang, "menu_roots_empty"))

        excl_disp = ", ".join(exclude_folders) if exclude_folders else ", ".join(sorted(DEFAULT_EXCLUDE_DIRS)[:5]) + ", ..."
        print(t(lang, "menu_excludes", excl_disp))
        print(t(lang, "menu_lang"))
        print(t(lang, "menu_et_ok", et) if et else t(lang, "menu_et_missing"))
        print()
        print(t(lang, "menu_opt_1"))
        print(t(lang, "menu_opt_2"))
        print(t(lang, "menu_opt_3"))
        print(t(lang, "menu_opt_4"))
        print(t(lang, "menu_opt_5"))
        print(t(lang, "menu_opt_6"))
        if not et:
            print(t(lang, "menu_opt_i"))
        print(t(lang, "menu_opt_l"))
        print(t(lang, "menu_opt_0"))
        print("=" * 46)

        try:
            choice = input(t(lang, "menu_prompt") + ": ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            print(t(lang, "menu_bye"))
            return 0
        if choice == "0":
            print(t(lang, "menu_bye"))
            return 0
        elif choice.lower() == "l":
            lang = "en" if lang == "zh" else "zh"
            save_local_config(photo_roots, exclude_folders, lang)
        elif choice.lower() == "i":
            install_exiftool(get_user_tools_dir(PROJECT_ROOT), lang=lang)
            input(t(lang, "press_enter"))
        elif choice == "1":
            run_build(
                roots=[Path(r) for r in photo_roots],
                lang=lang,
                explicit_exiftool=args.exiftool,
                explicit_catalog=args.catalog,
                exclude_folders=exclude_folders,
                use_cache=not args.no_cache,
                use_db=not args.no_db,
                auto_open=not args.no_open,
            )
            input(t(lang, "press_enter"))
        elif choice == "6":
            run_gear_web(lang=lang, theme=str(cfg.get("Theme") or "auto"), auto_open=not args.no_open)
        elif choice == "2":
            raw = _normalize_cli_path(input(t(lang, "prompt_add_root") + ": "))
            if raw:
                p = Path(raw)
                if p.is_dir():
                    rp = str(p.resolve())
                    if any(rp.lower() == x.lower() for x in photo_roots):
                        print(t(lang, "dup_root", rp))
                    else:
                        photo_roots.append(rp)
                        save_local_config(photo_roots, exclude_folders, lang)
                        print(t(lang, "added_root", rp))
                else:
                    print(t(lang, "err_no_dir", raw))
        elif choice == "3":
            if photo_roots:
                raw = input(t(lang, "prompt_remove_root") + ": ").strip()
                if raw.isdigit():
                    idx = int(raw)
                    if 1 <= idx <= len(photo_roots):
                        removed = photo_roots.pop(idx - 1)
                        save_local_config(photo_roots, exclude_folders, lang)
                        print(t(lang, "removed_root", removed))
        elif choice == "4":
            cur = ", ".join(exclude_folders)
            raw = input(t(lang, "prompt_excludes", cur) + ": ").strip()
            if raw:
                exclude_folders = [x.strip() for x in raw.split(",") if x.strip()]
                save_local_config(photo_roots, exclude_folders, lang)
                print(t(lang, "saved_excludes", ", ".join(exclude_folders)))
        elif choice == "5":
            cache_path = get_cache_path(PROJECT_ROOT)
            if cache_path.is_file():
                try:
                    cache_path.unlink()
                except OSError as exc:
                    print(f"[WARN] Failed to delete cache: {exc}")
            print(t(lang, "cache_cleared"))
            run_build(
                roots=[Path(r) for r in photo_roots],
                lang=lang,
                explicit_exiftool=args.exiftool,
                explicit_catalog=args.catalog,
                exclude_folders=exclude_folders,
                use_cache=True,
                use_db=not args.no_db,
                auto_open=not args.no_open,
            )
            input(t(lang, "press_enter"))
        else:
            print(t(lang, "menu_invalid", choice))


def run_gear_web(lang: str, theme: str = "auto", auto_open: bool = True) -> int:
    """Run local HTTP Gear Workbench server in foreground until interrupted."""
    srv = GearWebServer(project_root=PROJECT_ROOT, default_lang=lang, default_theme=theme)
    try:
        url = srv.start()
    except Exception as exc:
        print(f"[ERROR] Failed to start Gear Workbench server: {exc}")
        return 1
    print(t(lang, "gear_web_started", url))
    if auto_open:
        webbrowser.open(url)
    stop_evt = threading.Event()
    try:
        while not stop_evt.is_set():
            stop_evt.wait(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
        print(t(lang, "gear_web_stopped"))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_stdio()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", line_buffering=True)
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="lens-note: Offline photography data retrospective")
    parser.add_argument("roots", nargs="*", help="One or more photo root directories")
    parser.add_argument("-o", "--output", help="Output HTML file path")
    parser.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    parser.add_argument("--exiftool", help="Explicit path to exiftool executable")
    parser.add_argument("--catalog", help="Explicit Lightroom/Capture One/Luminar catalog path")
    parser.add_argument("--exclude", action="append", default=[], help="Additional folder names to exclude")
    parser.add_argument("--no-cache", action="store_true", help="Ignore incremental EXIF cache")
    parser.add_argument("--no-db", action="store_true", help="Skip reading photo software databases")
    parser.add_argument("--no-open", action="store_true", help="Do not open generated HTML in browser")
    parser.add_argument("--update-gear-snapshot", action="store_true", help="Update gear asset usage snapshot even for custom roots")
    parser.add_argument("--install-exiftool", action="store_true", help="Download and install ExifTool into tools/")
    parser.add_argument("--gui", action="store_true", help="Launch PySide6 desktop GUI")
    parser.add_argument("--gear-web", action="store_true", help="Launch localhost browser Gear Workbench server")
    parser.add_argument("--cli", action="store_true", help="Launch interactive terminal menu")
    parser.add_argument("--smoke-test", metavar="PATH", help="Write bundled self-check status JSON and exit")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    args = parser.parse_args(argv)

    if args.version:
        print(f"lens-note {APP_VERSION}")
        return 0

    if args.smoke_test:
        return run_smoke_test(Path(args.smoke_test), explicit_exiftool=args.exiftool)

    cfg = load_local_config()
    lang = args.lang if args.lang in ("zh", "en") else cfg.get("Lang") or detect_default_lang()
    if lang not in ("zh", "en"):
        lang = "zh"

    if args.install_exiftool:
        res = install_exiftool(get_user_tools_dir(PROJECT_ROOT), lang=lang)
        return 0 if res else 1

    if args.cli:
        return interactive_menu(args)

    if args.gear_web:
        return run_gear_web(
            lang=lang,
            theme=str(cfg.get("Theme") or "auto"),
            auto_open=not args.no_open,
        )

    has_cli_flags = any(
        (
            args.output,
            args.no_open,
            args.no_db,
            args.no_cache,
            args.catalog,
            args.exclude,
            args.update_gear_snapshot,
        )
    )
    if args.gui or (is_frozen() and not (args.roots and has_cli_flags)):
        initial_dirs = [_normalize_cli_path(r) for r in (args.roots or []) if Path(_normalize_cli_path(r)).is_dir()]
        try:
            return launch_qt_gui(
                initial_roots=initial_dirs or None,
                project_root=PROJECT_ROOT,
                open_browser_fn=open_in_browser,
            )
        except ImportError:
            print("[ERROR] PySide6 is not installed (pip install -r requirements-build.txt).")
            return 1

    if args.roots:
        roots = []
        for r in args.roots:
            norm_r = _normalize_cli_path(r)
            p = Path(norm_r)
            if not p.is_dir():
                print(t(lang, "err_no_dir", r))
                return 1
            roots.append(p)
        excludes = _as_str_list(cfg.get("ExcludeFolders")) + list(args.exclude or [])
        out_path = Path(args.output) if args.output else None
        upd_snap: Optional[bool] = True if args.update_gear_snapshot else (False if args.exclude else None)
        return run_build(
            roots=roots,
            lang=lang,
            explicit_exiftool=args.exiftool,
            explicit_catalog=args.catalog,
            output_path=out_path,
            exclude_folders=excludes,
            use_cache=not args.no_cache,
            use_db=not args.no_db,
            auto_open=not args.no_open,
            update_gear_snapshot=upd_snap,
        )

    try:
        return launch_qt_gui(project_root=PROJECT_ROOT, open_browser_fn=open_in_browser)
    except ImportError:
        print("[INFO] PySide6 not installed; falling back to CLI menu (pip install -r requirements-build.txt for GUI).")
        return interactive_menu(args)


if __name__ == "__main__":
    raise SystemExit(main())
