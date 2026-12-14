# Frontend Design Spec: Gear Workbench & Offline Report

- **Date**: 2026-12-14
- **Author role**: Design (Claude Sonnet) → handoff to implementation (Hydrogen, medium effort)
- **Status**: Draft for user sign-off. **No code has been changed.**
- **Depends on**: [2026-12-14-gear-web-workbench-architecture.md](./2026-12-14-gear-web-workbench-architecture.md) (backend/API contract)
- **Target file**: `templates/gear_report_template.html` (single self-contained file, dual runtime mode)

---

## 0. Read This First (for the implementer)

### 0.1 Hard constraints (from existing code and tests)
1. **Single file, zero network**: inline `<style>` + `<script>`; no CDN, no web fonts, no `@import url(http…)`. System font stacks only.
2. **Keep these exact strings in the template** — `tests/test_suite.py::test_build_gear_report_html_embeds_escaped_payload_and_renders_sections` (≈L2195–2259) asserts them:
   - marker `/*__GEAR_LEDGER_DATA__*/{}` and `/*__DEFAULT_LANG__*/"zh"` (both are replaced by `build_gear_report_html`; the replace targets are literal text)
   - element ids `categoryChart`, `quadChart`, `ledgerTableWrap` must exist in the markup
   - the payload must still be injected with `<` → `\u003c` (a gear name containing `</script>` must not break out)
   If the redesign needs different ids, update that test in the same commit and say so.
3. **Add** one new marker `/*__GEAR_RUNTIME__*/{"mode":"report"}` (backend step replaces it for the workbench). Default value must be a valid `report`-mode literal so the file works if nobody replaces it.
4. **No `innerHTML` with data.** All user strings (gear names, notes, linked keys) go through a DOM builder `h(tag, attrs, ...children)` using `textContent`. The old `esc()` + template-string approach is retired. Static i18n strings are also set via `textContent`.
5. **`tests` + `--smoke-test` + PyInstaller spec** must stay green; the template filename and bundling do not change.
6. Before writing any HTML/CSS/JS, the implementer must run the **`modern-web-guidance`** skill for dialog / popover / focus handling / `prefers-color-scheme` / `color-mix` support (rules require it for client-side web work). This spec was written without running it for implementation specifics — treat dialog and popover details below as design intent, not final API choices.

### 0.2 Corrections / requests back to the backend spec
I reviewed the backend spec critically. These affect the frontend; please settle them before P2.

| # | Issue | Why it matters | Proposed resolution |
|---|---|---|---|
| B1 | Marker name `/*__GEAR_RUNTIME__*/` is new; existing markers are `__GEAR_LEDGER_DATA__` / `__DEFAULT_LANG__` | Spec §5.1 reads as if it replaces them | **Add**, don't replace. Three markers total. |
| B2 | `build_gear_report_html` packs items **without** `allocation_mode`, `custom_shots`, `custom_keepers`, `exif_key` (see `gear_ledger.py` ≈L634–653) | The drawer cannot edit allocation without them. Joining `ledger.items` by `id` works but is fragile | Add those four fields to each packed item (and to `/api/state` `report.items`). Report mode then needs no second list. |
| B3 | **Ignoring an EXIF item deletes its price data** (`ignore_exif_item` drops the item from `items`; restore re-adds an empty one via sync) | Silent data loss if the user ignores then restores | Preferred: keep ignored items in the ledger with `ignored: true`. Minimum: UI warns explicitly in the confirm step (§6.6). **Decision needed.** |
| B4 | No cheap liveness endpoint | Heartbeat via `GET /api/state` is heavy | Add `GET /api/ping` → `{ok:true, ledger_updated_at}` |
| B5 | Desktop scan auto-syncs the ledger (`_on_scan_done`), so the file changes under an open browser tab | Tab shows stale data; a later save could overwrite synced rows | `/api/state` returns `ledger.updated_at`; item POSTs send `base_updated_at`; server replies `409 stale` when behind. Frontend refetches on tab focus when idle. |
| B6 | Client recomputes filtered KPIs (needed for filters), server recomputes unfiltered | Possible drift | Frontend runs a dev assertion: with default filters, client summary must equal `report.summary[mode]`; mismatch → `console.warn` + show server value. |
| B7 | `?token=` in the URL ends up in history | Low risk (random port, per-run token) but avoidable | Frontend copies token to `sessionStorage`, then `history.replaceState` removes it. Reload keeps working; a new browser session does not. |

---

## 1. Design Intent

**What the user said**: the current UI is "不好看" in both the Qt window and the HTML page. Competing tools (fuinnosho, Shelf) look like generic admin panels.

**What this tool is**: a photographer's private ledger. The mood is a *darkroom logbook* — calm, precise, warm — not a SaaS dashboard.

**Principles**
1. **Numbers are the hero.** Big, tabular, well-spaced. Everything else recedes.
2. **One accent.** Safelight amber (dark) / copper (paper). Colour is not the only carrier of meaning anywhere.
3. **Edit where you read.** Prices and status change in the table; everything else in a drawer.
4. **Honest about missing data.** Unknown is "—" and a to-do, never `0`.
5. **Same pixels online and offline.** Workbench and exported report share one visual system; only affordances differ.

---

## 2. Design Tokens

All colours via CSS custom properties on `:root[data-theme]`. No raw hex inside component rules.

### 2.1 Colour — Darkroom (default dark)

| Token | Value | Use |
|---|---|---|
| `--bg` | `#0B0D10` | page canvas |
| `--surface-1` | `#111418` | cards, table |
| `--surface-2` | `#171B21` | hover rows, inputs |
| `--surface-3` | `#1E232B` | popovers, drawer header |
| `--line` | `rgba(255,255,255,.07)` | hairlines |
| `--line-strong` | `rgba(255,255,255,.14)` | input borders, focus-adjacent |
| `--text` | `#ECEAE4` | primary (warm off-white) |
| `--text-2` | `#A9AEB9` | secondary |
| `--text-3` | `#8A909C` | tertiary — **minimum for any readable text** (≈5.6:1 on `--surface-1`) |
| `--accent` | `#F2A65A` | interactive, current-value series, focus ring |
| `--accent-ink` | `#1A1204` | text on accent fills |
| `--accent-soft` | `rgba(242,166,90,.14)` | selected/active backgrounds |
| `--pos` | `#4CC38A` | retained / appreciated / saved |
| `--neg` | `#F07178` | validation errors, destructive only |
| `--warn` | `#E3B341` | missing-data to-dos |
| `--series-muted` | `rgba(255,255,255,.16)` | purchase-price series |

### 2.2 Colour — Tactile Paper (light)

| Token | Value |
|---|---|
| `--bg` | `#F4F1EA` |
| `--surface-1` | `#FBF9F4` |
| `--surface-2` | `#F0EDE4` |
| `--surface-3` | `#FFFFFF` |
| `--line` | `rgba(28,27,25,.09)` |
| `--line-strong` | `rgba(28,27,25,.2)` |
| `--text` | `#1C1B19` |
| `--text-2` | `#4F4C45` |
| `--text-3` | `#6B675F` (≈5.3:1 on `--surface-1`) |
| `--accent` | `#B4501B` (copper; ≥4.5:1 on paper) |
| `--accent-ink` | `#FFFFFF` |
| `--accent-soft` | `rgba(180,80,27,.10)` |
| `--pos` | `#1B7F55` |
| `--neg` | `#B3261E` |
| `--warn` | `#8A5A00` |
| `--series-muted` | `rgba(28,27,25,.16)` |

> Values are starting points. **The implementer must verify contrast with a script** (text vs. its surface ≥ 4.5:1, UI borders/focus ≥ 3:1) in both themes and adjust the hex, not the rule.

### 2.3 Theme selection
- Three states: `auto` (default, follows `prefers-color-scheme`), `dark`, `light`. Stored in `localStorage["ln_gear_theme"]` inside `try/catch`.
- Applied as `data-theme="dark|light"` on `<html>` **before first paint** (tiny inline script at top of `<head>`) to avoid a flash.
- Header control is one icon button cycling auto → dark → light; `aria-label` states the *current* mode.

### 2.4 Typography (system stacks only)
```
--sans: "Inter", system-ui, -apple-system, "Segoe UI Variable Text", "Segoe UI",
        "PingFang SC", "Microsoft YaHei UI", "Noto Sans CJK SC", sans-serif;
--mono: ui-monospace, "Cascadia Mono", "SF Mono", Consolas, monospace;   /* ids/keys only */
```
- **Numbers use the sans stack with `font-variant-numeric: tabular-nums`**, not mono. (Mono-everywhere reads as a dev tool; tabular figures give alignment without the look.) Utility class `.num`.
- Scale (px): `11 / 12 / 13 / 14 / 16 / 20 / 28`. Table body 13, labels 12, KPI value 28/600/`-0.02em`, section titles 14/600.
- Line-height 1.5 body, 1.15 for KPI values. Never below 12px for readable text; 11px only for uppercase micro-labels with `letter-spacing:.04em`.

### 2.5 Shape, spacing, elevation
- Radius: 6 (inputs/chips), 10 (cards), 14 (drawer/popover). Spacing scale 4/8/12/16/24/32.
- Elevation by **surface ladder + hairline**, not shadows. Only the drawer and popovers use a shadow: `0 16px 48px rgba(0,0,0,.45)` (dark) / `0 12px 32px rgba(30,25,18,.14)` (paper).
- Focus ring (everywhere, never removed): `outline:2px solid var(--accent); outline-offset:2px`.

### 2.6 Motion
| Element | Duration / easing |
|---|---|
| hover/focus colour | 120ms ease-out |
| drawer in/out | 260ms `cubic-bezier(.16,1,.3,1)` in; 180ms ease-in out |
| saved flash on a cell | 600ms fade of `--pos` tint |
| chart bars first paint | 300ms grow, once per page load |
All motion is wrapped in `@media (prefers-reduced-motion: no-preference)`; reduced-motion users get instant state changes and a static ✓ glyph instead of the flash.

### 2.7 Icons
Inline SVG sprite (`<symbol>` set in `<body>` top), 16/20px, `stroke-width:1.6`, `currentColor`, `aria-hidden="true"` when decorative. **No emoji anywhere in chrome.** Needed icons: aperture (brand), eye / eye-off, sun / moon / auto, globe, plus, search, x, chevron-right, more-horizontal, download, upload, refresh, link, alert-triangle, check, camera, lens, light, modifier, tripod, accessory, info.

---

## 3. Runtime Modes

Read once at boot from the `__GEAR_RUNTIME__` marker: `{"mode":"report"|"workbench","token":"…","apiBase":""}`.

| Capability | `workbench` | `report` |
|---|---|---|
| Connection/save pill | yes | replaced by static badge "离线只读快照 · {scanned_at}" |
| `+ 添加器材` | yes | hidden |
| Inline cell editing | yes | cells render as plain text |
| Drawer | editable form | read-only inspector (same layout, inputs → text) |
| Ignored-gear manager, Sync EXIF, currency | in overflow menu | hidden |
| Export HTML / JSON backup | yes | JSON + CSV only (data already in page) |
| Theme, language, burst mode, filters, search, sort, privacy mask, charts | yes | yes |

Implementation rule: **one render path**. Components take `editable` from a single `RUNTIME.editable` boolean; no duplicated markup per mode.

---

## 4. Page Layout

Max content width 1280px, side gutters 24px (16px < 640px). Sticky top bar; everything else scrolls.

```
┌────────────────────────────────────────────────────────────────────────────┐
│ ◎ lens-note  器材工作台   ● 本地已连接 · 已保存 10:04    [折叠连拍|原始] ◐ 中/EN 👁 ⋯  [＋ 添加器材] │  56px sticky
├────────────────────────────────────────────────────────────────────────────┤
│ ⚠ 3 件待补现价 · 2 件缺购入日期                                [逐个补全 →]  │  to-do strip (only if needed)
│                                                                            │
│ ┌ 总购入投入 ┐ ┌ 当前估值 / 回血 ┐ ┌ 净折旧 · 保值率 ┐ ┌ 单张成本 [每张|每成片] ┐ │  KPI row (4)
│ │ ¥86,400   │ │ ¥61,200       │ │ ¥21,300        │ │ ¥1.84 / 张           │ │
│ │ 持有9 已出3│ │ ▓▓▓▓░ 在手/回血 │ │ ▓▓▓░ 保值 71%  │ │ 毛 ¥4.10 · 全库 11.6k张│ │
│ └───────────┘ └───────────────┘ └────────────────┘ └──────────────────────┘ │
│                                                                            │
│ ┌ 资产构成 (7/12) ─────────────────┐ ┌ 器材效率象限 (5/12) ───────────────┐ │
│ │ 相机   ▓▓▓▓▓▓▓▓░░░  ¥38k→¥29k 76%│ │  ·  ·                              │ │
│ │ 镜头   ▓▓▓▓▓▓░░░░░  ¥31k→¥22k 71%│ │ ─────┼─────  (median cross-hairs)   │ │
│ │ 灯具   ▓▓▓░░░░░░░░  ¥9k →¥6k   …│ │        ●  ●                        │ │
│ └──────────────────────────────────┘ └────────────────────────────────────┘ │
│                                                                            │
│ ┌ 器材明细 ──────────────────────────────────────────────────────────────┐ │
│ │ [全部 12|持有 9|已出 3]  [相机 2][镜头 5][灯具 3]…  [来源▾]  🔍 搜索 /   排序▾ │ │  toolbar
│ │ 器材              状态    购入价          现值/回血        拍摄/成片     单张成本   › │ │
│ │ ▣ Sony A7C II    持有    ¥14,500        ¥11,200         12,450/830   ¥0.27    › │ │
│ │   EXIF · 2024-03 · 持有 612 天          保值 77% ▓▓▓▓░    出片率 6.7%   毛 ¥1.16     │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
│ footer: 100% 本地离线运算 · 价格仅存于本地账本，未写入主年度报告                    │
└────────────────────────────────────────────────────────────────────────────┘
```

### 4.1 Breakpoints
| Width | Behaviour |
|---|---|
| ≥ 1200 | as drawn; KPI 4-up; charts 7/5 |
| 900–1199 | KPI 2×2; charts stacked (category first); table keeps 7 columns, name column flexes |
| 640–899 | table → **card list** (each row a 2-column grid card, edit still inline); drawer 100% width |
| < 640 | KPI 1-up (value left, sub right); top bar collapses secondary controls into the `⋯` menu; drawer becomes bottom sheet (90vh) |
No page-level horizontal scroll at any width. Test at 1440, 1024, 768, 375.

---

## 5. Component Specs

### 5.1 Top bar
- Left: aperture mark (SVG, accent), "lens-note" 600, "器材工作台" `--text-2`. Right-aligned cluster: burst segmented control, theme button, language button, privacy-mask button, `⋯` menu, primary `＋ 添加器材` (workbench only).
- **Connection pill** (workbench): states and exact copy (zh / en):
  | State | Dot | Text |
  |---|---|---|
  | idle/connected | `--pos` | 本地已连接 / Connected locally |
  | saving | pulsing `--accent` (static in reduced-motion) | 保存中… / Saving… |
  | saved | `--pos` | 已保存 HH:MM:SS / Saved HH:MM:SS (for 4s, then "已连接") |
  | save error (retrying) | `--warn` | 保存失败，重试中 / Save failed, retrying |
  | disconnected | `--neg` | 服务已断开 / Disconnected → opens the disconnect banner (§6.8) |
  `role="status"`, `aria-live="polite"`.
- `⋯` menu items: 导出离线 HTML · 导出账本 JSON · 导出表格 CSV · 导入账本 JSON · 已忽略器材 (N) · 从 EXIF 同步 · 币种… (workbench-only items hidden in report mode).

### 5.2 KPI cards (4)
Anatomy: label (12px `--text-2`) + info icon (tooltip with the formula) · value (28px) · sub-line (12px `--text-3`) · 4px micro-visual.

| # | Label | Value | Sub-line | Micro-visual |
|---|---|---|---|---|
| 1 | 总购入投入 | sum purchase | 持有 N · 已出 M | stacked bar owned/sold share |
| 2 | 当前估值 / 回血 | owned current + sold recovered | 在手 ¥a · 已出回血 ¥b | bar current ÷ purchase (paired only) |
| 3 | 净折旧 · 保值率 | paired net dep (`--pos` if ≤0) | 综合保值率 71.3% · 日均 ¥12.3 | retention bar |
| 4 | 单张成本 | net/shot (or net/keeper) | 毛 ¥a/张 · 全库 N 张 / M 成片 | none |
- Card 4 has an inline 2-option segmented toggle "每张 / 每成片" (`aria-pressed`), state `costBasis` is shared with the table's cost column.
- Missing data: value `—`, sub-line says what is needed ("填写购入价与现值后统计"). Never show `0` for unknown.
- The old 5th KPI (daily burn) folds into card 3's sub-line; the cost detail stays in the drawer.

### 5.3 To-do strip (replaces the coverage banner)
Shown only when `missing_valuation_count > 0` or `missing_date_count > 0`. Copy: "3 件已填购入价但缺现值 · 2 件缺购入日期". Button **逐个补全 →** enters *guided fill*: focuses the first row's missing cell, `Enter` commits and jumps to the next missing cell, `Esc` ends the mode. Report mode: strip is informational (no button).

### 5.4 Category breakdown (bullet bars)
- One row per category present, **sorted by purchase sum descending**. Track width = purchase; filled portion = current value (`--accent`); remainder = depreciation (`--series-muted`, hatched via SVG pattern so it is not colour-only).
- Left: icon + label. Right: `¥38k → ¥29k · 76%` (compact format via `Intl.NumberFormat(notation:"compact")`).
- Row is a `<button>`: click toggles the category filter (shows as an active chip); `aria-pressed`. Hover/focus tooltip with exact values.
- Unpaired items (price but no value): row shows purchase track only + small "N 件待估值" warn tag.

### 5.5 Efficiency quadrant (scatter)
- X: shots, **log₁₀ scale** (shots range from tens to tens of thousands — linear collapses everything left). Y: net cost per shot (can be negative; zero line dashed `--pos`).
- Points: items with `effective_allocation !== "global"`, `shots > 0`, `net_cost_per_shot !== null`. Radius ∝ √purchase (5–12px). **Shape encodes category** (circle camera, triangle lens, square lighting, diamond others) so colour is not the only cue; colour = `--accent` (cost ≥ 0) / `--pos` (≤ 0).
- Median cross-hairs (x median, y median) split four quadrants; label only two corners: **主力 · 高频低折旧** (bottom-right) and **闲置风险 · 低频高折旧** (top-left), in `--text-3` 11px.
- Labels: show name for top 5 by purchase, or all if ≤ 8; collision rule — skip a label whose bbox intersects a placed one.
- Interaction: hover/focus → tooltip; click → open that item's drawer and scroll its row into view; each point `tabindex="0"` with `aria-label="名称，N 张，折旧每张 ¥x"`. The ledger table below is the accessible data fallback (state this in `aria-describedby` on the chart).
- Empty: "需要至少一件已填价格且有拍摄归属的器材".

### 5.6 Ledger table

**Toolbar** (wraps on narrow screens): status segmented with counts · category chips (multi-select, counts, `aria-pressed`) · source filter (全部 / EXIF 实拍 / 手动添加) · search (`/` focuses; clear button) · sort select · active-filter summary with "清除筛选".

**Columns (7)** — name column sticky-left, numeric columns right-aligned:

| # | Column | Line 1 | Line 2 (`--text-3`, 12px) | Editable |
|---|---|---|---|---|
| 1 | 器材 | category icon + name | source badge (EXIF / 手动) · notes truncated; manual items also show allocation badge (全库摊销 / 关联 A7C / 估算 500 张) | name only in drawer |
| 2 | 状态 | pill: 持有 / 已出 | — | click toggles (§6.3) |
| 3 | 购入价 | `¥14,500` | `2024-03 · 持有 612 天` | **yes** |
| 4 | 现值 / 回血 | `¥11,200` (label becomes **卖出价** for sold items) | `保值 77%` + 40px bar | **yes** |
| 5 | 拍摄 / 成片 | `12,450 / 830` | `出片率 6.7%` | no |
| 6 | 单张成本 | net per shot (or per keeper per `costBasis`) | `毛 ¥1.16` | no |
| 7 | — | chevron button → opens drawer | | |

Everything else (net depreciation, held days, daily/monthly cost, annualized rate, gross/net per keeper) lives in the drawer's metrics panel. The sort control still offers **all 15 legacy keys** so no capability is lost.

**Row states**: hover `--surface-2`; selected (drawer open) 2px accent bar on the left edge + `--accent-soft`; unpriced → purchase cell shows dashed placeholder "填写购入价"; priced-but-unvalued → current cell shows warn-tinted dashed placeholder "补填现值" and a 14px alert icon.

**Sorting**: header buttons with `aria-sort`; nulls always last; default sort purchase price desc.

**Footer row** (sticky bottom of card): totals for the *filtered* rows (purchase, current, net dep) — makes filtering feel meaningful.

**Narrow (<900)**: each row becomes a card: name + status on top, then a 2-column grid of labelled values; the same inline inputs.

### 5.7 Drawer (right slide-over)
- Width `min(440px, 100vw)`; backdrop `rgba(0,0,0,.4)`; opens on row chevron, row click (non-input area), or chart point. Implementation intent: native `<dialog>` + `showModal()` for built-in focus trap / Esc / inert background, animated via a class; fall back to a hand-rolled trap only if `modern-web-guidance` advises against it.
- **Focus**: on open focus the first field (or the close button in read-only); on close return focus to the originating row/point. `Esc` closes. `aria-labelledby` = drawer title.
- **Header**: category icon, item name (editable text input for manual items; static for EXIF), source badge, prev/next arrows (`↑/↓` moves to adjacent visible row), close.
- **Section A — 财务指标 (read-only grid, 2×4)**: 净折旧 · 保值率 · 持有天数 · 日均损耗 · 月均损耗 · 年化折旧 (`<30天` shown as text, never a number) · 毛/净 每张 · 毛/净 每成片. Unknown → "—" with a one-line reason tooltip.
- **Section B — 信息 (form)**: 分类 (select; manual only) · 状态 (segmented) · 购入日期 · 卖出日期 (only when sold) · 购入价 · 现值/卖出价 · 备注 (textarea, 500 chars, counter).
- **Section C — 拍摄归属 (manual items only)**: three radio cards:
  1. 全库摊销 — "按全库 N 张均摊"
  2. 关联器材 — select grouped `相机 / 镜头` from `snapshot.available_exif_links`; stored value is **prefixed** `camera:<name>` / `lens:<name>` (this is what `_resolve_item_shots_keepers` parses); only one allowed
  3. 估算张数 — two number inputs (shots, keepers); keepers ≤ shots validated client-side
  EXIF items instead show a locked note: "拍摄数据来自 EXIF，无需设置".
- **Footer**: danger zone. Manual → "删除器材"; EXIF → "忽略此器材". Two-step inline confirm (button turns into "确认删除 / 取消", 5s timeout); **never `window.confirm`**. EXIF copy must state the consequence per B3.
- **Autosave** for existing items (same 400ms debounce, same pill). **Create mode** ("添加器材") is the exception: explicit **添加** button (disabled until name valid), then the drawer switches to edit mode for that item.
- Report mode: identical layout, all inputs rendered as text, no footer.

### 5.8 Ignored-gear manager
Popover/dialog from `⋯`. List of ignored keys (prefix stripped, category icon), per-row **恢复**, plus **全部恢复**. Copy states that restored items return **without** price data (until B3 is resolved). Empty state: "没有被忽略的器材".

### 5.9 Tooltips
One shared tooltip element, `role="tooltip"`, shown on hover **and** focus, positioned with viewport clamping (reuse existing clamp logic), content built with DOM nodes.

### 5.10 Toasts
Bottom-centre, max one visible, 4s, `role="status"`. Used for sync results ("新增 2 · 迁移 1 · 已忽略跳过 0"), import success, export path. Errors that need action use the banner, not a toast.

---

## 6. Interaction Details

### 6.1 State shape (single store)
```
state = {
  runtime: {mode, token, apiBase, editable},
  prefs:   {lang, themePref, burstMode, costBasis, mask},        // persisted in localStorage (try/catch)
  data:    {currency, scanned_at, totals, items[], available_exif_links, ignored_exif_keys, updated_at},
  ui:      {statusFilter, catFilters:Set, sourceFilter, query, sortKey, sortAsc, drawer:{open, id, mode}, guided:null|…},
  net:     {phase:'idle'|'saving'|'error'|'offline', lastSavedAt, pending:Map<itemId, saveJob>}
}
```
`derive(state)` → filtered rows + summary + categories (port of existing `computeFilteredPortfolio`). Views subscribe and re-render.

### 6.2 Render strategy (fixes a real bug class)
The current page rebuilds everything through `innerHTML` on every change, which would destroy focus and caret while editing. New rules:
- KPIs, charts, chips: re-render fully (cheap, < 60 nodes).
- Table body: **keyed reconciliation** by item id (`Map<id, <tr>>`); patch only changed cells; **never replace a cell whose input has focus**.
- No re-render of the table while any inline input is focused except to patch *other* rows.

### 6.3 Inline editing (price cells, status)
- Cell looks like text; on hover shows a 1px dashed underline; on focus becomes an input (`inputmode="decimal"`, `aria-label` = "{器材名} 购入价"). Focus selects all.
- Parse: trim, drop thousands separators and currency symbol; empty → `null`; invalid/negative/non-finite → red border + message under the cell (`aria-describedby`), **no request sent**.
- Keys: `Enter` commit + move down same column; `Tab`/`Shift+Tab` commit + next/prev editable cell; `Esc` revert to last committed value; `↑/↓` while the caret is at the edge moves rows.
- **Save**: debounce 400ms after last change, flush immediately on blur/Enter. Optimistic: show the typed value; KPIs/charts update **only after** the server response (server is authoritative for derived metrics — held days, rounding, `<30d` guard).
- **Per-item serial queue**: at most one in-flight request per item id; later edits to the same item are coalesced into the next request; responses applied in order. On response, replace `state.data` from the returned state; if the server normalised a value (2-decimals rounding) and the cell is not focused, show the normalised value.
- Status toggle owned→sold: if `sold_date` empty, open the drawer with the sold-date field focused (the sale price is the 现值 cell, relabelled **卖出价**). sold→owned: clears sold date (server does this), immediate save.

### 6.4 Search / filters
- Search debounced 120ms over name + notes + category label; `/` focuses, `Esc` clears when focused.
- Filter/sort/search state is **not** persisted across reloads (except theme, lang, burst mode, costBasis, mask).

### 6.5 Burst mode
Segmented control "折叠连拍 / 原始快门". Switching re-reads each item's `folded` or `raw` metrics; table keeps scroll position and open drawer.

### 6.6 Destructive actions
Two-step inline confirm (§5.7). EXIF ignore copy (until B3 resolved): "忽略后该器材及其价格、备注将从账本移除；恢复时不会带回价格。" Manual delete: "删除后无法恢复。"

### 6.7 Sync & import/export
- 从 EXIF 同步 → `POST /api/ledger/sync` → toast with counts → state replaced.
- 导出 JSON: **client-side Blob** from in-memory ledger (works while disconnected). 导入 JSON: file input → validate shape client-side → `POST` (backend endpoint per architecture §4.2) → replace state.
- 导出 CSV (new, optional P2): visible table columns + all derived metrics, UTF-8 **with BOM** so Excel opens Chinese correctly; honours current filters.
- 导出离线 HTML → `POST /api/export-html` → toast with output path.

### 6.9 Disconnect / session handling (workbench)
| Condition | UX |
|---|---|
| `fetch` rejects / `/api/ping` fails twice | state `offline`; sticky banner: "本地服务已断开，修改不会保存。" Buttons: **重试连接**, **下载账本 JSON**. All inputs become `readonly` (no silent loss). Auto-retry ping every 5s; on success banner clears and state is refetched. |
| `403` (token/session) | banner: "会话已失效，请从桌面端重新打开器材工作台。" + **下载账本 JSON**. |
| `409 stale` | banner: "账本已在别处更新（例如扫描后自动同步）。" **刷新数据** (discards pending local edits after a confirm line showing how many). |
| `400` validation from server | inline message on the field; revert cell to last good value. |
| tab becomes visible and no edit pending | silent refetch of state (picks up scan-sync changes). |

### 6.10 Privacy mask
Eye button toggles `data-mask="1"` on `<html>`; `.money` elements get `filter: blur(7px)` + `user-select:none`. Persisted. **Caveat to show in the tooltip**: visual only — exported HTML and JSON still contain prices.

---

## 7. States Catalogue (each needs a design in the prototype)

1. Loaded, healthy (dark + paper).
2. Never scanned / no snapshot: KPI shows "—"; empty-state card with 3 steps ("在桌面端选择照片目录 → 扫描 → 回到此页同步").
3. Snapshot present, no priced items: KPIs "—" + hint; table rows show dashed price placeholders.
4. Mixed: some missing valuation / date → to-do strip + row hints.
5. Filter returns nothing: table empty state with "清除筛选".
6. Editing a cell (focus), invalid input, saving, saved flash.
7. Drawer: EXIF item, manual item (each allocation mode), sold item, create mode, read-only (report).
8. Disconnected banner; session-expired banner; stale banner.
9. Privacy mask on.
10. Narrow layouts (768 card list, 375 bottom sheet).

---

## 8. Accessibility Checklist (acceptance gate)
- Text contrast ≥ 4.5:1, UI components/focus ≥ 3:1, both themes (scripted check).
- Every interactive element reachable and operable by keyboard; visible focus ring everywhere.
- Charts: not colour-only (hatch + shape), tooltips on focus, ledger table is the data fallback.
- Inline inputs have programmatic labels; errors linked via `aria-describedby`; status pill is a live region.
- Drawer: focus moves in, trapped, returns to opener, `Esc` closes.
- `prefers-reduced-motion` honoured; `lang` attribute on `<html>` updates with the language toggle.
- Touch targets ≥ 40px in the card layout (<900px).

---

## 9. i18n
- Keep `I18N.zh` / `I18N.en` objects; **both must have identical key sets** (add a unit test that extracts keys from the template text and compares — no JS engine required).
- Format numbers/dates with `Intl.*` using explicit locale (`zh-CN` / `en-US`) from the language toggle, not the browser default, so output is stable across machines.
- Currency symbol comes from `ledger.currency` (default `¥`); placed before the number.
- Language toggle updates `document.documentElement.lang`.

---

## 10. JS Structure (inside the one file)
Sections in this order, each a labelled block: `RUNTIME` → `I18N` → `FORMAT` → `DOM helper h()` → `STORE` → `API` (fetch wrapper, `X-LensNote-Token`, error mapping, per-item queue, ping) → `DERIVE` → `VIEW: topbar, kpis, charts, toolbar, table, drawer, menus, banners, toast, tooltip` → `CONTROLLERS: edit, guided-fill, keyboard` → `BOOT`.
Estimated size: ~1,600–2,000 lines JS, ~500 lines CSS. Keep each view function < 80 lines.

---

## 11. Delivery Plan (gated — one at a time, verify, then next)

| Phase | Deliverable | Gate (user/QA must confirm) |
|---|---|---|
| **P0 Visual prototype** | Static HTML with fake data in `docs/superpowers/prototypes/gear-workbench/index.html`: both themes, both modes, states from §7 switchable via a debug bar. **No backend.** | **User approves the look.** This is the step that prevents another "还是不好看". |
| **P1 Report mode** | Rewrite `gear_report_template.html` with the new system, read-only, driven by the existing `build_gear_report_html` payload (+ B2 fields). Existing tests updated/green. | Screenshots at 1440/1024/768/375 × dark/light reviewed |
| **P2 Workbench mode** | Editing, drawer, banners wired to the API from the backend plan (backend phase must already be merged). A tiny in-test fake server validates the contract. | End-to-end: edit price → file on disk changes → KPIs update |
| **P3 Polish** | a11y audit, CSV, privacy mask, empty states, performance with 300+ items | Checklist §8 all ticked |

Backend order: B1–B7 decisions → backend server (separate plan) → P2. P0 and P1 can start immediately.

---

## 12. Verification Plan
- **Automated**: existing suite; update template assertions only where ids change; new tests — marker defaults valid, i18n key parity, payload escaping (`</script>` in name and notes), report-mode contains no `fetch(` to `/api/` unless runtime mode is workbench (string check on guarded block).
- **Visual**: browser screenshots (chrome-devtools / browser subagent) at 1440, 1024, 768, 375 in dark and paper; compare with prototype.
- **Behavioural (workbench)**: scripted run against a real `GearWebServer` on a temp ledger — edit price, toggle status, create/ignore/restore item, kill server mid-edit and confirm banner + readonly + JSON download.
- **Performance**: 300 items — table interaction stays < 50ms per edit commit; no layout shift when saving flash appears.

---

## 13. Out of Scope (explicitly)
Multi-currency conversion, photo thumbnails/previews, charts over time (no historical snapshots exist), cloud sync, authentication beyond the local token, any change to the main annual report template.
