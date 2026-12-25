"""Dictionary-compress scanned photo metadata and build standalone offline HTML report."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .gear_normalizer import GEAR_TYPE_CODES, ORIENT_CODES


def _safe_inline_json(obj: Any) -> str:
    return (
        json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_report_payload(dataset: dict[str, Any]) -> dict[str, Any]:
    """Convert scan_libraries() dataset into compact dictionary-encoded payload for the HTML UI."""
    photos: list[dict[str, Any]] = [p for p in (dataset.get("photos") or []) if p.get("date")]
    health: dict[str, Any] = dict(dataset.get("health") or {})

    if "rated_photos" not in health:
        health["rated_photos"] = sum(
            1
            for p in photos
            if int(p.get("rating", 0) or 0) >= 1
            or int(p.get("pick", 0) or 0) == 1
            or int(p.get("burst_rating", 0) or 0) >= 1
            or int(p.get("burst_pick", 0) or 0) == 1
        )

    date_set = sorted({p["date"] for p in photos if p.get("date")})
    date_idx = {d: i for i, d in enumerate(date_set)}
    years = sorted({d[:4] for d in date_set if len(d) >= 4})

    outing_meta: dict[str, dict[str, Any]] = {}
    for p in photos:
        oname = p["outing"]
        d = p["date"]
        if oname not in outing_meta:
            outing_meta[oname] = {
                "name": oname,
                "root": p.get("root", ""),
                "minDate": d,
                "maxDate": d,
                "year": d[:4],
                "month": d[:7],
            }
        else:
            if d < outing_meta[oname]["minDate"]:
                outing_meta[oname]["minDate"] = d
                outing_meta[oname]["year"] = d[:4]
                outing_meta[oname]["month"] = d[:7]
            if d > outing_meta[oname]["maxDate"]:
                outing_meta[oname]["maxDate"] = d

    outings = sorted(outing_meta.values(), key=lambda x: (x["minDate"], x["name"]), reverse=True)
    outing_idx = {o["name"]: i for i, o in enumerate(outings)}

    cameras = sorted({p["camera"] for p in photos})
    cam_idx = {c: i for i, c in enumerate(cameras)}

    lens_type_counts: dict[str, Counter[str]] = {}
    for p in photos:
        lname = p["lens"]
        lens_type_counts.setdefault(lname, Counter())[p.get("gear_type", "camera")] += 1

    lens_types: dict[str, str] = {
        ln: ("camera" if ln == "" and "camera" in cnt else cnt.most_common(1)[0][0])
        for ln, cnt in lens_type_counts.items()
    }

    lens_names = sorted(lens_types.keys(), key=lambda s: (s == "", s.lower()))
    lens_idx = {ln: i for i, ln in enumerate(lens_names)}
    lenses = [
        {"name": ln, "gearType": GEAR_TYPE_CODES.get(lens_types[ln], 0)}
        for ln in lens_names
    ]

    # Encode rows (16 elements):
    # [dateIdx, hour, outingIdx, camIdx, lensIdx, gearTypeCode, fl35, flPhys,
    #  rating, pick, orientCode, burstRep, burstRating, burstPick, fnum, iso]
    rows: list[list[Any]] = []
    for p in photos:
        rows.append(
            [
                date_idx[p["date"]],
                int(p.get("hour", 12)),
                outing_idx[p["outing"]],
                cam_idx[p["camera"]],
                lens_idx[p["lens"]],
                GEAR_TYPE_CODES.get(p.get("gear_type", "camera"), 0),
                p.get("fl35"),
                p.get("fl_phys"),
                int(p.get("rating", 0)),
                int(p.get("pick", 0)),
                ORIENT_CODES.get(p.get("orient", "U"), 3),
                int(p.get("burst_rep", 1)),
                int(p.get("burst_rating", p.get("rating", 0))),
                int(p.get("burst_pick", p.get("pick", 0))),
                p.get("fnum"),
                p.get("iso"),
            ]
        )

    return {
        "v": 2,
        "years": years,
        "dates": date_set,
        "outings": outings,
        "cameras": cameras,
        "lenses": lenses,
        "rows": rows,
        "health": health,
    }


def make_output_filename(photo_roots: list[Path]) -> str:
    """Create a clean filename slug from scanned folder names."""
    names = []
    for r in photo_roots:
        cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", r.resolve().name).strip("_")
        if cleaned and cleaned not in names:
            names.append(cleaned)
    slug = "_".join(names[:4]) if names else "recap"
    if len(names) > 4:
        slug += f"_plus{len(names) - 4}"
    if len(slug) > 100:
        slug = slug[:100].rstrip("_") or "recap"
    return f"{slug}_lens-note.html"


def build_html_report(
    dataset: dict[str, Any],
    template_path: Path,
    output_path: Path,
    default_lang: str = "zh",
) -> Path:
    """Render standalone offline HTML report to output_path."""
    payload = build_report_payload(dataset)
    json_safe = _safe_inline_json(payload)

    tpl = Path(template_path).read_text(encoding="utf-8")
    lang_code = "en" if default_lang == "en" else "zh"

    # Replace small static tokens BEFORE interpolating user-controlled JSON payload
    html = tpl.replace("__DEFAULT_LANG__", lang_code).replace("__LENS_NOTE_DATA__", json_safe)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    tmp.write_text(html, encoding="utf-8")
    os.replace(tmp, out)
    return out
