import hashlib
import hmac
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

# Isolate tests onto a temporary copy of movies.db + FORCE_SQLITE=1 so production data is untouched
TMP_DIR = tempfile.mkdtemp(prefix="cj_test_")
TEST_DB = os.path.join(TMP_DIR, "test_movies.db")
ORIG_DB = os.path.join(BASE_DIR, "movies.db")
if os.path.exists(ORIG_DB):
    shutil.copy2(ORIG_DB, TEST_DB)

os.environ["FORCE_SQLITE"] = "1"
os.environ["BOT_TOKEN"] = "1234567890:TEST_BOT_TOKEN_FOR_VERIFICATION_ONLY_ABCDE"
os.environ["SESSION_SECRET"] = "test_session_secret_0123456789abcdef_verify"
os.environ["OWNER_IDS"] = "6641619062"

import database
database.DB_PATH = TEST_DB
import admin_service
admin_service.DB_PATH = TEST_DB

database.init_db()

import security_service
import repository
import main
import bot as bot_mod


def sign_test_init_data(user_obj: dict, auth_date: int = None, start_param: str = "", bot_token: str = None) -> str:
    tok = bot_token or os.environ["BOT_TOKEN"]
    ts = auth_date if auth_date is not None else int(time.time())
    fields = {
        "auth_date": str(ts),
        "query_id": "AAEAAAEtestQuery",
        "user": json.dumps(user_obj, separators=(",", ":"), ensure_ascii=False),
    }
    if start_param:
        fields["start_param"] = start_param
    dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields.keys()))
    sec = hmac.new(b"WebAppData", tok.encode("utf-8"), hashlib.sha256).digest()
    h = hmac.new(sec, dcs.encode("utf-8"), hashlib.sha256).hexdigest()
    fields["hash"] = h
    return urllib.parse.urlencode(fields)


def http_req(url: str, method: str = "GET", body: dict = None, headers: dict = None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def run_unit_tests():
    print("\n=== [1/4] UNIT TESTS ===")
    # 1. Range parser
    assert main.parse_byte_range("bytes=0-1023", 10000) == (0, 1023, True)
    assert main.parse_byte_range("bytes=500-", 10000) == (500, 9999, True)
    assert main.parse_byte_range("bytes=-1000", 10000) == (9000, 9999, True)
    assert main.parse_byte_range("", 10000) == (0, 9999, False)
    print("  [PASS] RFC 7233 Byte-Range parser")

    # 2. Telegram initData HMAC verification
    valid_id = sign_test_init_data({"id": 111222, "first_name": "Ali", "username": "ali_test"})
    ok, ctx, code = security_service.verify_telegram_init_data(valid_id)
    assert ok and ctx["user"]["id"] == 111222 and code == "OK", f"Expected valid initData, got {ok} {code}"

    tampered = valid_id.replace("ali_test", "hacker_id")
    ok2, _, code2 = security_service.verify_telegram_init_data(tampered)
    assert not ok2 and code2 == "INVALID_SIGNATURE", f"Tampered initData should fail: {code2}"

    expired = sign_test_init_data({"id": 111222, "first_name": "Old"}, auth_date=int(time.time()) - 100000)
    ok3, _, code3 = security_service.verify_telegram_init_data(expired)
    assert not ok3 and code3 == "EXPIRED_INIT_DATA", f"Expired initData should fail: {code3}"
    print("  [PASS] Telegram initData HMAC, tamper detection, and replay age check")

    # 3. Session & Stream tokens
    tok, _ = security_service.create_session_token(111222, role="user", username="ali_test", first_name="Ali")
    assert security_service.verify_session_token(tok)["uid"] == 111222
    assert security_service.verify_session_token(tok + "x") is None
    st = security_service.create_stream_token(42, 111222)
    assert security_service.verify_stream_token(st, 42)["uid"] == 111222
    assert security_service.verify_stream_token(st, 999) is None
    print("  [PASS] Signed session & scoped stream tokens")

    # 4. SSRF URL & Secret Masking
    assert security_service.is_safe_external_url("https://image.tmdb.org/t/p/w500/abc.jpg")
    assert not security_service.is_safe_external_url("http://image.tmdb.org/abc.jpg")
    assert not security_service.is_safe_external_url("https://127.0.0.1/secret")
    assert not security_service.is_safe_external_url("https://169.254.169.254/latest/meta-data")
    assert not security_service.is_safe_external_url("javascript:alert(1)")
    masked = security_service.mask_secret("token 123456789:TEST_MASK_TOKEN_0123456789_ABCDEFGHIJK mongodb+srv://user:pass@host/db rnd_abc123456789")
    assert "TEST_MASK_TOKEN" not in masked and "user:pass@" not in masked and "rnd_abc123456789" not in masked
    print("  [PASS] SSRF URL filter & secret redaction")

    # 5. Bot Native WebView Button builder
    wbtn = bot_mod.build_webapp_button("Open App", "https://example.com/app")
    assert wbtn is not None
    print("  [PASS] Native Telegram WebView button builder")


def run_integration_and_security_tests():
    print("\n=== [2/4] INTEGRATION, SECURITY & RBAC HTTP TESTS ===")
    # Find free port on 127.0.0.1
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = main.StreamingHTTPServer(("127.0.0.1", port), main.HealthHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # 1. Serve Mini App HTML + Static + Path Traversal Guard
        st, hdrs, body = http_req(f"{base}/app")
        assert st == 200 and b'dir="rtl"' in body and b"/static/app.js" in body
        assert "frame-ancestors" in (hdrs.get("Content-Security-Policy") or hdrs.get("content-security-policy") or "")
        st_js, _, _ = http_req(f"{base}/static/app.js")
        st_css, _, _ = http_req(f"{base}/static/styles.css")
        assert st_js == 200 and st_css == 200
        st_trav, _, _ = http_req(f"{base}/static/../../token.txt")
        assert st_trav in (403, 404), f"Traversal should be blocked, got {st_trav}"
        print("  [PASS] Mini App HTML, CSP headers, static assets, and path traversal block")

        # 2. Old insecure /logs?key=6641619062 must return 401
        st_logs, _, _ = http_req(f"{base}/logs?key=6641619062")
        assert st_logs == 401, f"Insecure query key should fail, got {st_logs}"
        print("  [PASS] Legacy /logs static key access blocked (401)")

        # 3. Authenticate Owner (6641619062), User A (10001), User B (10002), User C (10003)
        def auth_user(uid, fname, uname):
            idata = sign_test_init_data({"id": uid, "first_name": fname, "username": uname})
            s, _, b = http_req(f"{base}/api/auth/telegram", method="POST", body={"init_data": idata})
            assert s == 200, f"Auth failed for {uid}: {s} {b}"
            return json.loads(b.decode("utf-8"))

        owner_auth = auth_user(6641619062, "Owner", "owner_cj")
        user_a_auth = auth_user(10001, "Alice", "alice_u")
        user_b_auth = auth_user(10002, "Bob", "bob_u")
        user_c_auth = auth_user(10003, "Charlie", "charlie_u")

        assert owner_auth["user"]["role"] == "owner" and owner_auth["user"]["is_admin"] is True
        assert user_a_auth["user"]["role"] == "user" and user_a_auth["user"]["is_admin"] is False
        h_owner = {"Authorization": f"Bearer {owner_auth['token']}"}
        h_a = {"Authorization": f"Bearer {user_a_auth['token']}"}
        h_b = {"Authorization": f"Bearer {user_b_auth['token']}"}
        h_c = {"Authorization": f"Bearer {user_c_auth['token']}"}
        print("  [PASS] Server-verified Telegram initData sessions for Owner & regular users")

        # 4. Catalog Auth Gate (401 outside Telegram) + Authenticated Catalog Search, Cartoons, Series & SQLi
        assert http_req(f"{base}/api/movies")[0] == 401, "Unauthenticated /api/movies must return 401"
        assert http_req(f"{base}/api/series")[0] == 401, "Unauthenticated /api/series must return 401"
        assert http_req(f"{base}/api/featured")[0] == 401, "Unauthenticated /api/featured must return 401"

        s_cat, _, b_cat = http_req(f"{base}/api/movies?page=abc&limit=9999&type=movies", headers=h_owner)
        assert s_cat == 200
        cat_data = json.loads(b_cat.decode("utf-8"))
        assert cat_data["limit"] == 50 and cat_data["page"] == 1
        assert len(cat_data["items"]) > 0
        sample_movie_id = cat_data["items"][0]["id"]

        s_sqli, _, b_sqli = http_req(f"{base}/api/movies?query=" + urllib.parse.quote("' OR 1=1 --"), headers=h_owner)
        assert s_sqli == 200 and json.loads(b_sqli.decode("utf-8"))["total"] == 0

        s_cart, _, b_cart = http_req(f"{base}/api/movies?type=cartoons&limit=5", headers=h_owner)
        assert s_cart == 200
        s_ser, _, b_ser = http_req(f"{base}/api/series?limit=5", headers=h_owner)
        assert s_ser == 200 and len(json.loads(b_ser.decode("utf-8"))["items"]) > 0
        s_sim, _, _ = http_req(f"{base}/api/media/{sample_movie_id}/similar", headers=h_owner)
        assert s_sim == 200
        print("  [PASS] Telegram-only catalog gate (401 external) & authenticated catalog/SQLi safety")

        # 5. User Library, Progress, History & IDOR Isolation
        s_t1, _, b_t1 = http_req(f"{base}/api/user/library/toggle", method="POST", body={"media_id": sample_movie_id, "list_type": "favorite"}, headers=h_a)
        assert s_t1 == 200 and json.loads(b_t1.decode())["active"] is True
        s_t2, _, _ = http_req(f"{base}/api/user/library/toggle", method="POST", body={"media_id": sample_movie_id, "list_type": "watchlist"}, headers=h_a)
        assert s_t2 == 200

        s_pr, _, _ = http_req(f"{base}/api/user/progress", method="POST", body={"media_id": sample_movie_id, "position_sec": 240, "duration_sec": 3600}, headers=h_a)
        assert s_pr == 200

        # Verify User A sees progress & favorites, User B sees ZERO of User A's items (IDOR check)
        _, _, b_lib_a = http_req(f"{base}/api/user/library?type=favorite", headers=h_a)
        _, _, b_lib_b = http_req(f"{base}/api/user/library?type=favorite", headers=h_b)
        assert any(it["id"] == sample_movie_id for it in json.loads(b_lib_a.decode())["items"])
        assert len(json.loads(b_lib_b.decode())["items"]) == 0

        _, _, b_cw_a = http_req(f"{base}/api/user/continue-watching", headers=h_a)
        assert any(it["id"] == sample_movie_id and it["position_sec"] == 240 for it in json.loads(b_cw_a.decode())["items"])

        # Delete user A account data & confirm session revocation
        s_del_a, _, _ = http_req(f"{base}/api/user/account-data", method="DELETE", headers=h_a)
        assert s_del_a == 200
        s_me_rev, _, _ = http_req(f"{base}/api/auth/me", headers=h_a)
        assert s_me_rev == 401, f"Revoked session should fail with 401, got {s_me_rev}"
        print("  [PASS] Library, Watch Progress, IDOR isolation, GDPR data delete & session revocation")

        # 6. Admin RBAC & Banned User Enforcement
        # User C (regular) cannot access admin endpoints
        assert http_req(f"{base}/api/admin/overview", headers=h_c)[0] == 403
        assert http_req(f"{base}/api/admin/content", method="POST", body={"title": "Hack"}, headers=h_c)[0] == 403
        assert http_req(f"{base}/api/admin/users/10002/role", method="POST", body={"role": "owner"}, headers=h_c)[0] == 403

        # Owner assigns content_manager to User C
        assert http_req(f"{base}/api/admin/users/10003/role", method="POST", body={"role": "content_manager"}, headers=h_owner)[0] == 200
        # Content manager CAN create draft movie, CANNOT delete or ban or assign roles
        s_cm_add, _, b_cm_add = http_req(
            f"{base}/api/admin/content",
            method="POST",
            body={"title": "Test Draft Cinema", "status": "draft", "release_year": 2026, "rating": 9.1, "target_msg_id": 777777},
            headers=h_c,
        )
        assert s_cm_add == 201
        created_id = json.loads(b_cm_add.decode())["movie"]["id"]
        assert http_req(f"{base}/api/admin/content/{created_id}", method="DELETE", headers=h_c)[0] == 403
        assert http_req(f"{base}/api/admin/users/10002/block", method="POST", body={"blocked": True}, headers=h_c)[0] == 403

        # Draft movie hidden from unauthenticated (401) & regular user (404), visible to admin (200)
        assert http_req(f"{base}/api/movie/{created_id}")[0] == 401
        assert http_req(f"{base}/api/movie/{created_id}", headers=h_b)[0] == 404
        assert http_req(f"{base}/api/movie/{created_id}", headers=h_owner)[0] == 200

        # Publish it
        assert http_req(f"{base}/api/admin/content/{created_id}", method="PUT", body={"status": "published"}, headers=h_c)[0] == 200
        assert http_req(f"{base}/api/movie/{created_id}", headers=h_b)[0] == 200

        # Owner bans User B -> User B locked out immediately
        assert http_req(f"{base}/api/admin/users/10002/block", method="POST", body={"blocked": True}, headers=h_owner)[0] == 200
        assert http_req(f"{base}/api/auth/me", headers=h_b)[0] == 403
        assert repository.is_user_blocked(10002) is True

        # Watch-data delete guard (409 unless force=1)
        assert http_req(f"{base}/api/user/progress", method="POST", body={"media_id": created_id, "position_sec": 30, "duration_sec": 600}, headers=h_owner)[0] == 200
        assert http_req(f"{base}/api/admin/content/{created_id}", method="DELETE", headers=h_owner)[0] == 409
        assert http_req(f"{base}/api/admin/content/{created_id}?force=1", method="DELETE", headers=h_owner)[0] == 200

        # Owner can read audit logs
        s_aud, _, b_aud = http_req(f"{base}/api/admin/audit-logs", headers=h_owner)
        assert s_aud == 200 and len(json.loads(b_aud.decode())["items"]) >= 4
        s_log, _, _ = http_req(f"{base}/api/admin/logs", headers=h_owner)
        assert s_log == 200
        print("  [PASS] Server RBAC enforcement, draft/publish lifecycle, ban lockouts & watch-data delete guard")

        # 7. Signed Stream & Download Access Check
        assert http_req(f"{base}/api/stream/{sample_movie_id}")[0] == 401
        assert http_req(f"{base}/api/stream/{sample_movie_id}?download=1")[0] == 401
        assert http_req(f"{base}/api/media/{sample_movie_id}/stream-url?download=1")[0] == 401
        s_url, _, b_url = http_req(f"{base}/api/media/{sample_movie_id}/stream-url", headers=h_owner)
        assert s_url == 200
        stream_path = json.loads(b_url.decode())["stream_url"]
        assert "?st=" in stream_path
        # Using that stream token on a DIFFERENT movie ID must fail with 401
        wrong_st_path = re_sub_id(stream_path, sample_movie_id, 1 if sample_movie_id != 1 else 2)
        assert http_req(f"{base}{wrong_st_path}")[0] == 401
        assert http_req(f"{base}{wrong_st_path}&download=1")[0] == 401

        s_dl, _, b_dl = http_req(f"{base}/api/media/{sample_movie_id}/stream-url?download=1", headers=h_owner)
        assert s_dl == 200
        dl_payload = json.loads(b_dl.decode())
        dl_path = dl_payload["download_url"]
        assert "&download=1" in dl_path and dl_payload.get("filename", "").endswith(".mp4")

        orig_resolve = main.resolve_media_target
        try:
            main.resolve_media_target = lambda mid: (12345, None, None, object(), 2048, "video/mp4")
            s_hd, h_hd, _ = http_req(f"{base}{dl_path}", method="HEAD")
            assert s_hd == 200, f"Expected 200 on HEAD download, got {s_hd}"
            cd_val = h_hd.get("Content-Disposition") or h_hd.get("content-disposition") or ""
            assert cd_val.startswith("attachment; filename="), f"Expected attachment Content-Disposition, got {cd_val!r}"
        finally:
            main.resolve_media_target = orig_resolve
        print("  [PASS] Scoped short-lived stream & ?download=1 Content-Disposition authorization")

        # 8. Rate Limiter Burst Check on Auth
        hit_429 = False
        for _ in range(30):
            s_rl, _, _ = http_req(f"{base}/api/auth/telegram", method="POST", body={"init_data": "bad"})
            if s_rl == 429:
                hit_429 = True
                break
        assert hit_429, "Rate limiter did not trigger 429 on auth burst"
        print("  [PASS] Sliding-window rate limiter enforced 429 on auth burst")

    finally:
        server.shutdown()
        server.server_close()


def re_sub_id(path: str, old_id: int, new_id: int) -> str:
    return path.replace(f"/api/stream/{old_id}", f"/api/stream/{new_id}")


def run_existing_streamer_unit_test():
    print("\n=== [3/4] EXISTING STREAMER COMPATIBILITY TESTS ===")
    from tests_verification import verify_streamer_pipeline
    assert verify_streamer_pipeline.verify_streaming_logic() is True


def run_frontend_static_checks():
    print("\n=== [4/4] FRONTEND SANITY & NO-FAKE-DATA CHECKS ===")
    html_p = os.path.join(BASE_DIR, "webapp", "index.html")
    js_p = os.path.join(BASE_DIR, "webapp", "app.js")
    css_p = os.path.join(BASE_DIR, "webapp", "styles.css")
    html = open(html_p, "r", encoding="utf-8").read()
    js = open(js_p, "r", encoding="utf-8").read()
    css = open(css_p, "r", encoding="utf-8").read()
    assert 'lang="ar" dir="rtl"' in html
    assert "CAST_AVATAR_POOL" not in js and "كريستوفر نولان" not in js
    assert "escapeHtml(" in js
    assert "BOT_TOKEN" not in js and "MONGO_URI" not in js
    assert ".player-scrubber-wrap" in css and "direction: ltr" in css
    print("  [PASS] Frontend RTL, zero hardcoded secrets, zero fake cast/director, XSS escaping")


if __name__ == "__main__":
    try:
        run_unit_tests()
        run_integration_and_security_tests()
        run_existing_streamer_unit_test()
        run_frontend_static_checks()
        print("\n==================================================")
        print("  ALL PLATFORM V2 AUDIT & VERIFICATION TESTS PASSED!")
        print("==================================================")
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
