"""Minimalist PySide6 Gear Workbench launcher & portfolio summary console."""

from __future__ import annotations

import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6 import QtCore, QtWidgets

from .app_paths import (
    get_aliases_path,
    get_cache_path,
    get_gear_ledger_path,
    get_gear_snapshot_path,
    get_gear_template_path,
    get_output_dir,
    get_user_aliases_path,
)
from .exif_scanner import build_snapshot_from_exif_cache
from .gear_ledger import (
    build_gear_report_html,
    evaluate_ledger_portfolio,
    load_gear_ledger,
    load_gear_snapshot,
    normalize_snapshot_aliases,
    save_gear_ledger,
    sync_snapshot_to_ledger,
)
from .gear_normalizer import GearNormalizer
from .gear_web_server import GearWebServer
from .i18n import t


def _fmt_money(cur: str, val: Optional[float], decimals: int = 0) -> str:
    if val is None:
        return "—"
    sign = "-" if val < 0 else ""
    return f"{sign}{cur}{abs(val):,.{decimals}f}"


class _WorkbenchSignals(QtCore.QObject):
    ledger_changed = QtCore.Signal()


class GearLedgerPage(QtWidgets.QWidget):
    """Lightweight launcher & summary card for the browser-based Gear Asset Workbench."""

    def __init__(
        self,
        project_root: Optional[Path] = None,
        open_browser_fn: Optional[Callable[[Path], None]] = None,
        lang: str = "zh",
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.project_root = project_root
        self.open_browser_fn = open_browser_fn
        self.lang = lang
        self._active_palette: dict[str, Any] = {}
        self._last_html: Optional[Path] = None
        self._last_hint_state: Optional[tuple[str, tuple[Any, ...]]] = None
        self._ledger: dict[str, Any] = {}
        self._snapshot: Optional[dict[str, Any]] = None
        self._kpi_cards: list[tuple[QtWidgets.QWidget, QtWidgets.QLabel, QtWidgets.QLabel, QtWidgets.QLabel]] = []
        self._kpi_cols = 4

        self._signals = _WorkbenchSignals(self)
        self._signals.ledger_changed.connect(self._on_external_ledger_changed)

        self._server = GearWebServer(
            project_root=self.project_root,
            default_lang=self.lang,
            on_ledger_changed=self._signals.ledger_changed.emit,
        )

        self._build_ui()
        self._apply_texts()
        self.refresh_from_disk()

    def _build_ui(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QtWidgets.QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        outer.addWidget(self._scroll)

        body = QtWidgets.QWidget()
        body.setStyleSheet("background: transparent;")
        self._scroll.setWidget(body)

        root = QtWidgets.QVBoxLayout(body)
        root.setContentsMargins(2, 4, 4, 8)
        root.setSpacing(14)

        # Primary Workbench Hero Card
        hero_card = QtWidgets.QFrame()
        hero_card.setObjectName("Card")
        hero_lay = QtWidgets.QVBoxLayout(hero_card)
        hero_lay.setContentsMargins(20, 18, 20, 18)
        hero_lay.setSpacing(12)

        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(10)
        self.title_lbl = QtWidgets.QLabel()
        self.title_lbl.setObjectName("HeroTitle")
        self.title_lbl.setWordWrap(True)
        top_row.addWidget(self.title_lbl, 1)
        self.srv_badge = QtWidgets.QLabel()
        self.srv_badge.setObjectName("VersionPill")
        self.srv_badge.setMinimumHeight(24)
        self.srv_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        top_row.addWidget(self.srv_badge, 0)
        hero_lay.addLayout(top_row)

        self.desc_lbl = QtWidgets.QLabel()
        self.desc_lbl.setObjectName("SubtitleLabel")
        self.desc_lbl.setWordWrap(True)
        hero_lay.addWidget(self.desc_lbl)

        self.snap_lbl = QtWidgets.QLabel()
        self.snap_lbl.setObjectName("DiagText")
        self.snap_lbl.setWordWrap(True)
        hero_lay.addWidget(self.snap_lbl)

        cta_row = QtWidgets.QHBoxLayout()
        cta_row.setSpacing(10)
        self.open_web_btn = QtWidgets.QPushButton()
        self.open_web_btn.setObjectName("PrimaryButton")
        self.open_web_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.open_web_btn.clicked.connect(self._on_open_web_workbench)

        self.stop_web_btn = QtWidgets.QPushButton()
        self.stop_web_btn.setObjectName("GhostSmallBtn")
        self.stop_web_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.stop_web_btn.clicked.connect(self._on_stop_web_workbench)

        cta_row.addWidget(self.open_web_btn)
        cta_row.addWidget(self.stop_web_btn)
        cta_row.addStretch(1)
        hero_lay.addLayout(cta_row)
        root.addWidget(hero_card)

        # 4 Lightweight Summary Tiles (4x1 -> 2x2 responsive)
        self.kpi_container = QtWidgets.QWidget()
        self.kpi_grid = QtWidgets.QGridLayout(self.kpi_container)
        self.kpi_grid.setContentsMargins(0, 0, 0, 0)
        self.kpi_grid.setSpacing(10)
        for _ in range(4):
            card = QtWidgets.QFrame()
            card.setObjectName("StatCard")
            cl = QtWidgets.QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(4)
            lbl_t = QtWidgets.QLabel()
            lbl_t.setObjectName("SubtitleLabel")
            lbl_v = QtWidgets.QLabel("—")
            lbl_v.setObjectName("StatValue")
            lbl_s = QtWidgets.QLabel()
            lbl_s.setObjectName("DiagText")
            lbl_s.setWordWrap(True)
            cl.addWidget(lbl_t)
            cl.addWidget(lbl_v)
            cl.addWidget(lbl_s)
            self._kpi_cards.append((card, lbl_t, lbl_v, lbl_s))
        self._relayout_kpis(4)
        root.addWidget(self.kpi_container)

        # Quick Offline & Sync Actions Card
        ops_card = QtWidgets.QFrame()
        ops_card.setObjectName("Card")
        ops_outer = QtWidgets.QVBoxLayout(ops_card)
        ops_outer.setContentsMargins(16, 12, 16, 12)
        ops_outer.setSpacing(8)
        ops_lay = QtWidgets.QHBoxLayout()
        ops_lay.setSpacing(10)

        self.sync_btn = QtWidgets.QPushButton()
        self.sync_btn.setObjectName("GhostSmallBtn")
        self.sync_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.sync_btn.clicked.connect(self._on_sync_clicked)

        self.gen_html_btn = QtWidgets.QPushButton()
        self.gen_html_btn.setObjectName("GhostSmallBtn")
        self.gen_html_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.gen_html_btn.clicked.connect(self._on_generate_html)

        self.open_html_btn = QtWidgets.QPushButton()
        self.open_html_btn.setObjectName("GhostSmallBtn")
        self.open_html_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.open_html_btn.clicked.connect(self._on_open_html)

        self.status_hint = QtWidgets.QLabel()
        self.status_hint.setObjectName("SubtitleLabel")
        self.status_hint.setWordWrap(True)

        ops_lay.addWidget(self.sync_btn)
        ops_lay.addWidget(self.gen_html_btn)
        ops_lay.addWidget(self.open_html_btn)
        ops_lay.addStretch(1)
        ops_outer.addLayout(ops_lay)
        ops_outer.addWidget(self.status_hint)
        root.addWidget(ops_card)
        root.addStretch(1)

    def _relayout_kpis(self, cols: int) -> None:
        while self.kpi_grid.count():
            self.kpi_grid.takeAt(0)
        self._kpi_cols = cols
        for idx, (card, _, _, _) in enumerate(self._kpi_cards):
            self.kpi_grid.addWidget(card, idx // cols, idx % cols)
        for c in range(4):
            self.kpi_grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        target_cols = 2 if self.width() < 820 else 4
        if target_cols != self._kpi_cols:
            self._relayout_kpis(target_cols)

    def apply_theme(self, palette: dict[str, Any]) -> None:
        self._active_palette = dict(palette)
        is_dark = palette.get("is_dark")
        if is_dark is True:
            self._server.default_theme = "dark"
        elif is_dark is False:
            self._server.default_theme = "light"
        else:
            self._server.default_theme = "auto"

    def set_busy(self, busy: bool) -> None:
        self.sync_btn.setEnabled(not busy)
        self.gen_html_btn.setEnabled(not busy)
        self.open_html_btn.setEnabled(not busy and bool(self._last_html and self._last_html.is_file()))

    def set_lang(self, lang: str) -> None:
        self.lang = "en" if lang == "en" else "zh"
        self._server.default_lang = self.lang
        self._apply_texts()
        self._render_summary()

    def apply_language(self, lang: str) -> None:
        self.set_lang(lang)

    def _apply_texts(self) -> None:
        self.title_lbl.setText(t(self.lang, "gui_workbench_title"))
        self.desc_lbl.setText(t(self.lang, "gui_workbench_desc"))
        self.open_web_btn.setText(t(self.lang, "gui_workbench_open"))
        self.stop_web_btn.setText(t(self.lang, "gui_workbench_stop"))
        self.sync_btn.setText(t(self.lang, "gui_ledger_sync"))
        self.gen_html_btn.setText(t(self.lang, "gui_ledger_gen_html"))
        self.open_html_btn.setText(t(self.lang, "gui_ledger_open_html"))

        self._kpi_cards[0][1].setText(t(self.lang, "gui_workbench_kpi_items"))
        self._kpi_cards[1][1].setText(t(self.lang, "gui_workbench_kpi_valued"))
        self._kpi_cards[2][1].setText(t(self.lang, "gui_workbench_kpi_dep"))
        self._kpi_cards[3][1].setText(t(self.lang, "gui_workbench_kpi_shot"))
        if self._last_hint_state is not None:
            hk, ha = self._last_hint_state
            self.status_hint.setText(t(self.lang, hk, *ha))
        self._refresh_server_badge()

    def _set_hint_key(self, key: str, *args: Any) -> None:
        self._last_hint_state = (key, args)
        self.status_hint.setText(t(self.lang, key, *args))

    def _refresh_server_badge(self) -> None:
        running = self._server.is_running
        target_obj = "StatusPillReady" if running else "VersionPill"
        if self.srv_badge.objectName() != target_obj:
            self.srv_badge.setObjectName(target_obj)
            self.srv_badge.style().unpolish(self.srv_badge)
            self.srv_badge.style().polish(self.srv_badge)
        if running and self._server.port is not None:
            self.srv_badge.setText(t(self.lang, "gui_workbench_status_on", self._server.port))
            self.stop_web_btn.setEnabled(True)
        else:
            self.srv_badge.setText(t(self.lang, "gui_workbench_status_off"))
            self.stop_web_btn.setEnabled(False)
        self.open_html_btn.setEnabled(bool(self._last_html and self._last_html.is_file()))

    def _build_normalizer(self) -> GearNormalizer:
        try:
            aliases = get_aliases_path(self.project_root)
            user_aliases = get_user_aliases_path(self.project_root)
            return GearNormalizer(
                aliases if aliases.is_file() else None,
                user_aliases if user_aliases.is_file() else None,
            )
        except Exception:
            return GearNormalizer()

    def _discover_latest_gear_html(self) -> Optional[Path]:
        try:
            out_dir = get_output_dir(self.project_root)
            if not out_dir.is_dir():
                return None
            cands = sorted(
                out_dir.glob("lens-note-gear-assets-*.html"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            return cands[0] if cands else None
        except OSError:
            return None

    def refresh_from_disk(self, normalizer: Optional[GearNormalizer] = None) -> None:
        norm = normalizer or self._build_normalizer()
        self._ledger = load_gear_ledger(get_gear_ledger_path(self.project_root))
        snap = load_gear_snapshot(get_gear_snapshot_path(self.project_root))
        if snap is None:
            cache_path = get_cache_path(self.project_root)
            if cache_path.is_file():
                snap = build_snapshot_from_exif_cache(cache_path, normalizer=norm)
        self._snapshot = normalize_snapshot_aliases(snap, norm) if (snap and norm) else snap
        if not (self._last_html and self._last_html.is_file()):
            self._last_html = self._discover_latest_gear_html()
        self._render_summary()

    def on_scan_snapshot_updated(self, snapshot: dict[str, Any], normalizer: Optional[GearNormalizer] = None) -> None:
        """Auto-sync ledger from freshly scanned snapshot through the server lock."""
        norm = normalizer or self._build_normalizer()
        try:
            synced, counts = self._server.sync_snapshot(snapshot, normalizer=norm)
        except Exception as exc:
            self._last_hint_state = None
            self.status_hint.setText(str(exc))
            QtWidgets.QMessageBox.warning(self, t(self.lang, "gui_err_title"), str(exc))
            return
        self._ledger = synced
        self._snapshot = normalize_snapshot_aliases(snapshot, norm) if norm else snapshot
        self._render_summary()
        self._set_hint_key(
            "gui_ledger_sync_done",
            counts["added"],
            counts["migrated"],
            counts["skipped_ignored"],
        )

    def _on_external_ledger_changed(self) -> None:
        self.refresh_from_disk()

    def _render_summary(self) -> None:
        self._refresh_server_badge()
        ev = evaluate_ledger_portfolio(self._ledger, self._snapshot, mode="folded")
        s = ev["summary"]
        cur = ev["currency"]

        totals = ((self._snapshot or {}).get("totals") or {}).get("folded") or {}
        shots = int(totals.get("shots", 0))
        keepers = int(totals.get("keepers", 0))
        scanned_at = str((self._snapshot or {}).get("scanned_at") or "")
        if self._snapshot:
            self.snap_lbl.setText(
                t(self.lang, "gui_workbench_snapshot_line", scanned_at or "—", f"{shots:,}", f"{keepers:,}")
            )
        else:
            self.snap_lbl.setText(t(self.lang, "gui_workbench_snapshot_none"))

        total_items = int(s["total_items"])
        missing_v = int(s["missing_valuation_count"])
        valued = max(0, total_items - missing_v)
        ret_str = f"{s['overall_retention_rate'] * 100:.1f}%" if s["overall_retention_rate"] is not None else "—"
        net_dep = _fmt_money(cur, s["paired_net_dep"] if s["paired_purchase_sum"] > 0 else None, 0)
        net_shot = _fmt_money(cur, s["net_cost_per_shot"], 2)
        gross_shot = _fmt_money(cur, s["gross_cost_per_shot"], 2)

        self._kpi_cards[0][2].setText(str(total_items))
        self._kpi_cards[0][3].setText(t(self.lang, "gui_workbench_kpi_items_sub", s["owned_count"], s["sold_count"]))

        self._kpi_cards[1][2].setText(f"{valued}/{total_items}" if total_items else "0")
        self._kpi_cards[1][3].setText(t(self.lang, "gui_workbench_kpi_valued_sub", missing_v))

        self._kpi_cards[2][2].setText(net_dep)
        self._kpi_cards[2][3].setText(t(self.lang, "gui_workbench_kpi_dep_sub", ret_str))

        self._kpi_cards[3][2].setText(net_shot)
        self._kpi_cards[3][3].setText(t(self.lang, "gui_workbench_kpi_shot_sub", gross_shot))

    def _on_open_web_workbench(self) -> None:
        try:
            url = self._server.start()
        except Exception as exc:
            self._last_hint_state = None
            self.status_hint.setText(str(exc))
            QtWidgets.QMessageBox.warning(self, t(self.lang, "gui_err_title"), str(exc))
            return
        self._refresh_server_badge()
        opened = False
        try:
            opened = bool(webbrowser.open(url))
        except Exception:
            opened = False
        if not opened:
            self._last_hint_state = None
            self.status_hint.setText(url)

    def _on_stop_web_workbench(self) -> None:
        self._server.stop()
        self._refresh_server_badge()

    def _on_sync_clicked(self) -> None:
        norm = self._build_normalizer()
        self.refresh_from_disk(norm)
        if not self._snapshot:
            self._set_hint_key("gui_workbench_snapshot_none")
            return
        self.on_scan_snapshot_updated(self._snapshot, norm)

    def _on_generate_html(self) -> None:
        norm = self._build_normalizer()
        self.refresh_from_disk(norm)
        out_dir = get_output_dir(self.project_root)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = out_dir / f"lens-note-gear-assets-{stamp}.html"
        try:
            built = build_gear_report_html(
                ledger=self._ledger,
                snapshot=self._snapshot,
                template_path=get_gear_template_path(self.project_root),
                output_path=out_path,
                default_lang=self.lang,
                mode="folded",
                normalizer=norm,
            )
        except Exception as exc:
            self._last_hint_state = None
            self.status_hint.setText(str(exc))
            QtWidgets.QMessageBox.warning(self, t(self.lang, "gui_err_title"), str(exc))
            return
        self._last_html = built
        self._refresh_server_badge()
        self._set_hint_key("gui_ledger_html_done", built.name)
        if callable(self.open_browser_fn):
            self.open_browser_fn(built)

    def _on_open_html(self) -> None:
        if self._last_html and self._last_html.is_file():
            if callable(self.open_browser_fn):
                self.open_browser_fn(self._last_html)
        else:
            self._last_html = self._discover_latest_gear_html()
            self._refresh_server_badge()

    def shutdown_server(self) -> None:
        self._server.stop()
