# Gear Ledger & Cost Estimator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local-only Gear Ledger & Cost Estimator (`器材资产`) tab in the Qt desktop GUI and a matching standalone offline HTML report (`lens-note-gear-ledger.html`), while keeping the main annual retrospective HTML completely price-free.

**Architecture:** Extract a normalized usage snapshot (`gear_usage_snapshot.json`) from `scan_libraries()` (with an identical-dedup `cache/exif_cache.json` bootstrap fallback) and store user valuations in `gear_ledger.json`. A dedicated engine (`src/gear_ledger.py`) reconciles aliases/ignores, computes gross cost, net depreciation, holding burn, and non-EXIF allocations without camera+lens double-counting, serving both a modular Qt panel (`src/gui_ledger_panel.py`) and an offline SVG HTML generator (`templates/gear_report_template.html`).

**Architecture Diagram:**

```mermaid
flowchart LR
    EXIF["scan_libraries() / exif_cache.json"] --> SNAP["gear_usage_snapshot.json<br/>(raw & folded shots/keepers)"]
    SNAP --> SYNC["src/gear_ledger.py<br/>sync + alias migrate + math"]
    LEDGER["gear_ledger.json<br/>(prices, dates, lights/gear)"] --> SYNC
    SYNC --> QT["src/gui_ledger_panel.py<br/>(Qt Tab inside gui_qt.py)"]
    SYNC --> HTML["build_gear_report_html()<br/>+ gear_report_template.html"]
    HTML --> OUT["lens-note-gear-ledger.html<br/>(Isolated private HTML)"]
    EXIF --> MAIN["report_builder.py -> main HTML<br/>(Strictly price-free)"]
```

**Tech Stack:** Python 3.9+ (stdlib), PySide6 (desktop GUI), pure HTML/CSS/SVG + vanilla JS (offline single-file report), `unittest` (test suite).

**Spec:** [2026-12-12-gear-ledger-cost-design.md](file:///E:/Code/lens-note/docs/superpowers/specs/2026-12-12-gear-ledger-cost-design.md)

## Global Constraints

- Zero external network requests, zero CDN assets, and zero third-party Python dependencies beyond existing stdlib + PySide6.
- Main annual retrospective HTML (`templates/report_template.html` / `src/report_builder.py`) MUST NOT read, embed, or expose any price or ledger field.
- All persistent writable files reside under `get_app_data_dir()` ([src/app_paths.py](file:///E:/Code/lens-note/src/app_paths.py)); bundled templates reside under `get_resource_dir()`.
- Single-coin currency string defaults to `"¥"`, editable locally; default output filename is `lens-note-gear-ledger.html` under `get_output_dir()`.
- All Qt UI copy and HTML report labels must provide synchronized Simplified Chinese (`zh`) and English (`en`), plus dark/light theme support.
- Per-item cost divides by attributed item shots/keepers; portfolio KPI cost-per-shot always divides filtered financial sums by library-wide `totals[mode]` (`shots` / `keepers`), never summing camera + lens per-shot figures.

## Review Focus

1. Unvalued priced items (`purchase_price` set, `current_value is None`): must appear in `owned_purchase_sum` / `gross` metrics, increment `missing_valuation_count`, and never silently default `current_value` to `0.0` in `paired_net_dep` or `overall_retention_rate`.
2. Short or malformed holding dates (`held_days < 30`, future `purchase_date` relative to `as_of_date`, invalid `"2026-99-99"`): clamp `held_days >= 1` for valid dates, return `None` for `annualized_depreciation_rate` when `held_days < 30`, and treat invalid date strings as missing (`missing_date_count += 1`) without crashing.
3. Alias migration, empty/`"Unknown Camera"` filtering, and `ignored_exif_keys`: skip `"Unknown Camera"` / `""` on sync, honor `ignored_exif_keys` until restored, and migrate renamed keys (e.g. `"ILCE-7M4"` -> `"Sony A7M4"`) without wiping existing prices or colliding if the target already exists.
4. Ad-hoc CLI scan overwrite protection: scanning a temporary single trip folder via CLI when `PhotoRoots` already holds the full library and `gear_usage_snapshot.json` exists must NOT clobber lifetime shot counts unless `--update-gear-snapshot` is passed.
5. XSS-safe JSON embedding and strict privacy isolation: `gear_ledger` script serialization in HTML must escape `</` (`<` -> `\u003c`), and `build_html_report()` in `src/report_builder.py` must produce zero price/ledger leakage.

---

### Task 1: App Paths, Usage Snapshot Aggregation, Cache Bootstrap & CLI Guard

**Files:**
- Modify: `src/app_paths.py:96-118`
- Modify: `src/exif_scanner.py:981-1010`
- Modify: `lens_note.py:84-130`, `lens_note.py:291-356`
- Test: `tests/test_suite.py`

**Interfaces:**
- Produces in `src/app_paths.py`:
  - `get_gear_ledger_path(project_root: Optional[Path] = None) -> Path` (`gear_ledger.json`)
  - `get_gear_snapshot_path(project_root: Optional[Path] = None) -> Path` (`gear_usage_snapshot.json`)
  - `get_gear_template_path(project_root: Optional[Path] = None) -> Path` (`templates/gear_report_template.html`)
- Produces in `src/exif_scanner.py`:
  - `aggregate_gear_usage_snapshot(photos: list[dict[str, Any]], scanned_roots: list[str], source_mode: str = "scan") -> dict[str, Any]`
  - `build_snapshot_from_exif_cache(cache_path: Path, normalizer: GearNormalizer, photo_roots: Optional[list[Path]] = None, exclude_folders: Optional[list[str]] = None) -> Optional[dict[str, Any]]`
- Produces in `lens_note.py`:
  - `should_update_gear_snapshot(scanned_roots: list[Path], config_roots: list[str], snapshot_path: Path, force_update: bool = False) -> bool`

- [ ] **Step 1: Write failing tests for paths, snapshot aggregation, cache fallback, and CLI overwrite guard**

```python
class TestGearSnapshotAndPaths(unittest.TestCase):
    def test_gear_paths_respect_source_and_frozen_dirs(self) -> None: ...
    def test_aggregate_snapshot_tracks_raw_folded_and_skips_empty_unknown(self) -> None:
        # 2 cameras (1 Unknown Camera) + 2 lenses (1 empty) with burst_rep=1/0 -> verify totals keep all shots, dicts include valid names & active_days
        ...
    def test_bootstrap_from_cache_filters_roots_dedups_pairs_and_folds_bursts(self) -> None:
        # cache has root1 (.JPG+.ARW+.xmp at ts=100.0 & 100.2s) + excluded subfolder + outside root2 -> assert deduped & filtered & folded totals match scan rules
        ...
    def test_cli_snapshot_guard_protects_existing_snapshot_on_adhoc_root(self) -> None:
        # existing snapshot + config PhotoRoots=[2025, 2026], scanned=[Trip] -> False unless force_update=True or snapshot missing
        ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `py -3 -m unittest tests.test_suite.TestGearSnapshotAndPaths -v`
Expected: FAIL with `ImportError` / `AttributeError`.

- [ ] **Step 3: Add path helpers to `src/app_paths.py`**

Add `get_gear_ledger_path()`, `get_gear_snapshot_path()`, and `get_gear_template_path()` following exact `get_user_aliases_path` and `get_template_path` patterns in [src/app_paths.py](file:///E:/Code/lens-note/src/app_paths.py#L96-L118).

- [ ] **Step 4: Implement `aggregate_gear_usage_snapshot` and `build_snapshot_from_exif_cache` in `src/exif_scanner.py`**

Implementation rules:
- `aggregate_gear_usage_snapshot(photos, scanned_roots, source_mode="scan")` aggregates:
  - `totals.raw` (`shots = len(photos)`, `keepers = sum(rating >= 1 or pick == 1)`), `totals.folded` (only `burst_rep == 1`, checking `burst_rating >= 1 or burst_pick == 1`).
  - `cameras` and `lenses` keyed by normalized name (skip `cam_name == "Unknown Camera"` and `not lens_name` in their dicts while retaining their counts in `totals`), tracking `gear_type`, `raw_shots`, `raw_keepers`, `folded_shots`, `folded_keepers`, `first_date`, `last_date`, `active_days` (`len(distinct dates)`).
- `build_snapshot_from_exif_cache` reads `cache/exif_cache.json`, filters paths under resolved `photo_roots` (if non-empty) and excludes directory segments matching `_should_exclude_dir(..., exclude_set)`, skips `.xmp`, builds `(dir_norm, stem)` groups choosing highest-priority rendered file metadata (`RENDERED_EXTS` over `RAW_EXTS`) and merging `rt`/`pk`, constructs lightweight `photos` dicts normalized through `GearNormalizer`, runs `_apply_burst_folding(photos)`, and delegates to `aggregate_gear_usage_snapshot(..., source_mode="cache_fallback")`. Return `None` if no matching cache entries exist.

- [ ] **Step 5: Wire CLI `--update-gear-snapshot` & guard in `lens_note.py`**

Add `should_update_gear_snapshot(scanned_roots, config_roots, snapshot_path, force_update=False)` in [lens_note.py](file:///E:/Code/lens-note/lens_note.py) comparing canonical lowercase `os.path.normpath(str(p.resolve()))` sets; call it at the end of `run_build()` (`update_gear_snapshot: Optional[bool] = None`) and add `--update-gear-snapshot` flag in `main()`. Save via JSON helper (`save_gear_snapshot` imported or lightweight write).

- [ ] **Step 6: Run tests to verify they pass**

Run: `py -3 -m unittest tests.test_suite.TestGearSnapshotAndPaths -v`
Expected: PASS (4/4 tests OK).

- [ ] **Step 7: Commit**

```bash
git add src/app_paths.py src/exif_scanner.py lens_note.py tests/test_suite.py
git commit -m "feat: add gear snapshot aggregation, cache bootstrap fallback, and CLI guard"
```

---

### Task 2: Gear Ledger Persistence, Sync/Alias Reconciliation & Cost Calculation Engine

**Files:**
- Create: `src/gear_ledger.py`
- Test: `tests/test_suite.py`

**Interfaces:**
- Consumes from Task 1: `aggregate_gear_usage_snapshot`, `build_snapshot_from_exif_cache` (`src/exif_scanner.py`), `get_gear_ledger_path`, `get_gear_snapshot_path` (`src/app_paths.py`).
- Produces in `src/gear_ledger.py`:
  - `GEAR_CATEGORIES = ("camera", "lens", "lighting", "modifier", "support", "accessory")`
  - `load_gear_ledger(path: Path) -> dict[str, Any]`
  - `save_gear_ledger(path: Path, ledger: dict[str, Any]) -> None`
  - `load_gear_snapshot(path: Path) -> Optional[dict[str, Any]]`
  - `save_gear_snapshot(path: Path, snapshot: dict[str, Any]) -> None`
  - `sync_snapshot_to_ledger(ledger: dict[str, Any], snapshot: Optional[dict[str, Any]], normalizer: Optional[GearNormalizer] = None) -> tuple[dict[str, Any], dict[str, int]]` (returns updated ledger + counts `{"added", "migrated", "skipped_ignored"}`)
  - `ignore_exif_item(ledger: dict[str, Any], item_id: str) -> dict[str, Any]`
  - `restore_ignored_exif_keys(ledger: dict[str, Any], keys: Optional[list[str]] = None) -> dict[str, Any]`
  - `upsert_manual_item(ledger: dict[str, Any], item_data: dict[str, Any]) -> dict[str, Any]`
  - `evaluate_item_metrics(item: dict[str, Any], snapshot: Optional[dict[str, Any]], mode: str = "folded", as_of_date: Optional[date] = None) -> dict[str, Any]`
  - `evaluate_ledger_portfolio(ledger: dict[str, Any], snapshot: Optional[dict[str, Any]], mode: str = "folded", status_filter: str = "all", category_filter: str = "all", as_of_date: Optional[date] = None) -> dict[str, Any]`

- [ ] **Step 1: Write failing unit tests covering schema, sync/alias migration/ignore, dual cost math, non-EXIF allocations & edge cases**

```python
class TestGearLedgerEngine(unittest.TestCase):
    def test_sync_skips_unknown_honors_ignored_and_migrates_aliases(self) -> None: ...
    def test_alias_migration_preserves_both_when_target_already_exists(self) -> None: ...
    def test_evaluate_item_handles_owned_sold_appreciation_and_unvalued_item(self) -> None:
        # Unvalued item (current_value=None) -> gross_per_shot calculated, net_depreciation=None
        # Sold item -> net_depreciation = purchase - recovered; appreciated item -> negative net_depreciation
        ...
    def test_holding_duration_short_hold_and_invalid_date_guards(self) -> None:
        # held_days=10 (<30) -> annualized_rate=None; future purchase_date -> held_days=1; "2026-99-99" -> missing date
        ...
    def test_non_exif_allocation_modes_and_no_double_counting_portfolio(self) -> None:
        # Body(10000) + Lens(5000) + Light global(2000) + Modifier linked_exif(500) + Tripod custom_shots(300, 100 shots)
        # Assert portfolio gross/shot = 17800 / library_shots (NEVER body/shot + lens/shot!)
        # Assert filtered category="lens" divides 5000 by library_shots
        # Assert portfolio_daily_cost sums active valid daily_cost items & reports missing_valuation_count / missing_date_count
        ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `py -3 -m unittest tests.test_suite.TestGearLedgerEngine -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.gear_ledger'`.

- [ ] **Step 3: Implement `src/gear_ledger.py` persistence, sync, and financial evaluator**

Key algorithmic invariants pinned by the spec:
- Valid price parsing: `float` (`>= 0.0`, `None` if empty/unset; negative prices rejected/clamped safely to `None` during sanitization).
- Valid ISO date parsing (`_parse_iso_date`): `datetime.strptime(s, "%Y-%m-%d").date()`; invalid string returns `None` and counts into `missing_date_count`.
- `held_days`: for `status == "sold"`, use `sold_date` if valid else `as_of_date`; `max(1, (end_date - p_date).days + 1)`.
- `annualized_depreciation_rate`: `(net_depreciation / purchase) / (held_days / 365.0)` ONLY when `purchase > 0` and `net_depreciation is not None` and `held_days >= 30`; else `None`.
- `linked_exif`: resolve single linked key `"camera:<name>"` or `"lens:<name>"` (stored as single-element `linked_exif_keys`) from `snapshot`.
- `evaluate_ledger_portfolio`: filters items first (`status_filter` in `{"all", "owned", "sold"}`, `category_filter`), computes `owned_*`, `sold_*`, `paired_purchase_sum`, `paired_valuation_sum`, `paired_net_dep`, `overall_retention_rate`, `portfolio_daily_cost`, `active_owned_daily_cost`, `missing_valuation_count`, `missing_date_count`, `category_breakdown`, and portfolio per-shot / per-keeper dividing by `snapshot["totals"][mode]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `py -3 -m unittest tests.test_suite.TestGearLedgerEngine -v`
Expected: PASS (all assertions OK).

- [ ] **Step 5: Commit**

```bash
git add src/gear_ledger.py tests/test_suite.py
git commit -m "feat: add gear ledger persistence, alias sync, and cost calculation engine"
```

---

### Task 3: Standalone Gear Valuation & Cost HTML Template & Builder

**Files:**
- Create: `templates/gear_report_template.html`
- Modify: `src/gear_ledger.py` (add `build_gear_report_html`)
- Test: `tests/test_suite.py`

**Interfaces:**
- Consumes from Task 2: `evaluate_ledger_portfolio`, `load_gear_ledger`, `load_gear_snapshot` (`src/gear_ledger.py`).
- Produces in `src/gear_ledger.py`:
  - `build_gear_report_html(ledger: dict[str, Any], snapshot: Optional[dict[str, Any]], template_path: Path, output_path: Path, default_lang: str = "zh", mode: str = "folded", as_of_date: Optional[date] = None) -> Path`
  - Payload key embedded into `templates/gear_report_template.html`: replaces `/*__GEAR_LEDGER_DATA__*/{}` (escaped with `.replace("<", "\\u003c")` to prevent `</script>` XSS injection) and `/*__DEFAULT_LANG__*/"zh"`.

- [ ] **Step 1: Write failing tests for HTML report build, XSS escaping & strict price-privacy isolation from main report**

```python
class TestGearReportHtml(unittest.TestCase):
    def test_build_gear_report_html_embeds_escaped_payload_and_renders_sections(self) -> None:
        # Item named 'Godox </script><script>alert(1)</script>' -> assert no raw '</script>' inside injected JSON block, asset ledger present
        ...
    def test_main_report_remains_completely_isolated_from_gear_ledger_prices(self) -> None:
        # Build main report_template HTML via build_html_report while gear_ledger.json exists with purchase_price=98765.43 -> assert '98765' and 'purchase_price' never appear in main report HTML
        ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `py -3 -m unittest tests.test_suite.TestGearReportHtml -v`
Expected: FAIL with `ImportError` / missing template.

- [ ] **Step 3: Create offline `templates/gear_report_template.html` matching Darkroom/Archival Paper aesthetic & live EN/ZH**

Include zero-CDN inline CSS/SVG/JS implementing all spec Section 6.2 views:
1. Topbar: Title + currency badge + status filter (`All / Owned / Sold`) + category filter (`All / Camera / Lens / Lighting / Modifier / Support / Accessory`) + burst-mode toggle (`Folded / Raw`) + search box + Theme (`Darkroom / Paper`) + Lang (`EN / 中文`).
2. Portfolio Hero KPI cards: Total Invested, Current Value & Sold Recovered, Net Depreciation & Retention Rate (with missing valuation badge), Portfolio Gross vs Net Cost/Shot & Cost/Keeper (explicitly showing `÷ library total`), Total Daily Burn (active/filtered + missing date note).
3. Category Allocation SVG Chart: side-by-side Invested vs Current/Recovered bars per category with net loss/retention tooltip.
4. Efficiency & Retention Quadrant SVG Chart: plots items with attributed shots (`X = keepers or shots`, `Y = net cost/shot`), highlighting Workhorse / High-Retention / High-Burn Dust Collector zones.
5. Non-EXIF & Lighting Summary Panel + Full Sortable Asset Ledger Table (`Purchase`, `Current/Sold`, `Net Dep`, `Retention %`, `Held Days`, `Daily Cost`, `Annualized Dep %` with `<30d` guard, `Shots`, `Keepers`, `Gross/Shot`, `Net/Shot`, `Net/Keeper`).
6. Pure client-side recalculation matching `src/gear_ledger.py` when user toggles `status`, `category`, or `folded/raw` directly in browser!

- [ ] **Step 4: Implement `build_gear_report_html()` in `src/gear_ledger.py`**

Precompute `folded` and `raw` evaluated snapshots/items + metadata (`currency`, `generated_at`, `source_mode`, `snapshot_meta`) into payload JSON, escape `<` as `\u003c`, inject cleanly into `gear_report_template.html`, and write UTF-8 HTML file.

- [ ] **Step 5: Run tests to verify they pass**

Run: `py -3 -m unittest tests.test_suite.TestGearReportHtml -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add templates/gear_report_template.html src/gear_ledger.py tests/test_suite.py
git commit -m "feat: add standalone offline gear valuation and cost HTML report"
```

---

### Task 4: Desktop Qt `GearLedgerPage` & Edit/Ignored Dialogs

**Files:**
- Modify: `src/i18n.py`
- Create: `src/gui_ledger_panel.py`
- Test: `tests/test_suite.py`

**Interfaces:**
- Consumes from Task 1–3: `src/gear_ledger.py` functions, `src/app_paths.py` getters, `build_snapshot_from_exif_cache`, `GearNormalizer`, `t(lang, key, *args)`.
- Produces in `src/gui_ledger_panel.py`:
  - `class EditGearAssetDialog(QtWidgets.QDialog)` — lets user pick Category (`camera` / `lens` / `lighting` / `modifier` / `support` / `accessory`), Name, Status (`owned` / `sold`), Purchase Price, Current/Sold Price, Purchase Date (`YYYY-MM-DD`), Sold Date (`YYYY-MM-DD`, enabled when `sold`), Allocation Mode (shown for `manual` items: `global` / `linked_exif` dropdown of scanned cameras & lenses / `custom_shots` + `custom_keepers`), Notes; returns cleaned dict via `.result_data()`.
  - `class GearLedgerPage(QtWidgets.QWidget)` with methods:
    - `apply_language(lang: str) -> None`
    - `apply_theme(pal: dict[str, str]) -> None`
    - `refresh_from_disk(normalizer: Optional[GearNormalizer] = None) -> None`
    - `on_scan_snapshot_updated(snapshot: dict[str, Any], normalizer: GearNormalizer) -> None`
    - Public/test-accessible actions: `sync_from_snapshot()`, `add_manual_item(...)`, `export_gear_html() -> Path`

- [ ] **Step 1: Write failing Qt offscreen tests for `GearLedgerPage` and `EditGearAssetDialog`**

```python
class TestGuiLedgerPanel(unittest.TestCase):
    def test_gear_ledger_page_sync_add_lighting_edit_and_export_html(self) -> None:
        # Instantiate GearLedgerPage offscreen with temp project_root + snapshot
        # Verify auto-sync adds camera/lens, add_manual_item adds lighting, evaluate totals update, export_gear_html writes valid file
        ...
    def test_edit_gear_asset_dialog_validates_dates_prices_and_allocation(self) -> None:
        # Test manual lighting item edit + custom_shots + sold status fields
        ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `py -3 -m unittest tests.test_suite.TestGuiLedgerPanel -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.gui_ledger_panel'`.

- [ ] **Step 3: Add bilingual `zh`/`en` keys to `src/i18n.py`**

Add clean `gui_ledger_*` and `dlg_asset_*` strings covering navigation pill, KPI card labels, toolbar actions, category/status labels, cache-fallback banner, ignore/restore dialog, and HTML export notification.

- [ ] **Step 4: Implement `src/gui_ledger_panel.py`**

Design highlights matching `src/gui_qt.py` QSS tokens (`#Card`, `#StatCard`, `#StatValue`, `#StatValueAccent`, `#StatCaption`, `#PrimaryButton`, `#GhostSmallBtn`, `#DiagBanner`):
- Cache-fallback notice banner when `source_mode == "cache_fallback"` or no snapshot yet.
- 4 `#StatCard` KPI widgets (Total Invested, Current Value + Recovered, Net Depreciation & Retention, Portfolio Cost/Keeper).
- Toolbar buttons (`Sync Gear`, `+ Add Light/Accessory`, `Restore Ignored`, `Currency`, `Generate Asset HTML`, `Open Asset HTML`) + filters (`Category`, `Status`, `Burst Folded` toggle).
- Clean sortable `QTableWidget` with double-click / Edit & Delete row buttons, opening `EditGearAssetDialog`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `py -3 -m unittest tests.test_suite.TestGuiLedgerPanel -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/i18n.py src/gui_ledger_panel.py tests/test_suite.py
git commit -m "feat: implement desktop Qt GearLedgerPage and asset editor dialogs"
```

---

### Task 5: Integrate Navigation Switcher & Auto Snapshot Hook in `src/gui_qt.py`

**Files:**
- Modify: `src/gui_qt.py:1270-1370`, `src/gui_qt.py:1585-1635`, `src/gui_qt.py:2090-2190`
- Test: `tests/test_suite.py`

**Interfaces:**
- Consumes from Task 1–4: `GearLedgerPage` (`src/gui_ledger_panel.py`), `aggregate_gear_usage_snapshot`, `save_gear_snapshot`, `get_gear_snapshot_path`.
- Produces on `LensNoteMainWindow`:
  - Top navigation pills (`nav_scan_btn`, `nav_ledger_btn`) controlling `main_stack: QtWidgets.QStackedWidget` (`0` = Scan page, `1` = `self.ledger_page: GearLedgerPage`).
  - Automatic snapshot persistence inside `_start_scan`'s `_worker` -> `_on_scan_done` calling `self.ledger_page.on_scan_snapshot_updated(...)`.

- [ ] **Step 1: Write failing integration test in `TestGuiHelpers` checking tab switch, theme/lang propagation & scan snapshot hook**

```python
    def test_main_window_switches_to_gear_ledger_page_and_propagates_theme_lang(self) -> None:
        # Instantiate LensNoteMainWindow offscreen -> switch nav_ledger_btn -> main_stack index == 1 -> toggle language/theme -> verify ledger_page reflects change cleanly
        ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `py -3 -m unittest tests.test_suite.TestGuiHelpers.test_main_window_switches_to_gear_ledger_page_and_propagates_theme_lang -v`
Expected: FAIL (`AttributeError: 'LensNoteMainWindow' object has no attribute 'main_stack'`).

- [ ] **Step 3: Wire `main_stack`, header nav pills, theme/language propagation, and scan-done snapshot save in `src/gui_qt.py`**

- Keep header global (logo, title, ExifTool pill, Theme menu, Lang button) + segmented nav switcher (`扫描与生成` | `器材资产`).
- Move Card 1–3 of Scan UI into page 0 of `self.main_stack`; add `GearLedgerPage` as page 1.
- Inside `_start_scan`'s `_worker`, compute and save `aggregate_gear_usage_snapshot(dataset["photos"], [str(r) for r in roots])` to `get_gear_snapshot_path(self.project_root)`, and trigger `self.ledger_page.refresh_from_disk(...)` in `_on_scan_done`.
- Propagate `set_theme()` and `toggle_language()` into `self.ledger_page` and update QSS for segmented nav pills + table styling cleanly across all 4 built-in themes.

- [ ] **Step 4: Run test & full existing Qt GUI tests**

Run: `py -3 -m unittest tests.test_suite.TestGuiHelpers tests.test_suite.TestGuiLedgerPanel -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/gui_qt.py tests/test_suite.py
git commit -m "feat: integrate Gear Ledger navigation tab and scan snapshot sync in main window"
```

---

### Task 6: Packaging Spec, Smoke Verification & End-to-End Test Sweep

**Files:**
- Modify: `scripts/lens_note.spec:10-14`
- Modify: `lens_note.py:132-166`
- Modify: `scripts/build_release.py:54-68`
- Test: `tests/test_suite.py`

**Interfaces:**
- Bundles `templates/gear_report_template.html` into PyInstaller `datas` under `"templates"` and verifies `"gear_template_exists": True` in `--smoke-test` JSON.

- [ ] **Step 1: Update packaging spec & smoke-test assertion tests in `tests/test_suite.py`**

Extend `TestPackagingSpec.test_pyinstaller_spec_excludes_heavy_qt_and_bundles_assets` and `TestEntrypointAndSmoke.test_smoke_test_writes_status_json` to assert `"gear_report_template.html"` is listed in `lens_note.spec` and `"gear_template_exists": True` is checked by `run_smoke_test`.

- [ ] **Step 2: Run updated tests to verify they fail before edits**

Run: `py -3 -m unittest tests.test_suite.TestPackagingSpec tests.test_suite.TestEntrypointAndSmoke -v`
Expected: FAIL.

- [ ] **Step 3: Update `scripts/lens_note.spec`, `lens_note.py`, and `scripts/build_release.py`**

Add `(str(PROJECT_ROOT / "templates" / "gear_report_template.html"), "templates")` to `datas` in [scripts/lens_note.spec](file:///E:/Code/lens-note/scripts/lens_note.spec#L10-L14); add `"gear_template_exists"` in [lens_note.py](file:///E:/Code/lens-note/lens_note.py#L132-L166) and [scripts/build_release.py](file:///E:/Code/lens-note/scripts/build_release.py#L66).

- [ ] **Step 4: Run full test suite (`tests/test_suite.py`) & live desktop/CLI smoke verification**

Run: `py -3 -m unittest discover -s tests -v`
Expected: All tests pass with 0 failures and 0 skipped tests.

- [ ] **Step 5: Commit**

```bash
git add scripts/lens_note.spec scripts/build_release.py lens_note.py tests/test_suite.py
git commit -m "chore: bundle gear report template and verify smoke check"
```
