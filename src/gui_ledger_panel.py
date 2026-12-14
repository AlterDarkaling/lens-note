"""PySide6 Gear Asset Ledger panel and item editor dialogs."""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6 import QtCore, QtGui, QtWidgets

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


class _FlowLayout(QtWidgets.QLayout):
    """Responsive wrapping flow layout so buttons and filters adapt across window widths and DPI scales."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None, h_spacing: int = 8, v_spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QtWidgets.QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing

    def __del__(self) -> None:
        while self._items:
            self.takeAt(0)

    def addItem(self, item: QtWidgets.QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QtWidgets.QLayoutItem]:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> Optional[QtWidgets.QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> QtCore.Qt.Orientation:
        return QtCore.Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QtCore.QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QtCore.QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QtCore.QSize:
        return self.minimumSize()

    def minimumSize(self) -> QtCore.QSize:
        size = QtCore.QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QtCore.QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0

        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width()
            if line_h > 0 and next_x > eff.right() + 1:
                x = eff.x()
                y += line_h + self._v_space
                next_x = x + hint.width()
                line_h = 0
            if not test_only:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))
            x = next_x + self._h_space
            line_h = max(line_h, hint.height())
        return (y + line_h - rect.y()) + m.bottom()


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
        self._kpi_cols: int = 4
        self.ledger: dict[str, Any] = load_gear_ledger(get_gear_ledger_path(self.project_root))
        self.snapshot: Optional[dict[str, Any]] = None
        self._evaluated_items: list[dict[str, Any]] = []

        self._build_ui()
        self.refresh_from_disk()
        self.apply_language(self.lang)

    def _build_ui(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.page_scroll = QtWidgets.QScrollArea(self)
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.page_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.page_scroll, 1)

        body = QtWidgets.QWidget(self.page_scroll)
        root = QtWidgets.QVBoxLayout(body)
        root.setContentsMargins(0, 0, 2, 0)
        root.setSpacing(10)
        self.page_scroll.setWidget(body)

        self.notice_frame = QtWidgets.QFrame(body)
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

        # 4 Responsive Summary Stat Cards (4x1 on wide viewports, 2x2 on compact)
        self._kpi_container = QtWidgets.QWidget(body)
        self._kpi_grid = QtWidgets.QGridLayout(self._kpi_container)
        self._kpi_grid.setContentsMargins(0, 0, 0, 0)
        self._kpi_grid.setSpacing(8)
        self._kpi_cards: list[QtWidgets.QFrame] = []
        self._kpis: list[tuple[QtWidgets.QLabel, QtWidgets.QLabel, QtWidgets.QLabel]] = []
        for idx in range(4):
            sc = QtWidgets.QFrame(self._kpi_container)
            sc.setObjectName("StatCard")
            sc.setMinimumWidth(0)
            sc.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Minimum)
            v = QtWidgets.QVBoxLayout(sc)
            v.setContentsMargins(12, 9, 12, 9)
            v.setSpacing(2)
            cap = QtWidgets.QLabel(sc)
            cap.setObjectName("StatCaption")
            cap.setWordWrap(True)
            val = QtWidgets.QLabel("—", sc)
            val.setObjectName("StatValueAccent" if idx == 2 else "StatValue")
            sub = QtWidgets.QLabel("", sc)
            sub.setObjectName("StatCaption")
            sub.setWordWrap(True)
            v.addWidget(cap)
            v.addWidget(val)
            v.addWidget(sub)
            self._kpi_cards.append(sc)
            self._kpis.append((cap, val, sub))
        self._relayout_kpis(920)
        root.addWidget(self._kpi_container)

        # Toolbar & Filters Card with FlowLayout
        self.ctrl_card = QtWidgets.QFrame(body)
        self.ctrl_card.setObjectName("Card")
        c_lay = QtWidgets.QVBoxLayout(self.ctrl_card)
        c_lay.setContentsMargins(13, 10, 13, 10)
        c_lay.setSpacing(8)

        row1_wrap = QtWidgets.QWidget(self.ctrl_card)
        row1 = _FlowLayout(row1_wrap, h_spacing=8, v_spacing=6)
        row1.setContentsMargins(0, 0, 0, 0)
        self.sync_btn = QtWidgets.QPushButton(row1_wrap)
        self.sync_btn.setObjectName("GhostSmallBtn")
        self.sync_btn.clicked.connect(lambda: self.sync_from_snapshot())
        self.add_btn = QtWidgets.QPushButton(row1_wrap)
        self.add_btn.setObjectName("GhostSmallBtn")
        self.add_btn.clicked.connect(self._on_add_clicked)
        self.restore_btn = QtWidgets.QPushButton(row1_wrap)
        self.restore_btn.setObjectName("GhostSmallBtn")
        self.restore_btn.clicked.connect(self._on_restore_ignored)
        self.currency_btn = QtWidgets.QPushButton(row1_wrap)
        self.currency_btn.setObjectName("GhostSmallBtn")
        self.currency_btn.clicked.connect(self._on_change_currency)
        self.open_btn = QtWidgets.QPushButton(row1_wrap)
        self.open_btn.setObjectName("GhostSmallBtn")
        self.open_btn.clicked.connect(self._on_open_existing_html)
        self.export_btn = QtWidgets.QPushButton(row1_wrap)
        self.export_btn.setObjectName("PrimaryButton")
        self.export_btn.setStyleSheet("padding: 5px 14px; font-size: 12px;")
        self.export_btn.clicked.connect(lambda: self.export_gear_html(open_after=True))
        for b in (self.sync_btn, self.add_btn, self.restore_btn, self.currency_btn, self.open_btn, self.export_btn):
            b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            row1.addWidget(b)
        c_lay.addWidget(row1_wrap)

        row2_wrap = QtWidgets.QWidget(self.ctrl_card)
        row2 = _FlowLayout(row2_wrap, h_spacing=10, v_spacing=6)
        row2.setContentsMargins(0, 0, 0, 0)

        cat_grp = QtWidgets.QWidget(row2_wrap)
        cat_l = QtWidgets.QHBoxLayout(cat_grp)
        cat_l.setContentsMargins(0, 0, 0, 0)
        cat_l.setSpacing(6)
        self.cat_lbl = QtWidgets.QLabel(cat_grp)
        self.cat_lbl.setObjectName("SectionLabel")
        self.cat_combo = QtWidgets.QComboBox(cat_grp)
        self.cat_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cat_combo.currentIndexChanged.connect(self._on_filter_changed)
        cat_l.addWidget(self.cat_lbl)
        cat_l.addWidget(self.cat_combo)

        st_grp = QtWidgets.QWidget(row2_wrap)
        st_l = QtWidgets.QHBoxLayout(st_grp)
        st_l.setContentsMargins(0, 0, 0, 0)
        st_l.setSpacing(6)
        self.status_lbl = QtWidgets.QLabel(st_grp)
        self.status_lbl.setObjectName("SectionLabel")
        self.status_combo = QtWidgets.QComboBox(st_grp)
        self.status_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.status_combo.currentIndexChanged.connect(self._on_filter_changed)
        st_l.addWidget(self.status_lbl)
        st_l.addWidget(self.status_combo)

        self.mode_btn = QtWidgets.QPushButton(row2_wrap)
        self.mode_btn.setObjectName("GhostSmallBtn")
        self.mode_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.mode_btn.clicked.connect(self._toggle_mode)
        self.feedback_lbl = QtWidgets.QLabel("", row2_wrap)
        self.feedback_lbl.setObjectName("MutedLabel")
        self.feedback_lbl.setWordWrap(True)

        row2.addWidget(cat_grp)
        row2.addWidget(st_grp)
        row2.addWidget(self.mode_btn)
        row2.addWidget(self.feedback_lbl)
        c_lay.addWidget(row2_wrap)
        root.addWidget(self.ctrl_card)

        # Compact 7-Column Responsive Ledger Table
        table_card = QtWidgets.QFrame(body)
        table_card.setObjectName("Card")
        table_card.setMinimumHeight(260)
        t_lay = QtWidgets.QVBoxLayout(table_card)
        t_lay.setContentsMargins(12, 10, 12, 10)
        self.table = QtWidgets.QTableWidget(0, 7, table_card)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.cellDoubleClicked.connect(lambda row, _col: self._edit_row(row))
        self.table.installEventFilter(self)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(44)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col_i in range(1, 6):
            hdr.setSectionResizeMode(col_i, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 92)
        t_lay.addWidget(self.table, 1)
        root.addWidget(table_card, 1)

    def _relayout_kpis(self, width: int) -> None:
        target_cols = 2 if width < 700 else 4
        if getattr(self, "_kpi_grid_built", False) and target_cols == self._kpi_cols:
            return
        self._kpi_cols = target_cols
        self._kpi_grid_built = True
        while self._kpi_grid.count():
            self._kpi_grid.takeAt(0)
        for col_i in range(4):
            self._kpi_grid.setColumnStretch(col_i, 1 if col_i < target_cols else 0)
        for idx, card in enumerate(self._kpi_cards):
            r = idx // target_cols
            c = idx % target_cols
            self._kpi_grid.addWidget(card, r, c)

    def _adjust_table_columns(self) -> None:
        if not self.table or self.table.columnCount() < 7:
            return
        hdr = self.table.horizontalHeader()
        min_floors = {1: 82, 2: 82, 3: 72, 4: 72, 5: 84}
        for col_i in range(1, 6):
            hdr.setSectionResizeMode(col_i, QtWidgets.QHeaderView.ResizeMode.Interactive)
            hint_w = self.table.sizeHintForColumn(col_i)
            hdr_w = hdr.sectionSizeHint(col_i)
            w_val = max(min_floors[col_i], hint_w + 14, hdr_w + 14)
            hdr.resizeSection(col_i, w_val)
        act_w_max = 86
        for r_idx in range(self.table.rowCount()):
            cw = self.table.cellWidget(r_idx, 6)
            if cw is not None:
                act_w_max = max(act_w_max, cw.sizeHint().width() + 8)
        hdr.resizeSection(6, act_w_max)

        other_total = sum(self.table.columnWidth(c) for c in range(1, 7))
        vp_w = self.table.viewport().width()
        min_name_w = 160 if self.width() < 720 else 175
        if vp_w > 0 and vp_w - other_total < min_name_w:
            hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
            hdr.resizeSection(0, min_name_w)
        else:
            hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.updateGeometries()

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if obj is getattr(self, "table", None) and event.type() == QtCore.QEvent.Type.Resize:
            self._adjust_table_columns()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._relayout_kpis(event.size().width())
        self._adjust_table_columns()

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
            t(self.lang, "gui_ledger_col_buy"),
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

        fm = self.table.fontMetrics()
        min_row_h = max(46, fm.lineSpacing() * 2 + 14)

        self.table.setRowCount(0)
        self.table.setRowCount(len(self._evaluated_items))
        for r_idx, it in enumerate(self._evaluated_items):
            cat_lbl = t(self.lang, f"gui_ledger_cat_{it['category']}")
            st_lbl = t(self.lang, "gui_ledger_status_sold" if it["status"] == "sold" else "gui_ledger_status_owned")
            name_cell = f"{it['name']}\n{cat_lbl} · {st_lbl}"
            name_item = QtWidgets.QTableWidgetItem(name_cell)
            tip_parts = [it["name"], f"{cat_lbl} · {st_lbl}"]
            if it.get("notes"):
                tip_parts.append(str(it["notes"]))
            name_item.setToolTip("\n".join(tip_parts))
            self.table.setItem(r_idx, 0, name_item)

            buy_s = _fmt_money(cur, it["purchase_price"], 0)
            val_s = _fmt_money(cur, it["current_value"], 0)
            price_item = QtWidgets.QTableWidgetItem(f"{buy_s}\n{val_s}" if (buy_s != "—" or val_s != "—") else "—")
            price_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r_idx, 1, price_item)

            ret_cell = f"({it['retention_rate'] * 100:.0f}%)" if it["retention_rate"] is not None else ""
            dep_cell = (
                f"{_fmt_money(cur, it['net_depreciation'], 0)}\n{ret_cell}".strip()
                if it["net_depreciation"] is not None
                else "—"
            )
            dep_item = QtWidgets.QTableWidgetItem(dep_cell)
            dep_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r_idx, 2, dep_item)

            hold_cell = (
                f"{it['held_days']}d\n{_fmt_money(cur, it['daily_cost'], 1)}/d"
                if it["held_days"] is not None and it["daily_cost"] is not None
                else (f"{it['held_days']}d" if it["held_days"] is not None else "—")
            )
            hold_item = QtWidgets.QTableWidgetItem(hold_cell)
            hold_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r_idx, 3, hold_item)

            shots_cell = f"{it['shots']:,}\n{it['keepers']:,}" if it["shots"] > 0 else "0\n0"
            shots_item = QtWidgets.QTableWidgetItem(shots_cell)
            shots_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r_idx, 4, shots_item)

            unit_cell = (
                f"{_fmt_money(cur, it['net_cost_per_shot'], 2)}\n{_fmt_money(cur, it['gross_cost_per_shot'], 2)}"
                if (it["net_cost_per_shot"] is not None or it["gross_cost_per_shot"] is not None)
                else "—"
            )
            unit_item = QtWidgets.QTableWidgetItem(unit_cell)
            unit_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(r_idx, 5, unit_item)

            act_w = QtWidgets.QWidget(self.table.viewport())
            act_l = QtWidgets.QHBoxLayout(act_w)
            act_l.setContentsMargins(4, 2, 4, 2)
            act_l.setSpacing(4)
            ed_b = QtWidgets.QPushButton(t(self.lang, "gui_ledger_edit"), act_w)
            ed_b.setObjectName("GhostSmallBtn")
            ed_b.setStyleSheet("padding: 3px 9px; font-size: 11.5px;")
            ed_b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            ed_b.clicked.connect(lambda _chk=False, r=r_idx: self._edit_row(r))
            dl_b = QtWidgets.QPushButton("×", act_w)
            dl_b.setObjectName("RowRemoveBtn")
            dl_b.setToolTip(t(self.lang, "gui_ledger_del"))
            dl_b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            dl_b.clicked.connect(lambda _chk=False, r=r_idx: self._delete_row(r))
            act_l.addWidget(ed_b)
            act_l.addWidget(dl_b)
            act_w.adjustSize()
            self.table.setCellWidget(r_idx, 6, act_w)
            self.table.setRowHeight(r_idx, max(min_row_h, act_w.sizeHint().height() + 10))

        self._adjust_table_columns()
        QtCore.QTimer.singleShot(0, self._adjust_table_columns)
