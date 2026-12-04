import asyncio
import os
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

TMP_DIR = tempfile.mkdtemp(prefix="cj_bot_v2_")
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

import admin_handlers
import bot as bot_mod
import repository
from telethon import types as tl_types


def test_static_no_direct_video_delivery():
    bot_src = open(os.path.join(BASE_DIR, "bot.py"), "r", encoding="utf-8").read()
    assert "send_file(" not in bot_src, "bot.py must NOT call send_file() for direct video delivery"
    assert "والتحميل" not in bot_src, "bot.py must NOT mention direct bot download ('والتحميل')"
    assert "التحميل المباشر" not in bot_src, "bot.py must NOT offer direct bot download ('التحميل المباشر')"
    print("  [PASS] Zero direct video file send/download callbacks in bot.py")


def test_reply_inline_markup_serialization():
    wbtn = bot_mod.build_webapp_button("🚀 فتح", "https://example.com/app")
    rm = tl_types.ReplyInlineMarkup([tl_types.KeyboardButtonRow([wbtn])])
    raw = bytes(rm)
    assert isinstance(raw, (bytes, bytearray)) and len(raw) > 10

    for text, btns in [
        bot_mod.build_welcome_view(),
        bot_mod.build_about_platform_view(include_home=True),
        bot_mod.build_media_webapp_card({"id": 1, "clean_title": "Test Movie", "quality": "1080p"}),
    ]:
        assert text
        built = bot_mod.bot.build_reply_markup(btns)
        assert isinstance(bytes(built), (bytes, bytearray)) and len(bytes(built)) > 0
    print("  [PASS] ReplyInlineMarkup bytes(rm) serialization for WebView & inline views")


class FakeMsgEvent:
    def __init__(self, sender_id: int, raw_text: str, msg_id: int = 10):
        self.sender_id = sender_id
        self.chat_id = sender_id
        self.id = msg_id
        self.raw_text = raw_text
        self.is_private = True
        self.pattern_match = None
        self.replies = []
        self.edits = []
        self.answers = []

    async def get_sender(self):
        return SimpleNamespace(id=self.sender_id, username=f"user_{self.sender_id}", first_name="Test", last_name="")

    async def reply(self, text, buttons=None, **kwargs):
        self.replies.append((text, buttons, kwargs))
        return SimpleNamespace(id=99)

    async def edit(self, text, buttons=None, **kwargs):
        self.edits.append((text, buttons, kwargs))

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))


async def _run_async_bot_handler_tests():
    sent_messages = []
    send_file_calls = []

    orig_send_message = bot_mod.bot.send_message
    orig_send_file = getattr(bot_mod.bot, "send_file", None)

    async def fake_send_message(chat_id, text, buttons=None, **kwargs):
        sent_messages.append((chat_id, text, buttons, kwargs))
        return SimpleNamespace(id=101)

    async def fake_send_file(*args, **kwargs):
        send_file_calls.append((args, kwargs))
        raise AssertionError("bot.send_file must NEVER be called!")

    async def fake_check_subs(bot_inst, uid, force_live=False):
        return True, []

    bot_mod.bot.send_message = fake_send_message
    bot_mod.bot.send_file = fake_send_file
    orig_check_subs = admin_handlers.check_user_subscriptions
    admin_handlers.check_user_subscriptions = fake_check_subs

    try:
        # Pick a published movie from DB
        sample = database.get_miniapp_movies(page=1, limit=1, content_type="movies")["items"][0]
        sample_id = sample["id"]

        # 1. /start welcome
        ev_start = FakeMsgEvent(123456, "/start")
        ev_start.pattern_match = re.match(r"^\s*[\u200e\u200f]?/(?:start|ابدأ|بدء)(?:@[\w_]+)?(?:\s+(.+))?", "/start")
        await bot_mod.start_handler(ev_start)
        assert ev_start.replies, "/start produced no reply"
        assert "سينما جيت" in ev_start.replies[0][0]
        assert bot_mod._has_webview_buttons(ev_start.replies[0][1])

        # 2. /start movie_<id> deep link -> Mini App URL only, zero send_file
        ev_dl = FakeMsgEvent(123456, f"/start movie_{sample_id}")
        ev_dl.pattern_match = re.match(r"^\s*[\u200e\u200f]?/(?:start|ابدأ|بدء)(?:@[\w_]+)?(?:\s+(.+))?", f"/start movie_{sample_id}")
        sent_messages.clear()
        await bot_mod.start_handler(ev_dl)
        assert sent_messages and f"?movie={sample_id}" in str(bytes(bot_mod.bot.build_reply_markup(sent_messages[-1][2])))
        assert not send_file_calls

        # 3. /admin (owner vs non-admin)
        ev_admin_user = FakeMsgEvent(123456, "/admin")
        await bot_mod.admin_cmd_handler(ev_admin_user)
        assert not ev_admin_user.replies, "Regular user must not receive /admin menu"

        ev_admin_owner = FakeMsgEvent(6641619062, "/admin")
        await bot_mod.admin_cmd_handler(ev_admin_owner)
        assert ev_admin_owner.replies and "لوحة تحكم" in ev_admin_owner.replies[0][0]

        # 4. /settings & notification toggle
        ev_set = FakeMsgEvent(123456, "/settings")
        await bot_mod.settings_cmd_handler(ev_set)
        assert ev_set.replies and "إعدادات حسابك" in ev_set.replies[0][0]

        before_notif = repository.get_user_preferences(123456)["notifications_enabled"]
        ev_tog = FakeMsgEvent(123456, "")
        ev_tog.pattern_match = re.match(r"^user_(settings_menu|toggle_notif)", "user_toggle_notif")
        await bot_mod.user_settings_callback(ev_tog)
        after_notif = repository.get_user_preferences(123456)["notifications_enabled"]
        assert before_notif != after_notif

        # 5. /about & about_platform callback
        ev_about = FakeMsgEvent(123456, "/about")
        await bot_mod.about_cmd_handler(ev_about)
        assert ev_about.replies
        about_txt = ev_about.replies[0][0]
        assert "@zxeeabot" in about_txt and "@NitroJet3BOT" in about_txt and "@DSAS3" in about_txt

        ev_about_cb = FakeMsgEvent(123456, "")
        await bot_mod.about_platform_callback(ev_about_cb)
        assert ev_about_cb.edits and "@zxeeabot" in ev_about_cb.edits[0][0]

        # 6. safe_reply WebView -> Button.url fallback when Telegram rejects WebView button
        class RejectWebViewEvent(FakeMsgEvent):
            async def reply(self, text, buttons=None, **kwargs):
                if bot_mod._has_webview_buttons(buttons):
                    raise ValueError("BUTTON_TYPE_INVALID")
                return await super().reply(text, buttons=buttons, **kwargs)

        ev_fb = RejectWebViewEvent(123456, "/about")
        txt, btns = bot_mod.build_about_platform_view(include_home=True)
        await bot_mod.safe_reply(ev_fb, txt, buttons=btns)
        assert ev_fb.replies and not bot_mod._has_webview_buttons(ev_fb.replies[0][1])

        assert not send_file_calls, f"Unexpected send_file calls: {send_file_calls}"
        print("  [PASS] /start, /admin, /settings, /about, deep-link WebView-only & fallback handlers")
    finally:
        bot_mod.bot.send_message = orig_send_message
        if orig_send_file is not None:
            bot_mod.bot.send_file = orig_send_file
        admin_handlers.check_user_subscriptions = orig_check_subs


if __name__ == "__main__":
    print("=== AUDIT V2 BOT & ADMIN HANDLERS VERIFICATION ===")
    try:
        test_static_no_direct_video_delivery()
        test_reply_inline_markup_serialization()
        asyncio.run(_run_async_bot_handler_tests())
        print(">>> BOT & ADMIN HANDLERS VERIFICATION PASSED 100% <<<")
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
