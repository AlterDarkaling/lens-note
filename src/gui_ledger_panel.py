"""PySide6 Gear Asset Ledger panel and item editor dialogs."""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6 import QtCore, QtWidgets

from .app_paths import (
    get_aliases_path,
    get_cache_path,
    get_config_path,
    get_gear_ledger_path,
    get_gear_snapshot_path,
    get_gear_template_path,
    get_output_dir,
    get_user_aliases_path,
)
from .exif_scanner import build_snapshot_from_exif_cache
from .gear_ledger import (
    GEAR_CATEGORIES,
    build_gear_report_html,
    evaluate_ledger_portfolio,
    ignore_exif_item,
    load_gear_ledger,
    load_gear_snapshot,
    normalize_snapshot_aliases,
    restore_ignored_exif_keys,
    save_gear_ledger,
    sync_snapshot_to_ledger,
    upsert_manual_item,
)
from .gear_normalizer import GearNormalizer
from .i18n import t


def _valid_optional_iso_date(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _parse_optional_price(text: str) -> Optional[float]:
    s = (text or "").strip().replace(",", "")
    if not s:
        return None
    try:
        v = float(s)
        if not math.isfinite(v) or v < 0.0:
            return None
        return round(v, 2)
    except (ValueError, OverflowError):
        return None


def _parse_optional_nonneg_int(text: str) -> Optional[int]:
    s = (text or "").strip().replace(",", "")
    if not s:
        return 0
    try:
        f = float(s)
        if not math.isfinite(f) or f < 0.0 or not float(int(f)) == f:
            return None
        return int(f)
    except (ValueError, OverflowError):
        return None


def _fmt_money(cur: str, val: Optional[float], decimals: int = 0) -> str:
    if val is None:
        return "—"
    sign = "-" if val < 0 else ""
    return f"{sign}{cur}{abs(val):,.{decimals}f}"


class EditGearAssetDialog(QtWidgets.QDialog):
    """Modal dialog for creating or editing a gear asset entry."""

    def __init__(
        self,
        item: Optional[dict[str, Any]] = None,
        exif_choices: Optional[list[tuple[str, str]]] = None,
        lang: str = "zh",
        palette: Optional[dict[str, Any]] = None,
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.lang = lang
        self._base_item = dict(item or {})
        self._is_manual = (self._base_item.get("source") or "manual") == "manual"
        self._exif_choices = list(exif_choices or [])

        title_key = "dlg_asset_title_edit" if item else "dlg_asset_title_new"
        self.setWindowTitle(t(self.lang, title_key))
        self.setMinimumWidth(460)
        if palette:
            self.setStyleSheet(
                f"QDialog {{ background-color: {palette['bg']}; color: {palette['text']}; }}"
                f"QLabel {{ color: {palette['text_soft']}; }}"
            )

        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(10)

        self.name_edit = QtWidgets.QLineEdit(str(self._base_item.get("name") or ""), self)
        self.name_edit.setReadOnly(not self._is_manual)
        form.addRow(t(self.lang, "dlg_asset_name"), self.name_edit)

        self.cat_combo = QtWidgets.QComboBox(self)
        for c in GEAR_CATEGORIES:
            self.cat_combo.addItem(t(self.lang, f"gui_ledger_cat_{c}"), c)
        cur_cat = str(self._base_item.get("category") or "lighting")
        cat_idx = max(0, self.cat_combo.findData(cur_cat))
        self.cat_combo.setCurrentIndex(cat_idx)
        form.addRow(t(self.lang, "dlg_asset_cat"), self.cat_combo)

        self.status_combo = QtWidgets.QComboBox(self)
        self.status_combo.addItem(t(self.lang, "gui_ledger_status_owned"), "owned")
        self.status_combo.addItem(t(self.lang, "gui_ledger_status_sold"), "sold")
        cur_st = str(self._base_item.get("status") or "owned")
        self.status_combo.setCurrentIndex(1 if cur_st == "sold" else 0)
        self.status_combo.currentIndexChanged.connect(self._sync_visibility)
        form.addRow(t(self.lang, "dlg_asset_status"), self.status_combo)

        buy_val = self._base_item.get("purchase_price")
        self.buy_edit = QtWidgets.QLineEdit("" if buy_val is None else str(buy_val), self)
        self.buy_edit.setPlaceholderText("0")
        form.addRow(t(self.lang, "dlg_asset_buy_price"), self.buy_edit)

        cur_val = self._base_item.get("current_value")
        self.val_edit = QtWidgets.QLineEdit("" if cur_val is None else str(cur_val), self)
        self.val_edit.setPlaceholderText("—")
        form.addRow(t(self.lang, "dlg_asset_cur_price"), self.val_edit)

        self.buy_date_edit = QtWidgets.QLineEdit(str(self._base_item.get("purchase_date") or ""), self)
        self.buy_date_edit.setPlaceholderText("2025-05-01")
        form.addRow(t(self.lang, "dlg_asset_buy_date"), self.buy_date_edit)

        self.sold_date_edit = QtWidgets.QLineEdit(str(self._base_item.get("sold_date") or ""), self)
        self.sold_date_edit.setPlaceholderText("2026-06-01")
        form.addRow(t(self.lang, "dlg_asset_sold_date"), self.sold_date_edit)

        if self._is_manual:
            self.alloc_combo = QtWidgets.QComboBox(self)
            self.alloc_combo.setObjectName("allocCombo")
            self.alloc_combo.addItem(t(self.lang, "dlg_asset_alloc_global"), "global")
            self.alloc_combo.addItem(t(self.lang, "dlg_asset_alloc_linked"), "linked_exif")
            self.alloc_combo.addItem(t(self.lang, "dlg_asset_alloc_custom"), "custom_shots")
            cur_alloc = str(self._base_item.get("allocation_mode") or "global")
            a_idx = max(0, self.alloc_combo.findData(cur_alloc))
            self.alloc_combo.setCurrentIndex(a_idx)
            self.alloc_combo.currentIndexChanged.connect(self._sync_visibility)

            self.linked_combo = QtWidgets.QComboBox(self)
            self.linked_combo.setObjectName("linkedCombo")
            for key, label in self._exif_choices:
                self.linked_combo.addItem(label, key)
            linked_keys = self._base_item.get("linked_exif_keys") or []
            if linked_keys:
                l_idx = self.linked_combo.findData(linked_keys[0])
                if l_idx >= 0:
                    self.linked_combo.setCurrentIndex(l_idx)

            self.custom_shots_edit = QtWidgets.QLineEdit(str(self._base_item.get("custom_shots") or ""), self)
            self.custom_shots_edit.setObjectName("customShotsEdit")
            self.custom_shots_edit.setPlaceholderText("0")
            self.custom_keepers_edit = QtWidgets.QLineEdit(str(self._base_item.get("custom_keepers") or ""), self)
            self.custom_keepers_edit.setObjectName("customKeepersEdit")
            self.custom_keepers_edit.setPlaceholderText("0")

            self.alloc_label = QtWidgets.QLabel(t(self.lang, "dlg_asset_alloc"), self)
            self.linked_label = QtWidgets.QLabel(t(self.lang, "dlg_asset_linked_target"), self)
            self.cshots_label = QtWidgets.QLabel(t(self.lang, "dlg_asset_custom_shots"), self)
            self.ckeepers_label = QtWidgets.QLabel(t(self.lang, "dlg_asset_custom_keepers"), self)
            form.addRow(self.alloc_label, self.alloc_combo)
            form.addRow(self.linked_label, self.linked_combo)
            form.addRow(self.cshots_label, self.custom_shots_edit)
            form.addRow(self.ckeepers_label, self.custom_keepers_edit)

        self.notes_edit = QtWidgets.QLineEdit(str(self._base_item.get("notes") or ""), self)
        form.addRow(t(self.lang, "dlg_asset_notes"), self.notes_edit)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QtWidgets.QPushButton(t(self.lang, "dlg_asset_cancel"), self)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QtWidgets.QPushButton(t(self.lang, "dlg_asset_save"), self)
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save_clicked)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        form.addRow(btns)

        self._sync_visibility()

    def _sync_visibility(self) -> None:
        is_sold = self.status_combo.currentData() == "sold"
        self.sold_date_edit.setEnabled(is_sold)
        if not self._is_manual:
            return
        alloc = self.alloc_combo.currentData()
        show_link = alloc == "linked_exif"
        show_custom = alloc == "custom_shots"
        self.linked_label.setVisible(show_link)
        self.linked_combo.setVisible(show_link)
        self.cshots_label.setVisible(show_custom)
        self.custom_shots_edit.setVisible(show_custom)
        self.ckeepers_label.setVisible(show_custom)
        self.custom_keepers_edit.setVisible(show_custom)

    def _on_save_clicked(self) -> None:
        for raw_txt in (self.buy_edit.text().strip(), self.val_edit.text().strip()):
            if raw_txt and _parse_optional_price(raw_txt) is None:
                QtWidgets.QMessageBox.warning(
                    self,
                    t(self.lang, "gui_err_title"),
                    t(self.lang, "dlg_asset_invalid_num", raw_txt),
                )
                return
        if self._is_manual:
            for raw_int in (self.custom_shots_edit.text().strip(), self.custom_keepers_edit.text().strip()):
                if raw_int and _parse_optional_nonneg_int(raw_int) is None:
                    QtWidgets.QMessageBox.warning(
                        self,
                        t(self.lang, "gui_err_title"),
                        t(self.lang, "dlg_asset_invalid_num", raw_int),
                    )
                    return
        buy_s = self.buy_date_edit.text().strip()
        if not _valid_optional_iso_date(buy_s):
            QtWidgets.QMessageBox.warning(self, t(self.lang, "gui_err_title"), t(self.lang, "dlg_asset_invalid_date", buy_s))
            return
        sold_s = self.sold_date_edit.text().strip()
        if self.status_combo.currentData() == "sold" and not _valid_optional_iso_date(sold_s):
            QtWidgets.QMessageBox.warning(self, t(self.lang, "gui_err_title"), t(self.lang, "dlg_asset_invalid_date", sold_s))
            return
        self.accept()

    def result_data(self) -> dict[str, Any]:
        status = str(self.status_combo.currentData() or "owned")
        alloc = str(self.alloc_combo.currentData() or "global") if self._is_manual else "exif"
        linked: list[str] = []
        if self._is_manual and alloc == "linked_exif":
            if self.linked_combo.currentData():
                linked = [str(self.linked_combo.currentData())]
            elif not self._exif_choices:
                linked = list(self._base_item.get("linked_exif_keys") or [])[:1]
        c_shots = (_parse_optional_nonneg_int(self.custom_shots_edit.text()) or 0) if self._is_manual else 0
        c_keepers = (_parse_optional_nonneg_int(self.custom_keepers_edit.text()) or 0) if self._is_manual else 0

        item_id = str(self._base_item.get("id") or "").strip()
        if not item_id and self._is_manual:
            item_id = f"manual:{uuid.uuid4().hex[:8]}"

        return {
            "id": item_id,
            "name": self.name_edit.text().strip() or str(self._base_item.get("name") or "Unnamed Gear"),
            "source": str(self._base_item.get("source") or "manual"),
            "exif_key": str(self._base_item.get("exif_key") or ""),
            "category": str(self.cat_combo.currentData() or "lighting"),
            "status": status,
            "purchase_price": _parse_optional_price(self.buy_edit.text()),
            "current_value": _parse_optional_price(self.val_edit.text()),
            "purchase_date": self.buy_date_edit.text().strip(),
            "sold_date": self.sold_date_edit.text().strip() if status == "sold" else "",
            "allocation_mode": alloc,
            "linked_exif_keys": linked,
            "custom_shots": c_shots,
            "custom_keepers": c_keepers,
            "notes": self.notes_edit.text().strip(),
            "gear_type": str(self._base_item.get("gear_type") or ""),
        }


class GearLedgerPage(QtWidgets.QWidget):
    """Desktop Qt page for managing gear valuations, non-EXIF gear, and exporting HTML report."""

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
        self.lang = lang if lang in ("zh", "en") else "zh"
        self.mode = "folded"
        self.status_filter = "all"
        self.category_filter = "all"
        self._active_palette: dict[str, Any] = {}
        self.ledger: dict[str, Any] = load_gear_ledger(get_gear_ledger_path(self.project_root))
        self.snapshot: Optional[dict[str, Any]] = None
        self._evaluated_items: list[dict[str, Any]] = []

        self._build_ui()
        self.refresh_from_disk()
        self.apply_language(self.lang)

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        self.notice_frame = QtWidgets.QFrame(self)
        self.notice_frame.setObjectName("DiagBanner")
        self.notice_frame.setProperty("warn", True)
        nf_lay = QtWidgets.QHBoxLayout(self.notice_frame)
        nf_lay.setContentsMargins(11, 8, 11, 8)
        self.notice_label = QtWidgets.QLabel(self.notice_frame)
        self.notice_label.setObjectName("DiagText")
        self.notice_label.setProperty("warn", True)
        self.notice_label.setWordWrap(True)
        nf_lay.addWidget(self.notice_label)
        self.notice_frame.setVisible(False)
        root.addWidget(self.notice_frame)

        # 4 Summary Stat Cards
        kpi_row = QtWidgets.QHBoxLayout()
        kpi_row.setSpacing(8)
        self._kpis: list[tuple[QtWidgets.QLabel, QtWidgets.QLabel, QtWidgets.QLabel]] = []
        for idx in range(4):
            sc = QtWidgets.QFrame(self)
            sc.setObjectName("StatCard")
            v = QtWidgets.QVBoxLayout(sc)
            v.setContentsMargins(12, 9, 12, 9)
            v.setSpacing(2)
            cap = QtWidgets.QLabel(sc)
            cap.setObjectName("StatCaption")
            val = QtWidgets.QLabel("—", sc)
            val.setObjectName("StatValueAccent" if idx == 2 else "StatValue")
            sub = QtWidgets.QLabel("", sc)
            sub.setObjectName("StatCaption")
            v.addWidget(cap)
            v.addWidget(val)
            v.addWidget(sub)
            kpi_row.addWidget(sc, 1)
            self._kpis.append((cap, val, sub))
        root.addLayout(kpi_row)

        # Toolbar & Filters Card
        ctrl_card = QtWidgets.QFrame(self)
        ctrl_card.setObjectName("Card")
        c_lay = QtWidgets.QVBoxLayout(ctrl_card)
        c_lay.setContentsMargins(13, 10, 13, 10)
        c_lay.setSpacing(8)

        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(8)
        self.sync_btn = QtWidgets.QPushButton(self)
        self.sync_btn.setObjectName("GhostSmallBtn")
        self.sync_btn.clicked.connect(lambda: self.sync_from_snapshot())
        self.add_btn = QtWidgets.QPushButton(self)
        self.add_btn.setObjectName("GhostSmallBtn")
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.restore_btn = QtWidgets.QPushButton(self)
        self.restore_btn.setObjectName("GhostSmallBtn")
        self.restore_btn.clicked.connect(self._on_restore_ignored)
        self.currency_btn = QtWidgets.QPushButton(self)
        self.currency_btn.setObjectName("GhostSmallBtn")
        self.currency_btn.clicked.connect(self._on_change_currency)
        self.export_btn = QtWidgets.QPushButton(self)
        self.export_btn.setObjectName("PrimaryButton")
        self.export_btn.clicked.connect(lambda: self.export_gear_html(open_after=True))
        self.open_btn = QtWidgets.QPushButton(self)
        self.open_btn.clicked.connect(self._on_open_existing_html)
        for b in (self.sync_btn, self.add_btn, self.restore_btn, self.currency_btn):
            row1.addWidget(b)
        row1.addStretch(1)
        row1.addWidget(self.open_btn)
        row1.addWidget(self.export_btn)
        c_lay.addLayout(row1)

        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(10)
        self.cat_lbl = QtWidgets.QLabel(self)
        self.cat_lbl.setObjectName("SectionLabel")
        self.cat_combo = QtWidgets.QComboBox(self)
        self.cat_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.status_lbl = QtWidgets.QLabel(self)
        self.status_lbl.setObjectName("SectionLabel")
        self.status_combo = QtWidgets.QComboBox(self)
        self.status_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.mode_btn = QtWidgets.QPushButton(self)
        self.mode_btn.setObjectName("GhostSmallBtn")
        self.mode_btn.clicked.connect(self._toggle_mode)
        self.feedback_lbl = QtWidgets.QLabel("", self)
        self.feedback_lbl.setObjectName("MutedLabel")
        row2.addWidget(self.cat_lbl)
        row2.addWidget(self.cat_combo)
        row2.addWidget(self.status_lbl)
        row2.addWidget(self.status_combo)
        row2.addWidget(self.mode_btn)
        row2.addStretch(1)
        row2.addWidget(self.feedback_lbl)
        c_lay.addLayout(row2)
        root.addWidget(ctrl_card)

        # Ledger Table
        table_card = QtWidgets.QFrame(self)
        table_card.setObjectName("Card")
        t_lay = QtWidgets.QVBoxLayout(table_card)
        t_lay.setContentsMargins(12, 10, 12, 10)
        self.table = QtWidgets.QTableWidget(0, 10, self)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        self.table.cellDoubleClicked.connect(lambda row, _col: self._edit_row(row))
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col_i in range(1, 10):
            hdr.setSectionResizeMode(col_i, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        t_lay.addWidget(self.table, 1)
        root.addWidget(table_card, 1)

    def _load_normalizer(self) -> GearNormalizer:
        return GearNormalizer(
            get_aliases_path(self.project_root),
            get_user_aliases_path(self.project_root),
        )

    def _resolve_snapshot(self, normalizer: Optional[GearNormalizer] = None) -> Optional[dict[str, Any]]:
        norm = normalizer or self._load_normalizer()
        snap_path = get_gear_snapshot_path(self.project_root)
        snap = load_gear_snapshot(snap_path)
        if snap is not None:
            return normalize_snapshot_aliases(snap, norm)
        cfg_roots: list[Path] = []
        cfg_excludes: list[str] = []
        cfg_path = get_config_path(self.project_root)
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    cfg_roots = [Path(str(r)) for r in (cfg.get("PhotoRoots") or []) if str(r).strip()]
                    cfg_excludes = [str(x) for x in (cfg.get("ExcludeFolders") or []) if str(x).strip()]
            except Exception:
                pass
        raw_fb = build_snapshot_from_exif_cache(
            get_cache_path(self.project_root),
            norm,
            photo_roots=cfg_roots or None,
            exclude_folders=cfg_excludes or None,
        )
        return normalize_snapshot_aliases(raw_fb, norm)

    def refresh_from_disk(self, normalizer: Optional[GearNormalizer] = None) -> None:
        norm = normalizer or self._load_normalizer()
        self.ledger = load_gear_ledger(get_gear_ledger_path(self.project_root))
        self.snapshot = self._resolve_snapshot(norm)
        if not self.ledger["items"] and self.snapshot is not None:
            self.ledger, counts = sync_snapshot_to_ledger(self.ledger, self.snapshot, normalizer=norm)
            if counts["added"] or counts["migrated"]:
                save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
        self._render_view()

    def on_scan_snapshot_updated(self, snapshot: dict[str, Any], normalizer: GearNormalizer) -> None:
        self.snapshot = normalize_snapshot_aliases(snapshot, normalizer)
        self.ledger = load_gear_ledger(get_gear_ledger_path(self.project_root))
        self.ledger, _ = sync_snapshot_to_ledger(self.ledger, self.snapshot, normalizer=normalizer)
        save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
        self._render_view()

    def sync_from_snapshot(self) -> dict[str, int]:
        norm = self._load_normalizer()
        self.snapshot = self._resolve_snapshot(norm)
        self.ledger, counts = sync_snapshot_to_ledger(self.ledger, self.snapshot, normalizer=norm)
        save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
        self._render_view()
        self.feedback_lbl.setText(
            t(self.lang, "gui_ledger_sync_done", counts["added"], counts["migrated"], counts["skipped_ignored"])
        )
        return counts

    def add_manual_item(self, item_data: dict[str, Any]) -> None:
        payload = {**item_data, "source": "manual"}
        self.ledger = upsert_manual_item(self.ledger, payload)
        save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
        self._render_view()

    def _exif_choices(self) -> list[tuple[str, str]]:
        choices: list[tuple[str, str]] = []
        if not self.snapshot:
            return choices
        for cname in sorted((self.snapshot.get("cameras") or {}).keys()):
            choices.append((f"camera:{cname}", cname))
        for lname in sorted((self.snapshot.get("lenses") or {}).keys()):
            choices.append((f"lens:{lname}", lname))
        return choices

    def _on_add_clicked(self) -> None:
        dlg = EditGearAssetDialog(
            item=None,
            exif_choices=self._exif_choices(),
            lang=self.lang,
            palette=self._active_palette or None,
            parent=self,
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.add_manual_item(dlg.result_data())

    def _edit_row(self, row: int) -> None:
        if row < 0 or row >= len(self._evaluated_items):
            return
        item = self._evaluated_items[row]
        dlg = EditGearAssetDialog(
            item=item,
            exif_choices=self._exif_choices(),
            lang=self.lang,
            palette=self._active_palette or None,
            parent=self,
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.ledger = upsert_manual_item(self.ledger, dlg.result_data())
            save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
            self._render_view()

    def _delete_row(self, row: int) -> None:
        if row < 0 or row >= len(self._evaluated_items):
            return
        item = self._evaluated_items[row]
        self.ledger = ignore_exif_item(self.ledger, item["id"])
        save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
        self._render_view()

    def _on_restore_ignored(self) -> None:
        ignored = self.ledger.get("ignored_exif_keys") or []
        if not ignored:
            QtWidgets.QMessageBox.information(self, t(self.lang, "gui_err_title"), t(self.lang, "gui_ledger_no_ignored"))
            return
        ans = QtWidgets.QMessageBox.question(
            self,
            t(self.lang, "gui_err_title"),
            t(self.lang, "gui_ledger_restore_confirm", len(ignored)),
        )
        if ans == QtWidgets.QMessageBox.StandardButton.Yes:
            self.ledger = restore_ignored_exif_keys(self.ledger)
            save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
            self.sync_from_snapshot()

    def _on_change_currency(self) -> None:
        cur = str(self.ledger.get("currency") or "¥")
        text, ok = QtWidgets.QInputDialog.getText(
            self,
            t(self.lang, "gui_err_title"),
            t(self.lang, "gui_ledger_currency_prompt"),
            QtWidgets.QLineEdit.EchoMode.Normal,
            cur,
        )
        if ok and text.strip():
            self.ledger["currency"] = text.strip()[:6]
            save_gear_ledger(get_gear_ledger_path(self.project_root), self.ledger)
            self._render_view()

    def _toggle_mode(self) -> None:
        self.mode = "raw" if self.mode == "folded" else "folded"
        self.apply_language(self.lang)
        self._render_view()

    def _on_filter_changed(self) -> None:
        cat_d = self.cat_combo.currentData()
        st_d = self.status_combo.currentData()
        if cat_d is not None:
            self.category_filter = str(cat_d)
        if st_d is not None:
            self.status_filter = str(st_d)
        self._render_view()

    def _default_output_html(self) -> Path:
        return get_output_dir(self.project_root) / "lens-note-gear-ledger.html"

    def export_gear_html(self, open_after: bool = True) -> Path:
        out_path = self._default_output_html()
        tpl_path = get_gear_template_path(self.project_root)
        built = build_gear_report_html(
            ledger=self.ledger,
            snapshot=self.snapshot,
            template_path=tpl_path,
            output_path=out_path,
            default_lang=self.lang,
            mode=self.mode,
        )
        self.feedback_lbl.setText(t(self.lang, "gui_ledger_html_done", built.name))
        self.open_btn.setEnabled(built.is_file())
        if open_after and self.open_browser_fn is not None:
            self.open_browser_fn(built)
        return built

    def _on_open_existing_html(self) -> None:
        out = self._default_output_html()
        if out.is_file() and self.open_browser_fn is not None:
            self.open_browser_fn(out)

    def apply_theme(self, pal: dict[str, Any]) -> None:
        self._active_palette = dict(pal)
        self.table.setStyleSheet(
            f"QTableWidget {{ background-color: {pal['card']}; color: {pal['text']}; border: 1px solid {pal['card_border']}; border-radius: 8px; gridline-color: {pal['card_border']}; }}"
            f"QHeaderView::section {{ background-color: {pal['surface_alt']}; color: {pal['text_soft']}; border: none; border-bottom: 1px solid {pal['card_border']}; padding: 6px 8px; font-weight: 600; }}"
        )

    def apply_language(self, lang: str) -> None:
        self.lang = lang if lang in ("zh", "en") else "zh"
        self.sync_btn.setText(t(self.lang, "gui_ledger_sync"))
        self.add_btn.setText(t(self.lang, "gui_ledger_add"))
        self.export_btn.setText(t(self.lang, "gui_ledger_gen_html"))
        self.open_btn.setText(t(self.lang, "gui_ledger_open_html"))
        self.cat_lbl.setText(t(self.lang, "gui_ledger_filter_cat"))
        self.status_lbl.setText(t(self.lang, "gui_ledger_filter_status"))
        self.mode_btn.setText(
            t(self.lang, "gui_ledger_mode_folded" if self.mode == "folded" else "gui_ledger_mode_raw")
        )

        self.cat_combo.blockSignals(True)
        self.cat_combo.clear()
        self.cat_combo.addItem(t(self.lang, "gui_ledger_cat_all"), "all")
        for c in GEAR_CATEGORIES:
            self.cat_combo.addItem(t(self.lang, f"gui_ledger_cat_{c}"), c)
        c_idx = max(0, self.cat_combo.findData(self.category_filter))
        self.cat_combo.setCurrentIndex(c_idx)
        self.cat_combo.blockSignals(False)

        self.status_combo.blockSignals(True)
        self.status_combo.clear()
        self.status_combo.addItem(t(self.lang, "gui_ledger_status_all"), "all")
        self.status_combo.addItem(t(self.lang, "gui_ledger_status_owned"), "owned")
        self.status_combo.addItem(t(self.lang, "gui_ledger_status_sold"), "sold")
        s_idx = max(0, self.status_combo.findData(self.status_filter))
        self.status_combo.setCurrentIndex(s_idx)
        self.status_combo.blockSignals(False)

        self.table.setHorizontalHeaderLabels([
            t(self.lang, "gui_ledger_col_name"),
            t(self.lang, "gui_ledger_col_cat"),
            t(self.lang, "gui_ledger_col_status"),
            t(self.lang, "gui_ledger_col_buy"),
            t(self.lang, "gui_ledger_col_val"),
            t(self.lang, "gui_ledger_col_dep"),
            t(self.lang, "gui_ledger_col_hold"),
            t(self.lang, "gui_ledger_col_shots"),
            t(self.lang, "gui_ledger_col_unit"),
            t(self.lang, "gui_ledger_col_act"),
        ])
        self._render_view()

    def _render_view(self) -> None:
        if self.snapshot is None:
            self.notice_label.setText(t(self.lang, "gui_ledger_banner_empty"))
            self.notice_frame.setVisible(True)
        elif self.snapshot.get("source_mode") == "cache_fallback":
            self.notice_label.setText(t(self.lang, "gui_ledger_banner_cache"))
            self.notice_frame.setVisible(True)
        else:
            self.notice_frame.setVisible(False)

        cur = str(self.ledger.get("currency") or "¥")
        ignored_cnt = len(self.ledger.get("ignored_exif_keys") or [])
        self.restore_btn.setText(t(self.lang, "gui_ledger_restore", ignored_cnt))
        self.currency_btn.setText(t(self.lang, "gui_ledger_currency", cur))
        self.open_btn.setEnabled(self._default_output_html().is_file())

        ev = evaluate_ledger_portfolio(
            self.ledger,
            self.snapshot,
            mode=self.mode,
            status_filter=self.status_filter,
            category_filter=self.category_filter,
        )
        s = ev["summary"]
        self._evaluated_items = ev["items"]

        ret_str = f"{s['overall_retention_rate'] * 100:.1f}%" if s["overall_retention_rate"] is not None else "—"
        self._kpis[0][0].setText(t(self.lang, "gui_ledger_kpi_invested"))
        self._kpis[0][1].setText(_fmt_money(cur, s["total_purchase_sum"], 0))
        self._kpis[0][2].setText(t(self.lang, "gui_ledger_kpi_invested_sub", s["owned_count"], s["sold_count"]))

        self._kpis[1][0].setText(t(self.lang, "gui_ledger_kpi_current"))
        self._kpis[1][1].setText(_fmt_money(cur, s["owned_current_sum"] + s["sold_recovered_sum"], 0))
        self._kpis[1][2].setText(
            t(
                self.lang,
                "gui_ledger_kpi_current_sub",
                _fmt_money(cur, s["owned_current_sum"], 0),
                _fmt_money(cur, s["sold_recovered_sum"], 0),
            )
        )

        self._kpis[2][0].setText(t(self.lang, "gui_ledger_kpi_dep"))
        has_paired = s["paired_purchase_sum"] > 0 or s["paired_net_dep"] != 0
        self._kpis[2][1].setText(_fmt_money(cur, s["paired_net_dep"], 0) if has_paired else "—")
        self._kpis[2][2].setText(t(self.lang, "gui_ledger_kpi_ret", ret_str, s["missing_valuation_count"]))

        self._kpis[3][0].setText(t(self.lang, "gui_ledger_kpi_cost"))
        self._kpis[3][1].setText(_fmt_money(cur, s["net_cost_per_shot"], 2))
        self._kpis[3][2].setText(
            t(
                self.lang,
                "gui_ledger_kpi_cost_sub",
                _fmt_money(cur, s["gross_cost_per_shot"], 2),
                _fmt_money(cur, s["net_cost_per_keeper"], 2),
                s["library_shots"],
            )
        )

        self.table.setRowCount(len(self._evaluated_items))
        for r_idx, it in enumerate(self._evaluated_items):
            self.table.setItem(r_idx, 0, QtWidgets.QTableWidgetItem(it["name"]))
            self.table.setItem(r_idx, 1, QtWidgets.QTableWidgetItem(t(self.lang, f"gui_ledger_cat_{it['category']}")))
            st_lbl = t(self.lang, "gui_ledger_status_sold" if it["status"] == "sold" else "gui_ledger_status_owned")
            self.table.setItem(r_idx, 2, QtWidgets.QTableWidgetItem(st_lbl))
            self.table.setItem(r_idx, 3, QtWidgets.QTableWidgetItem(_fmt_money(cur, it["purchase_price"], 0)))
            self.table.setItem(r_idx, 4, QtWidgets.QTableWidgetItem(_fmt_money(cur, it["current_value"], 0)))

            ret_cell = f"{it['retention_rate'] * 100:.0f}%" if it["retention_rate"] is not None else "—"
            dep_cell = f"{_fmt_money(cur, it['net_depreciation'], 0)} ({ret_cell})" if it["net_depreciation"] is not None else "—"
            self.table.setItem(r_idx, 5, QtWidgets.QTableWidgetItem(dep_cell))

            hold_cell = (
                f"{it['held_days']}d · {_fmt_money(cur, it['daily_cost'], 1)}/d"
                if it["held_days"] is not None and it["daily_cost"] is not None
                else (f"{it['held_days']}d" if it["held_days"] is not None else "—")
            )
            self.table.setItem(r_idx, 6, QtWidgets.QTableWidgetItem(hold_cell))

            shots_cell = f"{it['shots']} / {it['keepers']}" if it["shots"] > 0 else "0 / 0"
            self.table.setItem(r_idx, 7, QtWidgets.QTableWidgetItem(shots_cell))

            unit_cell = f"{_fmt_money(cur, it['net_cost_per_shot'], 2)} / {_fmt_money(cur, it['gross_cost_per_shot'], 2)}"
            self.table.setItem(r_idx, 8, QtWidgets.QTableWidgetItem(unit_cell))

            act_w = QtWidgets.QWidget(self.table)
            act_l = QtWidgets.QHBoxLayout(act_w)
            act_l.setContentsMargins(2, 2, 2, 2)
            act_l.setSpacing(4)
            ed_b = QtWidgets.QPushButton(t(self.lang, "gui_ledger_edit"), act_w)
            ed_b.setObjectName("GhostSmallBtn")
            ed_b.clicked.connect(lambda _chk=False, r=r_idx: self._edit_row(r))
            dl_b = QtWidgets.QPushButton(t(self.lang, "gui_ledger_del"), act_w)
            dl_b.setObjectName("TextClearBtn")
            dl_b.clicked.connect(lambda _chk=False, r=r_idx: self._delete_row(r))
            act_l.addWidget(ed_b)
            act_l.addWidget(dl_b)
            self.table.setCellWidget(r_idx, 9, act_w)
            self.table.setRowHeight(r_idx, 36)
