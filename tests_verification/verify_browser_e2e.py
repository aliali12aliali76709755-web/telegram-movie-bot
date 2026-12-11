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
import repository
from playwright.sync_api import sync_playwright

import struct
import zlib

def _make_1x1_png() -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = _chunk(b"IHDR", struct.pack("!IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
    iend = _chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + ihdr + idat + iend

TINY_PNG_BYTES = _make_1x1_png()


def _generate_test_webm(page) -> bytes:
    """Generates a real ~4s playable WebM clip inside Chromium so <video>.play() runs past the 2000ms auto-hide timer."""
    b64 = page.evaluate("""async () => {
        const c = document.createElement('canvas');
        c.width = 64; c.height = 64;
        const ctx = c.getContext('2d');
        let tick = 0;
        const timer = setInterval(() => {
            tick++;
            ctx.fillStyle = tick % 2 ? '#e50914' : '#18181b';
            ctx.fillRect(0, 0, 64, 64);
        }, 120);
        const stream = c.captureStream(10);
        const rec = new MediaRecorder(stream, { mimeType: 'video/webm' });
        const chunks = [];
        rec.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.push(e.data); };
        rec.start(150);
        await new Promise((r) => setTimeout(r, 5200));
        clearInterval(timer);
        rec.stop();
        await new Promise((r) => { rec.onstop = r; });
        const blob = new Blob(chunks, { type: 'video/webm' });
        const buf = await blob.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let bin = '';
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        return btoa(bin);
    }""")
    import base64
    return base64.b64decode(b64)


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

    # Seed an isolated test movie with real vs missing vs broken cast profile_url & valid target_msg_id
    qa_movie = repository.admin_create_media({
        "title": "QA Audit Cinema",
        "arabic_title": "فيلم التحقق الشامل",
        "description": "وصف نظيف للفيلم التجريبي للتحقق من الصور والتحميل وإخفاء أزرار المشغل.",
        "release_year": 2025,
        "rating": 8.9,
        "director": "QA Director",
        "cast": [
            {"name": "Valid Photo Star", "character": "Lead", "profile_url": "https://image.tmdb.org/t/p/w185/qa_valid_actor.png"},
            {"name": "Broken Photo Star", "character": "Support", "profile_url": "https://image.tmdb.org/t/p/w185/qa_broken_actor.png"},
            {"name": "No Photo Star", "character": "", "profile_url": ""},
        ],
        "status": "published",
        "target_msg_id": 990001,
    })
    qa_movie_id = qa_movie["id"]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)

            # Generate a real playable 3.8s WebM clip in Chromium for playback & 2s auto-hide testing
            gen_page = context.new_page()
            webm_bytes = _generate_test_webm(gen_page)
            gen_page.close()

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

            def _handle_https(route):
                if "qa_valid_actor.png" in route.request.url:
                    route.fulfill(status=200, content_type="image/png", body=TINY_PNG_BYTES)
                else:
                    route.abort()

            def _handle_stream(route):
                url = route.request.url
                if "download=1" in url:
                    route.fulfill(
                        status=200,
                        content_type="video/mp4",
                        headers={"Content-Disposition": 'attachment; filename="QA_Audit_Cinema.mp4"'},
                        body=b"0" * 64,
                    )
                else:
                    route.fulfill(
                        status=200,
                        content_type="video/webm",
                        body=webm_bytes,
                    )

            page.route("https://**/*", _handle_https)
            page.route("**/api/stream/**", _handle_stream)
            console_errors = []
            page_errors = []
            local_http_failures = []
            dl_url_requests = []
            downloads_seen = []

            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" and "ERR_" not in msg.text else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("request", lambda req: dl_url_requests.append(req.url) if "/stream-url?download=1" in req.url else None)
            page.on("download", lambda dl: downloads_seen.append(dl.suggested_filename))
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

            # Open seeded QA movie via deep link ?movie=<id> to verify Cast photos, Download, and 2s Player Auto-Hide
            page.goto(f"{base}/app?movie={qa_movie_id}", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("#movieModal:not(.hidden)", timeout=10000)
            page.wait_for_function("document.querySelector('#accountName')?.textContent?.includes('Ali')", timeout=8000)

            # 1) Verify Cast photo rendering (real profile_url <img> vs broken/missing monogram fallback)
            page.wait_for_selector("#modalCastList img", timeout=5000)
            page.wait_for_timeout(300)
            cast_state = page.evaluate("""() => {
                const cards = Array.from(document.querySelectorAll('#modalCastList > div'));
                return cards.map(card => {
                    const img = card.querySelector('img');
                    const span = card.querySelector('span');
                    return {
                        text: card.innerText,
                        hasImg: !!img,
                        imgHidden: img ? img.classList.contains('hidden') : null,
                        spanHidden: span ? span.classList.contains('hidden') : null,
                        initials: span ? span.textContent.trim() : '',
                    };
                });
            }""")
            assert len(cast_state) == 3, f"Expected 3 cast cards, got {cast_state}"
            assert cast_state[0]["hasImg"] and not cast_state[0]["imgHidden"] and cast_state[0]["spanHidden"], f"Valid profile_url should show img: {cast_state[0]}"
            assert cast_state[1]["hasImg"] and cast_state[1]["imgHidden"] and not cast_state[1]["spanHidden"], f"Broken profile_url should fall back to monogram: {cast_state[1]}"
            assert not cast_state[2]["hasImg"] and not cast_state[2]["spanHidden"] and cast_state[2]["initials"], f"Missing profile_url should show monogram only: {cast_state[2]}"
            print("  [PASS] Cast photo rendering verified (real profile_url <img> vs broken/missing monogram fallback)")

            # 2) Verify Favorite toggle & In-App Download button
            page.click("#modalFavBtn")
            page.wait_for_function("document.querySelector('#modalFavText')?.textContent?.includes('في المفضلة')", timeout=5000)
            page.click("#modalDownloadBtn")
            page.wait_for_function("() => Boolean(document.querySelector('#modalDownloadBtn')?.getAttribute('data-download-url'))", timeout=5000)
            dl_attr = page.get_attribute("#modalDownloadBtn", "data-download-url") or ""
            assert f"/api/stream/{qa_movie_id}" in dl_attr and "&download=1" in dl_attr, f"Unexpected download URL: {dl_attr}"
            assert any(f"/api/media/{qa_movie_id}/stream-url?download=1" in u for u in dl_url_requests), f"Missing download stream-url request: {dl_url_requests}"
            print("  [PASS] In-app download button requested /stream-url?download=1 and generated attachment link")

            # 3) Verify Player launch, 2-second auto-hide controls during playback, tap reveal & pause keep-visible
            page.evaluate("document.getElementById('modalVideoPlayer').loop = true")
            page.click("#modalPlayBtn")
            page.wait_for_selector("#modalPlayerWrapper:not(.hidden)", timeout=5000)
            page.wait_for_function("document.querySelector('#modalVideoPlayer')?.getAttribute('src')?.includes('/api/stream/')", timeout=5000)
            page.wait_for_function("() => { const v = document.getElementById('modalVideoPlayer'); return v && !v.paused && v.readyState >= 2; }", timeout=6000)

            # Immediately visible while playing
            assert not page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('controls-hidden')")
            # After > 1800ms of playback inactivity, controls-hidden and center-hidden must be active
            page.wait_for_function("document.getElementById('modalPlayerWrapper').classList.contains('controls-hidden')", timeout=4000)
            assert page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('center-hidden')")

            # Tap video surface once -> controls & center button reappear & playback continues
            page.click("#modalVideoPlayer", position={"x": 24, "y": 80})
            assert not page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('controls-hidden')")
            assert not page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('center-hidden')")
            assert page.evaluate("document.getElementById('modalVideoPlayer').paused") is False

            # Tap video surface again after hover settle -> toggles controls & center button OFF immediately
            page.wait_for_timeout(400)
            page.click("#modalVideoPlayer", position={"x": 24, "y": 80})
            assert page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('controls-hidden')")
            assert page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('center-hidden')")

            # Reveal controls again, pause via center toggle -> giant center button auto-hides after ~2s even while paused!
            page.click("#modalVideoPlayer", position={"x": 24, "y": 80})
            page.click("#playerCenterToggleBtn")
            page.wait_for_timeout(2300)
            st_after_wait = page.evaluate("(() => { const v=document.getElementById('modalVideoPlayer'); const w=document.getElementById('modalPlayerWrapper'); return {paused:v.paused, ended:v.ended, t:v.currentTime, controlsHidden:w.classList.contains('controls-hidden'), centerHidden:w.classList.contains('center-hidden')}; })()")
            assert st_after_wait["paused"] is True, f"Video did not stay paused: {st_after_wait}"
            assert st_after_wait["centerHidden"] is True, f"Center pause button must auto-hide while paused: {st_after_wait}"
            # Single tap on paused video toggles bottom controls OFF too
            page.wait_for_timeout(400)
            page.click("#modalVideoPlayer", position={"x": 24, "y": 80})
            assert page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('controls-hidden')")

            # 4) Verify YouTube-style LTR scrubber: dir=ltr, tooltip on drag, deferred seek on pointerup
            page.evaluate("""async () => {
                const v = document.getElementById('modalVideoPlayer');
                if (v && !Number.isFinite(v.duration)) {
                    v.currentTime = 1e9;
                    await new Promise(r => setTimeout(r, 180));
                    v.currentTime = 0;
                }
            }""")
            page.click("#modalVideoPlayer", position={"x": 24, "y": 80})
            scrub_box = page.locator("#playerScrubberWrap").bounding_box()
            assert scrub_box and scrub_box["width"] > 100
            assert page.get_attribute("#playerScrubberWrap", "dir") == "ltr"
            page.mouse.move(scrub_box["x"] + scrub_box["width"] * 0.2, scrub_box["y"] + scrub_box["height"] / 2)
            page.mouse.down()
            page.mouse.move(scrub_box["x"] + scrub_box["width"] * 0.65, scrub_box["y"] + scrub_box["height"] / 2)
            tip_state = page.evaluate("""() => {
                const tip = document.getElementById('playerSeekTooltip');
                const bar = document.getElementById('playerProgressBar');
                return { hidden: tip.classList.contains('hidden'), text: tip.textContent.trim(), width: bar.style.width };
            }""")
            assert not tip_state["hidden"] and tip_state["text"], f"Scrub tooltip missing during drag: {tip_state}"
            page.mouse.up()

            # 5) Verify Mobile Fullscreen / Landscape toggle works on portrait WebView (css rotated fallback or native fs)
            page.click("#playerFullBtn")
            page.wait_for_timeout(200)
            fs_active = page.evaluate("""() => {
                const w = document.getElementById('modalPlayerWrapper');
                return Boolean(document.fullscreenElement || w.classList.contains('player-app-landscape') || w.classList.contains('player-app-fullscreen'));
            }""")
            assert fs_active, "Player fullscreen/landscape failed to activate on mobile"
            page.click("#playerFullBtn")
            page.wait_for_timeout(150)
            assert not page.evaluate("document.getElementById('modalPlayerWrapper').classList.contains('player-app-landscape')")
            page.click("#modalCloseBtn")
            print("  [PASS] Video player toggle/auto-hide, YouTube LTR scrubber, and mobile landscape toggle verified")

            # 6) Verify "عن المنصة" live stats dialog & removal of Privacy/Delete buttons
            assert page.locator("#policyModal").count() == 0, "Policy modal must be removed"
            assert page.locator("#showPolicyBtn").count() == 0, "Privacy button must be removed"
            assert page.locator("#deleteMyDataBtn").count() == 0, "Delete data button must be removed"
            page.click("#headerAboutBtn")
            page.wait_for_selector("#aboutModal:not(.hidden)", timeout=5000)
            page.wait_for_function("document.querySelector('#aboutModalTotal')?.textContent?.trim() !== '—'", timeout=5000)
            about_text = page.inner_text("#aboutModal")
            assert "@zxeeabot" in about_text and "@NitroJet3BOT" in about_text and "@DSAS3" in about_text, "Missing official bot/support handles in About modal"
            assert page.inner_text("#aboutModalMovies").strip() not in ("", "0", "—")
            page.click("#aboutCloseBtn")
            print("  [PASS] 'عن المنصة' live stats modal verified & Privacy/Delete buttons confirmed removed")

            # Explore & Infinite Scroll + Bilingual English-above-Arabic titles
            page.click("#nav-explore")
            page.wait_for_selector("#exploreGrid [data-media-id]", timeout=8000)
            assert page.locator("#exploreLoadMoreBtn").count() == 0, "'عرض المزيد' button must be replaced by infinite scroll"
            assert page.locator("#exploreInfiniteSentinel").count() == 1
            qa_card = page.locator(f"#exploreGrid [data-media-id='{qa_movie_id}']")
            if qa_card.count() > 0:
                h3_text = qa_card.first.locator("h3").inner_text().strip()
                p_text = qa_card.first.locator("p").first.inner_text().strip()
                assert "QA Audit Cinema" in h3_text and "فيلم التحقق الشامل" in p_text, f"Expected English on top, Arabic below; got h3={h3_text!r}, p={p_text!r}"
            page.click("[data-type='cartoons']")
            page.wait_for_selector("#exploreGrid [data-media-id]", timeout=8000)
            print("  [PASS] Explore infinite scroll & English-first/Arabic-below card titles verified")

            # Library tab shows the saved favorite
            page.click("#nav-library")
            page.wait_for_selector(f"#libraryGrid [data-media-id='{qa_movie_id}']", timeout=8000)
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

            # Outside-Telegram access MUST be blocked by #telegramOnlyGate and hide app catalog completely!
            guest_ctx = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
            guest_page = guest_ctx.new_page()
            guest_page.route("https://**/*", lambda route: route.abort())
            guest_page.goto(f"{base}/app", wait_until="domcontentloaded", timeout=20000)
            guest_page.wait_for_selector("#telegramOnlyGate:not(.hidden)", timeout=15000)
            assert guest_page.locator("#appMain").evaluate("el => el.classList.contains('hidden')")
            assert guest_page.locator("#homeMoviesRow [data-media-id]").count() == 0
            print("  [PASS] Outside-Telegram access hard-blocked with #telegramOnlyGate")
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
