# lens-note

<p align="center">
  <strong>Find out which lenses actually deliver your keepers — and how much every shutter click really costs.</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="https://github.com/AlterDarkaling/lens-note/releases">Download Latest Release</a>
</p>

**lens-note** is a desktop + browser photography retrospective and gear asset tracker. Point it at your photo folders to generate an **interactive HTML shooting recap** and open a **local Gear Asset & Cost Workbench** right in your browser.

---

## Screenshots

### 1. Photography Data Recap
> Track keeper rates, annual shooting heatmaps, focal length habits, and a lens "Workhorse vs. Dust-Collector" quadrant with Darkroom / Archival Paper themes and PNG share card export.

![Photography Data Recap](docs/screenshots/shooting-recap.png)

### 2. Gear Asset & Cost Workbench
> Browser-based asset ledger: track purchase prices, current values, and resale recovery with retention leaderboards, an exploded asset-mix donut, efficiency quadrant, and a unified multi-select filter rail.

![Gear Asset & Cost Workbench](docs/screenshots/gear-workbench.png)

---

## Features

### Shooting Recap
- **Keeper Rate First**: Combines star ratings and pick flags to reveal which camera, lens, focal length, and shoot truly produce your best work.
- **Burst Folding & RAW+JPG Deduplication**: Automatically folds continuous bursts and AEB brackets into 1 logical composition (with a one-click toggle back to raw shutter counts) and deduplicates `RAW + JPG + XMP` pairs.
- **Multi-Software Rating Sync**: Reads embedded EXIF/XMP ratings, `.xmp` sidecars, and local catalogs from **Lightroom Classic** (`.lrcat`), **Capture One**, **PixCake**, **PixPretty**, and **Luminar Neo**.
- **Multi-Year & Multi-Device**: Combine multiple folders (e.g. `2025` + `2026`) across cameras, drones, gimbals (e.g. Osmo Pocket 3), action cams, and phones, with zoom-lens focal heatmaps.
- **Portable Single-File HTML**: Works offline with **Darkroom / Archival Paper** themes, **EN / 中文** toggle, and 2x **PNG share card export**.

### Gear Asset & Cost Workbench
- **Browser Inline Ledger**: Scan your library in the desktop launcher, then edit purchase prices, current/resale values, dates (`yyyymmdd` auto-formatted to `YYYY/MM/DD`), and notes directly in your browser.
- **Cost-per-Shot & Depreciation**: Calculates total invested, current value, recovered cash, net depreciation, daily burn rate, and **gross / net cost per shot** (or **per keeper**).
- **Leaderboards & Charts**: Includes **Top Retention**, **Best Value / Shot**, **Depreciation Watch**, an adaptive **Asset Mix Donut**, and an **Efficiency Quadrant**.
- **Non-EXIF Gear Support**: Manually track lights, modifiers, tripods, and filters, attributing their cost to a linked camera/lens, across the whole library, or by custom shot estimates.
- **Unified Right-Side Multi-Select Filters**: Filter by keyword, status, multi-select categories, and source — updating KPIs, leaderboards, charts, and the ledger table in sync. Includes one-click amount masking and standalone HTML snapshot export.

---

## Quick Start

### Option 1: Portable Desktop App (Recommended)

Download the archive for your OS from [**GitHub Releases**](https://github.com/AlterDarkaling/lens-note/releases) (Python and ExifTool are pre-bundled — extract and run):

1. **Windows (`windows-x64.zip`)**: Extract and double-click `lens-note\LensNote.exe`, then drag your photo folders into the window.
2. **macOS Apple Silicon (`macos-arm64.zip`)**: Extract `LensNote.app` into `/Applications`. On first launch of an unsigned build, **Right-click → Open** or run `xattr -cr /Applications/LensNote.app`.
3. **Linux (`linux-x64.tar.gz`)**: Extract and run `./lens-note/LensNote`.

> Generated HTML reports are saved to `~/Documents/lens-note` (or `output/` when running from source) and open automatically in your default browser.

### Option 2: Run from Source

1. Ensure **Python 3.9+** is installed (running from source also requires ExifTool — run `python lens_note.py --install-exiftool` to install it automatically).
2. **Zero-dependency CLI**: Drag photo folders onto `Start-LensNote.bat`, or run:
   ```bash
   python lens_note.py "D:\Photos\2025" "D:\Photos\2026"
   ```
3. **Desktop GUI from source**:
   ```bash
   pip install -r requirements-build.txt
   python lens_note.py --gui
   ```

---

## CLI & Development

<details>
<summary>Expand CLI flags, packaging, and test commands</summary>

```bash
# Auto-download and install ExifTool
python lens_note.py --install-exiftool

# Multi-year combined recap
python lens_note.py "D:\Photos\2025" "D:\Photos\2026"

# Skip photo software DBs (embedded & .xmp ratings only)
python lens_note.py "D:\Photos\2026" --no-db

# Force full EXIF rescan
python lens_note.py "D:\Photos\2026" --no-cache

# Launch the Gear Workbench browser server directly
python lens_note.py --gear-web

# Interactive CLI menu
python lens_note.py --cli

# Build portable desktop archive locally
pip install -r requirements-build.txt
python scripts/build_release.py --version v1.2.0

# Run automated tests
python -m unittest discover -s tests -v
```

</details>

---

## License

[MIT License](LICENSE)
