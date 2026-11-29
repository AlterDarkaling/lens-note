# lens-note Minimalist Desktop GUI & Cross-Platform Portable Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a cross-platform darkroom-styled Qt (`PySide6`) desktop GUI shell over the zero-dependency Python scanning core, pre-bundle ExifTool into portable Windows/macOS/Linux archives, and automate multi-platform GitHub Releases builds via GitHub Actions.

**Architecture:** The core scanning, deduplication, rating fusion, burst folding, and HTML report builder in `src/` remain 100% Python stdlib with zero third-party dependencies so headless CLI runs stay lightweight. A new runtime path resolver (`src/app_paths.py`) cleanly separates read-only frozen bundle resources from writable per-OS user config/cache and `~/Documents/lens-note` report outputs, while a new `PySide6` desktop window (`src/gui_qt.py`) wraps `scan_libraries` and `install_exiftool` with native folder drag-and-drop and thread-safe progress updates. A cross-platform packager (`packaging/build_release.py` + `packaging/lens_note.spec`) pre-stages official ExifTool beside the pruned PyInstaller `--onedir` build and runs inside a `.github/workflows/release.yml` matrix on `windows-latest`, `macos-latest`, and `ubuntu-latest`.

**Architecture Diagram:**

```mermaid
graph TD
    subgraph "Entry & Shell"
        BAT["Start-LensNote.bat / OS App Bundle"] --> ENTRY["lens_note.py (main / --gui / --cli / --smoke-test)"]
        ENTRY -->|"GUI mode"| GUI["src/gui_qt.py (PySide6 Darkroom Window + Drag & Drop)"]
        ENTRY -->|"CLI / Headless"| CLI["interactive_menu / run_build"]
    end

    subgraph "Core Engine (100% Python Stdlib)"
        GUI -->|"worker thread + progress_callback"| BUILD["run_build()"]
        CLI --> BUILD
        PATHS["src/app_paths.py"] -->|"frozen vs source paths"| ENTRY
        PATHS -->|"config / cache / output / tools"| BUILD
        BUILD --> ET["src/exiftool_setup.py"]
        BUILD --> SCAN["src/exif_scanner.py"]
        SCAN --> DB["src/rating_sources.py (LR / C1 / PixCake / POSIX)"]
        SCAN --> NORM["src/gear_normalizer.py"]
        BUILD --> RPT["src/report_builder.py -> Browser HTML"]
    end

    subgraph "Release CI Pipeline"
        GH[".github/workflows/release.yml"] -->|"Tests (Ubuntu + Windows)"| PKG["packaging/build_release.py + lens_note.spec"]
        PKG -->|"Pre-bundles ExifTool + Pruned PySide6"| ZIP["Portable Archives + SHA256SUMS -> GitHub Releases"]
    end
```

**Tech Stack:** Python 3.9+ (stdlib core, `sqlite3`, `threading`), `PySide6` (Qt6 Widgets desktop shell), `PyInstaller` (`--onedir --windowed`), ExifTool (`exiftool.exe` Win64 / `Image-ExifTool` pure-Perl POSIX), GitHub Actions (`windows-latest`, `macos-latest`, `ubuntu-latest`), `unittest`.

**Spec:** [2026-11-29-desktop-gui-release-design.md](file:///E:/Code/lens-note/docs/superpowers/specs/2026-11-29-desktop-gui-release-design.md)

## Global Constraints

- **Core dependency floor:** `src/` scanning/reporting modules and CLI (`lens_note.py` without `--gui`) MUST remain 100% Python 3.9+ stdlib with zero third-party `pip` dependencies; `PySide6` and `PyInstaller` live strictly in `requirements-build.txt` and `src/gui_qt.py`.
- **GUI toolkit & visual scope:** Desktop GUI MUST open generated reports in the system default browser (no WebView2/Electron embed). Keep darkroom palette (`#121110` bg, `#1C1A17` card, `#2E2A25` border, `#EDE7DD` text, `#9C9284` muted, `#D4A359` accent, `#4EA874` ready, `#D96B52` warn) and bilingual `zh`/`en` live toggle.
- **Zero-setup ready-to-use archives:** Release builds MUST bundle official ExifTool into `tools/` inside the portable archive (`lens-note-<ver>-windows-x64.zip`, `lens-note-<ver>-macos-arm64.zip`, `lens-note-<ver>-linux-x64.tar.gz`) with single desktop executable (`LensNote.exe` on Windows, no second CLI exe).
- **Bundle pruning:** PyInstaller spec MUST exclude heavy unused Qt modules (`PySide6.QtWebEngineCore`, `PySide6.QtWebEngineWidgets`, `PySide6.QtQuick`, `PySide6.QtQml`, `PySide6.Qt3DCore`, `PySide6.QtMultimedia`, `PySide6.QtBluetooth`, `PySide6.QtNfc`, `PySide6.QtPositioning`, `PySide6.QtSensors`, `PySide6.QtSerialPort`, `PySide6.QtSql`, `PySide6.QtTest`, `PySide6.QtPdf`, `tkinter`).
- **Windows silent subprocesses & stdio:** All `subprocess.run` calls in `src/exif_scanner.py` and `src/exiftool_setup.py` MUST set `creationflags=subprocess.CREATE_NO_WINDOW` when `os.name == "nt"`. `lens_note.py` MUST guard `None` `sys.stdout`/`sys.stderr` under `--windowed` builds.
- **macOS database scope (Option 1):** Real macOS support covers Lightroom Classic (`.lrcat`), Capture One (`ZMACROOT` + `ZWINROOT`), and PixCake (`~/Library/Application Support/...`); PixPretty and Luminar Neo require generic POSIX `/` path support for cross-platform tests without guessing proprietary macOS volume IDs.
- **100% read-only on user media:** Never write inside photo directories, `.xmp` sidecars, software catalogs, or read-only frozen `.app` / `_MEIPASS` bundles.

## Review Focus

- **Windows `--windowed` `None` stdio crash:** Launching `LensNote.exe --smoke-test out.json` or running `scan_libraries()` when `sys.stdout`/`sys.stderr` are `None` must redirect streams safely without raising `AttributeError` (covered in Task 5).
- **Read-only bundle vs persistent user storage:** In frozen mode, config and incremental cache must resolve to OS user app-data dirs (`%LOCALAPPDATA%\lens-note` / `~/Library/Application Support/lens-note` / `~/.local/share/lens-note`) and HTML reports to `~/Documents/lens-note`, never `_MEIPASS` or `.app/Contents/MacOS` (covered in Task 1).
- **macOS Finder missing `PATH` & bundled POSIX ExifTool permissions:** `resolve_exiftool()` must locate frozen `tools/exiftool` (exe-dir, `_MEIPASS/tools`, `Contents/Resources/tools`), `/opt/homebrew/bin/exiftool`, and `/usr/local/bin/exiftool`, and POSIX archive installation must `chmod 0755` the `exiftool` script alongside `lib/` (covered in Task 2).
- **Capture One `ZMACROOT` & POSIX rating DB tests on Linux/macOS CI:** `tests/test_suite.py` and `src/rating_sources.py` must not fail when `Path.drive == ""` on `ubuntu-latest`/`macos-latest`, and Capture One must read `ZMACROOT` if `ZWINROOT` is absent (covered in Task 3).
- **Drag-and-drop & worker failure recovery in GUI:** Dropping files, duplicate folders, or invalid paths onto the Qt window must ignore non-directories and deduplicate cleanly, and a failing background scan or ExifTool install must re-enable controls via main-thread signals without leaving the window locked (covered in Task 4).

---

### Task 1: Runtime Path Resolution & Version Metadata

**Files:**
- Create: `src/version.py`
- Create: `src/app_paths.py`
- Modify: `tests/test_suite.py`

**Interfaces:**
- Consumes: `sys.frozen`, `sys._MEIPASS`, `sys.executable`, `os.environ`, `Path.home()`
- Produces:
  - `src/version.py`: `APP_VERSION: str`
  - `src/app_paths.py`:
    - `is_frozen() -> bool`
    - `get_resource_dir(project_root: Optional[Path] = None) -> Path`
    - `get_app_data_dir(project_root: Optional[Path] = None) -> Path`
    - `get_output_dir(project_root: Optional[Path] = None) -> Path`
    - `get_tools_search_dirs(project_root: Optional[Path] = None) -> list[Path]`
    - `get_user_tools_dir(project_root: Optional[Path] = None) -> Path`
    - `get_config_path(project_root: Optional[Path] = None) -> Path`
    - `get_cache_path(project_root: Optional[Path] = None) -> Path`
    - `get_aliases_path(project_root: Optional[Path] = None) -> Path`
    - `get_template_path(project_root: Optional[Path] = None) -> Path`

- [ ] **Step 1: Write failing tests for source vs frozen cross-platform path resolution**

Add `TestAppPaths` to [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):

```python
class TestAppPaths(unittest.TestCase):
    def test_source_mode_uses_project_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(sys, "frozen", False, create=True):
                self.assertFalse(is_frozen())
                self.assertEqual(get_resource_dir(root), root.resolve())
                self.assertEqual(get_app_data_dir(root), root.resolve())
                self.assertEqual(get_output_dir(root), (root / "output").resolve())
                self.assertEqual(get_config_path(root), (root / "config.local.json").resolve())
                self.assertEqual(get_cache_path(root), (root / "cache" / "exif_cache.json").resolve())

    def test_frozen_mode_separates_bundle_from_writable_user_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            bundle = td / "bundle"
            exe_dir = td / "LensNote.app" / "Contents" / "MacOS"
            res_tools = td / "LensNote.app" / "Contents" / "Resources" / "tools"
            home = td / "home"
            (home / "Documents").mkdir(parents=True)
            exe_dir.mkdir(parents=True)
            res_tools.mkdir(parents=True)

            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", str(bundle), create=True),
                mock.patch.object(sys, "executable", str(exe_dir / "LensNote")),
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch("pathlib.Path.home", return_value=home),
            ):
                self.assertTrue(is_frozen())
                self.assertEqual(get_resource_dir(), bundle.resolve())
                self.assertEqual(
                    get_app_data_dir(),
                    (home / "Library" / "Application Support" / "lens-note").resolve(),
                )
                self.assertEqual(get_output_dir(), (home / "Documents" / "lens-note").resolve())
                tools_dirs = get_tools_search_dirs()
                self.assertIn(res_tools.resolve(), tools_dirs)
                self.assertIn((bundle / "tools").resolve(), tools_dirs)
```

Also add a Windows frozen case in `TestAppPaths` asserting `%LOCALAPPDATA%\lens-note` and `XDG_DATA_HOME/lens-note` on Linux.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestAppPaths -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.app_paths'`

- [ ] **Step 3: Implement `src/version.py` and `src/app_paths.py`**

Create [src/version.py](file:///E:/Code/lens-note/src/version.py) defining `APP_VERSION = "dev"`.
Create [src/app_paths.py](file:///E:/Code/lens-note/src/app_paths.py):
- `is_frozen()` checks `bool(getattr(sys, "frozen", False))`.
- `get_resource_dir(project_root)`: when frozen, uses `Path(sys._MEIPASS).resolve()` if present, else checks `exe.parent.parent / "Resources"` if it contains `templates/`, else `exe.parent`. When not frozen, returns `project_root.resolve()`.
- `get_app_data_dir(project_root)`: when not frozen, returns `project_root.resolve()`; when frozen, uses `LOCALAPPDATA` (Win) / `~/Library/Application Support` (macOS) / `XDG_DATA_HOME` or `~/.local/share` (Linux) + `"lens-note"`.
- `get_output_dir(project_root)`: when not frozen, `project_root.resolve() / "output"`; when frozen, `Path.home() / "Documents" / "lens-note"` if `(Path.home() / "Documents").is_dir()` else `get_app_data_dir(project_root) / "output"`.
- `get_tools_search_dirs(project_root)`: returns deduplicated list including `exe_dir / "tools"`, `exe_dir.parent / "Resources" / "tools"` (macOS `.app`), `resource_dir / "tools"`, `app_data_dir / "tools"`, `project_root / "tools"`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_suite.TestAppPaths -v`
Expected: PASS (all assertions green).

- [ ] **Step 5: Commit**

```bash
git add src/version.py src/app_paths.py tests/test_suite.py
git commit -m "feat: add cross-platform app path resolver and version metadata"
```

---

### Task 2: Cross-Platform ExifTool Setup, Scanner `progress_callback`, and Silent Windows Subprocesses

**Files:**
- Modify: `src/exiftool_setup.py:1-137`
- Modify: `src/exif_scanner.py:303-349,499-688,837-865`
- Modify: `tests/test_suite.py`

**Interfaces:**
- Consumes: `src/app_paths.py` (`get_tools_search_dirs`, `get_user_tools_dir`)
- Produces:
  - `src/exiftool_setup.py`:
    - `_subprocess_run_kwargs() -> dict[str, Any]`
    - `resolve_exiftool(explicit_path: Optional[str] = None, project_root: Optional[Path] = None) -> Optional[str]`
    - `install_exiftool(target_dir: Optional[Path] = None, zip_path: Optional[str] = None, lang: str = "zh", progress_callback: Optional[Callable[[str], None]] = None) -> Optional[str]`
  - `src/exif_scanner.py`:
    - `scan_libraries(..., progress_callback: Optional[Callable[[dict[str, Any]], None]] = None) -> dict[str, Any]`
    - Event dict payloads: `{"stage": "walk_start"}`, `{"stage": "walk_done", "total_files": int, ...}`, `{"stage": "cache_hit", "hits": int, "to_scan": int}`, `{"stage": "exif_progress", "done": int, "total": int}`, `{"stage": "db_start"}`, `{"stage": "done", "logical_photos": int, "elapsed_sec": float}`

- [ ] **Step 1: Write failing tests for POSIX ExifTool resolution, `.tar.gz` install, `CREATE_NO_WINDOW`, and `progress_callback`**

Add `TestCrossPlatformExifToolAndProgress` to [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):
1. `test_resolve_exiftool_checks_frozen_resources_and_homebrew`: creates fake `LensNote.app/Contents/Resources/tools/exiftool` (`chmod 0o755`) and verifies `resolve_exiftool()` finds it under mocked `sys.frozen=True`, `sys.platform="darwin"`; also verifies `/opt/homebrew/bin/exiftool` probe via `Path.is_file` / candidate order.
2. `test_install_exiftool_posix_targz_archive`: builds an in-memory/temp `Image-ExifTool-13.00.tar.gz` containing `Image-ExifTool-13.00/exiftool` (`#!/usr/bin/env sh\necho 13.00`) and `Image-ExifTool-13.00/lib/Image/ExifTool.pm`, runs `install_exiftool(target_dir, zip_path=str(tar_path))` under mocked `os.name="posix"`, `subprocess.run` returning `returncode=0, stdout="13.00\n"`, and asserts `target_dir / "exiftool"` and `target_dir / "lib" / "Image" / "ExifTool.pm"` exist and mode includes executable bit.
3. `test_windows_subprocess_uses_create_no_window`: patches `os.name == "nt"` and `subprocess.CREATE_NO_WINDOW` (in case test runs on Linux!), inspects kwargs passed to `subprocess.run` inside `_run_exiftool_batch`.
4. `test_scan_libraries_emits_progress_callbacks`: calls `scan_libraries(..., progress_callback=events.append)` with mocked ExifTool batch and asserts stages `walk_start`, `walk_done`, `cache_hit`, `exif_progress`, `done` arrive in order with valid integer `done <= total`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestCrossPlatformExifToolAndProgress -v`
Expected: FAIL (new kwargs / POSIX tar handling missing).

- [ ] **Step 3: Implement cross-platform ExifTool & progress callbacks**

In [src/exiftool_setup.py](file:///E:/Code/lens-note/src/exiftool_setup.py):
- Add `_subprocess_run_kwargs()` returning `{"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}` on `os.name == "nt"`, else `{}`.
- Update `resolve_exiftool`: iterate candidate dirs from `get_tools_search_dirs(project_root)` checking `exiftool.exe` (Windows) and `exiftool` (POSIX), `SIBLING_TOOLKIT_EXIFTOOL`, `shutil.which(...)`, macOS `/opt/homebrew/bin/exiftool` & `/usr/local/bin/exiftool`, and Windows `LOCALAPPDATA`.
- Update `install_exiftool`: default `target_dir` to `get_user_tools_dir()` if `None`. On Windows (`os.name == "nt"`), keep `exiftool-*_64.zip` download/extract. On POSIX (`os.name != "nt"`), resolve latest version from `https://exiftool.org/ver.txt` (or `<a href>` on `https://exiftool.org/`) and download `https://exiftool.org/Image-ExifTool-{ver}.tar.gz` (with SourceForge fallback), extract `exiftool` + `lib/` with `tarfile.open(..., "r:*")` cleanly into `target_dir`, `os.chmod(target_exe, 0o755)`, and verify with `subprocess.run([str(target_exe), "-ver"], ..., **_subprocess_run_kwargs())`. Report messages via optional `progress_callback`.
- Apply `**_subprocess_run_kwargs()` to Windows `_run_exiftool_batch` subprocess call in [src/exif_scanner.py](file:///E:/Code/lens-note/src/exif_scanner.py) and add `progress_callback` emissions at each phase of `scan_libraries()`. Guard callback invocations with `if progress_callback:` so CLI behavior and all existing tests remain unchanged.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_suite.TestCrossPlatformExifToolAndProgress tests.test_suite.TestScannerAndReport -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/exiftool_setup.py src/exif_scanner.py tests/test_suite.py
git commit -m "feat: add cross-platform exiftool discovery/installer and scan progress callbacks"
```

---

### Task 3: Cross-Platform Software Rating Databases (`macOS Option 1` & POSIX Test Fix)

**Files:**
- Modify: `src/rating_sources.py:42-286,327-366,446-559`
- Modify: `tests/test_suite.py:189-265`

**Interfaces:**
- Consumes: `sqlite3`, `sys.platform`, `os.name`, `Path`
- Produces:
  - `_platform_special_dirs() -> list[Path]` (alias `_windows_special_dirs` kept if referenced externally, or clean rename)
  - `read_capture_one_ratings(...)` supporting both `ZWINROOT` and `ZMACROOT` columns
  - `discover_pixcake_dbs(...)` adding `~/Library/Application Support/PixCake*` when `sys.platform == "darwin"`
  - `read_pixpretty_ratings(...)` and `read_luminar_ratings(...)` supporting POSIX `/` roots cleanly alongside Windows drive/GUID roots

- [ ] **Step 1: Write failing tests for Capture One `ZMACROOT`, macOS PixCake App Support discovery, and POSIX PixPretty/Luminar rows**

Update `TestRatingSources` in [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):
1. Fix lines 231–253 so when `photo_dir.drive == ""` (Linux/macOS), PixPretty and Luminar test DB inserts use `"/"` as `root_path_id` / `volume` and `rel.lstrip("/")` cleanly (while keeping Windows drive tests when `photo_dir.drive` is non-empty), AND add an explicit cross-platform POSIX test method `test_macos_capture_one_zmacroot_and_pixcake_app_support`:
   - Creates a Capture One SQLite `ZPATHLOCATION` table having **`ZMACROOT` only (no `ZWINROOT` column)** with POSIX path `"/Users/alice/Photos/2026"` and asserts `read_capture_one_ratings` extracts `(norm_dir("/Users/alice/Photos/2026/2026-05-01"), "dsc00003") -> (5, 0)`.
   - Creates fake `home / "Library" / "Application Support" / "PixCake-qt_pro" / "db" / "project.db"` and verifies `discover_pixcake_dbs()` finds it under mocked `sys.platform == "darwin"` and `Path.home()`.
   - Verifies POSIX path handling in `read_pixpretty_ratings` and `read_luminar_ratings` with `"/Volumes/SSD/2026"` root even when executed on Windows!

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestRatingSources -v`
Expected: FAIL (`no such column: p.ZWINROOT`, macOS App Support empty, POSIX `/` skipped).

- [ ] **Step 3: Update `src/rating_sources.py` for cross-platform Option 1 compatibility**

In [src/rating_sources.py](file:///E:/Code/lens-note/src/rating_sources.py):
- In `discover_pixcake_dbs`: when `sys.platform == "darwin"`, check `Path.home() / "Library" / "Application Support" / sub` for `("PixCake-qt_pro/db", "PixCake-qt/db", "PixCake/db")`. (Similarly check XDG/macOS cleanly in `discover_pixpretty_dbs` without breaking Windows `%APPDATA%` / `%LOCALAPPDATA%`.)
- In `read_capture_one_ratings`: inspect `PRAGMA table_info(ZPATHLOCATION)` columns first; select `COALESCE(p.ZMACROOT, '')` / `COALESCE(p.ZWINROOT, '')` / `COALESCE(p.ZMACROOT, p.ZWINROOT, '')` based on existing columns so neither schema fails. Join `base_root` and `rel_clean` with `os.path.join` when Windows path or POSIX path cleanly.
- In `read_pixpretty_ratings` and `read_luminar_ratings`: detect POSIX absolute prefixes (`rid.startswith("/")`, `ppath.startswith("/")`, etc.) without calling `.replace("/", "\\")` unconditionally (only normalize separators using `os.sep` or preserve `/` for POSIX paths!) so POSIX tests pass on both POSIX CI runners and Windows!

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_suite.TestRatingSources -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/rating_sources.py tests/test_suite.py
git commit -m "fix: support macOS Capture One ZMACROOT, PixCake paths, and POSIX rating tests"
```

---

### Task 4: Bilingual GUI Copy & Qt (`PySide6`) Darkroom Control Window

**Files:**
- Modify: `src/i18n.py:1-141`
- Create: `src/gui_qt.py`
- Modify: `tests/test_suite.py`

**Interfaces:**
- Consumes:
  - `src/i18n.py`: `t`, `detect_default_lang`, `MESSAGES`
  - `src/app_paths.py`: `get_config_path`, `get_cache_path`, `get_output_dir`, `get_aliases_path`, `get_template_path`, `get_user_tools_dir`
  - `src/version.py`: `APP_VERSION`
  - `src/exiftool_setup.py`: `resolve_exiftool`, `install_exiftool`
  - `src/exif_scanner.py`: `scan_libraries`, `DEFAULT_EXCLUDE_DIRS`
  - `src/report_builder.py`: `build_html_report`, `make_output_filename`
- Produces:
  - `src/gui_qt.py`:
    - Pure-Python testable helpers (usable even without `PySide6`):
      - `merge_dropped_folders(existing: list[str], candidates: list[str]) -> tuple[list[str], int, int]` returning `(merged_roots, added_count, skipped_count)`
      - `parse_exclude_text(raw: str) -> list[str]`
      - `find_latest_report(output_dir: Path, roots: list[Path]) -> Optional[Path]`
      - `format_gui_summary(health: dict[str, Any], out_path: Path, lang: str) -> str`
    - `launch_qt_gui(initial_roots: Optional[list[str]] = None, project_root: Optional[Path] = None, open_browser_fn: Optional[Callable[[Path], None]] = None, config_loader=None, config_saver=None) -> int`

- [ ] **Step 1: Write failing tests for GUI controller helpers (and Qt widget smoke test if PySide6 available)**

Add `TestGuiHelpers` to [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):
1. `test_merge_dropped_folders_dedups_and_ignores_files`: verifies valid folders append without case-insensitive duplicates on existing list, regular files and nonexistent paths count as `skipped`, and order is preserved.
2. `test_parse_exclude_text_and_latest_report`: parses `"backups, clip，Cache"` (supports English and Chinese commas!) into `["backups", "clip", "Cache"]`; creates temp HTML files in `output_dir` and verifies `find_latest_report` prefers exact `make_output_filename(roots)` if present, otherwise most recently modified `*_lens-note.html`.
3. `test_format_gui_summary_zh_and_en`: verifies summary contains logical photos count, deduped pairs, keeper percentage, elapsed sec, and output path in both `"zh"` and `"en"`.
4. `test_gui_import_guard_when_pyside6_missing`: verifies `merge_dropped_folders` works cleanly even if `PySide6` is absent, while `launch_qt_gui` raises a clear `RuntimeError`/`ImportError` if `PySide6` cannot be imported.
5. Add conditional `test_qt_main_window_offscreen` (skipped automatically with `skipTest` when `PySide6` is not installed, runs under `QT_QPA_PLATFORM=offscreen` in CI build/test envs where `PySide6` IS installed!) verifying window instantiates, loads initial roots, and switches `"zh"` <-> `"en"` cleanly.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestGuiHelpers -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.gui_qt'`

- [ ] **Step 3: Add GUI i18n keys to `src/i18n.py` and implement `src/gui_qt.py`**

In [src/i18n.py](file:///E:/Code/lens-note/src/i18n.py):
- Add bilingual `"zh"` and `"en"` strings for window title, subtitle, dropzone hint, add/remove/clear folder buttons, exclude label & placeholder, cache checkbox, software DB checkbox, ExifTool ready/missing badges, install ExifTool button, generate/rescan/open-last/open-dir buttons, scanning stages, invalid-folder notice, and error dialog titles.

Create [src/gui_qt.py](file:///E:/Code/lens-note/src/gui_qt.py):
- Define pure-Python helpers (`merge_dropped_folders`, `parse_exclude_text`, `find_latest_report`, `format_gui_summary`) at module top level *before* lazy-importing `PySide6` inside `launch_qt_gui()` / widget class setup, so helper unit tests pass with zero pip packages installed!
- Inside Qt UI implementation:
  - Set Windows taskbar/AppID cleanly and `QApplication` high-DPI scaling + darkroom stylesheet (`#121110`, `#1C1A17`, `#2E2A25`, `#EDE7DD`, `#9C9284`, `#D4A359`, `#4EA874`, `#D96B52`).
  - Support native Drag & Drop (`setAcceptDrops(True)`, `dragEnterEvent`, `dropEvent` extracting `event.mimeData().urls()`, mapping `.toLocalFile()` through `merge_dropped_folders`).
  - Use a `QObject` worker signal bridge (`progress_signal(dict)`, `finished_signal(dict)`, `error_signal(str)`, `exiftool_installed_signal(str)`) backed by a daemon `threading.Thread` so UI stays responsive and never crashes across threads.
  - Persist `config.local.json` (via `config_saver`) whenever roots, excludes, or language change.
  - Lock buttons while scanning/installing and always re-enable on completion or exception.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_suite.TestGuiHelpers -v`
Expected: PASS (pure helpers pass; Qt offscreen test runs if `PySide6` is installed or skips cleanly otherwise).

- [ ] **Step 5: Commit**

```bash
git add src/i18n.py src/gui_qt.py tests/test_suite.py
git commit -m "feat: implement minimalist PySide6 darkroom desktop GUI shell"
```

---

### Task 5: Entrypoint Routing, `None`-Stream Safety, `--smoke-test`, and Launcher

**Files:**
- Modify: `lens_note.py:1-269`
- Modify: `Start-LensNote.bat:1-24`
- Create: `requirements-build.txt`
- Modify: `tests/test_suite.py`

**Interfaces:**
- Consumes: `src/app_paths.py`, `src/gui_qt.py`, `src/exiftool_setup.py`, `src/version.py`
- Produces:
  - `lens_note.py`:
    - `_ensure_stdio() -> None`
    - `run_smoke_test(out_json: Path, explicit_exiftool: Optional[str] = None) -> int`
    - `main(argv: Optional[list[str]] = None) -> int` supporting `--gui`, `--cli`, `--smoke-test PATH`, `--version`
  - `requirements-build.txt` (`PySide6>=6.7.0`, `pyinstaller>=6.10.0`)

- [ ] **Step 1: Write failing tests for `None` stdio protection, `--smoke-test`, and CLI/GUI routing**

Add `TestEntrypointAndSmoke` to [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):
1. `test_ensure_stdio_handles_none_streams`: sets `sys.stdout = None`, `sys.stderr = None` temporarily, calls `lens_note._ensure_stdio()` and `print("ok")`, and verifies no exception is raised.
2. `test_smoke_test_writes_status_json`: invokes `lens_note.main(["--smoke-test", str(out_json)])` with `resolve_exiftool` mocked to return a valid command/script (or real ExifTool if available) and asserts exit code `0` and JSON payload keys `{"version", "template_exists": True, "aliases_exists": True, "exiftool_ok": True, "exiftool_version"}`.
3. `test_main_routes_frozen_positional_dirs_to_gui_and_source_to_cli`:
   - When `is_frozen()` returns `True` and a valid photo dir is passed, asserts `launch_qt_gui` is called with `initial_roots=[str(photo_dir)]` instead of CLI `run_build`.
   - When `is_frozen()` returns `False` and `--cli` is passed, asserts `interactive_menu` is called.
   - When `is_frozen()` returns `False` and no args are passed, if `launch_qt_gui` raises `ImportError` (no PySide6), falls back cleanly to `interactive_menu` without crashing!

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestEntrypointAndSmoke -v`
Expected: FAIL (`_ensure_stdio` / `--smoke-test` / routing not implemented yet).

- [ ] **Step 3: Update `lens_note.py`, `Start-LensNote.bat`, and create `requirements-build.txt`**

In [lens_note.py](file:///E:/Code/lens-note/lens_note.py):
- Replace hardcoded `CONFIG_PATH`, `CACHE_PATH`, `ALIASES_PATH`, `TEMPLATE_PATH`, `OUTPUT_DIR` defaults with dynamic calls to `src.app_paths` helpers (keeping module-level constants or updating `load_local_config()` / `save_local_config()` / `run_build()` cleanly while avoiding breaking existing test imports).
- Call `_ensure_stdio()` at top of `main()`: when `sys.stdout is None` or `sys.stderr is None` (Windows `--windowed` frozen build), redirect missing streams to `open(os.devnull, "w", encoding="utf-8")`.
- Add `--gui`, `--cli`, `--smoke-test`, `--version` flags to `argparse`.
- Implement `run_smoke_test(out_json: Path, explicit_exiftool: Optional[str] = None) -> int`: checks `get_template_path().is_file()`, `get_aliases_path().is_file()`, calls `resolve_exiftool(...)`, executes `[et, "-ver"]` with `_subprocess_run_kwargs()`, writes result JSON to `out_json`, returns `0` if template, aliases, and ExifTool check all succeed (else `1`).
- Routing rules in `main()`:
  - `--smoke-test` -> `run_smoke_test(...)`
  - `--install-exiftool` -> `install_exiftool(...)`
  - `args.cli` -> `interactive_menu(args)`
  - `args.gui` or (`is_frozen()`): collect any valid directories from `args.roots` (passing them as `initial_roots`) and invoke `launch_qt_gui(...)`.
  - Source mode (`not is_frozen()`) with positional `args.roots`: run existing CLI `run_build(...)` (headless).
  - Source mode with no args and not `--cli`: attempt `launch_qt_gui(...)`; on `ImportError`, print concise one-line tip (`pip install -r requirements-build.txt` for GUI) and fall back to `interactive_menu(args)`.

Update [Start-LensNote.bat](file:///E:/Code/lens-note/Start-LensNote.bat):
- When `%~1` is empty, try `where pythonw` / `where pyw` first so double-clicking launches the desktop GUI cleanly without leaving a black CMD window open (falling back to `%PY_CMD%` if `pythonw` missing); when folders are dragged onto `Start-LensNote.bat`, keep synchronous `%PY_CMD% "%~dp0lens_note.py" %*`.

Create [requirements-build.txt](file:///E:/Code/lens-note/requirements-build.txt) pinning `PySide6>=6.7.0` and `pyinstaller>=6.10.0`.

- [ ] **Step 4: Run full local unit tests**

Run: `python -m unittest discover -s tests -v`
Expected: PASS (all tests including `TestEntrypointAndSmoke`).

- [ ] **Step 5: Commit**

```bash
git add lens_note.py Start-LensNote.bat requirements-build.txt tests/test_suite.py
git commit -m "feat: wire Qt GUI routing, windowed stdio safety, and CI smoke-test flag"
```

---

### Task 6: Release Packager, Pruned PyInstaller Spec, GitHub Actions Workflow, and Documentation

**Files:**
- Create: `packaging/lens_note.spec`
- Create: `packaging/build_release.py`
- Create: `.github/workflows/release.yml`
- Modify: `.gitignore`
- Modify: `README.md`
- Modify: `README.zh-CN.md`
- Modify: `tests/test_suite.py`

**Interfaces:**
- Consumes: `lens_note.py`, `src/version.py`, `src/exiftool_setup.py`, `requirements-build.txt`, `templates/report_template.html`, `gear_aliases.json`
- Produces:
  - `packaging/build_release.py` CLI: `--version VER [--exiftool-archive PATH] [--skip-smoke] [--output-dir DIR]`
  - Portable archives inside `dist/`:
    - `lens-note-<version>-windows-x64.zip` (`lens-note/LensNote.exe`, `_internal/`, `tools/`)
    - `lens-note-<version>-macos-arm64.zip` (`LensNote.app/` with `Contents/Resources/tools/`)
    - `lens-note-<version>-linux-x64.tar.gz` (`lens-note/LensNote`, `_internal/`, `tools/`)
  - `.github/workflows/release.yml` (`test` -> `build` -> `release`)

- [ ] **Step 1: Write failing test validating packaging/workflow config & build script helper logic**

Add `TestPackagingSpec` to [tests/test_suite.py](file:///E:/Code/lens-note/tests/test_suite.py):
1. Checks `packaging/lens_note.spec` exists, includes `templates/report_template.html` and `gear_aliases.json`, and explicitly excludes `PySide6.QtWebEngineCore`, `PySide6.QtWebEngineWidgets`, `PySide6.QtQuick`, `PySide6.QtMultimedia`, `tkinter`.
2. Checks `packaging/build_release.py` exposes `stage_exiftool_tools(...)` and `format_archive_name(version, sys_platform)` returning exact names (`lens-note-v1.1.0-windows-x64.zip`, `lens-note-v1.1.0-macos-arm64.zip`, `lens-note-v1.1.0-linux-x64.tar.gz`), plus stages a local test `.tar.gz` / `.zip` ExifTool archive into `tools/` cleanly.
3. Checks `.github/workflows/release.yml` parses cleanly (regex/structure check for `test`, `build`, `release` jobs, `windows-latest`, `macos-latest`, `ubuntu-latest`, and `--smoke-test`).

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_suite.TestPackagingSpec -v`
Expected: FAIL (`packaging/lens_note.spec` / `packaging/build_release.py` missing).

- [ ] **Step 3: Create `packaging/lens_note.spec`, `packaging/build_release.py`, `.github/workflows/release.yml`, and update `.gitignore` + READMEs**

1. Create [packaging/lens_note.spec](file:///E:/Code/lens-note/packaging/lens_note.spec):
   - Uses `PROJECT_ROOT = Path(SPECPATH).parent`.
   - `Analysis([str(PROJECT_ROOT / "lens_note.py")], datas=[(report_template.html, "templates"), (gear_aliases.json, ".")], excludes=[...pruned Qt modules + tkinter...])`.
   - `EXE(..., name="LensNote", console=False)` + `COLLECT(..., name="lens-note")`.
   - When `sys.platform == "darwin"`, wraps with `BUNDLE(coll, name="LensNote.app", bundle_identifier="com.alterdarkaling.lensnote", info_plist={"CFBundleShortVersionString": os.environ.get("LENS_NOTE_VERSION", "0.0.0"), "NSHighResolutionCapable": True})`.
2. Create [packaging/build_release.py](file:///E:/Code/lens-note/packaging/build_release.py):
   - Updates `src/version.py` during build (or writes normalized tag version like `v1.1.0` and restores if `--keep-version` not passed, or CI overwrites cleanly on fresh runner).
   - Calls `install_exiftool(...)` or extracts `--exiftool-archive` into staging `tools/`.
   - Invokes `pyinstaller --noconfirm --clean packaging/lens_note.spec` with `LENS_NOTE_VERSION` env var.
   - Copies staged `tools/` into final `--onedir` root (`dist/lens-note/tools` on Windows/Linux, `dist/LensNote.app/Contents/Resources/tools` on macOS, preserving permissions via `shutil.copytree` + `os.chmod`).
   - On macOS, runs `codesign --force --deep --sign - dist/LensNote.app`.
   - Runs built binary `--smoke-test <tmp_smoke.json>` (unless `--skip-smoke`) and asserts `exiftool_ok is True`, `template_exists is True`, `aliases_exists is True`.
   - Packs portable archive (`zip` preserving executable symlinks/bits on macOS via `ditto -c -k --sequesterRsrc --keepParent` or `zip -r -y`; `zipfile` on Windows; `tar -czf` on Linux).
3. Create [.github/workflows/release.yml](file:///E:/Code/lens-note/.github/workflows/release.yml):
   - Triggers: `push: tags: ["v*"]` and `workflow_dispatch` (with `version` string input).
   - `test` job: strategy matrix `[ubuntu-latest, windows-latest]`, Python `3.11`, runs `python -m unittest discover -s tests -v`.
   - `build` job (`needs: test`): matrix `[windows-latest, macos-latest, ubuntu-latest]`, installs `requirements-build.txt` (+ `libegl1 libxkbcommon0 libxcb-cursor0` on Ubuntu if needed for offscreen Qt verification), runs `tests` with `QT_QPA_PLATFORM=offscreen` + `python packaging/build_release.py --version <tag>`, uploads artifact.
   - `release` job (`needs: build`, `if: startsWith(github.ref, 'refs/tags/v')`): downloads all artifacts, generates `SHA256SUMS.txt`, creates GitHub Release via `softprops/action-gh-release@v2` with bilingual download/macOS Gatekeeper release notes (`xattr -cr LensNote.app`).
4. Update [.gitignore](file:///E:/Code/lens-note/.gitignore) to ignore `build/`, `dist/`, `.release_staging/`, `tools/exiftool`, `tools/lib/`.
5. Update [README.md](file:///E:/Code/lens-note/README.md) and [README.zh-CN.md](file:///E:/Code/lens-note/README.zh-CN.md) documenting:
   - Prebuilt portable downloads from **GitHub Releases** (Windows zip / macOS `.app` zip with Gatekeeper note / Linux tar.gz — zero Python & zero ExifTool setup needed).
   - Desktop GUI usage (`Start-LensNote.bat`, folder drag-and-drop) alongside zero-dep CLI usage & local build steps (`pip install -r requirements-build.txt`).

- [ ] **Step 4: Run full unit test suite**

Run: `python -m unittest discover -s tests -v`
Expected: PASS (all tests pass, 0 errors/failures).

- [ ] **Step 5: Commit**

```bash
git add packaging/ .github/workflows/release.yml .gitignore README.md README.zh-CN.md tests/test_suite.py
git commit -m "feat: add pruned PyInstaller packager and multi-OS GitHub Releases workflow"
```

---

## Self-Review Results

1. **Spec coverage:**
   - Minimalist `PySide6` darkroom desktop shell with folder Drag & Drop, exclude keywords, toggles, ExifTool indicator, progress bar, and open-report actions -> Task 4.
   - Core engine stays 100% Python stdlib -> Tasks 1, 2, 3, 5 (`PySide6` isolated to `src/gui_qt.py` & `requirements-build.txt`).
   - Pre-bundled ExifTool + portable archives for Windows/macOS/Linux + pruned Qt modules -> Tasks 2 & 6.
   - Read-only frozen paths vs OS user data & `~/Documents/lens-note` outputs -> Task 1 & Task 5.
   - Windows `CREATE_NO_WINDOW` & `None` stdio guards + single `LensNote.exe` entrypoint + `--smoke-test` -> Tasks 2 & 5.
   - macOS Option 1 DB scope (`ZMACROOT`, PixCake App Support, POSIX tests) -> Task 3.
   - Automated `.github/workflows/release.yml` -> Task 6.
2. **Type & signature consistency:** Verified `app_paths` (`get_resource_dir`, `get_app_data_dir`, `get_output_dir`, `get_tools_search_dirs`, `get_user_tools_dir`, `get_config_path`, `get_cache_path`, `get_aliases_path`, `get_template_path`), `scan_libraries(..., progress_callback=...)`, `merge_dropped_folders`, `launch_qt_gui`, and `run_smoke_test` match across tasks.
3. **Proportion & testability:** Every task carries isolated `unittest` coverage that runs without display or external network dependencies on both Windows and Linux CI runners.
