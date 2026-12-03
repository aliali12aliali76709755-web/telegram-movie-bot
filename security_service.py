import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from collections import defaultdict, deque

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# RBAC ROLES & PERMISSIONS MATRIX
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VALID_ROLES = ("owner", "admin", "content_manager", "moderator", "support", "user")

ROLE_PERMISSIONS = {
    "owner": {"*"},
    "admin": {
        "stats.read",
        "content.read",
        "content.write",
        "content.publish",
        "content.delete",
        "users.read",
        "users.ban",
        "fsub.manage",
        "notifications.manage",
        "audit.read",
        "integrity.read",
    },
    "content_manager": {
        "stats.read",
        "content.read",
        "content.write",
        "content.publish",
        "integrity.read",
    },
    "moderator": {
        "stats.read",
        "users.read",
        "users.ban",
        "integrity.read",
        "audit.read",
    },
    "support": {
        "stats.read",
        "users.read",
        "audit.read",
        "notifications.manage",
    },
    "user": set(),
}

ADMIN_PANEL_ROLES = {"owner", "admin", "content_manager", "moderator", "support"}

_EPHEMERAL_FALLBACK_SECRET = secrets.token_hex(32)


def get_bot_token() -> str:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        token_path = os.path.join(os.path.dirname(__file__), "token.txt")
        if os.path.exists(token_path):
            try:
                with open(token_path, "r", encoding="utf-8") as f:
                    token = f.read().strip()
            except Exception:
                pass
    return token


def get_session_secret() -> bytes:
    """
    Returns the HMAC key used for signing session & stream tokens.
    Uses SESSION_SECRET env var when configured; otherwise derives deterministically
    from BOT_TOKEN via SHA-256 (never a hardcoded constant literal).
    """
    env_sec = os.environ.get("SESSION_SECRET", "").strip()
    if env_sec:
        return hashlib.sha256(env_sec.encode("utf-8")).digest()

    tok = get_bot_token()
    if tok:
        return hmac.new(b"CinemaJetSessionKey_v2", tok.encode("utf-8"), hashlib.sha256).digest()

    return hashlib.sha256(_EPHEMERAL_FALLBACK_SECRET.encode("utf-8")).digest()


def mask_secret(text: str) -> str:
    """Redacts potential tokens, URIs, and API keys from log strings."""
    if not text:
        return ""
    s = str(text)
    s = re.sub(r"\b\d{7,12}:[A-Za-z0-9_-]{25,}\b", "[REDACTED_BOT_TOKEN]", s)
    s = re.sub(r"mongodb\+srv://[^@/\s]+@", "mongodb+srv://[REDACTED]@", s)
    s = re.sub(r"\b(AIzaSy|sk-or-|sk-ant-|gsk_|sk-|rnd_|AQ\.)[A-Za-z0-9._-]{8,}\b", "[REDACTED_KEY]", s)
    return s


def has_permission(role: str, permission: str) -> bool:
    perms = ROLE_PERMISSIONS.get(role or "user", set())
    return "*" in perms or permission in perms


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# BASE64URL & SIGNED TOKENS (SESSION & SHORT-LIVED STREAM URLS)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(s: str) -> bytes:
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def _sign_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    p_b64 = _b64u_encode(raw)
    sig = hmac.new(get_session_secret(), p_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{p_b64}.{_b64u_encode(sig)}"


def _verify_signed_token(token: str) -> dict | None:
    if not token or not isinstance(token, str) or "." not in token:
        return None
    parts = token.strip().split(".", 1)
    if len(parts) != 2:
        return None
    p_b64, sig_b64 = parts
    try:
        expected_sig = _b64u_encode(
            hmac.new(get_session_secret(), p_b64.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(expected_sig, sig_b64):
            return None
        payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        exp = int(payload.get("exp", 0))
        if exp <= int(time.time()):
            return None
        return payload
    except Exception:
        return None


def create_session_token(
    user_id: int,
    role: str = "user",
    username: str = "",
    first_name: str = "",
    ttl_sec: int = 43200,
) -> tuple[str, dict]:
    now = int(time.time())
    jti = secrets.token_hex(12)
    payload = {
        "typ": "sess",
        "uid": int(user_id),
        "role": role if role in VALID_ROLES else "user",
        "un": (username or "")[:64],
        "fn": (first_name or "")[:64],
        "jti": jti,
        "iat": now,
        "exp": now + int(ttl_sec),
    }
    return _sign_payload(payload), payload


def verify_session_token(token: str) -> dict | None:
    payload = _verify_signed_token(token)
    if not payload or payload.get("typ") != "sess":
        return None
    return payload


def create_stream_token(item_id: int, user_id: int, ttl_sec: int = 7200) -> str:
    now = int(time.time())
    payload = {
        "typ": "stream",
        "mid": int(item_id),
        "uid": int(user_id),
        "iat": now,
        "exp": now + int(ttl_sec),
    }
    return _sign_payload(payload)


def verify_stream_token(token: str, item_id: int) -> dict | None:
    payload = _verify_signed_token(token)
    if not payload or payload.get("typ") != "stream":
        return None
    if int(payload.get("mid", -1)) != int(item_id):
        return None
    return payload


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# OFFICIAL TELEGRAM MINI APP initData VERIFICATION (HMAC-SHA256)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def verify_telegram_init_data(init_data: str, bot_token: str = None, max_age_sec: int = 86400) -> tuple[bool, dict | None, str]:
    """
    Validates raw Telegram.WebApp.initData per official Telegram documentation:
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    Returns: (is_valid, auth_context_dict, error_code)
    """
    if not init_data or not isinstance(init_data, str):
        return False, None, "MISSING_INIT_DATA"

    token = (bot_token or get_bot_token() or "").strip()
    if not token:
        return False, None, "SERVER_BOT_TOKEN_MISSING"

    try:
        parsed_pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    except Exception:
        return False, None, "MALFORMED_INIT_DATA"

    data_map = {}
    received_hash = None
    for k, v in parsed_pairs:
        if k == "hash":
            received_hash = v
        else:
            data_map[k] = v

    if not received_hash or not re.fullmatch(r"[0-9a-fA-F]{64}", received_hash):
        return False, None, "INVALID_HASH_FORMAT"

    auth_date_raw = data_map.get("auth_date")
    if not auth_date_raw or not str(auth_date_raw).isdigit():
        return False, None, "MISSING_AUTH_DATE"

    auth_ts = int(auth_date_raw)
    now_ts = int(time.time())
    if auth_ts > now_ts + 120:
        return False, None, "FUTURE_AUTH_DATE"
    if (now_ts - auth_ts) > max_age_sec:
        return False, None, "EXPIRED_INIT_DATA"

    data_check_string = "\n".join(f"{k}={data_map[k]}" for k in sorted(data_map.keys()))
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_hash.lower(), received_hash.lower()):
        return False, None, "INVALID_SIGNATURE"

    user_raw = data_map.get("user")
    if not user_raw:
        return False, None, "MISSING_USER_PAYLOAD"

    try:
        user_obj = json.loads(user_raw)
        uid = int(user_obj["id"])
    except Exception:
        return False, None, "INVALID_USER_JSON"

    return True, {
        "user": {
            "id": uid,
            "username": sanitize_text(user_obj.get("username") or "", 64),
            "first_name": sanitize_text(user_obj.get("first_name") or "", 64),
            "last_name": sanitize_text(user_obj.get("last_name") or "", 64),
            "language_code": sanitize_text(user_obj.get("language_code") or "ar", 12),
            "photo_url": user_obj.get("photo_url") if is_safe_external_url(user_obj.get("photo_url") or "") else "",
        },
        "auth_date": auth_ts,
        "query_id": sanitize_text(data_map.get("query_id") or "", 128),
        "start_param": sanitize_text(data_map.get("start_param") or "", 128),
    }, "OK"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# INPUT VALIDATION, SANITIZATION & SSRF PROTECTION
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def sanitize_text(value: str, max_len: int = 250) -> str:
    if value is None:
        return ""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value)).strip()
    return s[:max_len]


def is_safe_external_url(url: str) -> bool:
    """
    Validates external media/poster URLs against XSS/SSRF vectors.
    Allows only HTTPS URLs to public non-private hosts.
    """
    if not url or not isinstance(url, str):
        return False
    u = url.strip()
    if len(u) > 1000:
        return False
    try:
        parsed = urllib.parse.urlparse(u)
    except Exception:
        return False
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            return False
    except ValueError:
        # Domain name: also block obvious metadata endpoints
        if host in {"metadata.google.internal", "169.254.169.254"}:
            return False
    return True


def safe_int(val, default: int, min_val: int = None, max_val: int = None) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    if min_val is not None:
        n = max(min_val, n)
    if max_val is not None:
        n = min(max_val, n)
    return n


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# SLIDING WINDOW RATE LIMITER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class SlidingWindowRateLimiter:
    def __init__(self):
        self._buckets = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, max_requests: int, window_sec: int) -> tuple[bool, int]:
        now = time.time()
        cutoff = now - window_sec
        with self._lock:
            q = self._buckets[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= max_requests:
                retry_after = max(1, int(q[0] + window_sec - now) + 1)
                return False, retry_after
            q.append(now)
            # Periodic cleanup to avoid unbounded dict growth
            if len(self._buckets) > 10000:
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale[:2000]:
                    del self._buckets[k]
            return True, 0


RATE_LIMITER = SlidingWindowRateLimiter()
