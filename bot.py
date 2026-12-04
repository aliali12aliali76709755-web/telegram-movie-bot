import asyncio
import os
import sys
import time
import re
import urllib.parse
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
if hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass
import cryptg
from telethon import TelegramClient, events, Button, types, errors
from telethon.tl import types as tl_types
from telethon.sessions import MemorySession, StringSession
from database import (
    get_media_item_by_id, search_media, get_stats,
    get_series_seasons, get_season_episodes, get_next_episode,
)
import admin_service
import admin_handlers
import ai_service
import security_service
import repository

API_ID = int(os.environ.get("TELEGRAM_API_ID", "32374871") or 32374871)
API_HASH = os.environ.get("TELEGRAM_API_HASH", "88bae070f4b4fb8f348eb6a16e8879d2").strip()
MINIAPP_URL = os.environ.get("MINIAPP_URL", "https://telegram-movie-bot-jno5.onrender.com/app").strip()
BOT_TOKEN = security_service.get_bot_token()

def build_webapp_button(text: str, url: str):
    """Creates a native Telegram inline WebView button when supported by Telethon TL types."""
    if hasattr(tl_types, "KeyboardInlineButton") and hasattr(tl_types, "InlineButtonTypeWebView"):
        btn = tl_types.KeyboardInlineButton(
            text=text,
            type=tl_types.InlineButtonTypeWebView(url=url),
        )
        if Button._is_inline(btn):
            return btn
    return Button.url(text, url=url)

def build_media_webapp_url(item_id: int, is_episode: bool = False) -> str:
    if is_episode:
        return f"{MINIAPP_URL}?startapp=ep_{int(item_id)}"
    return f"{MINIAPP_URL}?movie={int(item_id)}"

def _has_webview_buttons(buttons) -> bool:
    if not buttons:
        return False
    wv_type = getattr(tl_types, "InlineButtonTypeWebView", None)
    if wv_type is None:
        return False
    rows = buttons if isinstance(buttons, (list, tuple)) else [[buttons]]
    for row in rows:
        row_items = row if isinstance(row, (list, tuple)) else [row]
        for btn in row_items:
            if isinstance(getattr(btn, "type", None), wv_type):
                return True
    return False

def _buttons_to_url_fallback(buttons):
    if not buttons:
        return buttons
    wv_type = getattr(tl_types, "InlineButtonTypeWebView", None)
    rows = buttons if isinstance(buttons, (list, tuple)) else [[buttons]]
    converted = []
    for row in rows:
        row_items = row if isinstance(row, (list, tuple)) else [row]
        new_row = []
        for btn in row_items:
            btn_type = getattr(btn, "type", None)
            if wv_type is not None and isinstance(btn_type, wv_type):
                new_row.append(Button.url(btn.text, url=btn_type.url))
            else:
                new_row.append(btn)
        converted.append(new_row)
    return converted

BOT_USERNAME = "@zxeeabot"
MOVIES_CHANNEL = -1004477353424
SERIES_CHANNEL = -1004453601662
CARTOON_MOVIES_CHANNEL = -1003901894816
CARTOON_SERIES_CHANNEL = -1004402755149
TURKISH_CHANNEL = -1004406749578
KOREAN_CHANNEL = -1004440175699

MOVIES_PEER = types.InputPeerChannel(channel_id=4477353424, access_hash=-8914780067918483052)
SERIES_PEER = types.InputPeerChannel(channel_id=4453601662, access_hash=-9118092575347429633)
CARTOON_MOVIES_PEER = types.InputPeerChannel(channel_id=3901894816, access_hash=1540610137206805463)
CARTOON_SERIES_PEER = types.InputPeerChannel(channel_id=4402755149, access_hash=-562466612351977560)
TURKISH_PEER = types.InputPeerChannel(channel_id=4406749578, access_hash=-8231970028434736864)
KOREAN_PEER = types.InputPeerChannel(channel_id=4440175699, access_hash=-6372852165671040727)

CHANNEL_PEERS_MAP = {
    MOVIES_CHANNEL: MOVIES_PEER,
    SERIES_CHANNEL: SERIES_PEER,
    CARTOON_MOVIES_CHANNEL: CARTOON_MOVIES_PEER,
    CARTOON_SERIES_CHANNEL: CARTOON_SERIES_PEER,
    TURKISH_CHANNEL: TURKISH_PEER,
    KOREAN_CHANNEL: KOREAN_PEER,
}

def get_channel_peers_for_item(item):
    """
    Returns ordered list of candidate peers to fetch target_msg_id from.
    1. Exact channel_id if set on item.
    2. Category-based peer (cartoon movies/series, turkish, korean).
    3. Primary and fallback peers (movies/series).
    """
    peers = []
    if not item:
        return [MOVIES_PEER, SERIES_PEER]
    cid = item.get('channel_id')
    if cid and cid in CHANNEL_PEERS_MAP:
        peers.append(CHANNEL_PEERS_MAP[cid])

    is_cartoon = item.get('is_cartoon', 0)
    is_series = item.get('is_series', 0)
    raw = item.get('raw_caption', '') or ''
    genres = str(item.get('genres', '') or '')
    title = item.get('clean_title', '') or ''

    if is_cartoon or 'كرتون' in raw or 'أنمي' in raw or 'انمي' in raw or 'رسوم متحركة' in genres or 'كرتون' in title:
        if is_series:
            if CARTOON_SERIES_PEER not in peers:
                peers.append(CARTOON_SERIES_PEER)
            if CARTOON_MOVIES_PEER not in peers:
                peers.append(CARTOON_MOVIES_PEER)
        else:
            if CARTOON_MOVIES_PEER not in peers:
                peers.append(CARTOON_MOVIES_PEER)
            if CARTOON_SERIES_PEER not in peers:
                peers.append(CARTOON_SERIES_PEER)

    if 'تركي' in raw or 'تركية' in raw or 'تركي' in title:
        if TURKISH_PEER not in peers:
            peers.append(TURKISH_PEER)

    if is_series:
        if SERIES_PEER not in peers:
            peers.append(SERIES_PEER)
        if MOVIES_PEER not in peers:
            peers.append(MOVIES_PEER)
    else:
        if MOVIES_PEER not in peers:
            peers.append(MOVIES_PEER)
        if SERIES_PEER not in peers:
            peers.append(SERIES_PEER)

    return peers

COVER_IMAGE_PATH = os.path.join(os.path.dirname(__file__), "custom_cover.jpg")
THUMB_IMAGE_PATH = os.path.join(os.path.dirname(__file__), "custom_thumb_320.jpg")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TELETHON CLOUD RESILIENCE & MTPROTO AUTO-TIME SYNC PATCH
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Fixes MTProto clock drift and container sleep/wake desync:
# Prevents "Server sent a very new message with ID ... SecurityError: Too many messages had to be ignored consecutively"
try:
    import struct
    from telethon.network import mtprotostate

    def _resilient_decrypt_message_data(self, body):
        now = time.time()
        if len(body) < 8:
            raise mtprotostate.InvalidBufferError(body)

        key_id = struct.unpack('<Q', body[:8])[0]
        if key_id != self.auth_key.key_id:
            raise mtprotostate.SecurityError('Server replied with an invalid auth key')

        msg_key = body[8:24]
        aes_key, aes_iv = self._calc_key(self.auth_key.key, msg_key, False)
        body = mtprotostate.AES.decrypt_ige(body[24:], aes_key, aes_iv)

        our_key = mtprotostate.sha256(self.auth_key.key[96:96 + 32] + body)
        if msg_key != our_key.digest()[8:24]:
            raise mtprotostate.SecurityError("Received msg_key doesn't match with expected one")

        reader = mtprotostate.BinaryReader(body)
        reader.read_long()
        if reader.read_long() != self.id:
            raise mtprotostate.SecurityError('Server replied with a wrong session ID (see FAQ for details)')

        remote_msg_id = reader.read_long()
        if remote_msg_id % 2 != 1:
            raise mtprotostate.SecurityError('Server sent an even msg_id')

        if remote_msg_id <= self._highest_remote_id and remote_msg_id in self._recent_remote_ids:
            self._log.warning('Server resent the older message %d, ignoring', remote_msg_id)
            self._count_ignored()
            return None

        remote_sequence = reader.read_int()
        reader.read_int()
        obj = reader.tgread_object()

        if obj.CONSTRUCTOR_ID in (mtprotostate.BadServerSalt.CONSTRUCTOR_ID, mtprotostate.BadMsgNotification.CONSTRUCTOR_ID):
            self.update_time_offset(remote_msg_id)
        else:
            remote_msg_time = remote_msg_id >> 32
            time_delta = (now + self.time_offset) - remote_msg_time

            # If time drifted beyond tolerance (e.g. cloud VM paused or NTP drifted),
            # auto-synchronize MTProto time offset immediately instead of bricking!
            if time_delta > mtprotostate.MSG_TOO_OLD_DELTA or -time_delta > mtprotostate.MSG_TOO_NEW_DELTA:
                self.update_time_offset(remote_msg_id)
                self._ignore_count = 0

        self._recent_remote_ids.append(remote_msg_id)
        self._highest_remote_id = remote_msg_id
        self._ignore_count = 0

        return mtprotostate.TLMessage(remote_msg_id, remote_sequence, obj)

    mtprotostate.MTProtoState.decrypt_message_data = _resilient_decrypt_message_data
    print("🛡️ Telethon resilience & MTProto auto-resync patch installed successfully!", flush=True)
except Exception as _patch_err:
    print(f"⚠️ Telethon patch notice: {_patch_err}", flush=True)

def _load_bot_session_str():
    try:
        sess_file = os.path.join(os.path.dirname(__file__), 'bot_session_str.txt')
        if os.path.exists(sess_file):
            with open(sess_file, 'r', encoding='utf-8') as f:
                s = f.read().strip()
                if s:
                    return s
    except Exception:
        pass
    try:
        from database import get_mongo_db
        mdb = get_mongo_db()
        if mdb is not None:
            doc = mdb['bot_config'].find_one({'_id': 'bot_session'})
            if doc and doc.get('session_str'):
                return doc['session_str']
    except Exception:
        pass
    return ""

BOT_SESSION_STR = _load_bot_session_str()
bot = TelegramClient(StringSession(BOT_SESSION_STR), API_ID, API_HASH, connection_retries=None, retry_delay=3)

async def safe_answer(event, *args, **kwargs):
    """Safely answers a callback query without raising QueryIdInvalidError if expired."""
    if not event:
        return None
    try:
        return await event.answer(*args, **kwargs)
    except Exception:
        return None

async def safe_reply(event, text, buttons=None, **kwargs):
    """Replies safely, falling back to Button.url if Telegram/Telethon rejects WebView inline buttons."""
    try:
        return await event.reply(text, buttons=buttons, **kwargs)
    except Exception as e:
        if buttons is not None and _has_webview_buttons(buttons):
            print(f"⚠️ WebView button reply fallback to Button.url: {security_service.mask_secret(str(e))}", flush=True)
            return await event.reply(text, buttons=_buttons_to_url_fallback(buttons), **kwargs)
        raise

async def safe_send_message(chat_id, text, buttons=None, **kwargs):
    """Sends message safely, falling back to Button.url if Telegram/Telethon rejects WebView inline buttons."""
    try:
        return await bot.send_message(chat_id, text, buttons=buttons, **kwargs)
    except Exception as e:
        if buttons is not None and _has_webview_buttons(buttons):
            print(f"⚠️ WebView button send fallback to Button.url: {security_service.mask_secret(str(e))}", flush=True)
            return await bot.send_message(chat_id, text, buttons=_buttons_to_url_fallback(buttons), **kwargs)
        raise

async def safe_edit(event, text, buttons=None, **kwargs):
    """Edits message safely, ignoring MessageNotModifiedError and falling back to Button.url if needed."""
    try:
        return await event.edit(text, buttons=buttons, **kwargs)
    except errors.MessageNotModifiedError:
        return None
    except Exception as e:
        if buttons is not None and _has_webview_buttons(buttons):
            print(f"⚠️ WebView button edit fallback to Button.url: {security_service.mask_secret(str(e))}", flush=True)
            try:
                return await event.edit(text, buttons=_buttons_to_url_fallback(buttons), **kwargs)
            except errors.MessageNotModifiedError:
                return None
        raise

SEASON_NAMES = {
    1: "الأول", 2: "الثاني", 3: "الثالث", 4: "الرابع",
    5: "الخامس", 6: "السادس", 7: "السابع", 8: "الثامن",
    9: "التاسع", 10: "العاشر"
}

STORE_BOT_USERNAME = os.environ.get("STORE_BOT_USERNAME", "@NitroJet3BOT")

def build_welcome_view():
    text = (
        "أهلاً بك في **سينما جيت (CinemaJet)** 🎬\n\n"
        "• افتح **التطبيق المصغر** لتصفح المكتبة، المشاهدة الفورية، وحفظ المفضلة داخل تليجرام.\n"
        "• أو أرسل اسم أي فيلم أو مسلسل هنا وسأفتحه لك داخل التطبيق مباشرة.\n"
        "• لا تتذكر اسم العمل؟ جرّب **باحث المشاهد بالذكاء الاصطناعي**!"
    )
    buttons = [
        [build_webapp_button("🚀 فتح تطبيق سينما جيت 🎬", MINIAPP_URL)],
        [
            Button.inline("🧠 باحث المشاهد", data="ai_user_start"),
            Button.inline("✨ اقترح لي أفلام", data="ai_user_suggest")
        ],
        [
            Button.inline("⚙️ الإعدادات والتنبيهات", data="user_settings_menu"),
            Button.inline("ℹ️ عن المنصة", data="about_platform")
        ]
    ]
    return text, buttons

def build_about_platform_view(include_home: bool = True):
    try:
        stats = get_stats() or {}
    except Exception:
        stats = {}
    total_items = int(stats.get("total", 0) or 0)
    total_movies = int(stats.get("total_movies", 0) or 0)
    total_series = int(stats.get("total_series", 0) or 0)
    text = (
        "ℹ️ **عن منصة سينما جيت (CinemaJet)** 🎬\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "منصة عربية متكاملة لمشاهدة وتنزيل الأفلام والمسلسلات والأنمي بجودة عالية مباشرة عبر التطبيق المصغر والموقع الرسمي.\n\n"
        "📊 **إحصائيات المكتبة الحالية:**\n"
        f"• 🎞️ إجمالي الأعمال: **{total_items:,}**\n"
        f"• 🎬 الأفلام المتوفرة: **{total_movies:,}**\n"
        f"• 📺 المسلسلات المتوفرة: **{total_series:,}**\n\n"
        "🔗 **الحسابات والقنوات الرسمية:**\n"
        f"• 🤖 البوت الرسمي: {BOT_USERNAME}\n"
        f"• 🛍️ متجر البوت: {STORE_BOT_USERNAME}\n"
        "• 👨‍💻 الدعم الفني: @DSAS3\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "👇 **اضغط لفتح التطبيق المصغر:**"
    )
    buttons = [
        [build_webapp_button("🚀 فتح تطبيق سينما جيت 🎬", MINIAPP_URL)],
        [
            Button.url("🛍️ متجر البوت", url="https://t.me/NitroJet3BOT"),
            Button.url("👨‍💻 الدعم الفني", url="https://t.me/DSAS3")
        ]
    ]
    if include_home:
        buttons.append([Button.inline("🏠 الرئيسية", data="back_home")])
    return text, buttons

def build_media_webapp_card(item: dict, is_episode: bool = False, is_owner: bool = False):
    item_id = int(item["id"])
    url = build_media_webapp_url(item_id, is_episode=is_episode)
    if is_episode:
        series_title = item.get("series_title") or item.get("clean_title") or "مسلسل"
        season_num = item.get("season_num", 1)
        episode_num = item.get("episode_num", 1)
        s_name = SEASON_NAMES.get(season_num, str(season_num))
        text = (
            f"📺 **مسلسل: {series_title}**\n"
            f"🍿 **الموسم {s_name} — الحلقة {episode_num}**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            "🎬 **المشاهدة والتنزيل متاحان حصرياً داخل تطبيق سينما جيت والموقع:**"
        )
        btn_label = "🎬 فتح الحلقة في سينما جيت"
        copy_data = f"copylink_ep_{item_id}"
    elif item.get("is_series") == 1:
        series_title = item.get("series_title") or item.get("clean_title") or "مسلسل"
        seasons = get_series_seasons(series_title)
        text = (
            f"📺 **{series_title}**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            f"• عدد المواسم المتوفرة: **{len(seasons)}**\n"
            "🎬 **المشاهدة والتنزيل متاحان حصرياً داخل تطبيق سينما جيت والموقع:**"
        )
        btn_label = "📺 فتح المسلسل في سينما جيت"
        copy_data = f"copylink_series_{item_id}"
    else:
        title = item.get("clean_title") or item.get("arabic_title") or "فيلم"
        quality = item.get("quality") or "HD"
        year = item.get("release_year")
        year_line = f"📅 **السنة:** {year}\n" if year else ""
        text = (
            f"🎬 **فيلم: {title}**\n"
            f"🌟 **الجودة:** {quality}\n"
            f"{year_line}"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            "🍿 **المشاهدة والتنزيل متاحان حصرياً داخل تطبيق سينما جيت والموقع:**"
        )
        btn_label = "🎬 فتح الفيلم في سينما جيت"
        copy_data = f"copylink_movie_{item_id}"

    buttons = [[build_webapp_button(btn_label, url)]]
    if is_owner:
        buttons.append([Button.inline("🔗 نسخ رابط المشاركة", data=copy_data)])
    return text, buttons

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 1. ADMIN COMMANDS & STATE HANDLER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/admin(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def admin_cmd_handler(event):
    if not event.sender_id:
        return
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return

    if not admin_handlers.is_admin(event.sender_id):
        return
    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
    ai_service.set_user_ai_mode(event.sender_id, False)
    ai_service.set_admin_ai_mode(event.sender_id, False)
    text = admin_handlers.get_main_menu_text(event.sender_id)
    buttons = admin_handlers.get_main_menu_buttons()
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:cancel|exit|الغاء|إلغاء|خروج)(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def cancel_cmd_handler(event):
    if not event.sender_id:
        return
    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
    ai_service.set_user_ai_mode(event.sender_id, False)
    ai_service.set_admin_ai_mode(event.sender_id, False)
    await safe_reply(event, "✅ تم إلغاء العملية والعودة للوضع الطبيعي.", buttons=Button.clear())

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 2. START COMMAND HANDLER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:start|ابدأ|بدء)(?:@[\w_]+)?(?:\s+(.+))?', func=lambda e: e.is_private))
async def start_handler(event):
    if not event.sender_id:
        return
    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
    ai_service.set_user_ai_mode(event.sender_id, False)
    ai_service.set_admin_ai_mode(event.sender_id, False)

    try:
        sender = await event.get_sender()
        admin_service.record_user(
            event.sender_id,
            username=getattr(sender, 'username', None),
            first_name=getattr(sender, 'first_name', None),
            last_name=getattr(sender, 'last_name', None)
        )
    except Exception:
        admin_service.record_user(event.sender_id)

    # Reject blocked users safely
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت. للاستفسار تواصل مع الدعم الفني.")
        return

    # Check Mandatory Subscription (bypass for admin) - strictly live check!
    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id, force_live=True)
        if not is_ok:
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_reply(event, text, buttons=buttons)
            return

    param = event.pattern_match.group(1) if event.pattern_match else None
    if param:
        param = param.strip()
        if param.lower() == "about":
            text, buttons = build_about_platform_view(include_home=True)
            await safe_reply(event, text, buttons=buttons)
            return
        if param.lower() == "settings":
            await settings_cmd_handler(event)
            return

        target_id = None
        hint = None

        try:
            if param.startswith("movie_"):
                target_id = int(param.replace("movie_", ""))
                hint = "movie"
            elif param.startswith("series_"):
                target_id = int(param.replace("series_", ""))
                hint = "series"
            elif param.startswith("ep_") or param.startswith("episode_"):
                clean_param = param.replace("episode_", "").replace("ep_", "")
                target_id = int(clean_param)
                hint = "ep"
            elif param.isdigit():
                target_id = int(param)

            if target_id is not None:
                item = get_media_item_by_id(target_id)
                if item and item.get('is_series') == 1:
                    if hint == "ep" or (item.get('episode_num') and item.get('target_msg_id') and hint != "series"):
                        await deliver_episode_by_id(event.chat_id, target_id, reply_to=event.id)
                    else:
                        await display_series_by_id(event.chat_id, target_id, reply_to=event.id)
                else:
                    await deliver_movie_by_id(event.chat_id, target_id, reply_to=event.id)
                return
        except Exception as e:
            print(f"Deep link dispatch error for {param}: {security_service.mask_secret(str(e))}")

    text, buttons = build_welcome_view()
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:app|webapp|cinema|تطبيق)(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def miniapp_cmd_handler(event):
    if not event.sender_id:
        return
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return
    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_reply(event, text, buttons=buttons)
            return
    text = (
        "🍿 **تطبيق سينما جيت المصغر (CinemaJet Mini App)** 🎬\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "تصفح مكتبة الأفلام والمسلسلات والكرتون كاملة، تابع المشاهدة من آخر موضع، واحفظ مفضلاتك داخل تليجرام مباشرة:\n\n"
        "👇 **اضغط لفتح التطبيق المصغر:**"
    )
    buttons = [
        [build_webapp_button("🚀 فتح تطبيق سينما جيت 🎬", MINIAPP_URL)],
        [
            Button.url("🛍️ زيارة متجر البوت", url="https://t.me/NitroJet3BOT"),
            Button.inline("ℹ️ عن المنصة", data="about_platform")
        ]
    ]
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:about|حول|عن_المنصة)(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def about_cmd_handler(event):
    if not event.sender_id:
        return
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return
    text, buttons = build_about_platform_view(include_home=True)
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.CallbackQuery(data=b"about_platform"))
async def about_platform_callback(event):
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 تم تقييد وصول هذا الحساب.", alert=True)
        return
    await safe_answer(event)
    text, buttons = build_about_platform_view(include_home=True)
    try:
        await safe_edit(event, text, buttons=buttons)
    except Exception:
        await safe_reply(event, text, buttons=buttons)

@bot.on(events.CallbackQuery(data=b"back_home"))
async def back_home_callback(event):
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 تم تقييد وصول هذا الحساب.", alert=True)
        return
    await safe_answer(event)
    text, buttons = build_welcome_view()
    try:
        await safe_edit(event, text, buttons=buttons)
    except Exception:
        await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:settings|اعدادات|الإعدادات)(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def settings_cmd_handler(event):
    if not event.sender_id:
        return
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return
    prefs = repository.get_user_preferences(event.sender_id)
    notif_on = bool(prefs.get("notifications_enabled", 1))
    notif_label = "مفعلة 🟢" if notif_on else "معطلة 🔴"
    toggle_label = "🔕 تعطيل تنبيهات الأعمال الجديدة" if notif_on else "🔔 تفعيل تنبيهات الأعمال الجديدة"
    text = (
        "⚙️ **إعدادات حسابك في سينما جيت**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"• تنبيهات الحلقات والأعمال الجديدة: **{notif_label}**\n"
        "• إدارة الخصوصية، المفضلة، وسجل المشاهدة متاحة داخل التطبيق المصغر."
    )
    buttons = [
        [Button.inline(toggle_label, data="user_toggle_notif")],
        [build_webapp_button("👤 فتح الحساب والإعدادات", f"{MINIAPP_URL}?tab=account")],
        [Button.inline("ℹ️ عن المنصة", data="about_platform")],
    ]
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.CallbackQuery(pattern=r'^user_(settings_menu|toggle_notif)'))
async def user_settings_callback(event):
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 عذراً، تم تقييد وصول هذا الحساب.", alert=True)
        return
    action = event.pattern_match.group(1)
    if action == "toggle_notif":
        cur = repository.get_user_preferences(event.sender_id)
        new_val = 0 if cur.get("notifications_enabled", 1) else 1
        repository.update_user_preferences(event.sender_id, notifications_enabled=new_val)
        await safe_answer(event, "✅ تم حفظ تفضيل التنبيهات بنجاح", alert=False)
    else:
        await safe_answer(event)
    prefs = repository.get_user_preferences(event.sender_id)
    notif_on = bool(prefs.get("notifications_enabled", 1))
    notif_label = "مفعلة 🟢" if notif_on else "معطلة 🔴"
    toggle_label = "🔕 تعطيل تنبيهات الأعمال الجديدة" if notif_on else "🔔 تفعيل تنبيهات الأعمال الجديدة"
    text = (
        "⚙️ **إعدادات حسابك في سينما جيت**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"• تنبيهات الحلقات والأعمال الجديدة: **{notif_label}**"
    )
    buttons = [
        [Button.inline(toggle_label, data="user_toggle_notif")],
        [build_webapp_button("👤 فتح الحساب والإعدادات", f"{MINIAPP_URL}?tab=account")],
        [Button.inline("🏠 الرئيسية", data="back_home")],
    ]
    try:
        await safe_edit(event, text, buttons=buttons)
    except Exception:
        await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?/(?:ai|ذكاء)(?:@[\w_]+)?(?:\s|$)', func=lambda e: e.is_private))
async def ai_cmd_handler(event):
    if not event.sender_id:
        return
    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return

    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_reply(event, text, buttons=buttons)
            return

    ai_service.set_user_ai_mode(event.sender_id, True)
    text = (
        "🧠 **باحث المشاهد والاقتراحات بالذكاء الاصطناعي 🎬**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "نسيت اسم فيلم أو تبحث عن عمل بمواصفات معينة؟\n\n"
        "✨ اشرح لي أي مشهد، أو قصة، أو شخصيات، أو اطلب اقتراحات ذكية وسأساعدك وأوجهك مباشرة لصفحة العمل في تطبيق سينما جيت!\n\n"
        "✍️ **أرسل وصفك أو طلبك الآن في رسالة:**"
    )
    buttons = [[Button.inline("❌ خروج من وضع الذكاء الاصطناعي", data="ai_user_exit")]]
    await safe_reply(event, text, buttons=buttons)

@bot.on(events.NewMessage(pattern=r'^\s*[\u200e\u200f]?(?:/(?:support|help|مساعدة|دعم)(?:@[\w_]+)?(?:\s|$)|.*الدعم\s*الفني.*)', func=lambda e: e.is_private))
async def support_handler(event):
    text = (
        "💬 **قسم الدعم الفني والمساعدة**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "لطلب أي فيلم أو مسلسل، أو للإبلاغ عن أي استفسار أو مشكلة، "
        "يسعدنا تواصلك مباشرة مع فريق الدعم الفني عبر الرابط أدناه:\n\n"
        f"• 👨‍💻 الدعم الفني: @DSAS3\n"
        f"• 🤖 البوت الرسمي: {BOT_USERNAME}\n"
        f"• 🛍️ المتجر: {STORE_BOT_USERNAME}"
    )
    buttons = [
        [Button.url("👨‍💻 تواصل مع الدعم الفني", url="https://t.me/DSAS3")],
        [
            build_webapp_button("🚀 فتح تطبيق سينما جيت 🎬", MINIAPP_URL),
            Button.inline("ℹ️ عن المنصة", data="about_platform")
        ]
    ]
    await safe_reply(event, text, buttons=buttons)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 3. TEXT & SEARCH HANDLER (WITH ADMIN STATE INTERCEPTION)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.NewMessage(func=lambda e: e.is_private))
async def general_message_handler(event):
    if not event.sender_id:
        return
    raw_text = (event.raw_text or event.text or "").strip()
    admin_state = admin_handlers.ADMIN_STATES.get(event.sender_id)
    is_bcast_media = (
        admin_state
        and admin_state.get("action") == "broadcast_await_msg"
        and admin_handlers.is_admin(event.sender_id)
        and (getattr(event, "media", None) or getattr(event, "fwd_from", None))
    )
    if not raw_text and not is_bcast_media:
        return

    clean_cmd_text = raw_text.lstrip('\u200e\u200f \t')
    # Skip any slash commands (handled by dedicated command handlers)
    if clean_cmd_text.startswith('/'):
        return

    # Skip support phrase handled by support_handler
    if re.search(r'الدعم\s*الفني', raw_text):
        return

    # 1. Intercept Admin interactive states (with strict RBAC check)
    if event.sender_id in admin_handlers.ADMIN_STATES:
        if not admin_handlers.is_admin(event.sender_id):
            admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
        else:
            state = admin_handlers.ADMIN_STATES[event.sender_id]
            action = state.get('action')

            if action == 'broadcast_await_msg':
                if not admin_handlers.has_admin_permission(event.sender_id, "notifications.manage"):
                    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
                    await safe_reply(event, "⚠️ غير مصرح لك بتنفيذ الإذاعة الجماعية.")
                    return
                admin_handlers.ADMIN_STATES[event.sender_id] = {
                    'action': 'broadcast_confirm',
                    'msg': event
                }
                user_ids = admin_service.get_all_user_ids()
                buttons = [
                    [Button.inline("🚀 تأكيد وبدء الإذاعة فوراً", data="adm_bcast_confirm")],
                    [Button.inline("❌ إلغاء الإذاعة", data="adm_bcast_cancel")]
                ]
                await safe_reply(
                    event,
                    f"📢 **تم استلام رسالة الإذاعة بنجاح!**\n\n"
                    f"👥 سيتم إرسالها إلى: **{len(user_ids):,}** مستخدم.\n"
                    f"⚠️ هل أنت متأكد من بدء الإذاعة الجماعية الآن؟",
                    buttons=buttons
                )
                return

            elif action == 'fsub_add_title':
                if not admin_handlers.has_admin_permission(event.sender_id, "fsub.manage"):
                    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
                    await safe_reply(event, "⚠️ غير مصرح لك بإدارة الاشتراك الإجباري.")
                    return
                state['title'] = raw_text
                state['action'] = 'fsub_add_link'
                type_name = 'البوت' if state['type'] == 'bot' else ('القناة' if state['type'] == 'channel' else 'القروب')
                await safe_reply(
                    event,
                    f"🔗 **أرسل الآن رابط {type_name} أو المعرف العام:**\n"
                    f"مثال: `https://t.me/example` أو `@example`\n\n"
                    f"• للإلغاء، أرسل `/cancel`."
                )
                return

            elif action == 'fsub_add_link':
                if not admin_handlers.has_admin_permission(event.sender_id, "fsub.manage"):
                    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
                    await safe_reply(event, "⚠️ غير مصرح لك بإدارة الاشتراك الإجباري.")
                    return
                state['link'] = raw_text
                if state['type'] == 'bot':
                    admin_service.add_mandatory_channel(
                        title=state['title'],
                        link_or_username=state['link'],
                        chat_id=None,
                        channel_type='bot'
                    )
                    del admin_handlers.ADMIN_STATES[event.sender_id]
                    text, buttons = admin_handlers.get_fsub_view()
                    await safe_reply(event, f"✅ **تمت إضافة البوت ({state['title']}) بنجاح!**", buttons=buttons)
                    return
                else:
                    state['action'] = 'fsub_add_chat_id'
                    type_name = 'القناة' if state['type'] == 'channel' else 'القروب'
                    await safe_reply(
                        event,
                        f"🆔 **أرسل الآن معرف {type_name} الرقمي (Chat ID) أو المعرف العام (@username) للتحقق:**\n"
                        f"• للعامة: `@channel_username`\n"
                        f"• للخاصة: آيدي القناة الرقمي مثل `-1001234567890`\n"
                        f"*(ملاحظة هامة: يجب رفع البوت مشرفاً في القناة/القروب ليتمكن من فحص الأعضاء)*\n\n"
                        f"• أو أرسل نفس الرابط/المعرف إذا كانت عامة."
                    )
                    return

            elif action == 'fsub_add_chat_id':
                if not admin_handlers.has_admin_permission(event.sender_id, "fsub.manage"):
                    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
                    await safe_reply(event, "⚠️ غير مصرح لك بإدارة الاشتراك الإجباري.")
                    return
                chat_id_val = raw_text
                admin_service.add_mandatory_channel(
                    title=state['title'],
                    link_or_username=state['link'],
                    chat_id=chat_id_val,
                    channel_type=state['type']
                )
                del admin_handlers.ADMIN_STATES[event.sender_id]
                text, buttons = admin_handlers.get_fsub_view()
                await safe_reply(event, f"✅ **تمت إضافة {state['title']} بنجاح وتفعيل الفحص!**", buttons=buttons)
                return

            elif action == 'ai_await_key':
                if not admin_handlers.has_admin_permission(event.sender_id, "admin.key"):
                    admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
                    await safe_reply(event, "⚠️ غير مصرح لك بتحديث مفتاح الذكاء الاصطناعي.")
                    return
                key_input = raw_text
                del admin_handlers.ADMIN_STATES[event.sender_id]
                status_msg = await safe_reply(event, "⏳ جاري اختبار وصلاحية المفتاح مع مزود الذكاء الاصطناعي...")
                ok, res = await asyncio.to_thread(ai_service.test_api_key, key_input)
                if ok:
                    ai_service.set_ai_api_key(key_input)
                    text, buttons = admin_handlers.get_ai_settings_view()
                    await status_msg.edit("🎉 **تم حفظ واختبار مفتاح الـ API بنجاح!**\nالذكاء الاصطناعي مفعّل وجاهز لخدمة المستخدمين والمدير فوراً.", buttons=buttons)
                else:
                    text, buttons = admin_handlers.get_ai_settings_view()
                    safe_res = security_service.mask_secret(str(res))[:120]
                    await status_msg.edit(f"❌ **فشل التحقق من المفتاح:**\n`{safe_res}`\n\nيرجى التأكد من صحة المفتاح وإعادة المحاولة.", buttons=buttons)
                return

    # 1.5 Intercept Admin AI Assistant Dialogue
    if admin_handlers.is_admin(event.sender_id) and ai_service.is_admin_in_ai_mode(event.sender_id):
        try:
            async with bot.action(event.chat_id, 'typing'):
                ai_reply = await asyncio.to_thread(ai_service.chat_with_admin_ai, event.sender_id, raw_text)
        except Exception:
            ai_reply = await asyncio.to_thread(ai_service.chat_with_admin_ai, event.sender_id, raw_text)

        buttons = [
            [Button.inline("🔄 مسح الذاكرة", data="adm_ai_reset_mem")],
            [Button.inline("❌ إنهاء المحادثة والعودة للوحة", data="adm_ai_exit")]
        ]
        await safe_reply(event, ai_reply, buttons=buttons)
        return

    # 2. Record User & Check Mandatory Subscription
    try:
        sender = await event.get_sender()
        admin_service.record_user(
            event.sender_id,
            username=getattr(sender, 'username', None),
            first_name=getattr(sender, 'first_name', None),
            last_name=getattr(sender, 'last_name', None)
        )
    except Exception:
        admin_service.record_user(event.sender_id)

    if repository.is_user_blocked(event.sender_id):
        await safe_reply(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.")
        return

    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_reply(event, text, buttons=buttons)
            return

    # 2.5 Intercept User Movie Detective & Recommender AI Mode
    if ai_service.is_user_in_ai_mode(event.sender_id):
        try:
            async with bot.action(event.chat_id, 'typing'):
                res = await asyncio.to_thread(ai_service.chat_with_user_ai, event.sender_id, raw_text)
        except Exception:
            res = await asyncio.to_thread(ai_service.chat_with_user_ai, event.sender_id, raw_text)

        reply_text = res.get('response_text', '')
        buttons = []
        is_owner = admin_handlers.is_owner(event.sender_id)
        for s in res.get('series', [])[:3]:
            btn_text = f"📺 {s['series_title']} ({s['seasons_count']} مواسم)"
            webapp_btn = build_webapp_button(btn_text, build_media_webapp_url(s['first_id']))
            if is_owner:
                buttons.append([
                    webapp_btn,
                    Button.inline("🔗 نسخ الرابط", data=f"copylink_series_{s['first_id']}")
                ])
            else:
                buttons.append([webapp_btn])

        for m in res.get('movies', [])[:4]:
            mb = round((m.get('file_size') or 0) / (1024 * 1024))
            clean_disp = re.sub(r'[*_~`]+', '', m.get('clean_title') or '').strip()
            qual = m.get('quality') or 'HD'
            webapp_btn = build_webapp_button(
                f"🎬 {clean_disp[:28]} ({qual} | {mb}MB)",
                build_media_webapp_url(m['id'])
            )
            if is_owner:
                buttons.append([
                    webapp_btn,
                    Button.inline("🔗 نسخ الرابط", data=f"copylink_movie_{m['id']}")
                ])
            else:
                buttons.append([webapp_btn])

        if res.get('movies') or res.get('series'):
            reply_text += "\n\n🍿 **العمل متوفر — اضغط لفتحه داخل تطبيق سينما جيت والموقع:**"
        elif res.get('searched_terms'):
            reply_text += "\n\n⚠️ **هذا العمل غير متوفر حالياً في مكتبة القنوات، وتم تسجيله لإضافته قريباً.**"

        buttons.append([Button.inline("❌ خروج من وضع الذكاء الاصطناعي", data="ai_user_exit")])
        await safe_reply(event, reply_text, buttons=buttons)
        return

    # 3. Handle Russian buttons residue cleanup
    query = raw_text
    if any(k in query for k in ['Главное', 'пользователя', 'меню', 'пользовател']):
        await safe_reply(event, "✨ تم مسح وتطهير الأزرار القديمة بالكامل.", buttons=Button.clear())
        return

    if len(query) < 2:
        await safe_reply(event, "⚠️ يرجى كتابة حرفين على الأقل للبحث.")
        return

    # 4. Instant Search (< 0.5ms) -> Every result opens Mini App WebView URL ONLY
    t0 = time.time()
    results = search_media(query, limit=15)
    series_list = results['series']
    movies_list = results['movies']

    matched = series_list[0]['series_title'] if series_list else (movies_list[0]['clean_title'] if movies_list else None)
    is_ser = 1 if series_list else 0
    admin_service.log_search(event.sender_id, query, matched_title=matched, is_series=is_ser)

    if not series_list and not movies_list:
        buttons = [
            [Button.inline("🧠 تحليل المشهد بالذكاء الاصطناعي", data="ai_user_start")],
            [Button.inline("✨ اقتراحات أفلام بالذكاء الاصطناعي", data="ai_user_suggest")],
            [build_webapp_button("🚀 تصفح مكتبة سينما جيت 🎬", MINIAPP_URL)]
        ]
        await safe_reply(
            event,
            f"❌ لم يتم العثور على نتائج مباشرة لـ: **{query}**\n\n"
            "💡 **هل تشرح مشهداً أو قصة فيلم نسيت اسمه؟**\n"
            "اضغط على زر الذكاء الاصطناعي أدناه وسأتعرف عليه فوراً!",
            buttons=buttons
        )
        return

    buttons = []
    is_owner = admin_handlers.is_owner(event.sender_id)
    # 1. Add Series results (Mini App WebView)
    for s in series_list:
        btn_text = f"📺 {s['series_title']} ({s['seasons_count']} مواسم | {s['episodes_count']} حلقة)"
        webapp_btn = build_webapp_button(btn_text, build_media_webapp_url(s['first_id']))
        if is_owner:
            buttons.append([
                webapp_btn,
                Button.inline("🔗 نسخ الرابط", data=f"copylink_series_{s['first_id']}")
            ])
        else:
            buttons.append([webapp_btn])

    # 2. Add Movie results (Mini App WebView)
    for m in movies_list:
        mb = round((m.get('file_size') or 0) / (1024 * 1024))
        clean_disp = re.sub(r'[*_~`]+', '', m.get('clean_title') or '').strip()
        qual = m.get('quality') or 'HD'
        btn_text = f"🎬 {clean_disp[:28]} ({qual} | {mb}MB)"
        webapp_btn = build_webapp_button(btn_text, build_media_webapp_url(m['id']))
        if is_owner:
            buttons.append([
                webapp_btn,
                Button.inline("🔗 نسخ الرابط", data=f"copylink_movie_{m['id']}")
            ])
        else:
            buttons.append([webapp_btn])

    search_time = round((time.time() - t0) * 1000, 1)
    await safe_reply(
        event,
        f"🔎 **نتائج البحث عن:** `{query}`  *(⚡ {search_time}ms)*\n"
        "اضغط على العمل لفتحه داخل تطبيق سينما جيت والموقع:",
        buttons=buttons
    )

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 4. MANDATORY SUBSCRIPTION VERIFICATION CALLBACK
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.CallbackQuery(data=b"check_sub"))
async def check_sub_callback(event):
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 تم تقييد وصول هذا الحساب.", alert=True)
        return
    is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id, force_live=True)
    if is_ok:
        admin_service.mark_user_subscribed(event.sender_id)
        await safe_answer(event, "🎉 تم التحقق من اشتراكك بنجاح!", alert=False)
        welcome_text, welcome_buttons = build_welcome_view()
        try:
            await event.delete()
            await safe_send_message(event.chat_id, welcome_text, buttons=welcome_buttons)
        except Exception:
            try:
                await safe_edit(event, welcome_text, buttons=welcome_buttons)
            except Exception:
                await safe_send_message(event.chat_id, welcome_text, buttons=welcome_buttons)
    else:
        await safe_answer(event, "❌ لم تشترك في كافة القنوات المطلوبة بعد! يرجى الاشتراك في القنوات ثم الضغط مجدداً.", alert=True)
        text, buttons = admin_handlers.build_fsub_prompt(missing)
        try:
            await safe_edit(event, text, buttons=buttons)
        except Exception:
            pass

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 5. ADMIN PANEL CALLBACK ROUTER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.CallbackQuery(pattern=r'^adm_'))
async def admin_callback_router(event):
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.", alert=True)
        return

    if not admin_handlers.is_admin(event.sender_id):
        await safe_answer(event, "⚠️ غير مصرح لك بالوصول.", alert=True)
        return

    data = event.data.decode('utf-8')

    # Granular RBAC check by callback action
    required_perm = None
    if data in ("adm_stats_menu", "adm_top_menu") or data.startswith(("adm_stat_", "adm_top_movies_", "adm_top_series_")):
        required_perm = "stats.read"
    elif data.startswith("adm_fsub_"):
        required_perm = "fsub.manage"
    elif data.startswith("adm_bcast_"):
        required_perm = "notifications.manage"
    elif data in ("adm_ai_set_key", "adm_ai_test_key"):
        required_perm = "admin.key"

    if required_perm and not admin_handlers.has_admin_permission(event.sender_id, required_perm):
        await safe_answer(event, "⚠️ لا تملك الصلاحية الكافية لهذا الإجراء.", alert=True)
        return

    try:
        if data == "adm_main":
            admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
            ai_service.set_admin_ai_mode(event.sender_id, False)
            text = admin_handlers.get_main_menu_text(event.sender_id)
            buttons = admin_handlers.get_main_menu_buttons()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event, "تم تحديث اللوحة ✅")

        elif data == "adm_close":
            await safe_answer(event)
            try:
                await event.delete()
            except Exception:
                pass

        elif data == "adm_stats_menu":
            await safe_edit(
                event,
                "📊 **قسم الإحصائيات الدقيقة**\n━━━━━━━━━━━━━━━━━━━━━\nاختر الفترة الزمنية التي تريد عرض تفاصيلها:",
                buttons=admin_handlers.get_stats_menu_buttons()
            )
            await safe_answer(event)

        elif data.startswith("adm_stat_"):
            period = data.replace("adm_stat_", "")
            if period not in ("today", "week", "month", "year", "all"):
                await safe_answer(event, "⚠️ فترة غير صالحة.", alert=True)
                return
            text, buttons = admin_handlers.get_period_stats_view(period)
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_top_menu":
            await safe_edit(
                event,
                "🔝 **قائمة الأعمال الأكثر طلباً وبحثاً**\n━━━━━━━━━━━━━━━━━━━━━\nاختر نوع الأعمال لعرض توب 50:",
                buttons=admin_handlers.get_top_menu_buttons()
            )
            await safe_answer(event)

        elif data.startswith("adm_top_movies_"):
            page = int(data.split("_")[-1])
            text, buttons = admin_handlers.get_top_movies_view(page)
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data.startswith("adm_top_series_"):
            page = int(data.split("_")[-1])
            text, buttons = admin_handlers.get_top_series_view(page)
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_fsub_menu":
            text, buttons = admin_handlers.get_fsub_view()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_fsub_toggle":
            is_on = admin_service.toggle_force_sub()
            st = "تفعيل 🟢" if is_on else "تعطيل 🔴"
            await safe_answer(event, f"تم {st} الاشتراك الإجباري!", alert=True)
            text, buttons = admin_handlers.get_fsub_view()
            await safe_edit(event, text, buttons=buttons)

        elif data == "adm_fsub_reset":
            admin_service.reset_all_users_subscription()
            await safe_answer(event, "🔄 تم تصفير كاش اشتراك جميع المستخدمين بنجاح! سيتوجب عليهم التحقق مجدداً.", alert=True)

        elif data.startswith("adm_fsub_del_"):
            ch_id = int(data.replace("adm_fsub_del_", ""))
            admin_service.delete_mandatory_channel(ch_id)
            await safe_answer(event, "🗑️ تم حذف جهة الاشتراك بنجاح!", alert=True)
            text, buttons = admin_handlers.get_fsub_view()
            await safe_edit(event, text, buttons=buttons)

        elif data == "adm_fsub_add":
            text = (
                "➕ **إضافة جهة اشتراك إجباري جديدة**\n"
                "━━━━━━━━━━━━━━━━━━━━━\n"
                "اختر نوع جهة الاشتراك التي ترغب بإضافتها:"
            )
            buttons = [
                [
                    Button.inline("📢 قناة", data="adm_fsub_t_channel"),
                    Button.inline("👥 قروب", data="adm_fsub_t_group"),
                    Button.inline("🤖 بوت", data="adm_fsub_t_bot")
                ],
                [Button.inline("❌ إلغاء", data="adm_fsub_menu")]
            ]
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data.startswith("adm_fsub_t_"):
            ch_type = data.replace("adm_fsub_t_", "")
            if ch_type not in ("channel", "group", "bot"):
                await safe_answer(event, "⚠️ نوع غير صالح.", alert=True)
                return
            type_names = {'channel': 'القناة', 'group': 'القروب', 'bot': 'البوت'}
            admin_handlers.ADMIN_STATES[event.sender_id] = {
                'action': 'fsub_add_title',
                'type': ch_type
            }
            await safe_edit(
                event,
                f"✏️ **أرسل الآن اسم {type_names.get(ch_type, 'الجهة')}** الذي سيظهر للمستخدمين في الأزرار (مثال: قناة الأفلام الرسمية):\n\n"
                "• للإلغاء في أي وقت، أرسل `/cancel`."
            )
            await safe_answer(event)

        elif data == "adm_bcast_menu":
            text, buttons = admin_handlers.get_bcast_menu_view()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_bcast_start":
            admin_handlers.ADMIN_STATES[event.sender_id] = {'action': 'broadcast_await_msg'}
            await safe_edit(
                event,
                "📢 **أرسل الآن الرسالة أو الوسائط التي تريد إذاعتها لجميع المستخدمين:**\n\n"
                "• يمكنك إرسال: نص، صورة، فيديو، ملف، أو إعادة توجيه (Forward).\n"
                "• للإلغاء في أي وقت، أرسل `/cancel`."
            )
            await safe_answer(event)

        elif data == "adm_bcast_confirm":
            state = admin_handlers.ADMIN_STATES.get(event.sender_id)
            if not state or state.get('action') != 'broadcast_confirm':
                await safe_answer(event, "⚠️ لا توجد إذاعة جاهزة للتأكيد.", alert=True)
                return
            source_msg = state['msg']
            del admin_handlers.ADMIN_STATES[event.sender_id]
            await safe_answer(event, "🚀 تم بدء الإذاعة...")
            try:
                await event.delete()
            except Exception:
                pass
            user_ids = admin_service.get_all_user_ids()
            asyncio.create_task(admin_handlers.run_broadcast(bot, event.chat_id, source_msg, user_ids))

        elif data == "adm_bcast_cancel":
            admin_handlers.ADMIN_STATES.pop(event.sender_id, None)
            await safe_answer(event, "تم إلغاء الإذاعة.", alert=True)
            text, buttons = admin_handlers.get_bcast_menu_view()
            await safe_edit(event, text, buttons=buttons)

        elif data == "adm_ai_settings":
            text, buttons = admin_handlers.get_ai_settings_view()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_ai_set_key":
            admin_handlers.ADMIN_STATES[event.sender_id] = {'action': 'ai_await_key'}
            await safe_edit(
                event,
                "✏️ **أرسل الآن مفتاح الـ API الخاص بك في رسالة:**\n\n"
                "• يدعم جميع أنواع مفاتيح Google Gemini (الحديثة `AQ....` والسابقة `AIzaSy...`).\n"
                "• يدعم أيضاً مفاتيح OpenRouter و Groq و DeepSeek و OpenAI و Anthropic.\n"
                "• مزود بنظام تعزيز ذكي (AI Booster) لتقوية أي نموذج تلقائياً!\n"
                "• للإلغاء في أي وقت، أرسل `/cancel`."
            )
            await safe_answer(event)

        elif data == "adm_ai_test_key":
            key = ai_service.get_ai_api_key()
            if not key:
                await safe_answer(event, "⚠️ لم يتم إدخال أي مفتاح بعد!", alert=True)
                return
            await safe_answer(event, "⏳ جاري فحص واختبار المفتاح...")
            ok, msg = await asyncio.to_thread(ai_service.test_api_key, key)
            if ok:
                await safe_answer(event, "✅ الاتصال ناجح ومفتاح الذكاء الاصطناعي يعمل بكفاءة 100%!", alert=True)
                text, buttons = admin_handlers.get_ai_settings_view()
                await safe_edit(event, text, buttons=buttons)
            else:
                safe_msg = security_service.mask_secret(str(msg))[:100]
                await safe_answer(event, f"❌ فشل الاختبار: {safe_msg}", alert=True)

        elif data == "adm_ai_chat":
            ai_service.set_admin_ai_mode(event.sender_id, True)
            text, buttons = admin_handlers.get_admin_ai_chat_view()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)

        elif data == "adm_ai_reset_mem":
            ai_service.clear_admin_ai_session(event.sender_id)
            await safe_answer(event, "🔄 تم مسح الذاكرة وبدء جلسة حوارية جديدة بنجاح!", alert=True)

        elif data == "adm_ai_exit":
            ai_service.set_admin_ai_mode(event.sender_id, False)
            text = admin_handlers.get_main_menu_text(event.sender_id)
            buttons = admin_handlers.get_main_menu_buttons()
            await safe_edit(event, text, buttons=buttons)
            await safe_answer(event)
        else:
            await safe_answer(event, "⚠️ إجراء غير معروف.", alert=True)
    except Exception as e:
        print(f"admin_callback_router error on {data}: {security_service.mask_secret(str(e))}", flush=True)
        await safe_answer(event, "⚠️ حدث خطأ أثناء تنفيذ العملية، يرجى المحاولة مجدداً.", alert=True)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 5.5 USER AI CALLBACK ROUTER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@bot.on(events.CallbackQuery(pattern=r'^ai_user_'))
async def ai_user_callback_handler(event):
    data = event.data.decode('utf-8')

    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.", alert=True)
        return

    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            await safe_answer(event, "⚠️ يجب عليك الاشتراك في القنوات أولاً للمتابعة!", alert=True)
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            try:
                await safe_send_message(event.chat_id, text, buttons=buttons)
            except Exception:
                pass
            return

    if data == "ai_user_start":
        await safe_answer(event)
        ai_service.set_user_ai_mode(event.sender_id, True)
        text = (
            "🧠 **المساعد السينمائي الذكي 🎬**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            "أهلاً بك! يمكنك وصف أي فيلم أو مسلسل نسيت اسمه:\n"
            "• لقطة أو مشهد محدد أو فكرة القصة.\n"
            "• أسماء شخصيات أو أوصاف ممثلين.\n"
            "• أو اطلب ترشيحاً لأي تصنيف سينمائي تفضله.\n\n"
            "✍️ **تفضل بكتابة رسالتك وسأتعرف عليه فوراً:**"
        )
        buttons = [[Button.inline("❌ خروج من وضع الذكاء الاصطناعي", data="ai_user_exit")]]
        try:
            await safe_edit(event, text, buttons=buttons)
        except Exception:
            await safe_send_message(event.chat_id, text, buttons=buttons)

    elif data == "ai_user_suggest":
        await safe_answer(event)
        ai_service.set_user_ai_mode(event.sender_id, True)
        text = (
            "✨ **الترشيحات السينمائية الذكية 🍿**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            "أهلاً بك! اطلب ترشيحاتك السينمائية مباشرة:\n"
            "• *\"اقترح لي فيلم غموض بنهاية غير متوقعة\"*\n"
            "• *\"أفضل مسلسلات الجريمة القصيرة\"*\n\n"
            "✍️ **اكتب طلبك أو التصنيف المفضل وسأرشح لك الأفضل فوراً:**"
        )
        buttons = [[Button.inline("❌ خروج من وضع الذكاء الاصطناعي", data="ai_user_exit")]]
        try:
            await safe_edit(event, text, buttons=buttons)
        except Exception:
            await safe_send_message(event.chat_id, text, buttons=buttons)

    elif data == "ai_user_exit":
        ai_service.set_user_ai_mode(event.sender_id, False)
        await safe_answer(event, "تم الخروج من وضع الذكاء الاصطناعي.")
        try:
            await safe_edit(event, "🔍 اكتب اسم أي فيلم أو مسلسل في الشات للبحث العادي:")
        except Exception:
            await safe_send_message(event.chat_id, "🔍 اكتب اسم أي فيلم أو مسلسل في الشات للبحث العادي:")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 6. SERIES SEASONS & EPISODES BROWSING
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def build_series_seasons_view(item_id: int, is_owner: bool = False):
    item = get_media_item_by_id(item_id)
    if not item:
        return None, None

    series_title = item.get('series_title') or item.get('clean_title') or 'مسلسل'
    seasons = get_series_seasons(series_title)

    season_buttons = [
        [build_webapp_button("📺 فتح المسلسل في سينما جيت", build_media_webapp_url(item_id))]
    ]
    row_btns = []
    for s in seasons:
        row_btns.append(Button.inline(f"الموسم {s}", data=f"season_{item_id}_{s}"))
        if len(row_btns) == 2:
            season_buttons.append(row_btns)
            row_btns = []
    if row_btns:
        season_buttons.append(row_btns)

    nav_row = [Button.inline("رجوع للبحث", data="back_search")]
    if is_owner:
        nav_row.append(Button.inline("🔗 نسخ رابط المسلسل", data=f"copylink_series_{item_id}"))
    season_buttons.append(nav_row)

    text = (
        f"📺 **{series_title}**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"• عدد المواسم المتوفرة: **{len(seasons)}**\n"
        f"• المشاهدة والتنزيل متاحان حصرياً داخل تطبيق سينما جيت والموقع، أو اختر موسماً أدناه:"
    )
    return text, season_buttons

async def display_series_by_id(chat_id, item_id, reply_to=None):
    is_owner = admin_handlers.is_owner(chat_id)
    text, buttons = build_series_seasons_view(item_id, is_owner=is_owner)
    if not text:
        await safe_send_message(chat_id, "⚠️ المسلسل غير متوفر.", reply_to=reply_to)
        return
    await safe_send_message(chat_id, text, buttons=buttons, reply_to=reply_to)

@bot.on(events.CallbackQuery(pattern=r'^series_(\d+)'))
async def series_card_handler(event):
    admin_service.mark_user_interacted(event.sender_id)
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.", alert=True)
        return

    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            await safe_answer(event, "⚠️ يجب عليك الاشتراك في القنوات أولاً للمتابعة!", alert=True)
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_send_message(event.chat_id, text, buttons=buttons)
            return

    item_id = int(event.pattern_match.group(1))
    is_owner = admin_handlers.is_owner(event.sender_id)
    text, buttons = build_series_seasons_view(item_id, is_owner=is_owner)
    if not text:
        await safe_answer(event, "⚠️ المسلسل غير متوفر.", alert=True)
        return

    await safe_answer(event)
    await safe_edit(event, text, buttons=buttons)

@bot.on(events.CallbackQuery(pattern=r'^season_(\d+)_(\d+)'))
async def season_episodes_handler(event):
    admin_service.mark_user_interacted(event.sender_id)
    if repository.is_user_blocked(event.sender_id):
        await safe_answer(event, "🚫 عذراً، تم تقييد وصول هذا الحساب للبوت.", alert=True)
        return

    if not admin_handlers.is_admin(event.sender_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, event.sender_id)
        if not is_ok:
            await safe_answer(event, "⚠️ يجب عليك الاشتراك في القنوات أولاً للمتابعة!", alert=True)
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_send_message(event.chat_id, text, buttons=buttons)
            return

    item_id = int(event.pattern_match.group(1))
    season_num = int(event.pattern_match.group(2))

    item = get_media_item_by_id(item_id)
    if not item:
        await safe_answer(event, "⚠️ حدث خطأ.", alert=True)
        return

    series_title = item.get('series_title') or item.get('clean_title') or 'مسلسل'
    episodes = get_season_episodes(series_title, season_num)

    if not episodes:
        await safe_answer(event, "لا توجد حلقات مسجلة لهذا الموسم حالياً.", alert=True)
        return

    episode_buttons = []
    truncated = len(episodes) > 90
    row_btns = []
    for ep in episodes[:90]:
        ep_num = ep.get('episode_num') or 1
        ep_text = f"🎬 الحلقة {ep_num}"
        row_btns.append(build_webapp_button(ep_text, build_media_webapp_url(ep['id'], is_episode=True)))
        if len(row_btns) == 2:
            episode_buttons.append(row_btns)
            row_btns = []
    if row_btns:
        episode_buttons.append(row_btns)

    if truncated:
        episode_buttons.append([build_webapp_button(f"📺 عرض جميع الحلقات ({len(episodes)}) في التطبيق", build_media_webapp_url(item_id))])

    episode_buttons.append([
        Button.inline("قائمة المواسم", data=f"series_{item_id}"),
        Button.inline("القائمة الرئيسية", data="back_home")
    ])

    text = (
        f"📺 **{series_title}**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"📍 **الموسم {season_num} — اضغط على الحلقة لفتحها في تطبيق سينما جيت:**"
    )
    await safe_answer(event)
    await safe_edit(event, text, buttons=episode_buttons)

async def deliver_episode_by_id(chat_id, ep_id, callback_event=None, reply_to=None):
    admin_service.mark_user_interacted(chat_id)
    if repository.is_user_blocked(chat_id):
        if callback_event:
            await safe_answer(callback_event, "🚫 تم تقييد وصول هذا الحساب.", alert=True)
        return
    if not admin_handlers.is_admin(chat_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, chat_id, force_live=True)
        if not is_ok:
            if callback_event:
                await safe_answer(callback_event, "⚠️ يجب عليك الاشتراك في القنوات والقروبات المطلوبة أولاً للمتابعة!", alert=True)
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_send_message(chat_id, text, buttons=buttons)
            return

    item = get_media_item_by_id(ep_id)
    if not item:
        if callback_event:
            await safe_answer(callback_event, "⚠️ الحلقة غير متوفرة.", alert=True)
        elif reply_to:
            await safe_send_message(chat_id, "⚠️ الحلقة غير متوفرة.", reply_to=reply_to)
        return

    is_owner = admin_handlers.is_owner(chat_id)
    text, buttons = build_media_webapp_card(item, is_episode=True, is_owner=is_owner)
    s_title = item.get('series_title') or item.get('clean_title') or ''
    s_num = item.get('season_num') or 1
    ep_num = item.get('episode_num') or 0
    next_ep = get_next_episode(s_title, s_num, ep_num) if s_title else None
    if next_ep:
        buttons.append([build_webapp_button("الحلقة التالية ▶️", build_media_webapp_url(next_ep['id'], is_episode=True))])
    buttons.append([
        Button.inline("قائمة الحلقات", data=f"season_{item['id']}_{s_num}"),
        Button.inline("قائمة المواسم", data=f"series_{item['id']}")
    ])

    if callback_event:
        await safe_answer(callback_event)
        try:
            await safe_edit(callback_event, text, buttons=buttons)
        except Exception:
            await safe_send_message(chat_id, text, buttons=buttons)
    else:
        await safe_send_message(chat_id, text, buttons=buttons, reply_to=reply_to)

@bot.on(events.CallbackQuery(pattern=r'^play_ep_(\d+)'))
async def play_episode_handler(event):
    ep_id = int(event.pattern_match.group(1))
    await deliver_episode_by_id(event.chat_id, ep_id, callback_event=event)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 7. MOVIE MINI APP CARD REDIRECT (NO DIRECT FILE DELIVERY)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def deliver_movie_by_id(chat_id, movie_id, callback_event=None, reply_to=None):
    admin_service.mark_user_interacted(chat_id)
    if repository.is_user_blocked(chat_id):
        if callback_event:
            await safe_answer(callback_event, "🚫 تم تقييد وصول هذا الحساب.", alert=True)
        return
    if not admin_handlers.is_admin(chat_id):
        is_ok, missing = await admin_handlers.check_user_subscriptions(bot, chat_id, force_live=True)
        if not is_ok:
            if callback_event:
                await safe_answer(callback_event, "⚠️ يجب عليك الاشتراك في القنوات والقروبات المطلوبة أولاً للمتابعة!", alert=True)
            text, buttons = admin_handlers.build_fsub_prompt(missing)
            await safe_send_message(chat_id, text, buttons=buttons)
            return

    item = get_media_item_by_id(movie_id)

    if not item:
        if callback_event:
            await safe_answer(callback_event, "⚠️ الفيلم غير متوفر.", alert=True)
        elif reply_to:
            await safe_send_message(chat_id, "⚠️ الفيلم غير متوفر.", reply_to=reply_to)
        return

    # Auto-route if item is actually a series or episode
    if item.get('is_series') == 1:
        if item.get('episode_num') and item.get('target_msg_id'):
            await deliver_episode_by_id(chat_id, movie_id, callback_event=callback_event, reply_to=reply_to)
        else:
            await display_series_by_id(chat_id, movie_id, reply_to=reply_to)
        return

    is_owner = admin_handlers.is_owner(chat_id)
    text, buttons = build_media_webapp_card(item, is_episode=False, is_owner=is_owner)
    if callback_event:
        await safe_answer(callback_event)
        try:
            await safe_edit(callback_event, text, buttons=buttons)
        except Exception:
            await safe_send_message(chat_id, text, buttons=buttons)
    else:
        await safe_send_message(chat_id, text, buttons=buttons, reply_to=reply_to)

@bot.on(events.CallbackQuery(pattern=r'^copylink_(?:(movie|series|ep)_)?(\d+)'))
async def copy_link_handler(event):
    if not admin_handlers.is_owner(event.sender_id):
        await safe_answer(event, "⚠️ هذه الميزة مخصصة للمطور فقط.", alert=True)
        return

    explicit_type = event.pattern_match.group(1)
    item_id = int(event.pattern_match.group(2))
    item = get_media_item_by_id(item_id)
    bot_clean_user = BOT_USERNAME.lstrip('@')

    if explicit_type:
        link_type = explicit_type
    elif item and item.get('is_series') == 1:
        link_type = "ep" if item.get('episode_num') else "series"
    else:
        link_type = "movie"

    if link_type == "movie" and item and item.get('is_series') == 1:
        link_type = "series"

    if link_type == "series":
        title = (item.get('series_title') or item.get('clean_title')) if item else None
        title = title or f"المسلسل رقم {item_id}"
        link = f"https://t.me/{bot_clean_user}?start=series_{item_id}"
        header = "📺 رابط المسلسل المباشر (حصري لك):"
        card_content = f"📺 **المسلسل:** `{title}`"
        share_title = f"📺 شاهد مسلسل: {title}"
        alert_msg = "✅ تم توليد رابط المسلسل بنجاح!"
    elif link_type == "ep":
        if item:
            s_t = item.get('series_title') or item.get('clean_title') or 'مسلسل'
            title = f"{s_t} - الموسم {item.get('season_num') or 1} الحلقة {item.get('episode_num') or 1}"
        else:
            title = f"الحلقة رقم {item_id}"
        link = f"https://t.me/{bot_clean_user}?start=ep_{item_id}"
        header = "🎬 رابط الحلقة المباشر (حصري لك):"
        card_content = f"📺 **العمل:** `{title}`"
        share_title = f"🎬 شاهد {title}"
        alert_msg = "✅ تم توليد رابط الحلقة بنجاح!"
    else:
        title = (item.get('clean_title') or item.get('title')) if item else None
        title = title or f"الفيلم رقم {item_id}"
        link = f"https://t.me/{bot_clean_user}?start=movie_{item_id}"
        header = "🎬 رابط الفيلم المباشر (حصري لك):"
        card_content = f"🎬 **الفيلم:** `{title}`"
        share_title = f"🍿 شاهد فيلم: {title}"
        alert_msg = "✅ تم توليد رابط الفيلم بنجاح!"

    share_url = f"https://t.me/share/url?url={link}&text={urllib.parse.quote(share_title)}"

    buttons = [
        [Button.url("🚀 مشاركة الرابط بتليجرام", url=share_url)],
        [Button.inline("❌ إغلاق", data="adm_close")]
    ]

    await safe_reply(
        event,
        f"🔗 **{header}**\n\n"
        f"{card_content}\n"
        f"📌 **الرابط:**\n`{link}`\n\n"
        f"*(اضغط على الرابط أعلاه لنسخه فوراً أو اضغط زر المشاركة أدناه)*",
        buttons=buttons
    )
    await safe_answer(event, alert_msg)

@bot.on(events.CallbackQuery(pattern=r'^movie_(\d+)'))
async def play_movie_handler(event):
    movie_id = int(event.pattern_match.group(1))
    await deliver_movie_by_id(event.chat_id, movie_id, callback_event=event)

@bot.on(events.CallbackQuery(pattern=r'^back_search'))
async def back_search_handler(event):
    await safe_answer(event)
    await safe_edit(event, "🔍 اكتب اسم أي فيلم أو مسلسل في الشات للبحث:")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 8. MAIN ENTRY POINT WITH RECONNECT RESILIENCE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def main(state_dict: dict = None):
    def _bg_setup():
        try:
            import urllib.request
            import json
            for lc in ['', 'ar']:
                cmd_data = {
                    'commands': [
                        {'command': 'start', 'description': 'بدء تشغيل البوت والبحث 🎬'},
                        {'command': 'app', 'description': 'فتح تطبيق سينما جيت 📱'},
                        {'command': 'ai', 'description': 'باحث المشاهد بالذكاء الاصطناعي 🧠'},
                        {'command': 'settings', 'description': 'إعدادات الحساب والتنبيهات ⚙️'},
                        {'command': 'about', 'description': 'عن المنصة والإحصائيات ℹ️'},
                        {'command': 'help', 'description': 'المساعدة والدعم الفني 💬'}
                    ]
                }
                if lc:
                    cmd_data['language_code'] = lc
                req_cmd = urllib.request.Request(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/setMyCommands",
                    data=json.dumps(cmd_data).encode('utf-8'),
                    headers={'Content-Type': 'application/json'}
                )
                try:
                    urllib.request.urlopen(req_cmd, timeout=8)
                except Exception:
                    pass

            req_menu = urllib.request.Request(
                f"https://api.telegram.org/bot{BOT_TOKEN}/setChatMenuButton",
                data=json.dumps({
                    'menu_button': {
                        'type': 'web_app',
                        'text': '🎬 سينما جيت',
                        'web_app': {
                            'url': MINIAPP_URL
                        }
                    }
                }).encode('utf-8'),
                headers={'Content-Type': 'application/json'}
            )
            try:
                urllib.request.urlopen(req_menu, timeout=8)
            except Exception:
                pass
            print("Bot menu commands registered successfully in background!")
        except Exception as e:
            print(f"Notice setting bot commands: {security_service.mask_secret(str(e))}")

        try:
            admin_service.init_user_cache()
        except Exception as e:
            print(f"Notice init user cache: {security_service.mask_secret(str(e))}")

    while True:
        health_task = None
        try:
            print("Connecting Bot @zxeeabot...")
            await bot.start(bot_token=BOT_TOKEN)
            me = await bot.get_me()
            print(f"Bot @{me.username} ({me.first_name}) is LIVE and LISTENING for messages!", flush=True)

            # Persist authorized StringSession so future restarts never trigger FloodWait
            if hasattr(bot.session, 'save'):
                try:
                    s_str = bot.session.save()
                    if s_str:
                        from database import get_mongo_db
                        mdb = get_mongo_db()
                        if mdb is not None:
                            mdb['bot_config'].update_one(
                                {'_id': 'bot_session'},
                                {'$set': {'session_str': s_str, 'updated_at': time.time()}},
                                upsert=True
                            )
                        sess_file = os.path.join(os.path.dirname(__file__), 'bot_session_str.txt')
                        with open(sess_file, 'w', encoding='utf-8') as f:
                            f.write(s_str)
                except Exception as save_err:
                    print(f"Notice saving persistent session: {security_service.mask_secret(str(save_err))}")

            if state_dict is not None:
                state_dict["connected"] = True
                state_dict["username"] = f"@{me.username}" if me.username else "@zxeeabot"
                state_dict["id"] = me.id
                state_dict["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())

            # Run setup in background thread to avoid freezing the event loop
            import threading
            threading.Thread(target=_bg_setup, daemon=True).start()

            # Active Telegram connection health monitor
            async def _bot_health_checker():
                consecutive_fails = 0
                while True:
                    await asyncio.sleep(60)
                    try:
                        if not bot.is_connected():
                            consecutive_fails += 1
                        else:
                            await asyncio.wait_for(bot.get_me(), timeout=10)
                            consecutive_fails = 0
                    except Exception as he:
                        consecutive_fails += 1
                        print(f"⚠️ Bot health check notice ({consecutive_fails}/3): {security_service.mask_secret(str(he))}", flush=True)

                    if consecutive_fails >= 3:
                        print("🚨 Bot health check failed 3 times consecutively. Triggering auto-recovery exit...", flush=True)
                        import os
                        os._exit(1)

            health_task = asyncio.create_task(_bot_health_checker())

            await bot.run_until_disconnected()
        except errors.FloodWaitError as fwe:
            wait_s = fwe.seconds + 2
            print(f"⚠️ Telegram FloodWait of {wait_s}s required. Sleeping patiently...", flush=True)
            if state_dict is not None:
                state_dict["connected"] = False
                state_dict["last_error"] = f"FloodWait {wait_s}s"
            await asyncio.sleep(wait_s)
        except Exception as e:
            safe_err = security_service.mask_secret(str(e))
            print(f"Bot disconnected ({safe_err}). Reconnecting in 5s...", flush=True)
            if state_dict is not None:
                state_dict["connected"] = False
                state_dict["last_error"] = safe_err
            await asyncio.sleep(5)
        finally:
            if health_task is not None and not health_task.done():
                health_task.cancel()

if __name__ == "__main__":
    asyncio.run(main())
