"""Local gear asset ledger persistence, EXIF snapshot synchronization, and cost/depreciation evaluator."""

from __future__ import annotations

import copy
import json
import math
import os
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from .gear_normalizer import GearNormalizer

GEAR_CATEGORIES = ("camera", "lens", "lighting", "modifier", "support", "accessory")
GEAR_STATUSES = ("owned", "sold")
ALLOCATION_MODES = ("exif", "global", "linked_exif", "custom_shots")


def _default_ledger() -> dict[str, Any]:
    return {
        "version": 1,
        "currency": "¥",
        "updated_at": "",
        "ignored_exif_keys": [],
        "items": [],
    }


def _clean_price(val: Any) -> Optional[float]:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    return round(num, 2)


def _clean_nonneg_int(val: Any) -> int:
    if isinstance(val, bool) or val is None or val == "":
        return 0
    try:
        f = float(val)
        if not math.isfinite(f):
            return 0
        n = int(f)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(0, n)


def _parse_iso_date(val: Any) -> Optional[date]:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit():
        if len(s) != 8:
            return None
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            return None
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_date_str(val: Any) -> str:
    parsed = _parse_iso_date(val)
    return parsed.strftime("%Y/%m/%d") if parsed is not None else ""


def normalize_ledger_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Sanitize a single gear ledger entry dictionary to canonical shape."""
    source = str(raw.get("source") or "manual").strip()
    if source not in ("exif_camera", "exif_lens", "manual"):
        source = "manual"

    exif_key = str(raw.get("exif_key") or "").strip()
    name = str(raw.get("name") or exif_key or "Unnamed Gear").strip()
    cat = str(raw.get("category") or ("lens" if source == "exif_lens" else "camera" if source == "exif_camera" else "lighting")).strip()
    if cat not in GEAR_CATEGORIES:
        cat = "accessory"

    status = str(raw.get("status") or "owned").strip()
    if status not in GEAR_STATUSES:
        status = "owned"

    alloc = str(raw.get("allocation_mode") or ("exif" if source != "manual" else "global")).strip()
    if source != "manual":
        alloc = "exif"
    elif alloc not in ("global", "linked_exif", "custom_shots"):
        alloc = "global"

    item_id = str(raw.get("id") or "").strip()
    if not item_id:
        item_id = f"{source}:{exif_key}" if source != "manual" else f"manual:{uuid.uuid4().hex[:8]}"

    linked_raw = raw.get("linked_exif_keys") or []
    linked = [str(x).strip() for x in linked_raw if str(x).strip()][:1] if isinstance(linked_raw, list) else []

    return {
        "id": item_id,
        "name": name,
        "source": source,
        "exif_key": exif_key if source != "manual" else "",
        "category": cat,
        "status": status,
        "purchase_price": _clean_price(raw.get("purchase_price")),
        "current_value": _clean_price(raw.get("current_value")),
        "purchase_date": _normalize_date_str(raw.get("purchase_date")),
        "sold_date": _normalize_date_str(raw.get("sold_date")) if status == "sold" else "",
        "allocation_mode": alloc,
        "linked_exif_keys": linked,
        "custom_shots": _clean_nonneg_int(raw.get("custom_shots")),
        "custom_keepers": _clean_nonneg_int(raw.get("custom_keepers")),
        "notes": str(raw.get("notes") or "").strip(),
        "gear_type": str(raw.get("gear_type") or "").strip(),
        "ignored": bool(raw.get("ignored", False)) if source != "manual" else False,
    }


def load_gear_ledger(path: Path, strict: bool = False) -> dict[str, Any]:
    """Read local gear_ledger.json safely; when strict=True, raise on read/parse error of an existing file."""
    p = Path(path)
    out = _default_ledger()
    if not p.is_file():
        return out
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            if strict:
                raise ValueError("gear_ledger.json root must be a JSON object")
            return out
        currency = str(loaded.get("currency") or "¥").strip() or "¥"
        out["currency"] = currency
        out["updated_at"] = str(loaded.get("updated_at") or "")
        raw_ignored = loaded.get("ignored_exif_keys") or []
        if isinstance(raw_ignored, list):
            out["ignored_exif_keys"] = sorted({str(x).strip() for x in raw_ignored if str(x).strip()})
        raw_items = loaded.get("items") or []
        if isinstance(raw_items, list):
            out["items"] = [normalize_ledger_item(it) for it in raw_items if isinstance(it, dict)]
    except Exception:
        if strict:
            raise
        return _default_ledger()
    return out


def save_gear_ledger(path: Path, ledger: dict[str, Any]) -> None:
    """Persist normalized gear_ledger.json atomically with bounded Windows sharing retry."""
    import time as _time

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw_ignored = ledger.get("ignored_exif_keys")
    ignored_list = raw_ignored if isinstance(raw_ignored, list) else []
    payload = {
        "version": 1,
        "currency": str(ledger.get("currency") or "¥").strip() or "¥",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
        "ignored_exif_keys": sorted({str(x).strip() for x in ignored_list if isinstance(x, str) and x.strip()}),
        "items": [normalize_ledger_item(it) for it in (ledger.get("items") or []) if isinstance(it, dict)],
    }
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        last_err: Optional[Exception] = None
        for attempt in range(4):
            try:
                os.replace(str(tmp), str(p))
                return
            except PermissionError as exc:
                last_err = exc
                _time.sleep(0.03 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def load_gear_snapshot(path: Path) -> Optional[dict[str, Any]]:
    """Read gear_usage_snapshot.json if present and valid."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and ("cameras" in data or "lenses" in data):
            return data
    except Exception:
        pass
    return None


def save_gear_snapshot(path: Path, snapshot: dict[str, Any]) -> None:
    """Write aggregated gear_usage_snapshot.json atomically."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(p))
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def _resolve_alias_target(normalizer: GearNormalizer, source: str, exif_key: str) -> Optional[str]:
    if not exif_key:
        return None
    if source == "exif_camera":
        cand, _, _ = normalizer.normalize_camera("", exif_key)
        return cand if (cand and cand != "Unknown Camera") else None
    if source == "exif_lens":
        cand = normalizer.normalize_lens(exif_key, "", "", "")
        return cand or None
    return None


def normalize_snapshot_aliases(
    snapshot: Optional[dict[str, Any]],
    normalizer: Optional[GearNormalizer] = None,
) -> Optional[dict[str, Any]]:
    """Return snapshot copy with camera/lens buckets merged under current GearNormalizer aliases."""
    if not snapshot or normalizer is None:
        return snapshot
    out = copy.deepcopy(snapshot)

    def _merge_bucket(bucket: dict[str, Any], source: str, skip_names: set[str]) -> dict[str, Any]:
        merged: dict[str, dict[str, Any]] = {}
        for raw_key, stats in bucket.items():
            if not isinstance(stats, dict):
                continue
            target = _resolve_alias_target(normalizer, source, str(raw_key or "").strip()) or str(raw_key or "").strip()
            if not target or target in skip_names:
                continue
            if target not in merged:
                merged[target] = {
                    "gear_type": str(stats.get("gear_type") or "camera"),
                    "raw_shots": 0,
                    "raw_keepers": 0,
                    "folded_shots": 0,
                    "folded_keepers": 0,
                    "first_date": str(stats.get("first_date") or ""),
                    "last_date": str(stats.get("last_date") or ""),
                    "active_days": 0,
                }
            dst = merged[target]
            dst["raw_shots"] += int(stats.get("raw_shots", 0))
            dst["raw_keepers"] += int(stats.get("raw_keepers", 0))
            dst["folded_shots"] += int(stats.get("folded_shots", 0))
            dst["folded_keepers"] += int(stats.get("folded_keepers", 0))
            dst["active_days"] = max(dst["active_days"], int(stats.get("active_days", 0)))
            fd = str(stats.get("first_date") or "")
            ld = str(stats.get("last_date") or "")
            if fd and (not dst["first_date"] or fd < dst["first_date"]):
                dst["first_date"] = fd
            if ld and (not dst["last_date"] or ld > dst["last_date"]):
                dst["last_date"] = ld
        return merged

    out["cameras"] = _merge_bucket(out.get("cameras") or {}, "exif_camera", {"Unknown Camera"})
    out["lenses"] = _merge_bucket(out.get("lenses") or {}, "exif_lens", set())
    return out


def sync_snapshot_to_ledger(
    ledger: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    normalizer: Optional[GearNormalizer] = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Sync EXIF cameras/lenses into ledger without overwriting prices; migrate aliases & honor ignore list."""
    out = {
        "version": 1,
        "currency": str(ledger.get("currency") or "¥").strip() or "¥",
        "updated_at": str(ledger.get("updated_at") or ""),
        "ignored_exif_keys": sorted({str(x).strip() for x in (ledger.get("ignored_exif_keys") or []) if str(x).strip()}),
        "items": [copy.deepcopy(normalize_ledger_item(it)) for it in (ledger.get("items") or [])],
    }
    counts = {"added": 0, "migrated": 0, "skipped_ignored": 0}
    ignored_set = set(out["ignored_exif_keys"])
    if normalizer is not None:
        # 1. Migrate ignored_exif_keys alongside items so ignored gear stays restorable
        migrated_ignored: set[str] = set()
        for raw_key in ignored_set:
            if raw_key.startswith("exif_camera:"):
                raw_dev = raw_key[len("exif_camera:") :]
                res = _resolve_alias_target(normalizer, "exif_camera", raw_dev)
                migrated_ignored.add(f"exif_camera:{res or raw_dev}")
            elif raw_key.startswith("exif_lens:"):
                raw_dev = raw_key[len("exif_lens:") :]
                res = _resolve_alias_target(normalizer, "exif_lens", raw_dev)
                migrated_ignored.add(f"exif_lens:{res or raw_dev}")
            else:
                migrated_ignored.add(raw_key)
        ignored_set = migrated_ignored
        out["ignored_exif_keys"] = sorted(ignored_set)

        # 2. Migrate EXIF items (preserve both if both hold conflicting non-null prices; otherwise merge)
        existing_ids = {it["id"] for it in out["items"]}
        by_id: dict[str, dict[str, Any]] = {}
        new_items: list[dict[str, Any]] = []
        for it in out["items"]:
            if it["source"] in ("exif_camera", "exif_lens"):
                resolved = _resolve_alias_target(normalizer, it["source"], it["exif_key"])
                if resolved and resolved != it["exif_key"]:
                    target_id = f"{it['source']}:{resolved}"
                    if target_id in existing_ids:
                        existing_tgt = next((x for x in out["items"] if x["id"] == target_id), None)
                        has_price_conflict = bool(
                            existing_tgt
                            and (
                                (existing_tgt.get("purchase_price") is not None and it.get("purchase_price") is not None)
                                or (existing_tgt.get("current_value") is not None and it.get("current_value") is not None)
                            )
                        )
                        if has_price_conflict:
                            # Never discard user-entered conflicting prices; keep both entries intact
                            by_id[it["id"]] = it
                            new_items.append(it)
                            continue
                    old_key = it["exif_key"]
                    existing_ids.discard(it["id"])
                    existing_ids.add(target_id)
                    it["id"] = target_id
                    it["exif_key"] = resolved
                    if not it["name"] or it["name"] == old_key:
                        it["name"] = resolved
                    counts["migrated"] += 1
            if it["id"] in by_id and it["source"] in ("exif_camera", "exif_lens"):
                tgt = by_id[it["id"]]
                for fld in ("purchase_price", "current_value"):
                    if tgt.get(fld) is None and it.get(fld) is not None:
                        tgt[fld] = it[fld]
                for fld in ("purchase_date", "sold_date"):
                    if not tgt.get(fld) and it.get(fld):
                        tgt[fld] = it[fld]
                if it.get("notes") and it["notes"] not in (tgt.get("notes") or ""):
                    tgt["notes"] = f"{tgt['notes']} | {it['notes']}".strip(" |") if tgt.get("notes") else it["notes"]
                if not it.get("ignored") and tgt.get("ignored"):
                    tgt["ignored"] = False
                continue
            by_id[it["id"]] = it
            new_items.append(it)
        out["items"] = new_items

        # 3. Migrate manual items' linked_exif_keys
        for it in out["items"]:
            if it["source"] == "manual" and it.get("linked_exif_keys"):
                tok = str(it["linked_exif_keys"][0])
                if tok.startswith("camera:"):
                    old_k = tok[len("camera:") :]
                    res = _resolve_alias_target(normalizer, "exif_camera", old_k)
                    if res and res != old_k:
                        it["linked_exif_keys"] = [f"camera:{res}"]
                elif tok.startswith("lens:"):
                    old_k = tok[len("lens:") :]
                    res = _resolve_alias_target(normalizer, "exif_lens", old_k)
                    if res and res != old_k:
                        it["linked_exif_keys"] = [f"lens:{res}"]

    existing_ids = {it["id"] for it in out["items"]}
    # Reconcile item['ignored'] flags with migrated ignored_set
    for it in out["items"]:
        if it["source"] in ("exif_camera", "exif_lens"):
            if it["id"] in ignored_set:
                it["ignored"] = True
            elif it.get("ignored"):
                ignored_set.add(it["id"])
    out["ignored_exif_keys"] = sorted(ignored_set)

    if not snapshot:
        return out, counts

    def _sync_bucket(bucket: dict[str, Any], source: str, default_cat: str, skip_names: set[str]) -> None:
        for key, stats in bucket.items():
            clean_key = str(key or "").strip()
            if not clean_key or clean_key in skip_names:
                continue
            target_key = clean_key
            if normalizer is not None:
                aliased = _resolve_alias_target(normalizer, source, clean_key)
                if aliased:
                    target_key = aliased
            if not target_key or target_key in skip_names:
                continue
            item_id = f"{source}:{target_key}"
            if item_id in ignored_set:
                counts["skipped_ignored"] += 1
                continue
            if item_id in existing_ids:
                continue
            gear_type = str(stats.get("gear_type") or "") if isinstance(stats, dict) else ""
            out["items"].append(
                normalize_ledger_item(
                    {
                        "id": item_id,
                        "name": target_key,
                        "source": source,
                        "exif_key": target_key,
                        "category": default_cat,
                        "status": "owned",
                        "allocation_mode": "exif",
                        "gear_type": gear_type,
                    }
                )
            )
            existing_ids.add(item_id)
            counts["added"] += 1

    _sync_bucket(snapshot.get("cameras") or {}, "exif_camera", "camera", {"Unknown Camera"})
    _sync_bucket(snapshot.get("lenses") or {}, "exif_lens", "lens", set())
    return out, counts


def ignore_exif_item(ledger: dict[str, Any], item_id: str) -> dict[str, Any]:
    """Soft-hide an EXIF item (preserving prices/notes for restore) or remove a manual item."""
    out = copy.deepcopy(ledger)
    ignored = set(str(x).strip() for x in (out.get("ignored_exif_keys") or []) if str(x).strip())
    kept: list[dict[str, Any]] = []
    for it in out.get("items") or []:
        if it.get("id") == item_id:
            if it.get("source") in ("exif_camera", "exif_lens"):
                ignored.add(item_id)
                updated_it = copy.deepcopy(it)
                updated_it["ignored"] = True
                kept.append(updated_it)
            continue
        kept.append(it)
    out["items"] = kept
    out["ignored_exif_keys"] = sorted(ignored)
    return out


def restore_ignored_exif_keys(ledger: dict[str, Any], keys: Optional[list[str]] = None) -> dict[str, Any]:
    """Clear all or selected keys from ignored_exif_keys and un-hide preserved items."""
    out = copy.deepcopy(ledger)
    if keys is None:
        rm: Optional[set[str]] = None
        out["ignored_exif_keys"] = []
    else:
        rm = {str(k).strip() for k in keys if str(k).strip()}
        out["ignored_exif_keys"] = [k for k in (out.get("ignored_exif_keys") or []) if k not in rm]
    for it in out.get("items") or []:
        if it.get("ignored") and (rm is None or it.get("id") in rm):
            it["ignored"] = False
    return out


def upsert_manual_item(ledger: dict[str, Any], item_data: dict[str, Any]) -> dict[str, Any]:
    """Insert or update an asset entry inside ledger['items']."""
    out = copy.deepcopy(ledger)
    clean = normalize_ledger_item(item_data)
    items = [normalize_ledger_item(it) for it in (out.get("items") or [])]
    replaced = False
    for idx, it in enumerate(items):
        if it["id"] == clean["id"]:
            items[idx] = clean
            replaced = True
            break
    if not replaced:
        items.append(clean)
    out["items"] = items
    return out


def _resolve_item_shots_keepers(
    item: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    mode: str,
) -> tuple[int, int, str]:
    shot_field = "raw_shots" if mode == "raw" else "folded_shots"
    keep_field = "raw_keepers" if mode == "raw" else "folded_keepers"
    source = item.get("source", "manual")
    alloc = item.get("allocation_mode", "global")

    if source in ("exif_camera", "exif_lens") and snapshot:
        bucket_name = "cameras" if source == "exif_camera" else "lenses"
        stats = (snapshot.get(bucket_name) or {}).get(item.get("exif_key", ""), {})
        return int(stats.get(shot_field, 0)), int(stats.get(keep_field, 0)), "exif"

    if alloc == "custom_shots":
        return int(item.get("custom_shots") or 0), int(item.get("custom_keepers") or 0), "custom_shots"

    if alloc == "linked_exif" and snapshot:
        linked = item.get("linked_exif_keys") or []
        if linked:
            token = str(linked[0])
            if token.startswith("camera:"):
                stats = (snapshot.get("cameras") or {}).get(token[len("camera:") :], {})
                return int(stats.get(shot_field, 0)), int(stats.get(keep_field, 0)), "linked_exif"
            if token.startswith("lens:"):
                stats = (snapshot.get("lenses") or {}).get(token[len("lens:") :], {})
                return int(stats.get(shot_field, 0)), int(stats.get(keep_field, 0)), "linked_exif"
        return 0, 0, "linked_exif"

    if alloc == "global" and snapshot:
        totals = (snapshot.get("totals") or {}).get("raw" if mode == "raw" else "folded") or {}
        return int(totals.get("shots", 0)), int(totals.get("keepers", 0)), "global"

    return 0, 0, alloc


def evaluate_item_metrics(
    item_raw: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    mode: str = "folded",
    as_of_date: Optional[date] = None,
) -> dict[str, Any]:
    """Compute purchase, valuation, net depreciation, holding duration, and per-shot costs for one item."""
    item = normalize_ledger_item(item_raw)
    ref_date = as_of_date or date.today()
    purchase = item["purchase_price"]
    valuation = item["current_value"]

    net_dep: Optional[float] = None
    retention_rate: Optional[float] = None
    if purchase is not None and valuation is not None:
        net_dep = round(purchase - valuation, 2)
        if purchase > 0.0:
            retention_rate = valuation / purchase

    shots, keepers, eff_alloc = _resolve_item_shots_keepers(item, snapshot, mode)
    gross_shot = (purchase / shots) if (purchase is not None and shots > 0) else None
    gross_keeper = (purchase / keepers) if (purchase is not None and keepers > 0) else None
    net_shot = (net_dep / shots) if (net_dep is not None and shots > 0) else None
    net_keeper = (net_dep / keepers) if (net_dep is not None and keepers > 0) else None

    p_date = _parse_iso_date(item["purchase_date"])
    held_days: Optional[int] = None
    daily_cost: Optional[float] = None
    monthly_cost: Optional[float] = None
    annualized_rate: Optional[float] = None
    gross_daily_hold: Optional[float] = None

    if p_date is not None:
        if item["status"] == "sold":
            end_d = _parse_iso_date(item["sold_date"])
            if end_d is not None and end_d >= p_date:
                held_days = (end_d - p_date).days + 1
        else:
            held_days = max(1, (ref_date - p_date).days + 1)
        if held_days is not None:
            if purchase is not None:
                gross_daily_hold = purchase / held_days
            if net_dep is not None:
                daily_cost = net_dep / held_days
                monthly_cost = daily_cost * 30.4375
                if purchase is not None and purchase > 0.0 and held_days >= 30:
                    annualized_rate = (net_dep / purchase) / (held_days / 365.0)

    return {
        **item,
        "effective_allocation": eff_alloc,
        "shots": shots,
        "keepers": keepers,
        "net_depreciation": net_dep,
        "retention_rate": retention_rate,
        "gross_cost_per_shot": gross_shot,
        "gross_cost_per_keeper": gross_keeper,
        "net_cost_per_shot": net_shot,
        "net_cost_per_keeper": net_keeper,
        "held_days": held_days,
        "daily_cost": daily_cost,
        "monthly_cost": monthly_cost,
        "annualized_depreciation_rate": annualized_rate,
        "gross_daily_hold": gross_daily_hold,
        "has_paired_valuation": purchase is not None and valuation is not None,
        "missing_valuation": purchase is not None and valuation is None,
        "date_valid": held_days is not None,
    }


def evaluate_ledger_portfolio(
    ledger: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    mode: str = "folded",
    status_filter: str = "all",
    category_filter: str = "all",
    as_of_date: Optional[date] = None,
) -> dict[str, Any]:
    """Evaluate filtered gear ledger items and compute portfolio KPIs without camera+lens double counting."""
    ref_date = as_of_date or date.today()
    all_raw = [normalize_ledger_item(it) for it in (ledger.get("items") or [])]
    evaluated: list[dict[str, Any]] = []

    for it in all_raw:
        if it.get("ignored"):
            continue
        if status_filter in ("owned", "sold") and it["status"] != status_filter:
            continue
        if category_filter in GEAR_CATEGORIES and it["category"] != category_filter:
            continue
        evaluated.append(evaluate_item_metrics(it, snapshot, mode=mode, as_of_date=ref_date))

    totals_node = ((snapshot or {}).get("totals") or {}).get("raw" if mode == "raw" else "folded") or {}
    lib_shots = int(totals_node.get("shots", 0))
    lib_keepers = int(totals_node.get("keepers", 0))

    owned_purchase_sum = 0.0
    owned_current_sum = 0.0
    sold_purchase_sum = 0.0
    sold_recovered_sum = 0.0
    sold_paired_purchase_sum = 0.0
    sold_paired_recovered_sum = 0.0
    sold_paired_count = 0
    total_purchase_sum = 0.0
    paired_purchase_sum = 0.0
    paired_valuation_sum = 0.0
    paired_net_dep = 0.0
    missing_valuation_count = 0
    missing_date_count = 0
    portfolio_daily_cost = 0.0
    active_owned_daily_cost = 0.0
    has_daily_cost = False
    has_active_daily_cost = False
    owned_count = 0
    sold_count = 0

    cat_map: dict[str, dict[str, Any]] = {
        c: {"category": c, "count": 0, "purchase_sum": 0.0, "valuation_sum": 0.0, "paired_purchase_sum": 0.0, "net_dep": 0.0}
        for c in GEAR_CATEGORIES
    }

    for m in evaluated:
        p = m["purchase_price"]
        v = m["current_value"]
        c_entry = cat_map[m["category"]]
        c_entry["count"] += 1

        if m["status"] == "owned":
            owned_count += 1
            if p is not None:
                owned_purchase_sum += p
            if v is not None:
                owned_current_sum += v
        else:
            sold_count += 1
            if p is not None:
                sold_purchase_sum += p
            if v is not None:
                sold_recovered_sum += v
            if p is not None and v is not None:
                sold_paired_purchase_sum += p
                sold_paired_recovered_sum += v
                sold_paired_count += 1

        if p is not None:
            total_purchase_sum += p
            c_entry["purchase_sum"] += p
        if m["missing_valuation"]:
            missing_valuation_count += 1
        if not m["date_valid"] and m["has_paired_valuation"]:
            missing_date_count += 1

        if m["has_paired_valuation"] and p is not None and v is not None:
            paired_purchase_sum += p
            paired_valuation_sum += v
            paired_net_dep += p - v
            c_entry["paired_purchase_sum"] += p
            c_entry["valuation_sum"] += v
            c_entry["net_dep"] += p - v

        if m["daily_cost"] is not None:
            portfolio_daily_cost += m["daily_cost"]
            has_daily_cost = True
            if m["status"] == "owned":
                active_owned_daily_cost += m["daily_cost"]
                has_active_daily_cost = True

    overall_retention = (paired_valuation_sum / paired_purchase_sum) if paired_purchase_sum > 0.0 else None
    has_any_purchase = any(m["purchase_price"] is not None for m in evaluated)
    has_any_paired = any(m["has_paired_valuation"] for m in evaluated)

    gross_shot = (total_purchase_sum / lib_shots) if (has_any_purchase and lib_shots > 0) else None
    gross_keeper = (total_purchase_sum / lib_keepers) if (has_any_purchase and lib_keepers > 0) else None
    net_shot = (paired_net_dep / lib_shots) if (has_any_paired and lib_shots > 0) else None
    net_keeper = (paired_net_dep / lib_keepers) if (has_any_paired and lib_keepers > 0) else None

    return {
        "currency": str(ledger.get("currency") or "¥").strip() or "¥",
        "mode": "raw" if mode == "raw" else "folded",
        "status_filter": status_filter,
        "category_filter": category_filter,
        "summary": {
            "total_items": len(evaluated),
            "owned_count": owned_count,
            "sold_count": sold_count,
            "total_purchase_sum": round(total_purchase_sum, 2),
            "owned_purchase_sum": round(owned_purchase_sum, 2),
            "owned_current_sum": round(owned_current_sum, 2),
            "sold_purchase_sum": round(sold_purchase_sum, 2),
            "sold_recovered_sum": round(sold_recovered_sum, 2),
            "realized_loss": round(sold_paired_purchase_sum - sold_paired_recovered_sum, 2) if sold_paired_count > 0 else None,
            "paired_purchase_sum": round(paired_purchase_sum, 2),
            "paired_valuation_sum": round(paired_valuation_sum, 2),
            "paired_net_dep": round(paired_net_dep, 2),
            "overall_retention_rate": overall_retention,
            "missing_valuation_count": missing_valuation_count,
            "missing_date_count": missing_date_count,
            "library_shots": lib_shots,
            "library_keepers": lib_keepers,
            "gross_cost_per_shot": gross_shot,
            "gross_cost_per_keeper": gross_keeper,
            "net_cost_per_shot": net_shot,
            "net_cost_per_keeper": net_keeper,
            "portfolio_daily_cost": portfolio_daily_cost if has_daily_cost else None,
            "active_owned_daily_cost": active_owned_daily_cost if has_active_daily_cost else None,
        },
        "category_breakdown": [
            {
                **c,
                "purchase_sum": round(c["purchase_sum"], 2),
                "paired_purchase_sum": round(c["paired_purchase_sum"], 2),
                "valuation_sum": round(c["valuation_sum"], 2),
                "net_dep": round(c["net_dep"], 2),
            }
            for c in cat_map.values()
            if c["count"] > 0
        ],
        "items": evaluated,
    }


def _pack_mode_metrics(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "effective_allocation": m["effective_allocation"],
        "shots": m["shots"],
        "keepers": m["keepers"],
        "net_depreciation": m["net_depreciation"],
        "retention_rate": m["retention_rate"],
        "gross_cost_per_shot": m["gross_cost_per_shot"],
        "gross_cost_per_keeper": m["gross_cost_per_keeper"],
        "net_cost_per_shot": m["net_cost_per_shot"],
        "net_cost_per_keeper": m["net_cost_per_keeper"],
        "held_days": m["held_days"],
        "daily_cost": m["daily_cost"],
        "monthly_cost": m["monthly_cost"],
        "annualized_depreciation_rate": m["annualized_depreciation_rate"],
        "has_paired_valuation": m["has_paired_valuation"],
        "missing_valuation": m["missing_valuation"],
        "date_valid": m["date_valid"],
    }


def build_gear_payload(
    ledger: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    mode: str = "folded",
    as_of_date: Optional[date] = None,
    normalizer: Optional[GearNormalizer] = None,
) -> dict[str, Any]:
    """Assemble dual-mode (folded/raw) ledger evaluation payload for both offline HTML export and local web API."""
    ref_date = as_of_date or date.today()
    eff_snap = normalize_snapshot_aliases(snapshot, normalizer) if normalizer is not None else snapshot
    folded_eval = evaluate_ledger_portfolio(ledger, eff_snap, mode="folded", as_of_date=ref_date)
    raw_eval = evaluate_ledger_portfolio(ledger, eff_snap, mode="raw", as_of_date=ref_date)
    raw_by_id = {it["id"]: it for it in raw_eval["items"]}

    packed_items: list[dict[str, Any]] = []
    for f_item in folded_eval["items"]:
        r_item = raw_by_id.get(f_item["id"], f_item)
        packed_items.append(
            {
                "id": f_item["id"],
                "name": f_item["name"],
                "source": f_item["source"],
                "exif_key": f_item["exif_key"],
                "category": f_item["category"],
                "status": f_item["status"],
                "purchase_price": f_item["purchase_price"],
                "current_value": f_item["current_value"],
                "purchase_date": f_item["purchase_date"],
                "sold_date": f_item["sold_date"],
                "allocation_mode": f_item["allocation_mode"],
                "linked_exif_keys": f_item["linked_exif_keys"],
                "custom_shots": f_item["custom_shots"],
                "custom_keepers": f_item["custom_keepers"],
                "notes": f_item["notes"],
                "folded": _pack_mode_metrics(f_item),
                "raw": _pack_mode_metrics(r_item),
            }
        )

    totals_node = (eff_snap or {}).get("totals") or {}
    ignored_keys_set = {str(x).strip() for x in (ledger.get("ignored_exif_keys") or []) if str(x).strip()}
    cameras = sorted(
        k
        for k in ((eff_snap or {}).get("cameras") or {}).keys()
        if k and k != "Unknown Camera" and f"exif_camera:{k}" not in ignored_keys_set
    )
    lenses = sorted(
        k
        for k in ((eff_snap or {}).get("lenses") or {}).keys()
        if k and f"exif_lens:{k}" not in ignored_keys_set
    )

    return {
        "currency": str(ledger.get("currency") or "¥").strip() or "¥",
        "updated_at": str(ledger.get("updated_at") or ""),
        "ignored_exif_keys": sorted({str(x).strip() for x in (ledger.get("ignored_exif_keys") or []) if str(x).strip()}),
        "default_mode": "raw" if mode == "raw" else "folded",
        "scanned_at": str((eff_snap or {}).get("scanned_at") or ""),
        "source_mode": str((eff_snap or {}).get("source_mode") or ""),
        "totals": {
            "folded": totals_node.get("folded") or {"shots": 0, "keepers": 0},
            "raw": totals_node.get("raw") or {"shots": 0, "keepers": 0},
        },
        "available_exif_links": {
            "cameras": cameras,
            "lenses": lenses,
        },
        "summary": {
            "folded": folded_eval["summary"],
            "raw": raw_eval["summary"],
        },
        "category_breakdown": {
            "folded": folded_eval["category_breakdown"],
            "raw": raw_eval["category_breakdown"],
        },
        "items": packed_items,
    }


def _safe_inline_json(obj: Any) -> str:
    return (
        json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_gear_html_string(
    ledger: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    template_path: Path,
    default_lang: str = "zh",
    mode: str = "folded",
    runtime: Optional[dict[str, Any]] = None,
    as_of_date: Optional[date] = None,
    normalizer: Optional[GearNormalizer] = None,
) -> str:
    """Render gear workbench/report HTML string with safely escaped inline data and runtime descriptor."""
    payload = build_gear_payload(ledger, snapshot, mode=mode, as_of_date=as_of_date, normalizer=normalizer)
    lang_code = "en" if default_lang == "en" else "zh"
    runtime_obj = runtime if isinstance(runtime, dict) else {"mode": "report", "token": "", "apiBase": ""}

    tpl = Path(template_path).read_text(encoding="utf-8")
    # Replace small static tokens BEFORE interpolating user-controlled JSON payload
    return (
        tpl.replace('/*__DEFAULT_LANG__*/"zh"', json.dumps(lang_code))
        .replace('/*__GEAR_RUNTIME__*/{"mode":"report"}', f"/*__GEAR_RUNTIME__*/{_safe_inline_json(runtime_obj)}")
        .replace("/*__GEAR_LEDGER_DATA__*/{}", f"/*__GEAR_LEDGER_DATA__*/{_safe_inline_json(payload)}")
    )


def build_gear_report_html(
    ledger: dict[str, Any],
    snapshot: Optional[dict[str, Any]],
    template_path: Path,
    output_path: Path,
    default_lang: str = "zh",
    mode: str = "folded",
    as_of_date: Optional[date] = None,
    normalizer: Optional[GearNormalizer] = None,
) -> Path:
    """Build standalone offline HTML Gear Asset & Cost Estimator report."""
    html = render_gear_html_string(
        ledger=ledger,
        snapshot=snapshot,
        template_path=template_path,
        default_lang=default_lang,
        mode=mode,
        runtime={"mode": "report", "token": "", "apiBase": ""},
        as_of_date=as_of_date,
        normalizer=normalizer,
    )
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(html, encoding="utf-8")
        os.replace(str(tmp), str(out))
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    return out
