import asyncio
import http.cookies
import json
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
import time
import urllib.parse
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import security_service

# Ring buffer to capture last 200 sanitized stdout/stderr log lines for admin logs endpoint
_LOG_BUFFER = deque(maxlen=200)


class LogCapture:
    def __init__(self, original):
        self.original = original

    def write(self, s):
        masked = security_service.mask_secret(s) if s else s
        try:
            self.original.write(masked)
            self.original.flush()
        except Exception:
            pass
        if masked and masked.strip():
            _LOG_BUFFER.append(masked.strip())

    def flush(self):
        try:
            self.original.flush()
        except Exception:
            pass

    def reconfigure(self, **kwargs):
        if hasattr(self.original, "reconfigure"):
            try:
                return self.original.reconfigure(**kwargs)
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self.original, name)


sys.stdout = LogCapture(sys.stdout)
sys.stderr = LogCapture(sys.stderr)

# Global event loop reference for cross-thread Telethon async streaming
BOT_ASYNC_LOOP = None

BOT_RUNTIME_STATE = {
    "connected": False,
    "username": "@zxeeabot",
    "id": 8884645024,
    "started_at": None,
    "last_heartbeat": None,
    "last_error": None,
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEBAPP_DIR = os.path.realpath(os.path.join(BASE_DIR, "webapp"))

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HIGH-SPEED VIDEO STREAMING CACHE & UTILITIES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
_DOC_METADATA_CACHE = {}
_DOC_CACHE_LOCK = threading.Lock()
_STREAM_ITEM_CACHE = {}
_STREAM_ITEM_LOCK = threading.Lock()
_CACHE_TTL = 7200  # 2 hours


def _get_stream_item_cached(item_id: int):
    import database
    ver = database.get_catalog_version()
    now = time.time()
    with _STREAM_ITEM_LOCK:
        entry = _STREAM_ITEM_CACHE.get(item_id)
        if entry and entry[0] == ver and (now - entry[2]) < 600:
            return entry[1]
    item = database.get_movie_by_id(item_id)
    if item:
        with _STREAM_ITEM_LOCK:
            if len(_STREAM_ITEM_CACHE) >= 1000:
                oldest = min(_STREAM_ITEM_CACHE.items(), key=lambda kv: kv[1][2])[0]
                _STREAM_ITEM_CACHE.pop(oldest, None)
            _STREAM_ITEM_CACHE[item_id] = (ver, item, now)
    return item


def get_cached_media_document(target_msg_id):
    now = time.time()
    with _DOC_CACHE_LOCK:
        if target_msg_id in _DOC_METADATA_CACHE:
            doc, file_size, mime_type, cached_time = _DOC_METADATA_CACHE[target_msg_id]
            if now - cached_time < _CACHE_TTL:
                return doc, file_size, mime_type
            _DOC_METADATA_CACHE.pop(target_msg_id, None)
    return None


def set_cached_media_document(target_msg_id, doc, file_size, mime_type):
    now = time.time()
    with _DOC_CACHE_LOCK:
        if len(_DOC_METADATA_CACHE) >= 2000:
            oldest = sorted(_DOC_METADATA_CACHE.items(), key=lambda x: x[1][3])[:200]
            for k, _ in oldest:
                _DOC_METADATA_CACHE.pop(k, None)
        _DOC_METADATA_CACHE[target_msg_id] = (doc, file_size, mime_type, now)


def parse_byte_range(range_header: str, file_size: int):
    """
    Parses RFC 7233 Range header.
    Returns: (start, end, is_range_request)
    """
    if not range_header or not range_header.strip().startswith("bytes="):
        return 0, file_size - 1, False

    raw = range_header.strip()[6:].strip()
    if "," in raw:
        raw = raw.split(",")[0].strip()

    if raw.startswith("-"):
        try:
            suffix = int(raw[1:])
            start = max(0, file_size - suffix)
            end = file_size - 1
            return start, end, True
        except ValueError:
            return 0, file_size - 1, False

    if "-" in raw:
        parts = raw.split("-", 1)
        try:
            start = int(parts[0])
            if parts[1].strip():
                end = min(int(parts[1]), file_size - 1)
            else:
                end = file_size - 1
            return start, end, True
        except ValueError:
            return 0, file_size - 1, False

    return 0, file_size - 1, False


def cap_streaming_range(range_header: str | None, start: int, end: int, is_download: bool = False) -> int:
    """Caps open-ended streaming byte ranges (bytes=start-) to a fast sliding window (2MB initial / 4MB ongoing)."""
    if is_download or not range_header:
        return end
    raw = range_header.strip()
    if not raw.startswith("bytes="):
        return end
    spec = raw[6:].split(",", 1)[0].strip()
    if "-" not in spec or spec.startswith("-"):
        return end
    _, tail = spec.split("-", 1)
    if tail.strip():
        return end
    # When a player jumps near EOF (last 16MB) to read a trailing MP4 moov atom, serve through EOF in one request.
    if start > 0 and (end - start + 1) <= 16 * 1024 * 1024:
        return end
    window = (2 * 1024 * 1024) if start == 0 else (4 * 1024 * 1024)
    return min(end, start + window - 1)


def align_telegram_chunk_offset(start: int, chunk_size: int) -> tuple[int, int]:
    """Aligns Telegram upload.getFile offset to chunk_size so reads never cross a 1MB boundary."""
    if start <= 0 or chunk_size <= 0:
        return 0, 0
    aligned = (start // chunk_size) * chunk_size
    return aligned, start - aligned


def _sanitize_download_filename(item: dict | None, item_id: int, mime_type: str = "video/mp4") -> tuple[str, str]:
    """Builds sanitized (ascii_filename, utf8_filename) safe for Content-Disposition."""
    ext_map = {
        "video/x-matroska": ".mkv",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
        "video/x-msvideo": ".avi",
        "video/mp4": ".mp4",
    }
    ext = ext_map.get((mime_type or "").lower().split(";")[0].strip(), ".mp4")

    raw_title = ""
    if item:
        raw_title = item.get("title") or item.get("clean_title") or item.get("arabic_title") or ""
        if item.get("is_series") == 1 and item.get("episode_num"):
            s_num = int(item.get("season_num") or 1)
            e_num = int(item.get("episode_num") or 1)
            tag = f"S{s_num:02d}E{e_num:02d}"
            if tag.lower() not in raw_title.lower():
                base_series = item.get("series_title") or raw_title or f"Series_{item_id}"
                raw_title = f"{base_series} {tag}"

    cleaned = re.sub(r"https?://\S+", " ", str(raw_title or ""))
    cleaned = re.sub(r"@[A-Za-z0-9_]{3,}", " ", cleaned)
    cleaned = re.sub(r"[\x00-\x1f\x7f\"\\/:*?<>|;]+", " ", cleaned)
    cleaned = re.sub(r"\.\.+", ".", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if not cleaned:
        cleaned = f"CinemaJet_{item_id}"
    cleaned = cleaned[:120]

    utf8_name = f"{cleaned}{ext}"
    ascii_base = re.sub(r"[^A-Za-z0-9._ -]+", "_", cleaned)
    ascii_base = re.sub(r"[_\s]+", "_", ascii_base).strip("._-")
    if not ascii_base or len(ascii_base) < 2:
        ascii_base = f"CinemaJet_{item_id}"
    ascii_name = f"{ascii_base[:120]}{ext}"
    return ascii_name, utf8_name


def _build_content_disposition(item: dict | None, item_id: int, mime_type: str = "video/mp4") -> str:
    ascii_name, utf8_name = _sanitize_download_filename(item, item_id, mime_type)
    header = f'attachment; filename="{ascii_name}"'
    if utf8_name != ascii_name:
        header += f"; filename*=UTF-8''{urllib.parse.quote(utf8_name)}"
    return header


def resolve_media_target(item_id: int):
    """
    Resolves Telegram document metadata for item_id.
    Uses in-memory cache to eliminate redundant database and MTProto queries.
    Returns (target_msg_id, ch_peer, alt_peer, doc, file_size, mime_type)
    """
    import database
    from bot import bot as telethon_bot, MOVIES_PEER, SERIES_PEER, get_channel_peers_for_item

    item = _get_stream_item_cached(item_id)
    if not item or not item.get("target_msg_id") or not item.get("channel_id"):
        mdb = database.get_mongo_db()
        if mdb is not None:
            try:
                doc_entry = mdb["media_items"].find_one({"id": item_id})
                if doc_entry and doc_entry.get("target_msg_id"):
                    if not item:
                        item = database.format_movie_for_api(doc_entry)
                    item["target_msg_id"] = doc_entry.get("target_msg_id")
                    item["is_series"] = doc_entry.get("is_series", 0)
                    item["channel_id"] = doc_entry.get("channel_id")
                    item["is_cartoon"] = doc_entry.get("is_cartoon", 0)
                    if not item.get("file_size") and doc_entry.get("file_size"):
                        item["file_size"] = doc_entry.get("file_size")
            except Exception:
                pass

    if not item or not item.get("target_msg_id"):
        return None, None, None, None, 0, "video/mp4"

    target_msg_id = item["target_msg_id"]
    expected_size = int(item.get("file_size") or 0)
    candidate_peers = get_channel_peers_for_item(item)
    ch_peer = candidate_peers[0] if candidate_peers else (MOVIES_PEER if item.get("is_series") == 0 else SERIES_PEER)
    alt_peer = candidate_peers[1] if len(candidate_peers) > 1 else (SERIES_PEER if ch_peer == MOVIES_PEER else MOVIES_PEER)

    cache_key = f"{getattr(ch_peer, 'channel_id', 0)}_{target_msg_id}"
    cached = get_cached_media_document(cache_key) or get_cached_media_document(target_msg_id)
    if cached:
        doc, file_size, mime_type = cached
        return target_msg_id, ch_peer, alt_peer, doc, file_size, mime_type

    if BOT_ASYNC_LOOP is None or not telethon_bot:
        return target_msg_id, ch_peer, alt_peer, None, 0, "video/mp4"

    async def _get_one_peer_doc(peer):
        try:
            msg = await asyncio.wait_for(telethon_bot.get_messages(peer, ids=target_msg_id), timeout=9.0)
            if msg and msg.media and hasattr(msg.media, "document") and msg.media.document:
                d = msg.media.document
                return peer, d, int(getattr(d, "size", 0) or 0), d.mime_type or "video/mp4"
        except Exception:
            pass
        return peer, None, 0, "video/mp4"

    async def fetch_document():
        # Query candidate channels concurrently so slow/non-matching channels never stall stream startup
        results = await asyncio.gather(*(_get_one_peer_doc(p) for p in candidate_peers), return_exceptions=True)
        valid = [r for r in results if isinstance(r, tuple) and r[1] is not None and r[2] > 0]
        if not valid:
            return None, None, 0, "video/mp4"
        if expected_size > 0:
            # Prefer the channel whose document byte size matches DB metadata (guards against cross-channel msg ID collisions)
            exact = [r for r in valid if r[2] == expected_size]
            if exact:
                return exact[0]
            valid.sort(key=lambda r: abs(r[2] - expected_size))
        return valid[0]

    try:
        fut = asyncio.run_coroutine_threadsafe(fetch_document(), BOT_ASYNC_LOOP)
        resolved_peer, doc, file_size, mime_type = fut.result(timeout=15)
        if resolved_peer is not None:
            ch_peer = resolved_peer
            resolved_cache_key = f"{getattr(ch_peer, 'channel_id', 0)}_{target_msg_id}"
        else:
            resolved_cache_key = cache_key
        if doc and file_size > 0:
            set_cached_media_document(resolved_cache_key, doc, file_size, mime_type)
            if not item.get("channel_id") and getattr(ch_peer, "channel_id", None):
                resolved_cid = int(f"-100{ch_peer.channel_id}")
                def _persist_resolved_channel():
                    try:
                        m = database.get_mongo_db()
                        if m is not None:
                            m["media_items"].update_one({"id": item_id}, {"$set": {"channel_id": resolved_cid}})
                    except Exception:
                        pass
                threading.Thread(target=_persist_resolved_channel, daemon=True).start()
        return target_msg_id, ch_peer, alt_peer, doc, file_size, mime_type
    except Exception as e:
        print(f"resolve_media_target notice: {security_service.mask_secret(str(e) or type(e).__name__)}", flush=True)
        return target_msg_id, ch_peer, alt_peer, None, 0, "video/mp4"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HTTP API, MINI APP & STREAMING HANDLER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _is_allowed_origin(origin: str) -> bool:
    if not origin:
        return False
    origin_l = origin.strip().lower()
    env_allowed = os.environ.get("ALLOWED_ORIGIN", "https://telegram-movie-bot-jno5.onrender.com").strip().lower()
    if origin_l == env_allowed:
        return True
    try:
        parsed = urllib.parse.urlparse(origin_l)
        host = parsed.hostname or ""
        if host in ("localhost", "127.0.0.1"):
            return True
        if host == "telegram.org" or host.endswith(".telegram.org") or host == "t.me":
            return True
        if env_allowed and host == urllib.parse.urlparse(env_allowed).hostname:
            return True
    except Exception:
        pass
    return False


class HealthHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = 65536

    def _maybe_gzip(self, body: bytes) -> tuple[bytes, bool]:
        ae = self.headers.get("Accept-Encoding", "")
        if len(body) > 1024 and "gzip" in ae.lower():
            import gzip
            return gzip.compress(body, compresslevel=6), True
        return body, False

    def _write_body_chunked(self, body: bytes):
        for off in range(0, len(body), 16384):
            self.wfile.write(body[off : off + 16384])
        self.wfile.flush()

    def get_client_ip(self) -> str:
        xff = self.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0] if self.client_address else "unknown"

    def send_security_headers(self, is_html: bool = False):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if is_html:
            # Allow embedding inside Telegram Web / Desktop WebView frames
            self.send_header(
                "Content-Security-Policy",
                "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org;",
            )
        else:
            self.send_header("X-Frame-Options", "DENY")

    def send_cors_headers(self):
        origin = self.headers.get("Origin", "")
        if _is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Range")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges, Content-Disposition")

    def send_json(self, status_code: int, payload: dict, cache_control: str = "no-store", extra_cookies: list = None):
        # Drain small unread POST/PUT request bodies before responding early (prevents TCP RST on Windows/proxies)
        if not getattr(self, "_body_drained", False) and self.command in ("POST", "PUT", "PATCH"):
            try:
                clen = int(self.headers.get("Content-Length") or 0)
                if 0 < clen <= 65536:
                    self.rfile.read(clen)
                self._body_drained = True
            except Exception:
                pass
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        body, is_gz = self._maybe_gzip(body)
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        if extra_cookies:
            for c_hdr in extra_cookies:
                self.send_header("Set-Cookie", c_hdr)
        self.send_security_headers(is_html=False)
        self.send_cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self._write_body_chunked(body)

    def send_error_json(self, status_code: int, code: str, message: str):
        self.send_json(status_code, {"status": "error", "code": code, "message": message})

    def read_json_body(self, max_bytes: int = 65536) -> tuple[dict | None, str | None]:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}, None
        try:
            length = int(raw_len)
        except ValueError:
            return None, "INVALID_CONTENT_LENGTH"
        if length < 0 or length > max_bytes:
            return None, "PAYLOAD_TOO_LARGE"
        if length == 0:
            return {}, None
        try:
            raw = self.rfile.read(length)
            self._body_drained = True
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                return None, "INVALID_JSON_OBJECT"
            return obj, None
        except Exception:
            return None, "MALFORMED_JSON"

    def get_auth_context(self) -> tuple[dict | None, str | None]:
        """
        Extracts and validates Bearer or HttpOnly cookie session.
        Checks signature, expiry, session revocation, user block state, and live role.
        """
        import repository

        token = None
        auth_hdr = self.headers.get("Authorization", "")
        if auth_hdr.startswith("Bearer "):
            token = auth_hdr[7:].strip()
        if not token:
            cookie_hdr = self.headers.get("Cookie", "")
            if cookie_hdr:
                try:
                    c = http.cookies.SimpleCookie()
                    c.load(cookie_hdr)
                    if "cj_session" in c:
                        token = c["cj_session"].value
                except Exception:
                    pass
        if not token:
            return None, "AUTH_REQUIRED"

        payload = security_service.verify_session_token(token)
        if not payload:
            return None, "INVALID_OR_EXPIRED_SESSION"

        if repository.is_session_revoked(payload.get("jti", "")):
            return None, "SESSION_REVOKED"

        uid = int(payload["uid"])
        if repository.is_user_blocked(uid):
            return None, "USER_BLOCKED"

        live_role = repository.get_user_role(uid)
        payload["role"] = live_role
        return payload, None

    def require_auth(self) -> dict | None:
        ctx, err = self.get_auth_context()
        if not ctx:
            status = 403 if err == "USER_BLOCKED" else 401
            self.send_error_json(status, err or "AUTH_REQUIRED", "يرجى فتح التطبيق من داخل تليجرام للمتابعة")
            return None
        return ctx

    def require_permission(self, permission: str) -> dict | None:
        ctx = self.require_auth()
        if not ctx:
            return None
        if not security_service.has_permission(ctx.get("role"), permission):
            self.send_error_json(403, "FORBIDDEN", "ليس لديك صلاحية تنفيذ هذا الإجراء")
            return None
        return ctx

    def check_rate_limit(self, bucket: str, max_req: int, window_sec: int, user_key: str = None) -> bool:
        key = f"{bucket}:{user_key or self.get_client_ip()}"
        ok, retry = security_service.RATE_LIMITER.allow(key, max_req, window_sec)
        if not ok:
            self.send_json(
                429,
                {
                    "status": "error",
                    "code": "RATE_LIMITED",
                    "message": "تم تجاوز الحد المسموح من الطلبات مؤقتاً، يرجى الانتظار قليلاً",
                    "retry_after": retry,
                },
            )
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_security_headers(is_html=False)
        self.send_cors_headers()
        self.end_headers()

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)
        if path.startswith("/api/stream/") or path.startswith("/stream/"):
            try:
                parts = path.strip("/").split("/")
                item_id = int(parts[-1])
                if not self._authorize_stream_request(item_id, params):
                    return
                target_msg_id, ch_peer, alt_peer, doc, file_size, mime_type = resolve_media_target(item_id)
                if doc and file_size > 0:
                    is_download = params.get("download", ["0"])[0].lower() in ("1", "true", "yes")
                    cd_header = None
                    if is_download:
                        dl_item = _get_stream_item_cached(item_id)
                        cd_header = _build_content_disposition(dl_item, item_id, mime_type)
                    range_header = self.headers.get("Range")
                    if range_header:
                        start, end, is_range = parse_byte_range(range_header, file_size)
                        if is_range and start < file_size and start <= end:
                            content_length = end - start + 1
                            self.send_response(206)
                            self.send_header("Content-Type", mime_type or "video/mp4")
                            if cd_header:
                                self.send_header("Content-Disposition", cd_header)
                            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                            self.send_header("Content-Length", str(content_length))
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Cache-Control", "private, max-age=1800, no-transform")
                            self.send_header("Connection", "keep-alive")
                            self.send_security_headers(is_html=False)
                            self.send_cors_headers()
                            self.end_headers()
                            return
                    self.send_response(200)
                    self.send_header("Content-Type", mime_type or "video/mp4")
                    if cd_header:
                        self.send_header("Content-Disposition", cd_header)
                    self.send_header("Content-Length", str(file_size))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "private, max-age=1800, no-transform")
                    self.send_header("Connection", "keep-alive")
                    self.send_security_headers(is_html=False)
                    self.send_cors_headers()
                    self.end_headers()
                    return
            except Exception:
                pass
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_security_headers(is_html=False)
        self.send_cors_headers()
        self.end_headers()

    def _authorize_stream_request(self, item_id: int, params: dict) -> dict | None:
        """Verifies short-lived stream token (?st=) OR valid session token/cookie."""
        import database, repository

        st = params.get("st", [None])[0]
        uid = None
        role = "user"
        if st:
            st_payload = security_service.verify_stream_token(st, item_id)
            if not st_payload:
                self.send_error_json(401, "INVALID_STREAM_TOKEN", "انتهت صلاحية رابط البث، يرجى إعادة التشغيل")
                return None
            uid = int(st_payload["uid"])
            if repository.is_user_blocked(uid):
                self.send_error_json(403, "USER_BLOCKED", "الحساب مقيد")
                return None
            role = repository.get_user_role(uid)
        else:
            ctx, err = self.get_auth_context()
            if not ctx:
                self.send_error_json(401, err or "AUTH_REQUIRED", "يرجى فتح التطبيق من داخل تليجرام للمشاهدة")
                return None
            uid = int(ctx["uid"])
            role = ctx.get("role", "user")

        item = _get_stream_item_cached(item_id)
        if not item:
            self.send_error_json(404, "NOT_FOUND", "العمل غير موجود")
            return None
        if item.get("status", "published") != "published" and role not in security_service.ADMIN_PANEL_ROLES:
            self.send_error_json(404, "UNAVAILABLE", "هذا المحتوى غير متاح حالياً")
            return None

        return {"uid": uid, "role": role}

    def handle_video_stream(self, item_id: int, params: dict):
        from bot import bot as telethon_bot

        if not self._authorize_stream_request(item_id, params):
            return

        target_msg_id, ch_peer, alt_peer, doc, file_size, mime_type = resolve_media_target(item_id)

        if not target_msg_id:
            self.send_error_json(404, "VIDEO_NOT_READY", "الفيديو غير متوفر أو قيد النقل حالياً")
            return

        if BOT_ASYNC_LOOP is None or not telethon_bot:
            self.send_error_json(503, "STREAM_INITIALIZING", "خدمة البث قيد التجهيز، يرجى المحاولة بعد لحظات")
            return

        if not doc or file_size <= 0:
            self.send_error_json(404, "MEDIA_MISSING", "ملف التشغيل غير متاح حالياً")
            return

        range_header = self.headers.get("Range")
        start, end, is_range_request = parse_byte_range(range_header, file_size)
        is_download = params.get("download", ["0"])[0].lower() in ("1", "true", "yes")
        if is_range_request:
            end = cap_streaming_range(range_header, start, end, is_download=is_download)

        if start >= file_size or start > end:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{file_size}")
            self.send_header("Content-Length", "0")
            self.send_header("Accept-Ranges", "bytes")
            self.send_security_headers(is_html=False)
            self.send_cors_headers()
            self.end_headers()
            return

        content_length = end - start + 1
        cd_header = None
        if is_download:
            dl_item = _get_stream_item_cached(item_id)
            cd_header = _build_content_disposition(dl_item, item_id, mime_type)

        self.send_response(206 if is_range_request else 200)
        self.send_header("Content-Type", mime_type or "video/mp4")
        if cd_header:
            self.send_header("Content-Disposition", cd_header)
        if is_range_request:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(content_length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=1800, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("Keep-Alive", "timeout=60, max=100")
        self.send_security_headers(is_html=False)
        self.send_cors_headers()
        self.end_headers()

        CHUNK_SIZE = 65536 if (is_range_request and content_length <= 262144) else 262144
        aligned_start, skip_head = align_telegram_chunk_offset(start, CHUNK_SIZE)
        num_chunks = max(1, (content_length + skip_head + CHUNK_SIZE - 1) // CHUNK_SIZE)
        PREFETCH_CHUNKS = 12
        chunk_q = queue.Queue(maxsize=PREFETCH_CHUNKS)
        stop_event = threading.Event()

        async def fetch_chunks():
            dl_iter = None
            try:
                bytes_yielded = 0
                skip_rem = skip_head
                dl_iter = telethon_bot.iter_download(
                    doc,
                    offset=aligned_start,
                    limit=num_chunks,
                    chunk_size=CHUNK_SIZE,
                    request_size=CHUNK_SIZE,
                )
                async for chunk in dl_iter:
                    if stop_event.is_set():
                        break
                    if not chunk:
                        continue
                    if skip_rem > 0:
                        if len(chunk) <= skip_rem:
                            skip_rem -= len(chunk)
                            continue
                        chunk = chunk[skip_rem:]
                        skip_rem = 0
                    needed = content_length - bytes_yielded
                    if needed <= 0:
                        break
                    to_send = chunk[:needed] if len(chunk) > needed else chunk
                    while not stop_event.is_set():
                        try:
                            chunk_q.put_nowait(to_send)
                            break
                        except queue.Full:
                            await asyncio.sleep(0.01)
                    bytes_yielded += len(to_send)
                    if bytes_yielded >= content_length:
                        break
            except asyncio.CancelledError:
                pass
            except Exception as err:
                print(f"Streaming download error: {security_service.mask_secret(str(err))}", flush=True)
                while not stop_event.is_set():
                    try:
                        chunk_q.put_nowait(err)
                        break
                    except queue.Full:
                        await asyncio.sleep(0.01)
            finally:
                if dl_iter is not None and hasattr(dl_iter, "close"):
                    try:
                        await dl_iter.close()
                    except Exception:
                        pass
                while not stop_event.is_set():
                    try:
                        chunk_q.put_nowait(None)
                        break
                    except queue.Full:
                        try:
                            chunk_q.get_nowait()
                        except queue.Empty:
                            pass
                        await asyncio.sleep(0.01)

        fetch_fut = asyncio.run_coroutine_threadsafe(fetch_chunks(), BOT_ASYNC_LOOP)

        try:
            self.connection.settimeout(30)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

        try:
            while not stop_event.is_set():
                try:
                    item = chunk_q.get(timeout=25)
                except queue.Empty:
                    if fetch_fut.done():
                        break
                    continue
                if item is None or isinstance(item, Exception):
                    break
                self.wfile.write(item)
                self.wfile.flush()
        except (ConnectionResetError, BrokenPipeError, socket.error):
            pass
        except Exception:
            pass
        finally:
            stop_event.set()
            if not fetch_fut.done():
                fetch_fut.cancel()
            while not chunk_q.empty():
                try:
                    chunk_q.get_nowait()
                except queue.Empty:
                    break

    def _serve_static_asset(self, rel_path: str):
        clean_rel = rel_path.lstrip("/").replace("\\", "/")
        if ".." in clean_rel or clean_rel.startswith("."):
            self.send_error_json(403, "FORBIDDEN", "مسار غير مسموح")
            return
        ext = os.path.splitext(clean_rel)[1].lower()
        if ext not in (".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".woff2"):
            self.send_error_json(403, "FORBIDDEN", "نوع ملف غير مدعوم")
            return
        if clean_rel == "bot-avatar.jpg":
            clean_rel = "bot-logo.jpg"
        target_path = os.path.realpath(os.path.join(WEBAPP_DIR, clean_rel))
        if not target_path.startswith(WEBAPP_DIR + os.sep) or not os.path.isfile(target_path):
            self.send_error_json(404, "NOT_FOUND", "الملف غير موجود")
            return
        mime_type, _ = mimetypes.guess_type(target_path)
        if ext == ".js":
            mime_type = "application/javascript; charset=utf-8"
        elif ext == ".css":
            mime_type = "text/css; charset=utf-8"
        with open(target_path, "rb") as f:
            data = f.read()
        data, is_gz = self._maybe_gzip(data)
        self.send_response(200)
        self.send_header("Content-Type", mime_type or "application/octet-stream")
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache, must-revalidate")
        self.send_security_headers(is_html=False)
        self.send_cors_headers()
        self.end_headers()
        self._write_body_chunked(data)

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # GET ROUTES
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        # 1. Telegram Mini App Frontend (HTML/SPA)
        if path in ("/", "/app", "/miniapp", "/webapp"):
            html_path = os.path.join(WEBAPP_DIR, "index.html")
            if os.path.exists(html_path):
                with open(html_path, "rb") as f:
                    body = f.read()
                body, is_gz = self._maybe_gzip(body)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if is_gz:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_security_headers(is_html=True)
                self.send_cors_headers()
                self.end_headers()
                self._write_body_chunked(body)
            else:
                self.send_error_json(404, "TEMPLATE_NOT_FOUND", "واجهة التطبيق غير موجودة")
            return

        # 1.2 Static Mini App Assets (/static/app.js, /static/styles.css, /favicon.ico)
        if path == "/favicon.ico":
            self._serve_static_asset("bot-avatar.jpg")
            return
        if path.startswith("/static/"):
            self._serve_static_asset(path[len("/static/"):])
            return

        # 1.5 Authenticated Video Stream (HTTP Range)
        if path.startswith("/api/stream/") or path.startswith("/stream/"):
            try:
                item_id = int(path.strip("/").split("/")[-1])
            except Exception:
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف الفيديو غير صالح")
                return
            self.handle_video_stream(item_id, params)
            return

        # 2. Auth Session Introspection
        if path == "/api/auth/me":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            uid = int(ctx["uid"])
            role = ctx["role"]
            perms = sorted(list(security_service.ROLE_PERMISSIONS.get(role, set())))
            self.send_json(200, {
                "status": "success",
                "user": {
                    "id": uid,
                    "username": ctx.get("un", ""),
                    "first_name": ctx.get("fn", ""),
                    "role": role,
                    "permissions": perms,
                    "is_admin": role in security_service.ADMIN_PANEL_ROLES,
                },
                "preferences": repository.get_user_preferences(uid),
                "library_ids": repository.get_user_library_ids(uid),
            })
            return

        # 3. Signed Stream URL Issuer (Authenticated)
        if path.startswith("/api/media/") and path.endswith("/stream-url"):
            ctx = self.require_auth()
            if not ctx:
                return
            try:
                item_id = int(path.strip("/").split("/")[2])
            except Exception:
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف العمل غير صالح")
                return
            import database
            item = database.get_movie_by_id(item_id)
            if not item:
                self.send_error_json(404, "NOT_FOUND", "العمل غير موجود")
                return
            if item.get("status", "published") != "published" and ctx.get("role") not in security_service.ADMIN_PANEL_ROLES:
                self.send_error_json(404, "UNAVAILABLE", "العمل غير متاح حالياً")
                return
            if not item.get("target_msg_id"):
                self.send_error_json(404, "SOURCE_UNAVAILABLE", "مصدر التشغيل غير متوفر لهذا العمل حالياً")
                return
            st_token = security_service.create_stream_token(item_id, ctx["uid"], ttl_sec=7200)
            is_download = params.get("download", ["0"])[0].lower() in ("1", "true", "yes")
            base_stream_url = f"/api/stream/{item_id}?st={urllib.parse.quote(st_token)}"
            if is_download:
                ascii_name, _ = _sanitize_download_filename(item, item_id)
                dl_url = f"{base_stream_url}&download=1"
                self.send_json(200, {
                    "status": "success",
                    "stream_url": dl_url,
                    "download_url": dl_url,
                    "filename": ascii_name,
                    "expires_in": 7200,
                })
            else:
                self.send_json(200, {
                    "status": "success",
                    "stream_url": base_stream_url,
                    "expires_in": 7200,
                })
            return

        # 4. Similar Media Recommendations (Telegram Mini App session required)
        if path.startswith("/api/media/") and path.endswith("/similar"):
            if not self.require_auth():
                return
            try:
                item_id = int(path.strip("/").split("/")[2])
                import database
                items = database.get_similar_media(item_id, limit=8)
                self.send_json(200, {"status": "success", "items": items}, cache_control="private, max-age=180")
            except Exception:
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف العمل غير صالح")
            return

        # 5. Catalog List & Search (Telegram Mini App session required)
        if path == "/api/movies":
            if not self.require_auth():
                return
            query = security_service.sanitize_text(params.get("query", [None])[0] or params.get("q", [None])[0] or "", 100) or None
            if query and not self.check_rate_limit("search", 45, 60):
                return
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 5000)
            limit = security_service.safe_int(params.get("limit", ["24"])[0], 24, 1, 50)
            genre = security_service.sanitize_text(params.get("genre", [None])[0] or "", 60) or None
            sort = params.get("sort", ["featured"])[0]
            if sort not in ("featured", "rating", "year", "newest"):
                sort = "featured"
            content_type = params.get("type", [None])[0] or params.get("content_type", ["all"])[0]
            if content_type not in ("all", "movies", "series", "cartoons"):
                content_type = "all"
            year_val = security_service.safe_int(params.get("year", [None])[0], 0, 1900, 2035) or None
            lang_val = security_service.sanitize_text(params.get("language", [None])[0] or "", 40) or None

            try:
                import database
                res = database.get_miniapp_movies(
                    page=page, limit=limit, query=query, genre=genre,
                    sort=sort, content_type=content_type, year=year_val, language=lang_val,
                )
                self.send_json(200, {"status": "success", **res}, cache_control="private, max-age=60")
            except Exception as e:
                print(f"/api/movies error: {security_service.mask_secret(str(e))}", flush=True)
                self.send_error_json(500, "CATALOG_ERROR", "تعذر تحميل قائمة الأعمال حالياً")
            return

        # 6. Series Catalog & Episodes (Telegram Mini App session required)
        if path == "/api/series":
            if not self.require_auth():
                return
            query = security_service.sanitize_text(params.get("query", [None])[0] or params.get("q", [None])[0] or "", 100) or None
            if query and not self.check_rate_limit("search", 45, 60):
                return
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 5000)
            limit = security_service.safe_int(params.get("limit", ["24"])[0], 24, 1, 50)
            sort = params.get("sort", ["featured"])[0]
            try:
                import database
                res = database.get_miniapp_series(page=page, limit=limit, query=query, sort=sort)
                self.send_json(200, {"status": "success", **res}, cache_control="private, max-age=60")
            except Exception as e:
                print(f"/api/series error: {security_service.mask_secret(str(e))}", flush=True)
                self.send_error_json(500, "SERIES_ERROR", "تعذر تحميل قائمة المسلسلات حالياً")
            return

        if path.startswith("/api/series/") and path.endswith("/episodes"):
            ctx = self.require_auth()
            if not ctx:
                return
            try:
                raw_mid = path[len("/api/series/"):-len("/episodes")].strip("/")
                series_key = urllib.parse.unquote(raw_mid)
                import database, repository
                eps = database.get_series_episodes(series_key)
                if eps:
                    st_name = eps[0].get("series_title") or series_key
                    pmap = repository.get_series_progress_map(ctx["uid"], st_name)
                    for ep in eps:
                        prog = pmap.get(ep["id"])
                        ep["progress"] = prog
                        ep["stream_url"] = f"/api/stream/{ep['id']}?st={urllib.parse.quote(security_service.create_stream_token(ep['id'], ctx['uid']))}"
                self.send_json(200, {"status": "success", "episodes": eps, "total": len(eps)}, cache_control="private, max-age=60")
            except Exception as e:
                print(f"/api/series/episodes error: {security_service.mask_secret(str(e))}", flush=True)
                self.send_error_json(500, "EPISODES_ERROR", "تعذر تحميل الحلقات حالياً")
            return

        # 7. Single Movie Details (Telegram Mini App session required)
        if path.startswith("/api/movie/"):
            ctx = self.require_auth()
            if not ctx:
                return
            m_id_str = path.replace("/api/movie/", "").strip("/")
            if not m_id_str.isdigit():
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف العمل غير صالح")
                return
            import database, repository
            item = database.get_movie_by_id(int(m_id_str), include_variants=True)
            if not item:
                self.send_error_json(404, "NOT_FOUND", "العمل غير موجود")
                return
            if item.get("status", "published") != "published" and ctx.get("role") not in security_service.ADMIN_PANEL_ROLES:
                self.send_error_json(404, "UNAVAILABLE", "العمل غير متاح")
                return
            item["watch_progress"] = repository.get_item_progress(ctx["uid"], item["id"])
            self.send_json(200, {"status": "success", "movie": item}, cache_control="no-store")
            return

        # 8. Featured Carousel, Genres & Years (Telegram Mini App session required)
        if path == "/api/featured":
            if not self.require_auth():
                return
            limit = security_service.safe_int(params.get("limit", ["6"])[0], 6, 1, 12)
            try:
                import database
                featured = database.get_featured_movies(limit=limit)
                self.send_json(200, {"status": "success", "items": featured}, cache_control="private, max-age=120")
            except Exception:
                self.send_error_json(500, "FEATURED_ERROR", "تعذر تحميل الأعمال المميزة")
            return

        if path == "/api/genres":
            if not self.require_auth():
                return
            try:
                import database
                genres = database.get_genres_summary()
                self.send_json(200, {"status": "success", "genres": genres}, cache_control="private, max-age=300")
            except Exception:
                self.send_error_json(500, "GENRES_ERROR", "تعذر تحميل التصنيفات")
            return

        if path == "/api/years":
            if not self.require_auth():
                return
            try:
                import database
                years = database.get_available_years()
                self.send_json(200, {"status": "success", "years": years}, cache_control="private, max-age=300")
            except Exception:
                self.send_error_json(500, "YEARS_ERROR", "تعذر تحميل السنوات")
            return

        # 9. Authenticated User Library, Progress, History, Preferences & Notifications
        if path == "/api/user/library":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            ltype = params.get("type", ["favorite"])[0]
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 500)
            limit = security_service.safe_int(params.get("limit", ["24"])[0], 24, 1, 50)
            res = repository.get_user_library(ctx["uid"], list_type=ltype, page=page, limit=limit)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/user/continue-watching":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            items = repository.get_continue_watching(ctx["uid"], limit=16)
            self.send_json(200, {"status": "success", "items": items})
            return

        if path == "/api/user/history":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 500)
            limit = security_service.safe_int(params.get("limit", ["24"])[0], 24, 1, 50)
            res = repository.get_watch_history(ctx["uid"], page=page, limit=limit)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/user/preferences":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            prefs = repository.get_user_preferences(ctx["uid"])
            self.send_json(200, {"status": "success", "preferences": prefs})
            return

        if path == "/api/user/notifications":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            notifs = repository.get_user_notifications(ctx["uid"], limit=25)
            self.send_json(200, {"status": "success", "items": notifs})
            return

        # 10. Admin RBAC Endpoints
        if path == "/api/admin/overview":
            ctx = self.require_permission("stats.read")
            if not ctx:
                return
            import database, admin_service, repository
            self.send_json(200, {
                "status": "success",
                "role": ctx["role"],
                "catalog": database.get_stats(),
                "integrity": repository.admin_get_integrity_report(),
                "periods": admin_service.get_multi_period_stats(),
            })
            return

        if path == "/api/admin/content":
            ctx = self.require_permission("content.read")
            if not ctx:
                return
            import database
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 5000)
            limit = security_service.safe_int(params.get("limit", ["20"])[0], 20, 1, 50)
            query = security_service.sanitize_text(params.get("query", [None])[0] or "", 100) or None
            ctype = params.get("type", ["all"])[0]
            res = database.get_miniapp_movies(page=page, limit=limit, query=query, content_type=ctype, sort="newest", include_unpublished=True)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/admin/users":
            ctx = self.require_permission("users.read")
            if not ctx:
                return
            import repository
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 5000)
            limit = security_service.safe_int(params.get("limit", ["25"])[0], 25, 1, 50)
            query = security_service.sanitize_text(params.get("query", [None])[0] or "", 80) or None
            res = repository.admin_list_users(page=page, limit=limit, query=query)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/admin/audit-logs":
            ctx = self.require_permission("audit.read")
            if not ctx:
                return
            import repository
            page = security_service.safe_int(params.get("page", ["1"])[0], 1, 1, 5000)
            limit = security_service.safe_int(params.get("limit", ["30"])[0], 30, 1, 50)
            res = repository.get_audit_logs(page=page, limit=limit)
            self.send_json(200, {"status": "success", **res})
            return

        # 11. Status & Health Check
        if path in ("/status", "/health"):
            stats = {}
            db_status = "unknown"
            try:
                import database
                stats = database.get_stats()
                db_status = "connected" if database.get_mongo_db() is not None else "sqlite_fallback"
            except Exception:
                db_status = "degraded"

            resp = {
                "status": "online",
                "service": "telegram_movie_bot",
                "bot": "connected" if BOT_RUNTIME_STATE["connected"] else "disconnected",
                "bot_username": BOT_RUNTIME_STATE["username"],
                "bot_id": BOT_RUNTIME_STATE["id"],
                "bot_started_at": BOT_RUNTIME_STATE["started_at"],
                "last_heartbeat": BOT_RUNTIME_STATE["last_heartbeat"],
                "last_error": BOT_RUNTIME_STATE.get("last_error"),
                "database": db_status,
                "mongodb": db_status,
                "stats": stats,
            }
            self.send_json(200, resp, cache_control="no-store")
            return

        # 12. Secure Admin Logs (Bearer/Cookie Owner/Admin Session ONLY — removed static query key!)
        if path.startswith("/logs") or path == "/api/admin/logs":
            ctx = self.require_permission("audit.read")
            if not ctx:
                return
            body = "\n".join(_LOG_BUFFER).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_security_headers(is_html=False)
            self.send_cors_headers()
            self.end_headers()
            self._write_body_chunked(body)
            return

        self.send_json(200, {"status": "online", "service": "telegram_movie_bot", "miniapp": "/app"})

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # POST ROUTES
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # 1. Telegram WebApp initData Auth
        if path == "/api/auth/telegram":
            if not self.check_rate_limit("auth", 25, 60):
                return
            body, err = self.read_json_body(max_bytes=16384)
            if err:
                self.send_error_json(400, err, "طلب مصادقة غير صالح")
                return
            init_data = (body or {}).get("init_data", "")
            ok, auth_ctx, code = security_service.verify_telegram_init_data(init_data)
            if not ok:
                self.send_error_json(401, code, "تعذر التحقق من جلسة تليجرام، يرجى إعادة فتح التطبيق من البوت")
                return

            user = auth_ctx["user"]
            uid = user["id"]
            import admin_service, repository
            if repository.is_user_blocked(uid):
                self.send_error_json(403, "USER_BLOCKED", "تم تقييد وصول هذا الحساب")
                return

            admin_service.record_user(uid, username=user["username"], first_name=user["first_name"], last_name=user["last_name"])
            role = repository.get_user_role(uid)
            token, sess_payload = security_service.create_session_token(
                user_id=uid, role=role, username=user["username"], first_name=user["first_name"]
            )
            perms = sorted(list(security_service.ROLE_PERMISSIONS.get(role, set())))
            cookie_flags = "Path=/; HttpOnly; SameSite=Lax; Max-Age=43200"
            if self.headers.get("X-Forwarded-Proto", "").lower() == "https":
                cookie_flags += "; Secure"
            cookie_hdr = f"cj_session={token}; {cookie_flags}"

            self.send_json(
                200,
                {
                    "status": "success",
                    "token": token,
                    "expires_at": sess_payload["exp"],
                    "user": {
                        **user,
                        "role": role,
                        "permissions": perms,
                        "is_admin": role in security_service.ADMIN_PANEL_ROLES,
                    },
                    "start_param": auth_ctx.get("start_param", ""),
                    "preferences": repository.get_user_preferences(uid),
                    "library_ids": repository.get_user_library_ids(uid),
                },
                extra_cookies=[cookie_hdr],
            )
            return

        if path == "/api/auth/logout":
            ctx, _ = self.get_auth_context()
            if ctx:
                import repository
                repository.revoke_session_jti(ctx.get("jti", ""), ctx["uid"], ctx["exp"])
            self.send_json(
                200,
                {"status": "success"},
                extra_cookies=["cj_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"],
            )
            return

        # 2. User Library & Watch Progress & Preferences
        if path == "/api/user/library/toggle":
            ctx = self.require_auth()
            if not ctx:
                return
            body, err = self.read_json_body(max_bytes=4096)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            mid = security_service.safe_int((body or {}).get("media_id"), 0, 1)
            ltype = (body or {}).get("list_type", "favorite")
            if not mid or ltype not in ("favorite", "watchlist"):
                self.send_error_json(400, "INVALID_PARAMS", "معرف العمل أو نوع القائمة غير صالح")
                return
            import repository
            res = repository.toggle_library_item(ctx["uid"], mid, ltype)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/user/progress":
            ctx = self.require_auth()
            if not ctx:
                return
            body, err = self.read_json_body(max_bytes=4096)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            mid = security_service.safe_int((body or {}).get("media_id"), 0, 1)
            if not mid:
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرف العمل غير صالح")
                return
            try:
                pos = float((body or {}).get("position_sec", 0))
                dur = float((body or {}).get("duration_sec", 0))
            except (TypeError, ValueError):
                self.send_error_json(400, "INVALID_PROGRESS", "قيم الوقت غير صالحة")
                return
            import repository
            res = repository.save_watch_progress(ctx["uid"], mid, pos, dur)
            self.send_json(200, {"status": "success", **res})
            return

        if path == "/api/user/preferences":
            ctx = self.require_auth()
            if not ctx:
                return
            body, err = self.read_json_body(max_bytes=4096)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            import repository
            prefs = repository.update_user_preferences(
                ctx["uid"],
                language=(body or {}).get("language"),
                theme=(body or {}).get("theme"),
                notifications_enabled=(body or {}).get("notifications_enabled"),
            )
            self.send_json(200, {"status": "success", "preferences": prefs})
            return

        # 3. Admin Content Create, User Ban, Role Assign & Notifications
        if path == "/api/admin/content":
            ctx = self.require_permission("content.write")
            if not ctx:
                return
            body, err = self.read_json_body(max_bytes=32768)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            import repository
            try:
                created = repository.admin_create_media(body or {})
                repository.log_audit(ctx["uid"], ctx["role"], "CONTENT_CREATE", "media", created.get("id"), {"title": created.get("title")})
                self.send_json(201, {"status": "success", "movie": created})
            except ValueError as ve:
                self.send_error_json(400, "VALIDATION_ERROR", str(ve))
            except Exception as e:
                print(f"admin_create_media error: {security_service.mask_secret(str(e))}", flush=True)
                self.send_error_json(500, "CREATE_FAILED", "تعذر إضافة العمل حالياً")
            return

        if path.startswith("/api/admin/users/") and path.endswith("/block"):
            ctx = self.require_permission("users.ban")
            if not ctx:
                return
            parts = path.strip("/").split("/")
            target_uid = security_service.safe_int(parts[3] if len(parts) > 3 else None, 0, 1)
            if not target_uid:
                self.send_error_json(400, "INVALID_USER_ID", "معرف المستخدم غير صالح")
                return
            body, err = self.read_json_body(max_bytes=4096)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            import admin_service, repository
            target_role = repository.get_user_role(target_uid)
            if target_role == "owner":
                self.send_error_json(403, "CANNOT_BAN_OWNER", "لا يمكن حظر مالك المنصة")
                return
            is_blocked = 1 if bool((body or {}).get("blocked", True)) else 0
            admin_service.mark_user_blocked(target_uid, is_blocked)
            repository.log_audit(ctx["uid"], ctx["role"], "USER_BAN" if is_blocked else "USER_UNBAN", "user", target_uid)
            self.send_json(200, {"status": "success", "user_id": target_uid, "is_blocked": is_blocked})
            return

        if path.startswith("/api/admin/users/") and path.endswith("/role"):
            ctx = self.require_permission("*")  # Owner only
            if not ctx:
                return
            parts = path.strip("/").split("/")
            target_uid = security_service.safe_int(parts[3] if len(parts) > 3 else None, 0, 1)
            body, err = self.read_json_body(max_bytes=4096)
            if not target_uid or err:
                self.send_error_json(400, "INVALID_REQUEST", "طلب غير صالح")
                return
            new_role = (body or {}).get("role", "")
            if new_role not in security_service.VALID_ROLES:
                self.send_error_json(400, "INVALID_ROLE", "الصلاحية المطلوبة غير معروفة")
                return
            import repository
            repository.set_user_role(ctx["uid"], target_uid, new_role)
            repository.log_audit(ctx["uid"], ctx["role"], "ROLE_UPDATE", "user", target_uid, {"role": new_role})
            self.send_json(200, {"status": "success", "user_id": target_uid, "role": new_role})
            return

        if path == "/api/admin/notifications":
            ctx = self.require_permission("notifications.manage")
            if not ctx:
                return
            body, err = self.read_json_body(max_bytes=8192)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            title = security_service.sanitize_text((body or {}).get("title") or "", 120)
            msg = security_service.sanitize_text((body or {}).get("message") or "", 500)
            if not title or not msg:
                self.send_error_json(400, "VALIDATION_ERROR", "العنوان ونص الإشعار مطلوبان")
                return
            import repository
            notif = repository.create_notification(
                title=title,
                message=msg,
                user_id=(body or {}).get("user_id"),
                media_id=(body or {}).get("media_id"),
            )
            repository.log_audit(ctx["uid"], ctx["role"], "NOTIFICATION_CREATE", "notification", notif.get("id"), {"title": title})
            self.send_json(201, {"status": "success", "notification": notif})
            return

        self.send_error_json(404, "NOT_FOUND", "المسار غير موجود")

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # PUT / DELETE ROUTES
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/admin/content/"):
            ctx = self.require_permission("content.write")
            if not ctx:
                return
            m_id_str = path.replace("/api/admin/content/", "").strip("/")
            if not m_id_str.isdigit():
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف العمل غير صالح")
                return
            body, err = self.read_json_body(max_bytes=32768)
            if err:
                self.send_error_json(400, err, "بيانات غير صالحة")
                return
            if "status" in (body or {}) and not security_service.has_permission(ctx["role"], "content.publish"):
                self.send_error_json(403, "FORBIDDEN", "تغيير حالة النشر يتطلب صلاحية النشر")
                return
            import repository
            try:
                updated = repository.admin_update_media(int(m_id_str), body or {})
                if not updated:
                    self.send_error_json(404, "NOT_FOUND", "العمل غير موجود")
                    return
                repository.log_audit(ctx["uid"], ctx["role"], "CONTENT_UPDATE", "media", m_id_str, {"fields": list((body or {}).keys())})
                self.send_json(200, {"status": "success", "movie": updated})
            except ValueError as ve:
                self.send_error_json(400, "VALIDATION_ERROR", str(ve))
            except Exception as e:
                print(f"admin_update_media error: {security_service.mask_secret(str(e))}", flush=True)
                self.send_error_json(500, "UPDATE_FAILED", "تعذر تحديث العمل حالياً")
            return

        self.send_error_json(404, "NOT_FOUND", "المسار غير موجود")

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        if path == "/api/user/history":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            repository.clear_watch_history(ctx["uid"])
            self.send_json(200, {"status": "success"})
            return

        if path.startswith("/api/user/history/"):
            ctx = self.require_auth()
            if not ctx:
                return
            mid_str = path.replace("/api/user/history/", "").strip("/")
            if not mid_str.isdigit():
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف غير صالح")
                return
            import repository
            repository.delete_watch_history_item(ctx["uid"], int(mid_str))
            self.send_json(200, {"status": "success"})
            return

        if path == "/api/user/account-data":
            ctx = self.require_auth()
            if not ctx:
                return
            import repository
            repository.delete_all_user_data(ctx["uid"])
            repository.revoke_session_jti(ctx.get("jti", ""), ctx["uid"], ctx["exp"])
            self.send_json(
                200,
                {"status": "success", "deleted": True},
                extra_cookies=["cj_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"],
            )
            return

        if path.startswith("/api/admin/content/"):
            ctx = self.require_permission("content.delete")
            if not ctx:
                return
            mid_str = path.replace("/api/admin/content/", "").strip("/")
            if not mid_str.isdigit():
                self.send_error_json(400, "INVALID_MEDIA_ID", "معرّف العمل غير صالح")
                return
            force = params.get("force", ["0"])[0] == "1"
            import repository
            ok, reason = repository.admin_delete_media(int(mid_str), force=force)
            if not ok:
                if reason == "HAS_WATCH_DATA":
                    self.send_error_json(409, "HAS_WATCH_DATA", "العمل مرتبط بسجل مشاهدة مستخدمين؛ استخدم الأرشفة أو الحذف القسري عند الضرورة")
                    return
                self.send_error_json(404, "NOT_FOUND", "العمل غير موجود")
                return
            repository.log_audit(ctx["uid"], ctx["role"], "CONTENT_DELETE", "media", mid_str, {"force": force})
            self.send_json(200, {"status": "success", "deleted_id": int(mid_str)})
            return

        self.send_error_json(404, "NOT_FOUND", "المسار غير موجود")

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, socket.error):
            pass

    def log_message(self, format, *args):
        return


class StreamingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def start_http_server():
    port = int(os.environ.get("PORT", 10000))
    server = StreamingHTTPServer(("0.0.0.0", port), HealthHandler)
    print(f"Threading HTTP Server listening on 0.0.0.0:{port} (/app, /status, /api/*)...")
    server.serve_forever()


def keep_alive_watchdog():
    """Continuous watchdog thread pinging Render external URL every 8 minutes."""
    import urllib.request

    raw_public = os.environ.get("RENDER_EXTERNAL_URL", "https://telegram-movie-bot-jno5.onrender.com").rstrip("/")
    public_url = f"{raw_public}/status"
    port = int(os.environ.get("PORT", 10000))
    local_url = f"http://127.0.0.1:{port}/status"

    print("Keep-Alive Watchdog started. Monitoring every 8 minutes...")
    time.sleep(30)

    while True:
        BOT_RUNTIME_STATE["last_heartbeat"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        try:
            req = urllib.request.Request(
                public_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0.0.0 Safari/537.36"},
            )
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            try:
                with urllib.request.urlopen(local_url, timeout=5):
                    pass
            except Exception:
                pass
        time.sleep(480)


async def main():
    global BOT_ASYNC_LOOP
    BOT_ASYNC_LOOP = asyncio.get_running_loop()

    try:
        import database
        database.init_db()
        print("Database schema and indexes initialized.")
    except Exception as e:
        print(f"Notice during init_db: {security_service.mask_secret(str(e))}")

    t_http = threading.Thread(target=start_http_server, daemon=True)
    t_http.start()

    def _warm_startup_caches():
        try:
            import database
            database.refresh_catalog_cache()
            database.get_featured_movies(limit=6)
            database.get_miniapp_movies(page=1, limit=12, sort="newest", content_type="all")
            database.get_miniapp_movies(page=1, limit=12, sort="featured", content_type="movies")
            database.get_miniapp_series(page=1, limit=12)
            database.get_genres_summary()
            database.get_available_years()
            print("Catalog & Home caches pre-warmed in RAM.", flush=True)
        except Exception as e:
            print(f"Notice pre-warming caches: {security_service.mask_secret(str(e))}", flush=True)

    threading.Thread(target=_warm_startup_caches, daemon=True).start()

    t_keepalive = threading.Thread(target=keep_alive_watchdog, daemon=True)
    t_keepalive.start()

    try:
        import metadata_enricher
        metadata_enricher.start_background_enrichment_worker()
        print("Background movie metadata enrichment daemon launched.")
    except Exception as e:
        print(f"Notice starting metadata enricher: {security_service.mask_secret(str(e))}")

    from bot import main as run_bot
    await run_bot(state_dict=BOT_RUNTIME_STATE)


if __name__ == "__main__":
    asyncio.run(main())
