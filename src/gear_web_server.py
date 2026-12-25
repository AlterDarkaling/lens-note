"""Localhost loopback HTTP microservice for interactive browser-based Gear Ledger workbench."""

from __future__ import annotations

import hmac
import json
import math
import secrets
import threading
import uuid
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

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
    GEAR_STATUSES,
    build_gear_payload,
    build_gear_report_html,
    ignore_exif_item,
    load_gear_ledger,
    load_gear_snapshot,
    normalize_ledger_item,
    render_gear_html_string,
    restore_ignored_exif_keys,
    save_gear_ledger,
    sync_snapshot_to_ledger,
    upsert_manual_item,
)
from .gear_normalizer import GearNormalizer
from .version import APP_VERSION


_MAX_BODY_BYTES = 8 * 1024 * 1024
_MAX_IMPORT_ITEMS = 5000
_MAX_IMPORT_IGNORED = 5000


def _validate_optional_price(val: Any) -> tuple[bool, Optional[float]]:
    if val is None or val == "":
        return True, None
    if isinstance(val, bool):
        return False, None
    try:
        num = float(val)
    except (TypeError, ValueError, OverflowError):
        return False, None
    if not math.isfinite(num) or num < 0.0:
        return False, None
    return True, round(num, 2)


def _validate_optional_date(val: Any) -> tuple[bool, str]:
    if val is None:
        return True, ""
    if not isinstance(val, str):
        return False, ""
    s = val.strip()
    if not s:
        return True, ""
    if s.isdigit():
        if len(s) != 8:
            return False, ""
        try:
            return True, datetime.strptime(s, "%Y%m%d").strftime("%Y/%m/%d")
        except ValueError:
            return False, ""
    for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
        try:
            return True, datetime.strptime(s, fmt).strftime("%Y/%m/%d")
        except ValueError:
            continue
    return False, ""


def _validate_nonneg_int(val: Any) -> tuple[bool, int]:
    if val is None or val == "":
        return True, 0
    if isinstance(val, bool):
        return False, 0
    if isinstance(val, int):
        return (True, val) if val >= 0 else (False, 0)
    if isinstance(val, float) and math.isfinite(val) and val.is_integer() and val >= 0:
        return True, int(val)
    if isinstance(val, str) and val.strip().isdigit():
        return True, int(val.strip())
    return False, 0


class GearWebServer:
    """Thread-safe 127.0.0.1 HTTP microservice hosting the interactive Gear Workbench."""

    def __init__(
        self,
        project_root: Optional[Path] = None,
        default_lang: str = "zh",
        default_theme: str = "auto",
        on_ledger_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        self.project_root = Path(project_root).resolve() if project_root is not None else None
        self.default_lang = "en" if default_lang == "en" else "zh"
        self.default_theme = default_theme or "auto"
        self.on_ledger_changed = on_ledger_changed

        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._token = secrets.token_urlsafe(24)
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def token(self) -> str:
        return self._token

    @property
    def is_running(self) -> bool:
        return self._httpd is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> Optional[int]:
        if self._httpd is None:
            return None
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        p = self.port
        if p is None:
            return ""
        return f"http://127.0.0.1:{p}"

    @property
    def launch_url(self) -> str:
        if not self.is_running:
            return ""
        return f"{self.base_url}/?token={self._token}"

    def _build_normalizer(self) -> GearNormalizer:
        try:
            aliases = get_aliases_path(self.project_root)
            user_aliases = get_user_aliases_path(self.project_root)
            return GearNormalizer(aliases if aliases.is_file() else None, user_aliases if user_aliases.is_file() else None)
        except Exception:
            return GearNormalizer()

    def _load_effective_snapshot(self, normalizer: Optional[GearNormalizer]) -> Optional[dict[str, Any]]:
        norm = normalizer or GearNormalizer()
        snap_path = get_gear_snapshot_path(self.project_root)
        snap = load_gear_snapshot(snap_path)
        if snap is None:
            cache_path = get_cache_path(self.project_root)
            if cache_path.is_file():
                cfg_roots: Optional[list[Path]] = None
                cfg_excl: Optional[list[str]] = None
                cfg_path = get_config_path(self.project_root)
                if cfg_path.is_file():
                    try:
                        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                        if isinstance(cfg, dict):
                            if isinstance(cfg.get("PhotoRoots"), list):
                                cfg_roots = [Path(r) for r in cfg["PhotoRoots"] if isinstance(r, str) and r.strip()]
                            if isinstance(cfg.get("ExcludeFolders"), list):
                                cfg_excl = [e for e in cfg["ExcludeFolders"] if isinstance(e, str) and e.strip()]
                    except Exception:
                        pass
                snap = build_snapshot_from_exif_cache(cache_path, normalizer=norm, photo_roots=cfg_roots, exclude_folders=cfg_excl)
        return snap

    def sync_snapshot(
        self,
        snapshot: Optional[dict[str, Any]],
        normalizer: Optional[GearNormalizer] = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        """Thread-safe snapshot sync helper for desktop GUI callers sharing gear_ledger.json."""
        with self._lock:
            norm = normalizer or self._build_normalizer()
            ledger_path = get_gear_ledger_path(self.project_root)
            ledger = load_gear_ledger(ledger_path, strict=True)
            eff_snap = snapshot if snapshot is not None else self._load_effective_snapshot(norm)
            synced, counts = sync_snapshot_to_ledger(ledger, eff_snap, normalizer=norm)
            save_gear_ledger(ledger_path, synced)
            return synced, counts

    def _build_state_response_unlocked(self, normalizer: Optional[GearNormalizer] = None) -> dict[str, Any]:
        norm = normalizer or self._build_normalizer()
        ledger_path = get_gear_ledger_path(self.project_root)
        ledger = load_gear_ledger(ledger_path)
        snap = self._load_effective_snapshot(norm)
        report = build_gear_payload(ledger, snap, mode="folded", normalizer=norm)
        return {
            "ok": True,
            "server": {
                "version": APP_VERSION,
                "connected": True,
                "ledger_updated_at": ledger.get("updated_at") or "",
            },
            "config": {
                "default_lang": self.default_lang,
                "default_theme": self.default_theme,
            },
            "ledger": ledger,
            "snapshot": {
                "scanned_at": report.get("scanned_at", ""),
                "source_mode": report.get("source_mode", ""),
                "totals": report.get("totals", {}),
                "available_exif_links": report.get("available_exif_links", {"cameras": [], "lenses": []}),
            },
            "report": report,
        }

    def _notify_changed(self) -> None:
        if callable(self.on_ledger_changed):
            try:
                self.on_ledger_changed()
            except Exception:
                pass

    def _check_stale_unlocked(self, body: dict[str, Any], ledger: dict[str, Any]) -> Optional[dict[str, Any]]:
        if "base_updated_at" not in body or body["base_updated_at"] is None:
            return None
        base_ts = body["base_updated_at"]
        if not isinstance(base_ts, str):
            return {"ok": False, "error": "invalid_base_updated_at"}
        cur_ts = str(ledger.get("updated_at") or "")
        if cur_ts and base_ts != cur_ts:
            return {
                "ok": False,
                "error": "stale",
                "ledger_updated_at": cur_ts,
            }
        return None

    def start(self) -> str:
        """Start the local HTTP microservice on 127.0.0.1 with an ephemeral port."""
        with self._lifecycle_lock:
            if self.is_running:
                return self.launch_url
            self._token = secrets.token_urlsafe(24)
            return self._start_unlocked()

    def _start_unlocked(self) -> str:
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 10

            def version_string(self) -> str:
                return "lens-note"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _allowed_hosts(self) -> set[str]:
                p = owner.port
                return {f"127.0.0.1:{p}", f"localhost:{p}"}

            def _is_valid_host(self) -> bool:
                host = (self.headers.get("Host") or "").strip().lower()
                return host in self._allowed_hosts()

            def _is_valid_origin(self) -> bool:
                p = owner.port
                allowed = {f"http://127.0.0.1:{p}", f"http://localhost:{p}"}
                origin = (self.headers.get("Origin") or "").strip().rstrip("/").lower()
                if origin:
                    return origin in allowed
                referer = (self.headers.get("Referer") or "").strip().lower()
                if referer:
                    return any(referer.startswith(a + "/") or referer == a for a in allowed)
                return True

            def _token_from_cookie(self) -> str:
                raw_cookie = self.headers.get("Cookie") or ""
                if not raw_cookie:
                    return ""
                jar = cookies.SimpleCookie()
                try:
                    jar.load(raw_cookie)
                except Exception:
                    return ""
                morsel = jar.get("ln_token")
                return morsel.value if morsel is not None else ""

            def _check_token(self, allow_query: bool = False, allow_cookie: bool = False) -> bool:
                hdr = (self.headers.get("X-LensNote-Token") or "").strip()
                if hdr and hmac.compare_digest(hdr, owner._token):
                    return True
                if allow_query:
                    qs = parse_qs(urlparse(self.path).query)
                    qtok = (qs.get("token") or [""])[0].strip()
                    if qtok and hmac.compare_digest(qtok, owner._token):
                        return True
                if allow_cookie:
                    ctok = self._token_from_cookie().strip()
                    if ctok and hmac.compare_digest(ctok, owner._token):
                        return True
                return False

            def _send_json(self, code: int, payload: dict[str, Any], close: bool = False) -> None:
                raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if close:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(raw)

            def _send_html(self, code: int, html: str, set_cookie: bool = False) -> None:
                raw = html.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                )
                if set_cookie:
                    self.send_header("Set-Cookie", f"ln_token={owner._token}; HttpOnly; SameSite=Strict; Path=/")
                self.end_headers()
                self.wfile.write(raw)

            def _read_json_body(self) -> tuple[int, Optional[dict[str, Any]]]:
                te = (self.headers.get("Transfer-Encoding") or "").lower()
                if "chunked" in te:
                    return 411, None
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    return 400, None
                if length < 0:
                    return 400, None
                if length > _MAX_BODY_BYTES:
                    return 413, None
                if length == 0:
                    return 200, {}
                raw = self.rfile.read(length)
                if len(raw) != length:
                    return 400, None
                try:
                    obj = json.loads(raw.decode("utf-8"))
                    return (200, obj) if isinstance(obj, dict) else (400, None)
                except Exception:
                    return 400, None

            def do_GET(self) -> None:  # noqa: N802
                try:
                    if not self._is_valid_host():
                        self._send_json(403, {"ok": False, "error": "invalid_host"})
                        return
                    parsed = urlparse(self.path)
                    path = parsed.path

                    if path == "/favicon.ico":
                        self.send_response(204)
                        self.send_header("Content-Length", "0")
                        self.send_header("Cache-Control", "max-age=86400")
                        self.end_headers()
                        return

                    if path == "/":
                        if not self._check_token(allow_query=True, allow_cookie=True):
                            self._send_json(403, {"ok": False, "error": "invalid_token"})
                            return
                        with owner._lock:
                            norm = owner._build_normalizer()
                            ledger = load_gear_ledger(get_gear_ledger_path(owner.project_root))
                            snap = owner._load_effective_snapshot(norm)
                            html = render_gear_html_string(
                                ledger=ledger,
                                snapshot=snap,
                                template_path=get_gear_template_path(owner.project_root),
                                default_lang=owner.default_lang,
                                mode="folded",
                                runtime={
                                    "mode": "workbench",
                                    "token": owner._token,
                                    "apiBase": "",
                                    "defaultTheme": owner.default_theme,
                                },
                                normalizer=norm,
                            )
                        self._send_html(200, html, set_cookie=True)
                        return

                    if path == "/api/ping":
                        if not self._check_token(allow_query=False, allow_cookie=True):
                            self._send_json(403, {"ok": False, "error": "invalid_token"})
                            return
                        with owner._lock:
                            ledger = load_gear_ledger(get_gear_ledger_path(owner.project_root))
                            updated_at = str(ledger.get("updated_at") or "")
                        self._send_json(200, {"ok": True, "ledger_updated_at": updated_at})
                        return

                    if path == "/api/state":
                        if not self._check_token(allow_query=False, allow_cookie=True):
                            self._send_json(403, {"ok": False, "error": "invalid_token"})
                            return
                        with owner._lock:
                            state = owner._build_state_response_unlocked()
                        self._send_json(200, state)
                        return

                    self._send_json(404, {"ok": False, "error": "not_found"})
                except Exception:
                    try:
                        self._send_json(500, {"ok": False, "error": "internal_error"}, close=True)
                    except Exception:
                        pass

            def do_POST(self) -> None:  # noqa: N802
                try:
                    if not self._is_valid_host() or not self._is_valid_origin():
                        self._send_json(403, {"ok": False, "error": "invalid_origin"}, close=True)
                        return
                    if not self._check_token(allow_query=False, allow_cookie=False):
                        self._send_json(403, {"ok": False, "error": "invalid_token"}, close=True)
                        return

                    parsed = urlparse(self.path)
                    path = parsed.path
                    status_code, body = self._read_json_body()
                    if body is None:
                        err = "payload_too_large" if status_code == 413 else ("length_required" if status_code == 411 else "invalid_json")
                        self._send_json(status_code, {"ok": False, "error": err}, close=True)
                        return

                    if path == "/api/ledger/item":
                        self._handle_upsert_item(body)
                    elif path == "/api/ledger/delete":
                        self._handle_delete_item(body)
                    elif path == "/api/ledger/restore-ignored":
                        self._handle_restore_ignored(body)
                    elif path == "/api/ledger/sync":
                        self._handle_sync(body)
                    elif path == "/api/ledger/settings":
                        self._handle_settings(body)
                    elif path == "/api/export-html":
                        self._handle_export_html(body)
                    elif path == "/api/import-json":
                        self._handle_import_json(body)
                    else:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                except Exception:
                    try:
                        self._send_json(500, {"ok": False, "error": "internal_error"}, close=True)
                    except Exception:
                        pass

            def _handle_upsert_item(self, body: dict[str, Any]) -> None:
                ok_p, clean_p = _validate_optional_price(body.get("purchase_price"))
                if "purchase_price" in body and not ok_p:
                    self._send_json(400, {"ok": False, "error": "invalid_price"})
                    return
                ok_v, clean_v = _validate_optional_price(body.get("current_value"))
                if "current_value" in body and not ok_v:
                    self._send_json(400, {"ok": False, "error": "invalid_price"})
                    return
                ok_pd, clean_pd = _validate_optional_date(body.get("purchase_date"))
                if "purchase_date" in body and not ok_pd:
                    self._send_json(400, {"ok": False, "error": "invalid_date"})
                    return
                ok_sd, clean_sd = _validate_optional_date(body.get("sold_date"))
                if "sold_date" in body and not ok_sd:
                    self._send_json(400, {"ok": False, "error": "invalid_date"})
                    return
                for sf in ("id", "name", "notes", "category", "status", "allocation_mode"):
                    if sf in body and body[sf] is not None and not isinstance(body[sf], str):
                        self._send_json(400, {"ok": False, "error": f"invalid_{sf}"})
                        return
                ok_cs, clean_cs = _validate_nonneg_int(body.get("custom_shots"))
                if "custom_shots" in body and not ok_cs:
                    self._send_json(400, {"ok": False, "error": "invalid_shots"})
                    return
                ok_ck, clean_ck = _validate_nonneg_int(body.get("custom_keepers"))
                if "custom_keepers" in body and not ok_ck:
                    self._send_json(400, {"ok": False, "error": "invalid_shots"})
                    return

                with owner._lock:
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        ledger = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        self._send_json(503, {"ok": False, "error": "ledger_read_error"})
                        return
                    stale = owner._check_stale_unlocked(body, ledger)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return

                    item_id = (body.get("id") or "").strip()
                    existing = next((it for it in (ledger.get("items") or []) if it.get("id") == item_id), None)

                    if existing is not None:
                        if existing.get("ignored"):
                            self._send_json(409, {"ok": False, "error": "item_ignored"})
                            return
                        merged = dict(existing)
                        is_exif = merged.get("source") in ("exif_camera", "exif_lens")
                        if not is_exif and "name" in body:
                            nm = (body.get("name") or "").strip()[:200]
                            if not nm:
                                self._send_json(400, {"ok": False, "error": "empty_name"})
                                return
                            merged["name"] = nm
                        if not is_exif and "category" in body and body["category"] in GEAR_CATEGORIES:
                            merged["category"] = body["category"]
                        if "status" in body and body["status"] in GEAR_STATUSES:
                            merged["status"] = body["status"]
                        if "purchase_price" in body:
                            merged["purchase_price"] = clean_p
                        if "current_value" in body:
                            merged["current_value"] = clean_v
                        if "purchase_date" in body:
                            merged["purchase_date"] = clean_pd
                        if "sold_date" in body:
                            merged["sold_date"] = clean_sd
                        if merged["status"] == "sold" and merged.get("purchase_date") and merged.get("sold_date"):
                            if merged["sold_date"] < merged["purchase_date"]:
                                self._send_json(400, {"ok": False, "error": "sold_before_purchase"})
                                return
                        if "notes" in body:
                            merged["notes"] = (body.get("notes") or "")[:500].strip()
                        if not is_exif:
                            if "allocation_mode" in body:
                                merged["allocation_mode"] = body["allocation_mode"]
                            if "linked_exif_keys" in body:
                                raw_links = body["linked_exif_keys"]
                                if not isinstance(raw_links, list):
                                    self._send_json(400, {"ok": False, "error": "invalid_linked_exif_keys"})
                                    return
                                clean_links = [
                                    str(x).strip()
                                    for x in raw_links
                                    if isinstance(x, str) and str(x).strip().startswith(("camera:", "lens:"))
                                ]
                                merged["linked_exif_keys"] = clean_links[:1]
                            if "custom_shots" in body:
                                merged["custom_shots"] = clean_cs
                            if "custom_keepers" in body:
                                merged["custom_keepers"] = clean_ck
                            if int(merged.get("custom_keepers") or 0) > int(merged.get("custom_shots") or 0):
                                self._send_json(400, {"ok": False, "error": "keepers_exceed_shots"})
                                return
                        saved_id = merged["id"]
                        next_ledger = upsert_manual_item(ledger, merged)
                    else:
                        if item_id.startswith(("exif_camera:", "exif_lens:")):
                            self._send_json(400, {"ok": False, "error": "reserved_exif_id"})
                            return
                        nm = (body.get("name") or "").strip()[:200]
                        if not nm:
                            self._send_json(400, {"ok": False, "error": "empty_name"})
                            return
                        cat = (body.get("category") or "lighting").strip()
                        if cat not in GEAR_CATEGORIES:
                            cat = "accessory"
                        status = (body.get("status") or "owned").strip()
                        if status not in GEAR_STATUSES:
                            status = "owned"
                        if status == "sold" and clean_pd and clean_sd and clean_sd < clean_pd:
                            self._send_json(400, {"ok": False, "error": "sold_before_purchase"})
                            return
                        alloc = (body.get("allocation_mode") or "global").strip()
                        if alloc not in ("global", "linked_exif", "custom_shots"):
                            alloc = "global"
                        if clean_ck > clean_cs:
                            self._send_json(400, {"ok": False, "error": "keepers_exceed_shots"})
                            return
                        raw_links = body.get("linked_exif_keys") or []
                        clean_links = (
                            [
                                str(x).strip()
                                for x in raw_links
                                if isinstance(x, str) and str(x).strip().startswith(("camera:", "lens:"))
                            ][:1]
                            if isinstance(raw_links, list)
                            else []
                        )
                        new_item = normalize_ledger_item(
                            {
                                "id": f"manual:{uuid.uuid4().hex[:10]}",
                                "name": nm,
                                "source": "manual",
                                "category": cat,
                                "status": status,
                                "purchase_price": clean_p,
                                "current_value": clean_v,
                                "purchase_date": clean_pd,
                                "sold_date": clean_sd if status == "sold" else "",
                                "allocation_mode": alloc,
                                "linked_exif_keys": clean_links,
                                "custom_shots": clean_cs,
                                "custom_keepers": clean_ck,
                                "notes": (body.get("notes") or "")[:500].strip(),
                            }
                        )
                        saved_id = new_item["id"]
                        next_ledger = upsert_manual_item(ledger, new_item)

                    save_gear_ledger(ledger_path, next_ledger)
                    state = owner._build_state_response_unlocked()
                owner._notify_changed()
                self._send_json(200, {**state, "saved_item_id": saved_id})

            def _handle_delete_item(self, body: dict[str, Any]) -> None:
                raw_id = body.get("id")
                if not isinstance(raw_id, str) or not raw_id.strip():
                    self._send_json(400, {"ok": False, "error": "missing_id"})
                    return
                item_id = raw_id.strip()
                with owner._lock:
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        ledger = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        self._send_json(503, {"ok": False, "error": "ledger_read_error"})
                        return
                    stale = owner._check_stale_unlocked(body, ledger)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return
                    if not any(it.get("id") == item_id for it in (ledger.get("items") or [])):
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    next_ledger = ignore_exif_item(ledger, item_id)
                    save_gear_ledger(ledger_path, next_ledger)
                    state = owner._build_state_response_unlocked()
                owner._notify_changed()
                self._send_json(200, state)

            def _handle_restore_ignored(self, body: dict[str, Any]) -> None:
                raw_keys = body.get("keys")
                keys: Optional[list[str]] = None
                if raw_keys is not None:
                    if not isinstance(raw_keys, list) or not all(isinstance(k, str) for k in raw_keys):
                        self._send_json(400, {"ok": False, "error": "invalid_keys"})
                        return
                    keys = [k.strip() for k in raw_keys if k.strip()]
                with owner._lock:
                    norm = owner._build_normalizer()
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        ledger = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        self._send_json(503, {"ok": False, "error": "ledger_read_error"})
                        return
                    stale = owner._check_stale_unlocked(body, ledger)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return
                    restored = restore_ignored_exif_keys(ledger, keys=keys)
                    snap = owner._load_effective_snapshot(norm)
                    synced, counts = sync_snapshot_to_ledger(restored, snap, normalizer=norm)
                    save_gear_ledger(ledger_path, synced)
                    state = owner._build_state_response_unlocked(norm)
                owner._notify_changed()
                self._send_json(200, {**state, "sync_counts": counts})

            def _handle_sync(self, body: dict[str, Any]) -> None:
                with owner._lock:
                    norm = owner._build_normalizer()
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        ledger = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        self._send_json(503, {"ok": False, "error": "ledger_read_error"})
                        return
                    stale = owner._check_stale_unlocked(body, ledger)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return
                    snap = owner._load_effective_snapshot(norm)
                    synced, counts = sync_snapshot_to_ledger(ledger, snap, normalizer=norm)
                    save_gear_ledger(ledger_path, synced)
                    state = owner._build_state_response_unlocked(norm)
                owner._notify_changed()
                self._send_json(200, {**state, "sync_counts": counts})

            def _handle_settings(self, body: dict[str, Any]) -> None:
                raw_cur = body.get("currency")
                if not isinstance(raw_cur, str):
                    self._send_json(400, {"ok": False, "error": "invalid_currency"})
                    return
                cur = raw_cur.strip()
                if not cur or len(cur) > 8:
                    self._send_json(400, {"ok": False, "error": "invalid_currency"})
                    return
                with owner._lock:
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        ledger = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        self._send_json(503, {"ok": False, "error": "ledger_read_error"})
                        return
                    stale = owner._check_stale_unlocked(body, ledger)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return
                    ledger["currency"] = cur
                    save_gear_ledger(ledger_path, ledger)
                    state = owner._build_state_response_unlocked()
                owner._notify_changed()
                self._send_json(200, state)

            def _handle_export_html(self, body: dict[str, Any]) -> None:
                lang = "en" if body.get("default_lang") == "en" else "zh"
                mode = "raw" if body.get("mode") == "raw" else "folded"
                with owner._lock:
                    norm = owner._build_normalizer()
                    ledger = load_gear_ledger(get_gear_ledger_path(owner.project_root))
                    snap = owner._load_effective_snapshot(norm)
                    out_dir = get_output_dir(owner.project_root)
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    out_path = out_dir / f"lens-note-gear-assets-{stamp}.html"
                    seq = 1
                    while out_path.exists():
                        out_path = out_dir / f"lens-note-gear-assets-{stamp}-{seq}.html"
                        seq += 1
                    built = build_gear_report_html(
                        ledger=ledger,
                        snapshot=snap,
                        template_path=get_gear_template_path(owner.project_root),
                        output_path=out_path,
                        default_lang=lang,
                        mode=mode,
                        normalizer=norm,
                    )
                self._send_json(200, {"ok": True, "output_path": str(built)})

            def _handle_import_json(self, body: dict[str, Any]) -> None:
                raw_ledger = body.get("ledger")
                if not isinstance(raw_ledger, dict) or not isinstance(raw_ledger.get("items"), list):
                    self._send_json(400, {"ok": False, "error": "invalid_ledger_json"})
                    return
                if len(raw_ledger["items"]) > _MAX_IMPORT_ITEMS:
                    self._send_json(400, {"ok": False, "error": "too_many_items"})
                    return
                raw_ignored = raw_ledger.get("ignored_exif_keys")
                if raw_ignored is not None:
                    if not isinstance(raw_ignored, list) or not all(isinstance(x, str) for x in raw_ignored):
                        self._send_json(400, {"ok": False, "error": "invalid_ignored_keys"})
                        return
                    if len(raw_ignored) > _MAX_IMPORT_IGNORED:
                        self._send_json(400, {"ok": False, "error": "too_many_ignored_keys"})
                raw_cur = raw_ledger.get("currency")
                if raw_cur is not None and not isinstance(raw_cur, str):
                    self._send_json(400, {"ok": False, "error": "invalid_currency"})
                    return
                for it in raw_ledger["items"]:
                    if not isinstance(it, dict):
                        self._send_json(400, {"ok": False, "error": "invalid_item"})
                        return
                with owner._lock:
                    ledger_path = get_gear_ledger_path(owner.project_root)
                    try:
                        existing = load_gear_ledger(ledger_path, strict=True)
                    except Exception:
                        existing = {"updated_at": ""}
                    stale = owner._check_stale_unlocked(body, existing)
                    if stale is not None:
                        self._send_json(400 if stale.get("error") == "invalid_base_updated_at" else 409, stale)
                        return
                    cur_str = (raw_cur or "¥").strip()[:8] or "¥"
                    ignored_set = {x.strip() for x in (raw_ignored or []) if x.strip()}
                    dedup_by_id: dict[str, dict[str, Any]] = {}
                    for raw_it in raw_ledger["items"]:
                        ni = normalize_ledger_item(raw_it)
                        ni["name"] = ni["name"][:200]
                        ni["notes"] = ni["notes"][:500]
                        if ni["source"] in ("exif_camera", "exif_lens"):
                            if ni["id"] in ignored_set:
                                ni["ignored"] = True
                            elif ni.get("ignored"):
                                ignored_set.add(ni["id"])
                        else:
                            ni["ignored"] = False
                        dedup_by_id[ni["id"]] = ni
                    cleaned = {
                        "version": 1,
                        "currency": cur_str,
                        "ignored_exif_keys": sorted(ignored_set),
                        "items": list(dedup_by_id.values()),
                    }
                    save_gear_ledger(ledger_path, cleaned)
                    state = owner._build_state_response_unlocked()
                owner._notify_changed()
                self._send_json(200, state)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True, name="lens-note-gear-web")
        self._thread.start()
        return self.launch_url

    def stop(self) -> None:
        """Stop the local HTTP server gracefully."""
        with self._lifecycle_lock:
            httpd = self._httpd
            th = self._thread
            self._httpd = None
            self._thread = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
        if th is not None and th.is_alive():
            th.join(timeout=1.5)
