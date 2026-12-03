import hashlib
import hmac
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

TMP_DIR = tempfile.mkdtemp(prefix="cj_pw_")
TEST_DB = os.path.join(TMP_DIR, "pw_movies.db")
shutil.copy2(os.path.join(BASE_DIR, "movies.db"), TEST_DB)

os.environ["FORCE_SQLITE"] = "1"
os.environ["BOT_TOKEN"] = "1234567890:TEST_BOT_TOKEN_FOR_VERIFICATION_ONLY_ABCDE"
os.environ["SESSION_SECRET"] = "test_session_secret_0123456789abcdef_verify"
os.environ["OWNER_IDS"] = "6641619062"

import database
database.DB_PATH = TEST_DB
import admin_service
admin_service.DB_PATH = TEST_DB
database.init_db()

import main
from playwright.sync_api import sync_playwright


def sign_init_data(user_obj: dict) -> str:
    tok = os.environ["BOT_TOKEN"]
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAEAAAEpwTest",
        "user": json.dumps(user_obj, separators=(",", ":"), ensure_ascii=False),
    }
    dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields.keys()))
    sec = hmac.new(b"WebAppData", tok.encode("utf-8"), hashlib.sha256).digest()
    fields["hash"] = hmac.new(sec, dcs.encode("utf-8"), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(fields)


def run_browser_e2e():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = main.StreamingHTTPServer(("127.0.0.1", port), main.HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    owner_init = sign_init_data({"id": 6641619062, "first_name": "Ali", "username": "ali_owner"})

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)

            # Inject Telegram.WebApp before page scripts run; block external CDNs only if offline
            context.add_init_script(f"""
                window.Telegram = {{
                  WebApp: {{
                    initData: {json.dumps(owner_init)},
                    ready: () => {{}},
                    expand: () => {{}},
                    setHeaderColor: () => {{}},
                    setBackgroundColor: () => {{}},
                    BackButton: {{ show: () => {{}}, hide: () => {{}}, onClick: (cb) => {{ window.__tgBackCb = cb; }} }},
                    HapticFeedback: {{ impactOccurred: () => {{}} }}
                  }}
                }};
            """)

            page = context.new_page()
            # Abort only external HTTPS CDN/poster URLs so localhost 127.0.0.1 requests bypass route IPC overhead
            page.route("https://**/*", lambda route: route.abort())
            console_errors = []
            page_errors = []
            local_http_failures = []

            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" and "ERR_" not in msg.text else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("response", lambda r: local_http_failures.append(f"{r.status} {r.url}") if r.url.startswith(base) and r.status >= 400 and "/api/stream/" not in r.url else None)

            page.goto(f"{base}/app", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("#homeMoviesRow [data-media-id]", timeout=15000)

            # Check RTL & mobile responsive overflow
            dir_attr = page.get_attribute("html", "dir")
            assert dir_attr == "rtl", f"Expected RTL, got {dir_attr}"
            overflow_mobile = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
            assert not overflow_mobile, "Horizontal overflow detected at 375px mobile width!"
            print("  [PASS] Mobile (375px) RTL render & Home cards loaded without horizontal overflow")

            # Ensure Telegram initData auth completed before user actions
            page.wait_for_function("document.querySelector('#accountName')?.textContent?.includes('Ali')", timeout=8000)

            # Open movie modal, test Favorite toggle & Video Player DOM launch
            first_card = page.locator("#homeMoviesRow [data-media-id]").first
            first_id = int(first_card.get_attribute("data-media-id"))
            first_card.click()
            page.wait_for_selector("#movieModal:not(.hidden)", timeout=5000)
            page.click("#modalFavBtn")
            page.wait_for_function("document.querySelector('#modalFavText')?.textContent?.includes('في المفضلة')", timeout=5000)
            page.click("#modalPlayBtn")
            page.wait_for_selector("#modalPlayerWrapper:not(.hidden)", timeout=5000)
            page.wait_for_function("document.querySelector('#modalVideoPlayer')?.getAttribute('src')?.includes('/api/stream/')", timeout=5000)
            player_src = page.get_attribute("#modalVideoPlayer", "src") or ""
            assert "/api/stream/" in player_src, f"Expected authenticated stream URL, got {player_src}"
            page.click("#modalCloseBtn")
            print(f"  [PASS] Opened detail modal (#{first_id}), toggled Favorite & verified Player DOM")

            # Explore & Search
            page.click("#nav-explore")
            page.wait_for_selector("#exploreGrid [data-media-id]", timeout=8000)
            page.click("[data-type='cartoons']")
            page.wait_for_selector("#exploreGrid [data-media-id]", timeout=8000)
            print("  [PASS] Explore tab & Cartoons filter rendered results")

            # Library tab shows the saved favorite
            page.click("#nav-library")
            page.wait_for_selector(f"#libraryGrid [data-media-id='{first_id}']", timeout=8000)
            print("  [PASS] My Library displays Telegram-synced favorite item")

            # Account & Admin Panel (Owner role verified from server!)
            page.click("#nav-account")
            page.wait_for_selector("#openAdminPanelBtn:not(.hidden)", timeout=5000)
            assert "Ali" in page.inner_text("#accountName")
            page.click("#openAdminPanelBtn")
            page.wait_for_selector("#adminStatsGrid .surface-card", timeout=8000)
            print("  [PASS] Account view & RBAC Admin Dashboard loaded live metrics")

            # Desktop 1280px responsive check
            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(200)
            overflow_desktop = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
            assert not overflow_desktop, "Horizontal overflow detected at 1280px desktop width!"
            print("  [PASS] Desktop (1280px) responsive check without horizontal overflow")

            assert not page_errors, f"Uncaught page errors: {page_errors}"
            assert not console_errors, f"JS console errors: {console_errors}"
            assert not local_http_failures, f"Local API HTTP >=400 failures: {local_http_failures}"
            print("  [PASS] Zero JS pageerrors, zero local console errors, zero local HTTP >=400 failures")

            # Outside-Telegram preview fallback & API error resilience check
            guest_ctx = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
            guest_page = guest_ctx.new_page()
            guest_page.route("https://**/*", lambda route: route.abort())
            guest_page.goto(f"{base}/app", wait_until="domcontentloaded", timeout=20000)
            guest_page.wait_for_selector("#globalNoticeBanner:not(.hidden)", timeout=15000)
            assert "تليجرام" in guest_page.inner_text("#globalNoticeText")
            print("  [PASS] Outside-Telegram fallback banner displayed gracefully")
            guest_ctx.close()

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(TMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    print("\n=== PLAYWRIGHT HEADLESS BROWSER E2E VERIFICATION ===")
    run_browser_e2e()
    print(">>> BROWSER E2E VERIFICATION PASSED 100% <<<")
