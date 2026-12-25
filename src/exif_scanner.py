"""Multi-root directory scanner, incremental ExifTool cache, RAW+JPG+XMP deduplication, and 3-tier burst folding."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .exiftool_setup import _subprocess_run_kwargs
from .gear_normalizer import GearNormalizer
from .i18n import t
from .rating_sources import collect_all_software_ratings, merge_rating_pair

RENDERED_EXTS = {".jpg", ".jpeg", ".heic", ".hif", ".heif", ".tif", ".tiff"}
RAW_EXTS = {
    ".arw",
    ".cr2",
    ".cr3",
    ".nef",
    ".nrw",
    ".raf",
    ".orf",
    ".rw2",
    ".pef",
    ".srw",
    ".dng",
}
IMAGE_EXTS = RENDERED_EXTS | RAW_EXTS
SIDECAR_EXTS = {".xmp"}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".mts", ".m2ts", ".insv", ".lrv"}

DEFAULT_EXCLUDE_DIRS = {
    "backups",
    "backup",
    "clip",
    "lightroom",
    "cache",
    "cache2",
    "previews",
    "@eadir",
    ".git",
    "node_modules",
    "$recycle.bin",
    "system volume information",
    "tools",
    "exiftool_files",
    "恢复jpg星标",
    "清理无星标raw",
}

_PICK_DIR_RE = re.compile(
    r"^(?:\d{1,3}[-_.\s]*)?(精选|出片|成片|精修|修图|选片|picks?|selects?|selected|favorites?|fav|keepers?)(?:[-_.\s]*(?:jpg|jpeg|raw|heif|导出|photos?))?$",
    re.I,
)
_EDIT_STEM_SUFFIX_RE = re.compile(r"(?:[-_](?:edit|edited|retouch|hdr|pano|已编辑|精修))+$", re.I)


def _detect_pick_scope(root: Path, rel_parts: tuple[str, ...]) -> tuple[bool, str]:
    """Return (is_inside_pick_folder, owning_parent_dir_norm) for subfolders matching pick-folder keywords."""
    for idx, part in enumerate(rel_parts):
        if _PICK_DIR_RE.match(part.strip()):
            parent_dir = root.joinpath(*rel_parts[:idx]) if idx > 0 else root
            return True, os.path.normpath(str(parent_dir)).rstrip("\\/").lower()
    return False, ""

CACHE_VERSION = 4
EXIFTOOL_BATCH_SIZE = 1000
EXIFTOOL_TAGS = [
    "-FileType",
    "-Make",
    "-Model",
    "-LensModel",
    "-LensID",
    "-Lens",
    "-LensSpec",
    "-FocalLength#",
    "-FocalLengthIn35mmFormat#",
    "-FNumber#",
    "-ISO#",
    "-DateTimeOriginal",
    "-SubSecTimeOriginal",
    "-CreateDate",
    "-ModifyDate",
    "-ImageWidth#",
    "-ImageHeight#",
    "-Orientation#",
    "-ReleaseMode",
    "-ReleaseMode2",
    "-ContinuousDrive",
    "-DriveMode",
    "-ShootingMode",
    "-SequenceNumber",
    "-SequenceImageNumber#",
    "-BurstUUID",
    "-ExposureBracketValue#",
    "-BracketShotNumber#",
    "-Rating#",
    "-RatingPercent#",
    "-StarRating#",
    "-Pick#",
    "-PickLabel#",
]


def _scalar_value(val: Any) -> Any:
    if isinstance(val, list):
        for item in val:
            if item not in (None, ""):
                return item
        return None
    return val


def _dir_prefix(path_str: str) -> str:
    norm = os.path.normpath(path_str).lower()
    return norm if norm.endswith(os.sep) else norm + os.sep


def _root_display_label(root: Path) -> str:
    name = root.name.strip()
    if name:
        return name
    if root.drive:
        return root.drive.rstrip(":\\/") or str(root)
    return str(root)


def _pick_tag(obj: dict[str, Any], suffix: str) -> Any:
    """Lookup tag regardless of ExifTool -G1 group prefix, deprioritizing thumbnail/preview IFDs."""
    if suffix in obj:
        v = _scalar_value(obj[suffix])
        if v not in (None, ""):
            return v
    target = ":" + suffix
    fallback = None
    for k, v in obj.items():
        if k.endswith(target):
            sv = _scalar_value(v)
            if sv not in (None, ""):
                low_k = k.lower()
                if low_k.startswith(("ifd1:", "previewifd:", "thumbnailifd:", "mpf")):
                    if fallback is None:
                        fallback = sv
                    continue
                return sv
    return fallback


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    if "/" in s:
        parts = s.split("/", 1)
        try:
            num = float(parts[0])
            den = float(parts[1])
            return num / den if den != 0 else None
        except ValueError:
            return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def _to_int(val: Any) -> Optional[int]:
    f = _to_float(val)
    if f is None:
        return None
    return int(round(f))


def _parse_rating_and_pick(obj: dict[str, Any]) -> tuple[int, int]:
    """Extract (max_rating 0..5, is_picked 0..1) from an ExifTool JSON record."""
    best = 0
    picked = 0
    for k, raw in obj.items():
        tag = k.split(":")[-1]
        if tag not in ("Rating", "StarRating", "RatingPercent", "Pick", "PickLabel"):
            continue
        vals = raw if isinstance(raw, list) else [raw]
        for v in vals:
            iv = _to_int(v)
            if iv is None:
                continue
            if tag == "Pick":
                if iv == 1:
                    picked = 1
            elif tag == "PickLabel":
                if iv == 3:
                    picked = 1
            elif tag == "RatingPercent":
                mapped = (
                    5 if iv >= 88
                    else 4 if iv >= 63
                    else 3 if iv >= 38
                    else 2 if iv >= 13
                    else 1 if iv >= 1
                    else 0
                )
                if mapped > best:
                    best = mapped
            else:
                if 1 <= iv <= 5 and iv > best:
                    best = iv
                elif iv > 5:
                    best = 5
    return best, picked


def _parse_exif_datetime(
    raw: Any, subsec_raw: Any = None
) -> tuple[Optional[str], Optional[int], Optional[float], int]:
    """Parse '2026:01:02 11:26:29' + SubSecTimeOriginal into ('YYYY-MM-DD', hour, epoch_float, has_sub)."""
    if raw is None:
        return None, None, None, 0
    s = str(raw).strip()
    m = re.match(r"^(\d{4})[:-](\d{2})[:-](\d{2})(?:[T\s](\d{2}):(\d{2})(?::(\d{2}))?)?", s)
    if not m:
        return None, None, None, 0
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 1990:
        return None, None, None, 0
    try:
        datetime(y, mo, d)
    except ValueError:
        return None, None, None, 0
    date_str = f"{y:04d}-{mo:02d}-{d:02d}"
    hour = int(m.group(4)) if m.group(4) is not None else None
    if hour is not None and not (0 <= hour <= 23):
        hour = None
    epoch_float: Optional[float] = None
    has_sub = 0
    if m.group(4) is not None and m.group(5) is not None:
        hh = int(m.group(4))
        mm = int(m.group(5))
        ss = int(m.group(6)) if m.group(6) is not None else 0
        try:
            # Treat EXIF wall-clock time as UTC for monotonic relative deltas free of host DST skew
            base_ep = datetime(y, mo, d, hh, mm, ss, tzinfo=timezone.utc).timestamp()
            digits = re.sub(r"\D", "", str(subsec_raw).strip()) if subsec_raw is not None else ""
            if digits:
                frac = float("0." + digits)
                epoch_float = round(base_ep + frac, 3)
                has_sub = 1
            else:
                epoch_float = float(int(base_ep))
        except ValueError:
            epoch_float = None
            has_sub = 0
    return date_str, hour, epoch_float, has_sub


def _compact_exif_record(obj: dict[str, Any]) -> dict[str, Any]:
    """Convert raw ExifTool JSON object into a compact cacheable metadata dict."""
    rating, pick = _parse_rating_and_pick(obj)
    date_str, hour, epoch_float, has_sub = None, None, None, 0
    for tag_name in ("DateTimeOriginal", "CreateDate", "ModifyDate"):
        cand_raw = _pick_tag(obj, tag_name)
        if not cand_raw:
            continue
        sub_raw = _pick_tag(obj, "SubSecTimeOriginal") if tag_name == "DateTimeOriginal" else None
        ds, hr, ep, hs = _parse_exif_datetime(cand_raw, sub_raw)
        if ds is not None:
            date_str, hour, epoch_float, has_sub = ds, hr, ep, hs
            break

    bu = str(_pick_tag(obj, "BurstUUID") or "").strip()
    seq_raw = _pick_tag(obj, "SequenceNumber")
    if seq_raw is None or str(seq_raw).strip() == "":
        seq_raw = _pick_tag(obj, "SequenceImageNumber")
    is_explicit_single_seq = str(seq_raw or "").strip().lower() == "single"
    bsn = _to_int(_pick_tag(obj, "BracketShotNumber"))
    ebv = _to_float(_pick_tag(obj, "ExposureBracketValue"))

    seq_num = 0
    if not is_explicit_single_seq:
        sq = _to_int(seq_raw)
        if sq is not None and sq >= 1:
            seq_num = sq
        elif bsn is not None and bsn >= 1:
            seq_num = bsn
    elif bsn is not None and bsn >= 1:
        seq_num = bsn

    drive_parts = [
        str(_pick_tag(obj, tag) or "").strip()
        for tag in ("ReleaseMode", "ReleaseMode2", "ContinuousDrive", "DriveMode", "ShootingMode")
    ]
    drive_text = " ".join(p for p in drive_parts if p).lower()
    negated_hdr = bool(re.search(r"\b(no|off|none)\s+(hdr|bracket)", drive_text) or re.search(r"(hdr|bracket)\s+(off|disabled|none)", drive_text))
    negated_cont = bool(re.search(r"\b(no|off|none)\s+(continuous|burst)", drive_text) or re.search(r"(continuous|burst)\s+(off|disabled|none)", drive_text))

    if (
        (not negated_hdr and ("bracket" in drive_text or "aeb" in drive_text or "hdr" in drive_text))
        or (bsn is not None and bsn >= 1)
        or (ebv is not None and ebv != 0.0)
    ):
        drive_mode = "bracket"
    elif (
        (not negated_cont and any(tok in drive_text for tok in ("continuous", "burst", "speed priority", "cont.", "hi+")))
        or (seq_num >= 1 and not is_explicit_single_seq)
    ):
        drive_mode = "burst"
    elif is_explicit_single_seq or any(tok in drive_text for tok in ("normal", "single", "self-timer", "remote")):
        drive_mode = "single"
    else:
        drive_mode = ""

    fn_raw = _to_float(_pick_tag(obj, "FNumber"))
    iso_raw = _to_int(_pick_tag(obj, "ISO"))

    return {
        "ft": str(_pick_tag(obj, "FileType") or "").strip(),
        "mk": str(_pick_tag(obj, "Make") or "").strip(),
        "md": str(_pick_tag(obj, "Model") or "").strip(),
        "lm": str(_pick_tag(obj, "LensModel") or "").strip(),
        "li": str(_pick_tag(obj, "LensID") or "").strip(),
        "ln": str(_pick_tag(obj, "Lens") or "").strip(),
        "ls": str(_pick_tag(obj, "LensSpec") or "").strip(),
        "fl": _to_float(_pick_tag(obj, "FocalLength")),
        "fl35": _to_float(_pick_tag(obj, "FocalLengthIn35mmFormat")),
        "fn": round(fn_raw, 1) if (fn_raw is not None and fn_raw > 0) else None,
        "iso": int(iso_raw) if (iso_raw is not None and iso_raw >= 1) else None,
        "w": _to_int(_pick_tag(obj, "ImageWidth")),
        "h": _to_int(_pick_tag(obj, "ImageHeight")),
        "or": _to_int(_pick_tag(obj, "Orientation")),
        "dt": date_str,
        "hr": hour,
        "ts": epoch_float,
        "sub": has_sub,
        "dm": drive_mode,
        "sq": seq_num,
        "bu": bu,
        "rt": rating,
        "pk": pick,
    }


def _run_exiftool_batch(exiftool_path: str, file_paths: list[str]) -> list[Optional[dict[str, Any]]]:
    """Invoke ExifTool via UTF-8 stdin argfile with '--' option terminator to avoid temp-path and injection bugs."""
    if not file_paths:
        return []
    safe_indices: list[int] = []
    safe_paths: list[str] = []
    for i, fp in enumerate(file_paths):
        if "\n" in fp or "\r" in fp:
            continue
        safe_indices.append(i)
        safe_paths.append(fp)
    if not safe_paths:
        return [None] * len(file_paths)

    stdin_payload = "--\n" + "\n".join(safe_paths) + "\n"
    cmd = [
        exiftool_path,
        "-fast",
        "-q",
        "-charset",
        "filename=UTF8",
        "-json",
        "-a",
        "-G1",
        *EXIFTOOL_TAGS,
        "-@",
        "-",
    ]
    results: list[Optional[dict[str, Any]]] = [None] * len(file_paths)
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
            **_subprocess_run_kwargs(),
        )
        if proc.returncode not in (0, 1) or not proc.stdout.strip():
            return results
        parsed = json.loads(proc.stdout)
        if not isinstance(parsed, list):
            return results
        if len(parsed) == len(safe_paths):
            for idx, item in zip(safe_indices, parsed):
                if isinstance(item, dict):
                    results[idx] = _compact_exif_record(item)
            return results
        by_src: dict[str, dict[str, Any]] = {}
        for item in parsed:
            if isinstance(item, dict):
                src = item.get("SourceFile")
                if src:
                    by_src[os.path.normpath(src).lower()] = item
        for idx, fp in zip(safe_indices, safe_paths):
            item = by_src.get(os.path.normpath(fp).lower())
            if item:
                results[idx] = _compact_exif_record(item)
        return results
    except Exception:
        return results


def _logical_stem(filename: str) -> str:
    """Map DSC00065.JPG, DSC00065.ARW, DSC00065.xmp, DSC00065.ARW.xmp -> 'dsc00065'."""
    p = Path(filename)
    ext = p.suffix.lower()
    if ext == ".xmp":
        inner = Path(p.stem)
        if inner.suffix.lower() in IMAGE_EXTS:
            return inner.stem.lower()
    return p.stem.lower()


def _should_exclude_dir(dirname: str, exclude_set: set[str]) -> bool:
    low = dirname.lower()
    if low.startswith("."):
        return True
    if low in exclude_set:
        return True
    return False


_YEAR_DIR_RE = re.compile(r"^(?:19|20)\d{2}(?:年)?$")


def _resolve_outing_parts(rel_parts: tuple[str, ...]) -> tuple[Optional[str], str]:
    """Extract logical outing name, unwrapping leading pure-year archive folders when deeper subfolders exist."""
    if not rel_parts:
        return None, ""
    parts = list(rel_parts)
    skipped_years: list[str] = []
    while len(parts) >= 2 and _YEAR_DIR_RE.match(parts[0].strip()):
        skipped_years.append(parts.pop(0))
    return parts[0], "/".join(skipped_years)


def _focal_close(p1: dict[str, Any], p2: dict[str, Any]) -> bool:
    """True when two shots match focal length within 2mm (or if focal metadata missing on either)."""
    if p1.get("fl35") is not None and p2.get("fl35") is not None:
        return abs(float(p1["fl35"]) - float(p2["fl35"])) <= 2.0
    if p1.get("fl_phys") is not None and p2.get("fl_phys") is not None:
        return abs(float(p1["fl_phys"]) - float(p2["fl_phys"])) <= 2.0
    return (p1.get("fl35") is None and p2.get("fl35") is None) and (
        p1.get("fl_phys") is None and p2.get("fl_phys") is None
    )


def _apply_burst_folding(photos: list[dict[str, Any]]) -> tuple[int, int]:
    """Three-tier precision burst & AEB folding:
    1) BurstUUID grouping
    2) Explicit hardware single-shot exemption + hardware burst/bracket sequence grouping
    3) Sub-second (<=0.65s) or integer same-second (dt==0s) fallback when drive mode unknown
    """
    for p in photos:
        p["burst_rep"] = 1
        p["burst_rating"] = int(p.get("rating", 0))
        p["burst_pick"] = int(p.get("pick", 0))

    burst_groups = 0
    burst_folded_shots = 0

    def _flush(group: list[dict[str, Any]]) -> None:
        nonlocal burst_groups, burst_folded_shots
        if len(group) <= 1:
            return
        burst_groups += 1
        burst_folded_shots += len(group) - 1
        max_r = max(int(g.get("rating", 0)) for g in group)
        max_p = max(int(g.get("pick", 0)) for g in group)
        rep = max(
            group,
            key=lambda g: (
                int(g.get("rating", 0)),
                int(g.get("pick", 0)),
                -float(g["ts"]) if g.get("ts") is not None else float("-inf"),
            ),
        )
        for g in group:
            if g is rep:
                g["burst_rep"] = 1
                g["burst_rating"] = max_r
                g["burst_pick"] = max_p
            else:
                g["burst_rep"] = 0
                g["burst_rating"] = int(g.get("rating", 0))
                g["burst_pick"] = int(g.get("pick", 0))

    # Pass 1: BurstUUID exact grouping
    handled_indices: set[int] = set()
    uuid_buckets: dict[tuple[str, str, str], list[tuple[int, dict[str, Any]]]] = {}
    for idx, p in enumerate(photos):
        bu = (p.get("burst_uuid") or "").strip()
        if bu:
            uuid_buckets.setdefault((p["outing"], p["camera"], bu), []).append((idx, p))
            handled_indices.add(idx)

    for items in uuid_buckets.values():
        items.sort(key=lambda x: (float(x[1].get("ts") or 0.0), x[1].get("stem", ""), x[0]))
        _flush([x[1] for x in items])

    # Pass 2: Hardware Drive Mode + SequenceNumber + SubSec fallback
    candidates = [
        (i, p)
        for i, p in enumerate(photos)
        if i not in handled_indices and p.get("ts") is not None
    ]
    candidates.sort(
        key=lambda item: (
            item[1]["outing"],
            item[1]["camera"],
            item[1]["lens"],
            float(item[1]["ts"]),
            int(item[1].get("seq") or 0),
            item[1].get("stem", ""),
            item[0],
        )
    )

    def _should_merge(prev: dict[str, Any], cur: dict[str, Any]) -> bool:
        if (
            cur["outing"] != prev["outing"]
            or cur["camera"] != prev["camera"]
            or cur["lens"] != prev["lens"]
            or not _focal_close(prev, cur)
        ):
            return False

        dt = float(cur["ts"]) - float(prev["ts"])
        if dt < 0.0:
            return False

        pdm = prev.get("drive_mode") or ""
        cdm = cur.get("drive_mode") or ""
        psq = int(prev.get("seq") or 0)
        csq = int(cur.get("seq") or 0)

        if pdm == "burst" and cdm == "burst":
            if psq >= 1 and csq >= 1:
                return dt <= 2.5 and csq > psq
            return dt <= 1.2

        if pdm == "bracket" and cdm == "bracket":
            if psq >= 1 and csq >= 1:
                return dt <= 4.0 and csq > psq
            return dt <= 3.0

        if pdm == "" and cdm == "":
            if int(prev.get("has_sub") or 0) == 1 and int(cur.get("has_sub") or 0) == 1:
                return dt <= 0.65
            return dt == 0.0

        return False

    cur_group: list[dict[str, Any]] = []
    for _, p in candidates:
        if (p.get("drive_mode") or "") == "single":
            _flush(cur_group)
            cur_group = []
            continue
        if not cur_group:
            cur_group = [p]
            continue
        if _should_merge(cur_group[-1], p):
            cur_group.append(p)
        else:
            _flush(cur_group)
            cur_group = [p]
    _flush(cur_group)

    return burst_groups, burst_folded_shots


def scan_libraries(
    photo_roots: list[Path],
    exiftool_path: str,
    normalizer: GearNormalizer,
    cache_path: Optional[Path] = None,
    exclude_folders: Optional[list[str]] = None,
    use_cache: bool = True,
    use_db: bool = True,
    explicit_catalog: Optional[str] = None,
    lang: str = "zh",
    pixcake_db_root: Optional[str] = None,
    pixpretty_db_root: Optional[str] = None,
    progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    extra_catalogs: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Scan all photo_roots read-only, deduplicate RAW+JPG+XMP, merge ratings, and fold bursts."""

    def _notify(payload: dict[str, Any]) -> None:
        if progress_callback:
            try:
                progress_callback(payload)
            except Exception:
                pass

    t0 = time.perf_counter()
    resolved_roots: list[Path] = []
    seen_roots: set[str] = set()
    for r in photo_roots:
        rp = r.resolve()
        k = str(rp).lower()
        if rp.is_dir() and k not in seen_roots:
            seen_roots.add(k)
            resolved_roots.append(rp)

    exclude_set = set(DEFAULT_EXCLUDE_DIRS)
    if exclude_folders:
        for item in exclude_folders:
            cleaned = item.strip().lower()
            if cleaned:
                exclude_set.add(cleaned)

    print(t(lang, "scan_start"))
    print(t(lang, "scan_roots", " | ".join(str(r) for r in resolved_roots)))
    _notify({"stage": "walk_start"})

    # 1. Walk directories & isolate interference
    scanned_files: list[dict[str, Any]] = []
    rendered_count = 0
    raw_count = 0
    xmp_count = 0
    skipped_videos = 0

    for root in resolved_roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not _should_exclude_dir(d, exclude_set))
            dp = Path(dirpath)
            rel_parts = dp.relative_to(root).parts
            for fn in filenames:
                ext = Path(fn).suffix.lower()
                if ext in VIDEO_EXTS:
                    skipped_videos += 1
                    continue
                if ext not in IMAGE_EXTS and ext not in SIDECAR_EXTS:
                    continue
                fp = dp / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                if ext in RENDERED_EXTS:
                    rendered_count += 1
                elif ext in RAW_EXTS:
                    raw_count += 1
                else:
                    xmp_count += 1
                top_sub, year_prefix = _resolve_outing_parts(rel_parts)
                in_pick_dir, pick_scope_dir = _detect_pick_scope(root, rel_parts)
                scanned_files.append(
                    {
                        "path": str(fp),
                        "norm_key": os.path.normpath(str(fp)).lower(),
                        "dir_norm": os.path.normpath(dirpath).rstrip("\\/").lower(),
                        "stem": _logical_stem(fn),
                        "ext": ext,
                        "mtime_ns": st.st_mtime_ns,
                        "size": st.st_size,
                        "root_name": _root_display_label(root),
                        "top_sub": top_sub,
                        "year_prefix": year_prefix,
                        "in_pick_dir": in_pick_dir,
                        "pick_scope_dir": pick_scope_dir,
                    }
                )

    print(
        t(
            lang,
            "scan_walk_done",
            rendered_count + raw_count + xmp_count,
            rendered_count,
            raw_count,
            xmp_count,
            skipped_videos,
        )
    )
    _notify(
        {
            "stage": "walk_done",
            "total_files": rendered_count + raw_count + xmp_count,
            "rendered": rendered_count,
            "raw": raw_count,
            "xmp": xmp_count,
            "skipped_videos": skipped_videos,
        }
    )

    # 2. Load incremental cache
    cache_entries: dict[str, dict[str, Any]] = {}
    if use_cache and cache_path and cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == CACHE_VERSION:
                raw_entries = loaded.get("entries", {})
                if isinstance(raw_entries, dict):
                    cache_entries = raw_entries
        except Exception:
            cache_entries = {}

    to_scan_idx: list[int] = []
    file_metas: list[Optional[dict[str, Any]]] = [None] * len(scanned_files)
    cache_hits = 0

    for idx, f in enumerate(scanned_files):
        ce = cache_entries.get(f["norm_key"])
        if isinstance(ce, dict) and ce.get("mtime_ns") == f["mtime_ns"] and ce.get("size") == f["size"] and isinstance(ce.get("meta"), dict):
            file_metas[idx] = ce["meta"]
            cache_hits += 1
        else:
            to_scan_idx.append(idx)

    print(t(lang, "scan_cache_hit", cache_hits, len(to_scan_idx)))
    _notify({"stage": "cache_hit", "hits": cache_hits, "to_scan": len(to_scan_idx)})

    # 3. Scan new/changed files via parallel ExifTool batches
    total_new = len(to_scan_idx)
    if total_new > 0:
        chunks = [
            to_scan_idx[start : min(start + EXIFTOOL_BATCH_SIZE, total_new)]
            for start in range(0, total_new, EXIFTOOL_BATCH_SIZE)
        ]
        max_workers = min(4, max(1, os.cpu_count() or 2), len(chunks))
        done_count = 0
        lock = threading.Lock()

        def _worker(batch_indices: list[int]) -> tuple[list[int], list[Optional[dict[str, Any]]]]:
            batch_paths = [scanned_files[i]["path"] for i in batch_indices]
            return batch_indices, _run_exiftool_batch(exiftool_path, batch_paths)

        if max_workers <= 1:
            for batch_indices in chunks:
                b_idx, results = _worker(batch_indices)
                done_count += len(b_idx)
                print(t(lang, "scan_exif_batch", done_count, total_new))
                _notify({"stage": "exif_progress", "done": done_count, "total": total_new})
                for idx, meta in zip(b_idx, results):
                    if meta is not None:
                        file_metas[idx] = meta
                        f = scanned_files[idx]
                        cache_entries[f["norm_key"]] = {"mtime_ns": f["mtime_ns"], "size": f["size"], "meta": meta}
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_worker, ch) for ch in chunks]
                for fut in as_completed(futs):
                    b_idx, results = fut.result()
                    with lock:
                        done_count += len(b_idx)
                        print(t(lang, "scan_exif_batch", done_count, total_new))
                        _notify({"stage": "exif_progress", "done": done_count, "total": total_new})
                    for idx, meta in zip(b_idx, results):
                        if meta is not None:
                            file_metas[idx] = meta
                            f = scanned_files[idx]
                            cache_entries[f["norm_key"]] = {"mtime_ns": f["mtime_ns"], "size": f["size"], "meta": meta}

    active_keys = {f["norm_key"] for f in scanned_files}
    root_prefixes = tuple(_dir_prefix(str(r)) for r in resolved_roots)
    pruned_cache = {
        k: v
        for k, v in cache_entries.items()
        if k in active_keys or not k.startswith(root_prefixes)
    }

    cache_dirty = (total_new > 0) or (len(pruned_cache) != len(cache_entries))
    if use_cache and cache_path and cache_dirty:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_c = cache_path.with_name(f".{cache_path.name}.{os.getpid()}.tmp")
            tmp_c.write_text(
                json.dumps({"version": CACHE_VERSION, "entries": pruned_cache}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_c, cache_path)
        except Exception:
            pass

    # 4. Read local photo software databases (fast live read)
    db_ratings: dict[tuple[str, str], tuple[int, int]] = {}
    db_labels: list[str] = []
    lock_warnings: list[str] = []
    db_warnings: list[str] = []
    if use_db:
        print(t(lang, "scan_db_start"))
        _notify({"stage": "db_start"})
        db_ratings, db_labels, lock_warnings, db_warnings = collect_all_software_ratings(
            resolved_roots,
            explicit_catalog=explicit_catalog,
            allowed_exts=IMAGE_EXTS,
            lang=lang,
            pixcake_db_root=pixcake_db_root,
            pixpretty_db_root=pixpretty_db_root,
            extra_catalogs=extra_catalogs,
        )

    # 5. Group by (dir_norm, stem) to deduplicate RAW + JPG + XMP
    groups: dict[tuple[str, str], list[tuple[dict[str, Any], Optional[dict[str, Any]]]]] = {}
    for f, m in zip(scanned_files, file_metas):
        key = (f["dir_norm"], f["stem"])
        groups.setdefault(key, []).append((f, m))

    # 5b. Recognize folder-based picks ("精选 / 出片 / picks / selects"): deduplicate copies & apply pick=1
    stem_to_nonpick: dict[str, list[tuple[str, str]]] = {}
    for gkey, gitems in groups.items():
        if any(not f.get("in_pick_dir") and f["ext"] in IMAGE_EXTS for f, _ in gitems):
            stem_to_nonpick.setdefault(gkey[1], []).append(gkey)

    pick_folder_keys: set[tuple[str, str]] = set()
    pick_keys_to_remove: list[tuple[str, str]] = []
    pick_folder_matched = 0
    for gkey, gitems in groups.items():
        pick_rep = next((f for f, _ in gitems if f.get("in_pick_dir") and f["ext"] in IMAGE_EXTS), None)
        if not pick_rep:
            continue
        scope_dir = pick_rep.get("pick_scope_dir", "")
        stem_raw = gkey[1]
        base_stem = _EDIT_STEM_SUFFIX_RE.sub("", stem_raw)
        cand_stems = [stem_raw] if base_stem == stem_raw else [stem_raw, base_stem]

        matched_target: Optional[tuple[str, str]] = None
        pick_meta = next((m for _, m in gitems if m), None)
        pick_dt = pick_meta.get("dt") if pick_meta else None
        pick_md = (pick_meta.get("md") or "").strip().lower() if pick_meta else ""
        for cs in cand_stems:
            cands_in_scope = [
                tk
                for tk in stem_to_nonpick.get(cs, [])
                if tk[0] == scope_dir or (scope_dir and tk[0].startswith(scope_dir + os.sep))
            ]
            if not cands_in_scope:
                continue
            exact_dir = [tk for tk in cands_in_scope if tk[0] == scope_dir]
            if exact_dir:
                matched_target = exact_dir[0]
            elif len(cands_in_scope) == 1:
                matched_target = cands_in_scope[0]
            elif pick_dt:
                for tk in cands_in_scope:
                    t_meta = next((m for _, m in groups.get(tk, []) if m), None)
                    if t_meta and t_meta.get("dt") == pick_dt and (not pick_md or (t_meta.get("md") or "").strip().lower() == pick_md):
                        matched_target = tk
                        break
            if matched_target is not None:
                break

        if matched_target is not None:
            pick_folder_keys.add(matched_target)
            pick_keys_to_remove.append(gkey)
            if gkey in db_ratings:
                dr_g, dp_g = db_ratings[gkey]
                db_ratings[matched_target] = merge_rating_pair(db_ratings.get(matched_target), dr_g, max(1, dp_g))
            for _, m in gitems:
                if m:
                    db_ratings[matched_target] = merge_rating_pair(
                        db_ratings.get(matched_target),
                        int(m.get("rt") or 0),
                        max(1, int(m.get("pk") or 0)),
                    )
            pick_folder_matched += 1
        else:
            pick_folder_keys.add(gkey)
            pick_folder_matched += 1

    for rk in pick_keys_to_remove:
        groups.pop(rk, None)

    if pick_folder_matched > 0:
        lbl = (
            f"精选目录 ({pick_folder_matched})"
            if lang != "en"
            else f"Pick Folders ({pick_folder_matched})"
        )
        db_labels.append(lbl)

    outing_origins: dict[str, set[tuple[str, str]]] = {}
    for (_, _), items in groups.items():
        has_img = any(f["ext"] in IMAGE_EXTS for f, _ in items)
        if not has_img:
            continue
        f0 = items[0][0]
        if f0["top_sub"]:
            outing_origins.setdefault(f0["top_sub"], set()).add((f0["root_name"], f0.get("year_prefix", "")))

    photos: list[dict[str, Any]] = []
    deduped_pairs = 0
    missing_exif_count = 0
    unknown_lens_count = 0
    rated_count = 0

    for (dnorm, stem), items in groups.items():
        img_items = [(f, m) for f, m in items if f["ext"] in IMAGE_EXTS]
        if not img_items:
            continue

        rendered_in_group = sum(1 for f, _ in img_items if f["ext"] in RENDERED_EXTS)
        raw_in_group = sum(1 for f, _ in img_items if f["ext"] in RAW_EXTS)
        if rendered_in_group > 0 and raw_in_group > 0:
            deduped_pairs += 1

        img_items.sort(key=lambda x: (0 if x[0]["ext"] in RENDERED_EXTS else 1, x[0]["ext"]))

        def _first_str(field: str) -> str:
            for _, m in img_items:
                if m and m.get(field):
                    return str(m[field])
            return ""

        def _first_num(field: str) -> Any:
            for _, m in img_items:
                if m and m.get(field) is not None:
                    return m[field]
            return None

        make = _first_str("mk")
        model = _first_str("md")
        lens_model = _first_str("lm")
        lens_id = _first_str("li")
        lens_tag = _first_str("ln")
        lens_spec = _first_str("ls")

        fl_phys_raw = _first_num("fl")
        fl_35_raw = _first_num("fl35")
        fnum_raw = _first_num("fn")
        iso_raw = _first_num("iso")
        width = _first_num("w")
        height = _first_num("h")
        orient_num = _first_num("or")

        drive_mode = _first_str("dm")
        seq_num = int(_first_num("sq") or 0)
        burst_uuid = _first_str("bu")

        date_str = None
        hour = None
        ts_val = None
        has_sub = 0
        for _, m in img_items:
            if m and m.get("dt"):
                date_str = m["dt"]
                hour = m.get("hr")
                ts_val = m.get("ts")
                has_sub = int(m.get("sub") or 0)
                break

        f_rep = img_items[0][0]
        if not date_str:
            folder_cand = f_rep["top_sub"] or Path(f_rep["dir_norm"]).name
            dm = re.match(r"^(\d{4})-(\d{2})-(\d{2})", folder_cand)
            if dm:
                try:
                    datetime(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
                    date_str = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}"
                except ValueError:
                    date_str = None
            if not date_str:
                try:
                    dt_obj = datetime.fromtimestamp(f_rep["mtime_ns"] / 1e9)
                    date_str = dt_obj.strftime("%Y-%m-%d")
                    if hour is None:
                        hour = dt_obj.hour
                except (OSError, OverflowError, ValueError):
                    date_str = datetime.now().strftime("%Y-%m-%d")

        if hour is None:
            hour = 12

        best_rating, best_pick = 0, 0
        for _, m in items:
            if m:
                best_rating, best_pick = merge_rating_pair(
                    (best_rating, best_pick),
                    int(m.get("rt") or 0),
                    int(m.get("pk") or 0),
                )
        if (dnorm, stem) in db_ratings:
            dr, dp = db_ratings[(dnorm, stem)]
            best_rating, best_pick = merge_rating_pair((best_rating, best_pick), dr, dp)
        if (dnorm, stem) in pick_folder_keys:
            best_rating, best_pick = merge_rating_pair((best_rating, best_pick), 0, 1)

        if best_rating >= 1 or best_pick == 1:
            rated_count += 1

        if not make and not model and fl_phys_raw is None:
            missing_exif_count += 1

        cam_name, gear_type, crop_factor = normalizer.normalize_camera(make, model)
        lens_name = normalizer.normalize_lens(
            lens_model, lens_id, lens_tag, lens_spec, gear_type=gear_type, camera_name=cam_name
        )
        if not lens_name:
            unknown_lens_count += 1

        fl_35, fl_phys = normalizer.compute_focal_lengths(fl_phys_raw, fl_35_raw, crop_factor)
        orient = normalizer.compute_orientation(width, height, orient_num)

        if f_rep["top_sub"]:
            top_sub = f_rep["top_sub"]
            origins = outing_origins.get(top_sub, set())
            if len(origins) > 1:
                distinct_roots = {r for r, _ in origins}
                parts = []
                if len(distinct_roots) > 1:
                    parts.append(f_rep["root_name"])
                if f_rep.get("year_prefix"):
                    parts.append(f_rep["year_prefix"])
                parts.append(top_sub)
                outing_name = "/".join(parts)
            else:
                outing_name = top_sub
        else:
            outing_name = date_str

        photos.append(
            {
                "date": date_str,
                "hour": int(hour),
                "ts": ts_val,
                "has_sub": has_sub,
                "stem": stem,
                "drive_mode": drive_mode,
                "seq": seq_num,
                "burst_uuid": burst_uuid,
                "outing": outing_name,
                "root": f_rep["root_name"],
                "camera": cam_name,
                "lens": lens_name,
                "gear_type": gear_type,
                "fl35": fl_35,
                "fl_phys": fl_phys,
                "fnum": round(float(fnum_raw), 1) if (fnum_raw is not None and float(fnum_raw) > 0) else None,
                "iso": int(iso_raw) if (iso_raw is not None and int(iso_raw) >= 1) else None,
                "rating": best_rating,
                "pick": best_pick,
                "orient": orient,
            }
        )

    # 6. Fold burst & AEB sequences via 3-tier precision engine
    burst_groups, burst_folded_shots = _apply_burst_folding(photos)

    elapsed = time.perf_counter() - t0
    pct = (rated_count / len(photos) * 100.0) if photos else 0.0
    print(t(lang, "build_summary", len(photos), deduped_pairs, rated_count, pct, elapsed))
    _notify({"stage": "done", "logical_photos": len(photos), "elapsed_sec": round(elapsed, 2)})

    return {
        "photos": photos,
        "health": {
            "logical_photos": len(photos),
            "rendered_files": rendered_count,
            "raw_files": raw_count,
            "xmp_files": xmp_count,
            "deduped_pairs": deduped_pairs,
            "burst_groups": burst_groups,
            "burst_folded_shots": burst_folded_shots,
            "skipped_videos": skipped_videos,
            "missing_exif": missing_exif_count,
            "unknown_lens": unknown_lens_count,
            "rated_photos": rated_count,
            "db_sources": db_labels,
            "lock_warnings": lock_warnings,
            "db_warnings": db_warnings,
            "scanned_roots": [str(r) for r in resolved_roots],
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "elapsed_sec": round(elapsed, 2),
        },
    }


def _update_gear_bucket(
    buckets: dict[str, dict[str, Any]],
    date_sets: dict[str, set[str]],
    name: str,
    gear_type: str,
    date_str: str,
    is_raw_keeper: bool,
    is_rep: bool,
    is_folded_keeper: bool,
) -> None:
    if name not in buckets:
        buckets[name] = {
            "gear_type": gear_type or "camera",
            "raw_shots": 0,
            "raw_keepers": 0,
            "folded_shots": 0,
            "folded_keepers": 0,
            "first_date": date_str,
            "last_date": date_str,
            "active_days": 0,
        }
        date_sets[name] = set()
    entry = buckets[name]
    entry["raw_shots"] += 1
    if is_raw_keeper:
        entry["raw_keepers"] += 1
    if is_rep:
        entry["folded_shots"] += 1
        if is_folded_keeper:
            entry["folded_keepers"] += 1
    if date_str:
        date_sets[name].add(date_str)
        if not entry["first_date"] or date_str < entry["first_date"]:
            entry["first_date"] = date_str
        if not entry["last_date"] or date_str > entry["last_date"]:
            entry["last_date"] = date_str


def aggregate_gear_usage_snapshot(
    photos: list[dict[str, Any]],
    scanned_roots: list[str],
    source_mode: str = "scan",
) -> dict[str, Any]:
    """Aggregate normalized camera and lens shot/keeper metrics from scanned photos."""
    raw_shots = 0
    raw_keepers = 0
    folded_shots = 0
    folded_keepers = 0
    cameras: dict[str, dict[str, Any]] = {}
    cam_dates: dict[str, set[str]] = {}
    lenses: dict[str, dict[str, Any]] = {}
    lens_dates: dict[str, set[str]] = {}

    for p in photos:
        raw_shots += 1
        is_raw_keeper = int(p.get("rating", 0)) >= 1 or int(p.get("pick", 0)) == 1
        if is_raw_keeper:
            raw_keepers += 1
        is_rep = int(p.get("burst_rep", 1)) == 1
        is_folded_keeper = int(p.get("burst_rating", p.get("rating", 0))) >= 1 or int(
            p.get("burst_pick", p.get("pick", 0))
        ) == 1
        if is_rep:
            folded_shots += 1
            if is_folded_keeper:
                folded_keepers += 1

        cam_name = str(p.get("camera") or "").strip()
        lens_name = str(p.get("lens") or "").strip()
        gear_type = str(p.get("gear_type") or "camera")
        date_str = str(p.get("date") or "").strip()

        if cam_name and cam_name != "Unknown Camera":
            _update_gear_bucket(
                cameras, cam_dates, cam_name, gear_type, date_str, is_raw_keeper, is_rep, is_folded_keeper
            )
        if lens_name:
            _update_gear_bucket(
                lenses, lens_dates, lens_name, gear_type, date_str, is_raw_keeper, is_rep, is_folded_keeper
            )

    for name, dates in cam_dates.items():
        cameras[name]["active_days"] = len(dates)
    for name, dates in lens_dates.items():
        lenses[name]["active_days"] = len(dates)

    return {
        "version": 1,
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "roots": [str(r) for r in scanned_roots],
        "source_mode": source_mode,
        "totals": {
            "raw": {"shots": raw_shots, "keepers": raw_keepers},
            "folded": {"shots": folded_shots, "keepers": folded_keepers},
        },
        "cameras": cameras,
        "lenses": lenses,
    }


def build_snapshot_from_exif_cache(
    cache_path: Path,
    normalizer: Optional[GearNormalizer] = None,
    photo_roots: Optional[list[Path]] = None,
    exclude_folders: Optional[list[str]] = None,
) -> Optional[dict[str, Any]]:
    """Build baseline gear usage snapshot from exif_cache.json applying identical root/exclude/dedup/burst rules."""
    normalizer = normalizer or GearNormalizer()
    cp = Path(cache_path)
    if not cp.is_file():
        return None
    try:
        loaded = json.loads(cp.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            return None
        if "version" in loaded and loaded.get("version") != CACHE_VERSION:
            return None
        entries = loaded.get("entries", {})
    except Exception:
        return None
    if not isinstance(entries, dict) or not entries:
        return None

    norm_roots: list[str] = []
    for r in photo_roots or []:
        raw_r = os.path.normpath(str(Path(r).resolve()))
        is_win_drive_root = os.name == "nt" and len(raw_r) == 3 and raw_r[1:] == ":\\"
        if os.name == "nt" and len(raw_r) == 2 and raw_r[1] == ":":
            rs = (raw_r + os.sep).lower()
        elif is_win_drive_root or len(raw_r) <= 1:
            rs = raw_r.lower()
        else:
            rs = raw_r.rstrip("\\/").lower()
        if rs and rs not in norm_roots:
            norm_roots.append(rs)

    exclude_set = set(DEFAULT_EXCLUDE_DIRS)
    for item in exclude_folders or []:
        cleaned = str(item).strip().lower()
        if cleaned:
            exclude_set.add(cleaned)

    groups: dict[tuple[str, str], list[tuple[str, str, dict[str, Any]]]] = {}
    for raw_path, rec in entries.items():
        if not isinstance(rec, dict):
            continue
        meta = rec.get("meta")
        if not isinstance(meta, dict):
            continue
        ft = str(meta.get("ft") or "").upper()
        if ft == "XMP":
            continue
        norm_file = os.path.normpath(str(raw_path)).lower()
        p_obj = Path(norm_file)
        ext = p_obj.suffix.lower()
        if ext not in IMAGE_EXTS:
            continue

        matched_root = ""
        if norm_roots:
            for r_prefix in norm_roots:
                check_prefix = r_prefix if r_prefix.endswith(os.sep) else (r_prefix + os.sep)
                if norm_file == r_prefix or norm_file.startswith(check_prefix):
                    matched_root = r_prefix
                    break
            if not matched_root:
                continue

        parent_norm = os.path.normpath(str(p_obj.parent)).lower()
        dir_norm = parent_norm if (len(parent_norm) <= 1 or (os.name == "nt" and len(parent_norm) == 3 and parent_norm[1:] == ":\\")) else parent_norm.rstrip("\\/")
        rel_parts: tuple[str, ...]
        if matched_root:
            rel_str = os.path.relpath(parent_norm, matched_root)
            rel_parts = tuple(part for part in Path(rel_str).parts if part not in (".", ""))
            if any(_should_exclude_dir(part, exclude_set) for part in rel_parts if part and part != os.sep):
                continue
        else:
            # Without configured roots, avoid filtering arbitrary OS/drive ancestors above photo folders
            rel_parts = (p_obj.parent.name,) if p_obj.parent.name else ()

        top_sub, _ = _resolve_outing_parts(rel_parts)
        stem = _logical_stem(p_obj.name)
        groups.setdefault((dir_norm, stem), []).append((ext, top_sub or p_obj.parent.name, meta))

    if not groups:
        return None

    photos: list[dict[str, Any]] = []
    for (dir_norm, stem), items in groups.items():
        items.sort(key=lambda x: (0 if x[0] in RENDERED_EXTS else 1, x[0]))

        def _fstr(field: str) -> str:
            for _, _, m in items:
                if m.get(field):
                    return str(m[field])
            return ""

        def _fnum(field: str) -> Any:
            for _, _, m in items:
                if m.get(field) is not None:
                    return m[field]
            return None

        make = _fstr("mk")
        model = _fstr("md")
        cam_name, gear_type, crop_factor = normalizer.normalize_camera(make, model)
        lens_name = normalizer.normalize_lens(
            _fstr("lm"),
            _fstr("li"),
            _fstr("ln"),
            _fstr("ls"),
            gear_type=gear_type,
            camera_name=cam_name,
        )
        fl_35, fl_phys = normalizer.compute_focal_lengths(_fnum("fl"), _fnum("fl35"), crop_factor)
        best_rating, best_pick = 0, 0
        for _, _, m in items:
            best_rating, best_pick = merge_rating_pair(
                (best_rating, best_pick),
                int(m.get("rt") or 0),
                int(m.get("pk") or 0),
            )
        date_str = _fstr("dt")
        if not date_str:
            mtime_ns = items[0][2].get("mtime_ns")
            if mtime_ns is not None:
                try:
                    date_str = datetime.fromtimestamp(float(mtime_ns) / 1e9).strftime("%Y-%m-%d")
                except (OSError, OverflowError, ValueError):
                    date_str = ""
        photos.append(
            {
                "date": date_str,
                "hour": int(_fnum("hr") if _fnum("hr") is not None else 12),
                "ts": _fnum("ts"),
                "has_sub": int(_fnum("sub") or 0),
                "stem": stem,
                "drive_mode": _fstr("dm"),
                "seq": int(_fnum("sq") or 0),
                "burst_uuid": _fstr("bu"),
                "outing": items[0][1] or Path(dir_norm).name,
                "camera": cam_name,
                "lens": lens_name,
                "gear_type": gear_type,
                "fl35": fl_35,
                "fl_phys": fl_phys,
                "rating": best_rating,
                "pick": best_pick,
            }
        )

    _apply_burst_folding(photos)
    roots_out = [str(Path(r).resolve()) for r in (photo_roots or [])]
    return aggregate_gear_usage_snapshot(photos, scanned_roots=roots_out, source_mode="cache_fallback")
