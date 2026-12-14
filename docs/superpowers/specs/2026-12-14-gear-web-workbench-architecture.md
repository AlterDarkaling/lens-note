# Overall Architecture Spec: Localhost Gear Workbench & Minimal Desktop Launcher

- **Date**: 2026-12-14
- **Status**: Drafted for Architecture Sign-off & Frontend Spec Handoff (to Claude)
- **Project**: `lens-note` (`E:\Code\lens-note`)
- **Predecessor**: [2026-12-12-gear-ledger-cost-design.md](./2026-12-12-gear-ledger-cost-design.md)

---

## 1. Goals & Scope

User feedback after shipping the Qt `GearLedgerPage` and initial `gear_report_template.html`:
- The PySide6 Qt table/dialog workflow feels visually dated and cramped across window sizes/DPI scales, and maintaining heavy editable tables in Qt Widgets creates structural friction.
- The standalone HTML UI also lacks visual polish and currently only supports read-only viewing (`file://` static report).

**Approved Direction**:
1. **Architecture**: Local `127.0.0.1` Python stdlib HTTP microservice (`ThreadingHTTPServer`) + **system default browser tab** (`webbrowser.open`) as the rich interactive **Gear Asset Workbench**.
2. **Desktop Role Split**: PySide6 (`src/gui_qt.py`, `src/gui_ledger_panel.py`) steps back to a **clean, refined Launcher & EXIF Scan Console**—retaining folder selection, exclude rules, EXIF scanning, main photo-retrospective HTML generation, and a minimalist Gear Workbench launcher/status card. Heavy Qt asset tables and item editor dialogs are removed.
3. **Visual Quality Upgrade (Both Sides)**:
   - **Frontend (Web Workbench + Offline HTML Report)**: Elevated to a cohesive Darkroom Telemetry / Tactile Paper design system with inline editing, debounce auto-save, slide-over detail drawers, interactive cross-filtered charts, and full offline read-only HTML export parity.
   - **Desktop Launcher (PySide6)**: Visual hierarchy, surface elevation, spacing, and typography polish so the launcher feels deliberate and lightweight rather than utility-cluttered.
4. **Zero Packaging Bloat**: `PySide6.QtWebEngine*` stays excluded in [scripts/lens_note.spec](../../../scripts/lens_note.spec); no new third-party dependencies in [requirements-build.txt](../../../requirements-build.txt).

---

## 2. System Architecture & Responsibilities

```text
+-------------------------------------------------------------------+
| PySide6 Desktop App (Launcher & EXIF Scan Console)                |
|  - PhotoRoots / ExcludeFolders / CustomCatalogs / Lang / Theme    |
|  - ExifTool scan & main photography report builder                |
|  - Auto-updates gear_usage_snapshot.json & syncs EXIF items       |
|  - Controls embedded GearWebServer lifecycle (Start / Stop / URL) |
+---------------------------------+---------------------------------+
                                  | Starts in daemon thread (127.0.0.1:0)
                                  v
+-------------------------------------------------------------------+
| Embedded Localhost Microservice (src/gear_web_server.py, stdlib)  |
|  - GET  /                    -> Workbench HTML (injected token)   |
|  - GET  /api/state           -> Full ledger + snapshot + evals    |
|  - PATCH/POST /api/ledger/*  -> Validates, mutates, saves JSON    |
|  - POST /api/export-html     -> Writes standalone offline HTML    |
+---------------------------------+---------------------------------+
                                  | Reads & atomic-writes
                                  v
+-------------------------------------------------------------------+
| Local Persistent Data (<app_data_dir>, see src/app_paths.py)      |
|  - gear_ledger.json           (Single source of truth for prices) |
|  - gear_usage_snapshot.json   (Aggregated EXIF shots & keepers)   |
|  - gear_aliases.json / user_aliases.json                          |
|  - output/*.html              (Exported standalone read-only HTML)|
+-------------------------------------------------------------------+
```

### 2.1 Why Localhost (`127.0.0.1`) Instead of Static `file://` Editing
- Static `file://` pages cannot silently persist edits back to `gear_ledger.json` due to browser sandbox rules; `localStorage` under `file://` breaks portability across browsers and stays invisible to future EXIF scans.
- `http://127.0.0.1:<ephemeral_port>` with Python's `http.server.ThreadingHTTPServer` gives full DOM/CSS/SVG fidelity in the browser while keeping `gear_ledger.json` as the single disk-backed source of truth.

### 2.2 Entry Points
1. **From Desktop GUI (`src/gui_ledger_panel.py`)**: Clicking **"Open Gear Workbench in Browser"** starts `GearWebServer` (if not running) and opens `http://127.0.0.1:<port>/?token=<session_token>` in the user's default browser tab (`webbrowser.open`). Closing `LensNoteMainWindow` stops the server cleanly.
2. **From CLI (`lens_note.py`)**: Add `--gear-web` (plus an optional menu item in `interactive_menu`) that runs the local server in foreground until `Ctrl+C`, opens the default browser tab, and prints the local URL for recovery if closed.

---

## 3. Existing Backend Domain Model & Paths (`src/gear_ledger.py`, `src/app_paths.py`)

All backend logic in [src/gear_ledger.py](../../../src/gear_ledger.py) MUST remain authoritative so Python calculations, Qt summaries, HTTP API responses, and exported offline HTML stay 100% consistent.

### 3.1 File Paths (`src/app_paths.py`)
- `get_gear_ledger_path()` -> `<app_data_dir>/gear_ledger.json`
- `get_gear_snapshot_path()` -> `<app_data_dir>/gear_usage_snapshot.json`
- `get_gear_template_path()` -> `<resource_dir>/templates/gear_report_template.html`
- `get_output_dir()` -> `output/` (source) or `~/Documents/lens-note` (frozen)

### 3.2 Canonical Enumerations & Schemas
- **Categories** (`GEAR_CATEGORIES`): `"camera" | "lens" | "lighting" | "modifier" | "support" | "accessory"`
- **Statuses** (`GEAR_STATUSES`): `"owned" | "sold"`
- **Allocation Modes** (`ALLOCATION_MODES`):
  - `"exif"` (locked for `source in ("exif_camera", "exif_lens")`)
  - `"global"` (for `"manual"` items: uses `snapshot["totals"][mode]`)
  - `"linked_exif"` (for `"manual"` items: `linked_exif_keys = ["camera:<Name>"]` or `["lens:<Name>"]`, max 1 key)
  - `"custom_shots"` (for `"manual"` items: uses `custom_shots` & `custom_keepers`)
- **Item Shape** (`normalize_ledger_item`):
  ```json
  {
    "id": "exif_lens:FE 35mm F1.4 GM",
    "name": "FE 35mm F1.4 GM",
    "source": "exif_lens",
    "exif_key": "FE 35mm F1.4 GM",
    "category": "lens",
    "status": "owned",
    "purchase_price": 8200.0,
    "current_value": 6400.0,
    "purchase_date": "2024-03-10",
    "sold_date": "",
    "allocation_mode": "exif",
    "linked_exif_keys": [],
    "custom_shots": 0,
    "custom_keepers": 0,
    "notes": "",
    "gear_type": ""
  }
  ```
- **Sanitization & Financial Invariants (Enforced Server-Side)**:
  - Prices: finite non-negative float rounded to 2 decimals, or `null`. Reject `NaN`/`Infinity`/`< 0`.
  - Dates: empty string or strict `YYYY-MM-DD`. `sold_date` cleared automatically when `status == "owned"`.
  - Double-counting prevention: `library_shots` / `library_keepers` always come from `snapshot.totals[mode]`, never from summing bodies + lenses + lighting items.
  - Holding metrics (`evaluate_item_metrics`): `annualized_depreciation_rate` is `null` if `held_days < 30`; `missing_valuation` is true when `purchase_price != null && current_value == null`.
  - Sold realized loss (`evaluate_ledger_portfolio`): computed across paired sold items (`sold_paired_purchase_sum - sold_paired_recovered_sum`).

---

## 4. Backend HTTP API & Security Contract (`src/gear_web_server.py`)

### 4.1 Security Model (Localhost Hardening)
Because local HTTP servers run on loopback alongside other browser tabs:
1. Bind strictly to `("127.0.0.1", 0)`.
2. Generate `session_token = secrets.token_urlsafe(24)` per server lifecycle.
3. Validate `Host` header matches `127.0.0.1:<port>` or `localhost:<port>`.
4. For state-mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`):
   - Validate `Origin` / `Referer` (when sent by browser) matches `http://127.0.0.1:<port>` or `http://localhost:<port>`.
   - Validate `X-LensNote-Token` header via `hmac.compare_digest`.
5. For `GET /api/*`: require `X-LensNote-Token` header (or `?token=` for direct browser downloads if any).
6. For `GET /`: require `?token=<session_token>` query parameter (403 otherwise) and inject runtime config safely using `.replace("<", "\\u003c")` into the HTML bootstrap block.
7. Concurrency & atomicity: Wrap all ledger reads/mutations/saves in a `threading.Lock`, and upgrade `save_gear_ledger()` in [src/gear_ledger.py](../../../src/gear_ledger.py) to write to a sibling `.tmp` file + `os.replace()` for true crash-safe atomic persistence.

### 4.2 Endpoints

All API responses share envelope:
- Success (`200`): `{ "ok": true, ... }`
- Error (`400`/`403`/`404`/`409`/`500`): `{ "ok": false, "error": "<code_or_message>" }`

#### `GET /`
- Returns `text/html; charset=utf-8` (`Cache-Control: no-store`).
- Serves the template injected with `mode: "workbench"`, `api_base: ""`, `token`, default `lang`, default `theme`, and initial payload.

#### `GET /api/state`
- Reads latest `gear_ledger.json`, `gear_usage_snapshot.json`, normalizer aliases, and evaluates both `"folded"` and `"raw"` modes via `evaluate_ledger_portfolio`.
- Returns:
  ```json
  {
    "ok": true,
    "server": { "version": "1.x.x", "connected": true, "ledger_updated_at": "2026-12-14 10:00:00" },
    "config": { "default_lang": "zh", "default_theme": "dark" },
    "ledger": {
      "version": 1,
      "currency": "¥",
      "updated_at": "...",
      "ignored_exif_keys": ["exif_lens:Some Old Kit"],
      "items": [ ... ]
    },
    "snapshot": {
      "scanned_at": "2026-12-14 09:30:00",
      "source_mode": "exif_cache",
      "totals": { "folded": { "shots": 12000, "keepers": 840 }, "raw": { "shots": 15200, "keepers": 910 } },
      "available_exif_links": {
        "cameras": ["Sony A7C II"],
        "lenses": ["FE 35mm F1.4 GM"]
      }
    },
    "report": {
      "currency": "¥",
      "default_mode": "folded",
      "scanned_at": "...",
      "source_mode": "...",
      "totals": { ... },
      "items": [ /* packed folded + raw metrics identical to build_gear_report_html */ ],
      "summary": {
        "folded": { /* evaluate_ledger_portfolio["summary"] */ },
        "raw": { /* evaluate_ledger_portfolio["summary"] */ }
      },
      "category_breakdown": {
        "folded": [ ... ],
        "raw": [ ... ]
      }
    }
  }
  ```
  *Note*: Returning full normalized `items` with precomputed `folded` / `raw` server metrics ensures frontend charts/KPIs never drift from Python's math (e.g., `<30d` annualized guard or missing valuation flags).

#### `POST /api/ledger/settings`
- Body: `{ "currency": "¥" }` (validates non-empty string `<= 8` chars).
- Persists `currency` and returns fresh `/api/state` payload.

#### `POST /api/ledger/item` (Create manual item or update any item)
- Body: Partial or full item fields (`id` optional for new `"manual"` item; required for update).
- Validation:
  - Reject negative or non-numeric prices (`400 invalid_price`).
  - Reject invalid date strings (`400 invalid_date`).
  - Preserve `source`, `exif_key`, `allocation_mode="exif"` on EXIF-backed items (server prevents spoofing `source` or `exif_key`).
- Calls `upsert_manual_item` + `save_gear_ledger`, returns updated `/api/state` payload + `saved_item_id`.

#### `POST /api/ledger/delete`
- Body: `{ "id": "..." }`
- Behavior:
  - If `source in ("exif_camera", "exif_lens")`: delegates to `ignore_exif_item()` (moves into `ignored_exif_keys` so future EXIF syncs won't resurrect it).
  - If `source == "manual"`: permanently removes the item from `items`.
- Saves ledger and returns updated `/api/state` payload.

#### `POST /api/ledger/restore-ignored`
- Body: `{ "keys": ["exif_lens:..."] }` (or `{ "keys": null }` to restore all).
- Calls `restore_ignored_exif_keys()` + `sync_snapshot_to_ledger()`, saves ledger, returns updated `/api/state` payload + `sync_counts`.

#### `POST /api/ledger/sync`
- Reads `gear_usage_snapshot.json`; if absent, attempts `build_snapshot_from_exif_cache()` fallback cleanly.
- Runs `sync_snapshot_to_ledger()` with `GearNormalizer`, saves ledger, returns updated `/api/state` payload + `sync_counts` (`added`, `migrated`, `skipped_ignored`).

#### `POST /api/export-html`
- Body: `{ "default_lang": "zh" | "en", "mode": "folded" | "raw", "open_file": false }`
- Generates standalone read-only offline HTML into `<output_dir>/lens-note-gear-assets-YYYYMMDD-HHMMSS.html` (using `build_gear_report_html`), OR returns downloadable HTML content if requested (`download: true` via `/api/export-html/download`).

#### `GET /api/export-json` & `POST /api/import-json` (Safety & Backup)
- Allows exporting `gear_ledger.json` directly from the browser even as a manual backup, and importing a JSON ledger backup safely through `load_gear_ledger`-equivalent normalization.

---

## 5. Dual-Mode HTML Template & Export Compatibility

### 5.1 Unified Template Strategy (`templates/gear_report_template.html`)
Maintain **one** self-contained single-file template (`templates/gear_report_template.html`)—already bundled in [scripts/lens_note.spec](../../../scripts/lens_note.spec) and verified by `--smoke-test`—operating in two clean runtime modes controlled by an injected JSON flag:

- `/*__GEAR_RUNTIME__*/{"mode":"report","token":""}` (default inside template & output of `build_gear_report_html`)
- `/*__GEAR_RUNTIME__*/{"mode":"workbench","token":"<session_token>"}` (injected dynamically when served by `GearWebServer`)

Why unified instead of two separate HTML templates:
- Guaranteed 1:1 visual fidelity between live workbench and exported offline share/archive HTML.
- Single CSS design system, i18n bundle, SVG charts, and metric formatting logic—zero UI drift.
- Bundling/packaging stays simple (`scripts/lens_note.spec` needs no extra template files).

### 5.2 Mode Behavior Matrix
| Capability | `mode === "workbench"` (`127.0.0.1`) | `mode === "report"` (`file://` Offline Export) |
|---|---|---|
| Visual Theme (Darkroom / Paper) & EN/中文 Toggle | Full | Full |
| Burst Mode (`Folded` / `Raw`), Filters, Search, Sort | Full | Full |
| Interactive Charts + Click-to-Filter | Full | Full |
| Inline Price/Status/Allocation Editing | Enabled (autosaves to API) | Hidden / disabled |
| `+ Add Non-EXIF Gear` & Row Edit Slide-over Drawer | Full edit controls | Read-only inspector drawer |
| Ignore / Restore EXIF Manager & Sync Snapshot | Enabled | Hidden |
| Public Share `Hide Prices` Toggle | Optional quick preview | Enabled (defaults saved cleanly) |
| Connection Pill & Disconnected Recovery Banner | Live heartbeat / save state pill | Clean "Offline Read-Only Snapshot" badge |
| Export Read-Only HTML / Export JSON Backup | Enabled | Export JSON / Print-friendly |

---

## 6. Frontend Design & UX Requirements (Scope for Claude Frontend Spec)

To ensure high aesthetic craft and eliminate every problem found in the old UI, Claude's frontend spec and implementation MUST satisfy these constraints:

1. **Self-Contained Offline Asset Rule**:
   - Single `.html` file (`<style>` + `<script>` inline). **Zero external CDN scripts, stylesheets, or Google Fonts requests** (must render instantaneously and reliably offline on Windows/macOS).
   - Font stack: System grotesque + monospace UI stack with mandatory `font-variant-numeric: tabular-nums` on all prices, shot counts, keeper counts, ratios, days, and KPI readouts.
2. **Aesthetic Direction (from `ui-ux-pro-max` App Shell + Darkroom Telemetry)**:
   - Dual themes via semantic CSS custom properties: **Darkroom Obsidian** (layered dark surfaces—never raw `#000000` everywhere—crisp `1px` hairline borders, warm Leica/amber-terracotta + emerald telemetry accents) and **Tactile Paper** (`>= 4.5:1` WCAG text contrast).
   - Replace emoji badges/controls in UI chrome with **crisp inline SVG icons** (24px/16px viewBox, consistent `1.5`–`1.75` stroke weight).
   - Respect `@media (prefers-reduced-motion: reduce)`.
3. **Inline Editing & Fast Entry Workflow**:
   - Main table displays **at most 7 clean scannable columns** (Gear + Category/Source tag, Status, Purchase Price, Current/Sold Valuation, Shots / Keepers, Cost/Shot & Holding Cost, Drawer Trigger)—never cramming 15 horizontal columns.
   - `Purchase Price`, `Current/Sold Value`, and `Status` are directly editable inline inside the table row:
     - Click or `Tab` into cell -> immediate clean numeric/select focus;
     - `Enter` commits & moves down/next; `Esc` reverts;
     - **400ms debounce auto-save** + optimistic KPI recalculation + subtle saved flash/indicator (`Saving...` -> `Saved` -> idle) and per-field inline validation error without `alert()` popups.
4. **Slide-Over Detail & Creation Drawer**:
   - Right slide-over drawer (`max-width: 440px`, backdrop dim, `Esc` to close) handles secondary fields without cluttering the table: `name` (for manual gear), `category`, `purchase_date`, `sold_date`, `allocation_mode` (`global` / `linked_exif` / `custom_shots`), `linked_exif_keys` dropdown populated from `available_exif_links`, `custom_shots` / `custom_keepers`, `notes`, and `Ignore / Delete` (with safe inline two-step confirm, no browser `confirm()` dialog).
   - Ignored EXIF items recoverable via a clean compact drawer/popover (`Ignored Gear (N) -> Restore`).
5. **Interactive Charts That Drive Filtering**:
   - Category Breakdown (value & net depreciation bar/stacked SVG) and Utilization vs. Net Cost Quadrant (scatter SVG with crisp hover tooltips and zero overlapping labels).
   - Clicking a category bar or scatter quadrant highlights and filters the table below, with a clear active-filter chip to reset.
6. **Disconnect & Data-Loss Resilience**:
   - Lightweight connection heartbeat (`GET /api/state` or status check on focus / write failure). If desktop app stops (`Failed to fetch` / 403), banner clearly warns **"Local server disconnected — edits cannot auto-save"** with a one-click **"Download Local Ledger JSON Backup"** button so typed work is never lost.
7. **Responsive Breakpoints**:
   - Clean layout across `1440px`, `1024px`, `768px`, and `375px` viewports with zero unintended page-level horizontal overflow; XSS-safe DOM rendering (`textContent` / safe DOM builders—never raw `innerHTML` on untrusted gear names/notes).

---

## 7. Desktop Launcher Refactor Scope (`src/gui_qt.py` & `src/gui_ledger_panel.py`)

Once the backend server and frontend workbench are ready:
1. **`src/gui_ledger_panel.py` Slim-Down**:
   - Remove `_FlowLayout`, `QTableWidget` asset grid, inline row widgets, and `EditGearAssetDialog` (~700 lines of rigid Qt form code).
   - Replace `GearLedgerPage` with a clean, spacious **Workbench Launcher Card**:
     - Status indicator pill (`Local Service: Standby` / `Running at 127.0.0.1:<port>`);
     - 4 read-only summary metrics read via `evaluate_ledger_portfolio` (`Total Assets`, `Valued / Unvalued`, `Net Depreciation`, `Snapshot Usage Coverage`);
     - Primary button: **"Open Gear Workbench in Browser"**;
     - Secondary actions: **"Sync from EXIF Cache"**, **"Export Offline HTML Report"**, **"Stop Service"**.
2. **`src/gui_qt.py` Polish & Lifecycle**:
   - Improve spacing, header/nav pill balance, drop-zone card polish, and footer button alignment across `640x560` to desktop scales.
   - Hold optional `GearWebServer` controller on `LensNoteMainWindow`; call `on_scan_snapshot_updated()` after scan completes to refresh summary metrics (and optionally notify active server on next browser poll); shut down server inside `closeEvent`.
3. **`src/i18n.py`**:
   - Add strings for Workbench Server running/stopped states, `--gear-web` CLI help, and launcher card hints; keep `zh`/`en` parity.

---

## 8. Packaging, CLI & Verification Plan

1. **PyInstaller & Smoke Verification**:
   - Ensure `templates/gear_report_template.html` remains bundled in [scripts/lens_note.spec](../../../scripts/lens_note.spec) and passes `--smoke-test` in [scripts/build_release.py](../../../scripts/build_release.py).
2. **Backend & Contract Unit Tests (`tests/test_suite.py`)**:
   - `GearWebServer` lifecycle (binds `127.0.0.1`, ephemeral port, clean shutdown).
   - Auth security checks (missing/wrong token -> `403`, bad `Origin`/`Host` -> `403`, valid token -> `200`).
   - Full CRUD & financial math roundtrip via HTTP (`/api/state`, `/api/ledger/item`, `/api/ledger/delete`, `/api/ledger/restore-ignored`, `/api/ledger/sync`, `/api/ledger/settings`, `/api/export-html`), verifying atomic write to `gear_ledger.json` and exact parity with `build_gear_report_html`.
   - Regression test verifying `report_builder.py` (main photography report) stays 100% isolated from price data.
3. **Visual / Browser QA**:
   - Launch `GearWebServer` against fixture data + sample ledger and verify workbench mode & exported offline report mode visually in browser across desktop (`1440px`, `1024px`) and narrow (`768px`, `375px`) widths in both Darkroom & Tactile Paper themes, plus Qt desktop launcher layout check via `desktop-layout-qa` skill.
