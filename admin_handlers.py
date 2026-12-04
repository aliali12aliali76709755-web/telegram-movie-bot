import asyncio
import os
import json
import time
import urllib.request
import urllib.error
from telethon import events, Button
from telethon.errors import (
    UserIsBlockedError,
    InputUserDeactivatedError,
    FloodWaitError,
    UserNotParticipantError,
    ChatAdminRequiredError,
    ChannelPrivateError,
    ChannelInvalidError
)
import admin_service
import security_service

def get_bot_token() -> str:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        for p in ['token.txt', os.path.join(os.path.dirname(__file__), 'token.txt')]:
            if os.path.exists(p):
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        token = f.read().strip()
                        if token:
                            break
                except Exception:
                    pass
    return token

ADMIN_ID = 8625825633
ADMIN_IDS = {8625825633, 6641619062}
ADMIN_STATES = {}  # admin_id: {'action': ..., 'data': ...}

def _get_owner_ids() -> set:
    owners = set(ADMIN_IDS) | set(admin_service.ADMIN_IDS)
    raw = os.environ.get("OWNER_IDS", "").strip()
    if raw:
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                owners.add(int(part))
    return owners

def is_owner(user_id: int) -> bool:
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid in _get_owner_ids()


def is_admin(user_id: int) -> bool:
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    if uid in _get_owner_ids():
        return True
    try:
        import repository, security_service
        return repository.get_user_role(uid) in security_service.ADMIN_PANEL_ROLES
    except Exception:
        return False

def get_admin_role(user_id: int) -> str:
    if user_id is None:
        return "user"
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return "user"
    if uid in _get_owner_ids():
        return "owner"
    try:
        import repository
        return repository.get_user_role(uid)
    except Exception:
        return "user"

def has_admin_permission(user_id: int, permission: str) -> bool:
    if not is_admin(user_id):
        return False
    uid = int(user_id)
    if uid in _get_owner_ids():
        return True
    try:
        import repository, security_service
        role = repository.get_user_role(uid)
        if role not in security_service.ADMIN_PANEL_ROLES:
            return False
        if permission == "admin.key":
            return role in ("owner", "admin")
        return security_service.has_permission(role, permission)
    except Exception:
        return False

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 1. MAIN ADMIN PANEL VIEW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_main_menu_text(admin_user_id: int = None):
    try:
        overview = admin_service.get_users_overview() or {}
    except Exception:
        overview = {}
    try:
        fsub_status = "مفعل 🟢" if admin_service.is_force_sub_enabled() else "معطل 🔴"
    except Exception:
        fsub_status = "غير معروف"
    try:
        channels = admin_service.get_mandatory_channels() or []
    except Exception:
        channels = []
    display_id = admin_user_id if admin_user_id is not None else ADMIN_ID
    return (
        "👑 **لوحة تحكم الإدارة الرسمية**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"👋 أهلاً بك سيدي المدير (`{display_id}`).\n\n"
        f"📊 **نظرة عامة على النظام:**\n"
        f"• 👥 إجمالي المستخدمين: **{int(overview.get('total', 0)):,}**\n"
        f"• ✅ المشتركون بالقنوات: **{int(overview.get('subscribed', 0)):,}**\n"
        f"• 🚫 المحظورون / المعطلون: **{int(overview.get('blocked', 0)):,}**\n"
        f"• 🔐 الاشتراك الإجباري: **{fsub_status}** ({len(channels)} جهة)\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "اختر القسم المطلوب لإدارته:"
    )

def get_main_menu_buttons():
    return [
        [
            Button.inline("📊 الإحصائيات الشاملة", data="adm_stats_menu"),
            Button.inline("📢 الإذاعة الجماعية", data="adm_bcast_menu")
        ],
        [
            Button.inline("🔐 الاشتراك الإجباري", data="adm_fsub_menu"),
            Button.inline("🔝 الأكثر طلباً (توب 50)", data="adm_top_menu")
        ],
        [
            Button.inline("🤖 المساعد الذكي للمدير", data="adm_ai_chat"),
            Button.inline("⚙️ مفتاح AI API", data="adm_ai_settings")
        ],
        [
            Button.inline("🔄 تحديث اللوحة", data="adm_main"),
            Button.inline("❌ إغلاق", data="adm_close")
        ]
    ]

def get_ai_settings_view():
    import ai_service
    key = ai_service.get_ai_api_key()
    provider = ai_service.detect_provider(key) if key else "غير محدد"
    model = ai_service.get_ai_model()

    if key:
        masked_key = f"{key[:8]}...{key[-4:]}" if len(key) > 12 else "****"
        prov_labels = {
            'gemini': 'Google Gemini AI',
            'groq': 'Groq Superfast AI',
            'openrouter': 'OpenRouter Gateway',
            'openai': 'OpenAI ChatGPT',
            'deepseek': 'DeepSeek AI',
            'anthropic': 'Anthropic Claude'
        }
        prov_display = prov_labels.get(provider.lower(), provider.upper())
        status_text = (
            f"🟢 **مفعل وجاهز للعمل بكفاءة 100%**\n"
            f"• المفتاح: `{masked_key}`\n"
            f"• المزود: **{prov_display}**\n"
            f"• النموذج النشط: `{model}`\n"
            f"• نظام التعزيز وتقوية النماذج (AI Booster): **مفعل وشغال ⚡**"
        )
    else:
        status_text = (
            "🔴 **غير مُعيّن حتى الآن**\n\n"
            "💡 **البوت يقبل ويدعم جميع أنواع المفاتيح:**\n"
            "• مفاتيح Google Gemini (الحديثة `AQ.` والسابقة `AIzaSy`).\n"
            "• مفاتيح OpenRouter و Groq و DeepSeek و OpenAI و Anthropic.\n"
            "• حتى لو كان النموذج ضعيفاً، فنظام الـ Booster يقويه تلقائياً!"
        )

    text = (
        "⚙️ **إعدادات ومفتاح الذكاء الاصطناعي (AI API)**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 **الحالة الحالية:**\n{status_text}\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "اختر الإجراء المطلوب:"
    )

    buttons = [
        [Button.inline("🔑 إدخال / تحديث مفتاح API", data="adm_ai_set_key")],
        [Button.inline("🧪 فحص واختبار المفتاح", data="adm_ai_test_key")],
        [Button.inline("🔙 رجوع للرئيسية", data="adm_main")]
    ]
    return text, buttons

def get_admin_ai_chat_view():
    text = (
        "🤖 **المساعد التنفيذي الذكي للمدير جاهز الآن!**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "أنا مستشارك ومساعدك الذكي، متصل مباشرة بقاعدة البيانات الحية ومسلح بأحدث استراتيجيات النمو والتسويق والإعلانات.\n\n"
        "💡 **أمثلة لما يمكنك طلبه مني الآن:**\n"
        "• 📊 *\"كم شخص دخل وما اشترك وشنو السبب؟\"*\n"
        "• 📈 *\"اعطيني تحليل بالأرقام لأداء البوت وأكثر الأفلام طلباً اليوم\"*\n"
        "• ✍️ *\"اقنع الزبون يدخل على بوت متجر منتجات رقمية (اكتب رسالة إذاعة تسويقية قوية)\"*\n"
        "• 🎯 *\"اكتب لي رسالة تشويقية لتحفيز المستخدمين على التفاعل والبحث\"*\n"
        "• 💡 *\"اقترح أفكاراً جديدة لزيادة المشتركين والأرباح\"*\n\n"
        "✍️ **أرسل سؤالك أو طلبك في رسالة الآن مباشرة:**"
    )
    buttons = [
        [Button.inline("🔄 مسح الذاكرة وبدء حوار جديد", data="adm_ai_reset_mem")],
        [Button.inline("❌ إنهاء المحادثة والعودة للوحة", data="adm_main")]
    ]
    return text, buttons

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 2. STATS VIEW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_stats_menu_buttons():
    return [
        [
            Button.inline("📅 إحصائيات اليوم", data="adm_stat_today"),
            Button.inline("📅 هذا الأسبوع", data="adm_stat_week")
        ],
        [
            Button.inline("📅 هذا الشهر", data="adm_stat_month"),
            Button.inline("📅 هذه السنة", data="adm_stat_year")
        ],
        [
            Button.inline("🌐 الإحصائيات الشاملة (الكل)", data="adm_stat_all")
        ],
        [
            Button.inline("🔙 رجوع للرئيسية", data="adm_main")
        ]
    ]

def get_period_stats_view(period: str):
    period_data = admin_service.get_stats_for_period(period)
    text = admin_service.format_period_report(period, period_data)
    buttons = [
        [
            Button.inline("🔄 تحديث", data=f"adm_stat_{period}"),
            Button.inline("🔙 باقي الفترات", data="adm_stats_menu")
        ],
        [
            Button.inline("🏠 الرئيسية", data="adm_main")
        ]
    ]
    return text, buttons

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 3. TOP 50 VIEWS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_top_menu_buttons():
    return [
        [
            Button.inline("🎬 توب 50 أفلام", data="adm_top_movies_1"),
            Button.inline("📺 توب 50 مسلسلات", data="adm_top_series_1")
        ],
        [
            Button.inline("🔙 رجوع للرئيسية", data="adm_main")
        ]
    ]

def get_top_movies_view(page: int = 1):
    page = 2 if int(page or 1) >= 2 else 1
    items = admin_service.get_top_50_movies() or []
    start_idx = (page - 1) * 25
    page_items = items[start_idx:start_idx + 25]

    lines = [f"🔝 **أكثر 50 فيلماً طلباً وبحثاً (صفحة {page}/2):**\n━━━━━━━━━━━━━━━━━━━━━"]
    if page_items:
        for i, item in enumerate(page_items, start=start_idx + 1):
            title = str(item.get('title') or '')[:60]
            req_count = int(item.get('req_count') or 0)
            lines.append(f"{i}. 🎬 **{title}** — ({req_count} طلب)")
    else:
        lines.append("لا توجد بيانات متاحة حالياً.")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    text = "\n".join(lines)

    nav_row = []
    if page == 1:
        nav_row.append(Button.inline("الصفحة التالية ➡️", data="adm_top_movies_2"))
    else:
        nav_row.append(Button.inline("⬅️ الصفحة السابقة", data="adm_top_movies_1"))
    nav_row.append(Button.inline("🔙 رجوع", data="adm_top_menu"))

    return text, [nav_row, [Button.inline("🏠 الرئيسية", data="adm_main")]]

def get_top_series_view(page: int = 1):
    page = 2 if int(page or 1) >= 2 else 1
    items = admin_service.get_top_50_series() or []
    start_idx = (page - 1) * 25
    page_items = items[start_idx:start_idx + 25]

    lines = [f"🔝 **أكثر 50 مسلسلاً طلباً وبحثاً (صفحة {page}/2):**\n━━━━━━━━━━━━━━━━━━━━━"]
    if page_items:
        for i, item in enumerate(page_items, start=start_idx + 1):
            title = str(item.get('title') or '')[:60]
            req_count = int(item.get('req_count') or 0)
            lines.append(f"{i}. 📺 **{title}** — ({req_count} طلب)")
    else:
        lines.append("لا توجد بيانات متاحة حالياً.")
    lines.append("━━━━━━━━━━━━━━━━━━━━━")
    text = "\n".join(lines)

    nav_row = []
    if page == 1:
        nav_row.append(Button.inline("الصفحة التالية ➡️", data="adm_top_series_2"))
    else:
        nav_row.append(Button.inline("⬅️ الصفحة السابقة", data="adm_top_series_1"))
    nav_row.append(Button.inline("🔙 رجوع", data="adm_top_menu"))

    return text, [nav_row, [Button.inline("🏠 الرئيسية", data="adm_main")]]

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 4. MANDATORY SUBSCRIPTION VIEW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_fsub_view():
    is_on = admin_service.is_force_sub_enabled()
    status_text = "مفعل 🟢" if is_on else "معطل 🔴"
    channels = admin_service.get_mandatory_channels() or []

    lines = [
        "🔐 **إدارة نظام الاشتراك الإجباري**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"• حالة النظام الحالية: **{status_text}**\n"
        f"• إجمالي الجهات المضافة: **{len(channels)}**\n"
    ]

    type_icons = {'channel': '📢 قناة', 'group': '👥 قروب', 'bot': '🤖 بوت'}

    if channels:
        lines.append("\n📋 **قائمة القنوات والقروبات والبوتات:**")
        for ch in channels:
            st = "✅ نشط" if ch.get('is_active') else "⏸️ متوقف"
            ch_type = ch.get('channel_type', 'channel')
            t_name = type_icons.get(ch_type, ch_type)
            ch_title = (ch.get('title') or ch.get('link_or_username') or 'جهة اشتراك').strip()
            lines.append(f"• {t_name}: **{ch_title}** [{st}]")
            lines.append(f"   🔗 الرابط: `{ch.get('link_or_username', '')}`")
            if ch.get('chat_id'):
                lines.append(f"   🆔 الآيدي: `{ch['chat_id']}`")
    else:
        lines.append("\n⚠️ لم تقم بإضافة أي قناة أو قروب أو بوت بعد.")

    lines.append("\n━━━━━━━━━━━━━━━━━━━━━\nاختر الإجراء المطلوب:")
    text = "\n".join(lines)

    buttons = []
    # Toggle button
    btn_toggle_text = "🔴 تعطيل الاشتراك الإجباري" if is_on else "🟢 تفعيل الاشتراك الإجباري"
    buttons.append([Button.inline(btn_toggle_text, data="adm_fsub_toggle")])
    buttons.append([Button.inline("➕ إضافة قناة / قروب / بوت", data="adm_fsub_add")])

    # Delete buttons for each channel
    for ch in channels:
        ch_type = ch.get('channel_type', 'channel')
        t_icon = '📢' if ch_type == 'channel' else ('👥' if ch_type == 'group' else '🤖')
        ch_title = (ch.get('title') or ch.get('link_or_username') or 'قناة').strip()
        ch_id_val = ch.get('id')
        if ch_id_val is not None:
            buttons.append([
                Button.inline(f"❌ حذف {t_icon} {ch_title[:20]}", data=f"adm_fsub_del_{ch_id_val}")
            ])

    buttons.append([Button.inline("🔄 إعادة فحص اشتراك المستخدمين", data="adm_fsub_reset")])
    buttons.append([Button.inline("🔙 رجوع للرئيسية", data="adm_main")])

    return text, buttons

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 5. BROADCAST VIEW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def get_bcast_menu_view():
    overview = admin_service.get_users_overview()
    text = (
        "📢 **نظام الإذاعة الجماعية (Broadcast)**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 إجمالي المستخدمين المسجلين: **{overview['total']:,}**\n"
        f"• النشطون حالياً: **{overview['active']:,}**\n"
        f"• المحظورون / المعطلون: **{overview['blocked']:,}**\n\n"
        "⚡ **ملاحظة:** سيتم إرسال الإذاعة لجميع المستخدمين الذين استخدموا البوت، "
        "مع كشف وتسجيل من قام بحظر البوت تلقائياً في الإحصائيات.\n"
        "━━━━━━━━━━━━━━━━━━━━━"
    )
    buttons = [
        [Button.inline("📨 بدء إذاعة جديدة", data="adm_bcast_start")],
        [Button.inline("🔙 رجوع للرئيسية", data="adm_main")]
    ]
    return text, buttons

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 6. BROADCAST EXECUTION ENGINE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def run_broadcast(bot, admin_chat_id: int, source_msg, user_ids: list):
    status_msg = await bot.send_message(
        admin_chat_id,
        "🚀 **بدأت عملية الإذاعة الجماعية...**\n"
        f"👥 إجمالي المستهدفين: **{len(user_ids):,}** مستخدم\n"
        "⏳ يرجى الانتظار..."
    )

    total = len(user_ids)
    sent = 0
    blocked = 0
    failed = 0
    start_time = time.time()
    last_update_time = time.time()

    for idx, uid in enumerate(user_ids, start=1):
        try:
            # Send message or forward
            if source_msg.fwd_from:
                await bot.forward_messages(uid, source_msg)
            elif source_msg.media:
                await bot.send_file(uid, source_msg.media, caption=source_msg.text)
            else:
                await bot.send_message(uid, source_msg.text)
            sent += 1
        except UserIsBlockedError:
            blocked += 1
            admin_service.mark_user_blocked(uid, 1)
        except InputUserDeactivatedError:
            blocked += 1
            admin_service.mark_user_blocked(uid, 1)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 1)
            try:
                if source_msg.fwd_from:
                    await bot.forward_messages(uid, source_msg)
                elif source_msg.media:
                    await bot.send_file(uid, source_msg.media, caption=source_msg.text)
                else:
                    await bot.send_message(uid, source_msg.text)
                sent += 1
            except Exception:
                failed += 1
        except Exception as e:
            failed += 1

        # Periodic live status update every 3 seconds or 30 users
        if time.time() - last_update_time > 3 or idx == total:
            pct = round((idx / total) * 100, 1)
            elapsed = round(time.time() - start_time, 1)
            try:
                await status_msg.edit(
                    f"📢 **جاري تنفيذ الإذاعة الجماعية... ({pct}%)**\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"👥 التقدم: **{idx:,}** من **{total:,}**\n"
                    f"✅ تم الإرسال بنجاح: **{sent:,}**\n"
                    f"🚫 حظر/حساب محذوف: **{blocked:,}**\n"
                    f"⚠️ أخطاء أخرى: **{failed:,}**\n"
                    f"⏱️ الوقت المنقضي: **{elapsed}** ثانية\n"
                    f"━━━━━━━━━━━━━━━━━━━━━"
                )
                last_update_time = time.time()
            except Exception:
                pass
        
        # Gentle throttling to avoid flood bans
        await asyncio.sleep(0.04)

    total_time = round(time.time() - start_time, 1)
    await bot.send_message(
        admin_chat_id,
        f"🎉 **اكتملت الإذاعة الجماعية بنجاح!**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 إجمالي المستهدفين: **{total:,}**\n"
        f"✅ تم التسليم بنجاح: **{sent:,}**\n"
        f"🚫 مستخدمين حظروا البوت: **{blocked:,}**\n"
        f"⚠️ فشل الإرسال: **{failed:,}**\n"
        f"⏱️ استغرقت العملية كاملة: **{total_time}** ثانية\n"
        f"━━━━━━━━━━━━━━━━━━━━━",
        buttons=[[Button.inline("🏠 الرئيسية", data="adm_main")]]
    )

def _check_single_channel_membership(token: str, ch: dict, user_id: int) -> bool:
    """
    Direct live HTTP verification using Telegram Bot API getChatMember.
    Works for any channel or supergroup, public or private, without requiring user entities/access_hashes.
    Returns True ONLY if user is currently an active member (creator, administrator, member, or active restricted).
    """
    identifier = ch.get('chat_id') or ch.get('link_or_username')
    if not identifier:
        return True

    identifier_clean = str(identifier).strip()
    if "t.me/" in identifier_clean:
        parts = identifier_clean.split("t.me/")
        if len(parts) > 1 and not parts[1].startswith("+") and not parts[1].startswith("joinchat"):
            identifier_clean = f"@{parts[1].split('/')[0]}"

    url = f"https://api.telegram.org/bot{token}/getChatMember?chat_id={identifier_clean}&user_id={user_id}"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'MovieBot/1.0'})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            status = data.get('result', {}).get('status', '')
            if status in ('creator', 'administrator', 'member'):
                return True
            elif status == 'restricted':
                return bool(data.get('result', {}).get('is_member', False))
            return False  # 'left', 'kicked', etc.
    except urllib.error.HTTPError as e:
        err_body = e.read().decode('utf-8', errors='ignore')
        # User not found / not in channel / left -> definite False
        if any(term in err_body for term in ['PARTICIPANT_ID_INVALID', 'user not found', 'USER_NOT_PARTICIPANT']):
            return False
        print(f"getChatMember HTTP {e.code} for {identifier_clean}: {security_service.mask_secret(err_body[:100])}")
        return False
    except Exception as e:
        print(f"getChatMember error for {identifier_clean}: {security_service.mask_secret(str(e))}")
        return False

async def check_user_subscriptions(bot, user_id: int, force_live: bool = False):
    """
    Checks if a user is subscribed to all active mandatory channels/groups/bots.
    Strictly verifies live membership so users who leave after subscribing cannot use the bot.
    Returns: (is_ok: bool, missing_list: list)
    """
    if not admin_service.is_force_sub_enabled():
        return True, []

    if is_admin(user_id):
        return True, []

    # If not force_live, allow a 15-second fast window for consecutive rapid clicks (e.g. season -> episode)
    if not force_live and admin_service.is_user_cached_subscribed(user_id):
        return True, []

    channels = admin_service.get_active_mandatory_channels()
    if not channels:
        return True, []

    token = get_bot_token()
    if not token:
        return True, []

    # Check all active channels concurrently
    async def _verify_channel(ch):
        ch_type = ch.get('channel_type', 'channel')
        if ch_type == 'bot':
            return ch, True
        is_sub = await asyncio.to_thread(_check_single_channel_membership, token, ch, user_id)
        return ch, is_sub

    tasks = [_verify_channel(ch) for ch in channels]
    results = await asyncio.gather(*tasks)

    missing = [ch for ch, is_sub in results if not is_sub]

    if missing:
        # User is NOT currently a member in all channels! Mark unsubscribed immediately!
        admin_service.mark_user_unsubscribed(user_id)
        return False, missing

    # Confirmed subscribed right now!
    admin_service.mark_user_subscribed(user_id)
    return True, []

def build_fsub_prompt(missing_channels: list):
    text = (
        "⚠️ **عذراً عزيزي، يجب عليك الاشتراك في القنوات والقروبات التالية أولاً لاستخدام البوت:**\n\n"
        "*(ملاحظة: البوت يفحص عضويتك تلقائياً، وفي حال مغادرة أي قناة سيتوقف البوت حتى تعود للاشتراك)*\n\n"
        "اشترك عبر الأزرار أدناه، ثم اضغط على زر **(✅ تحقق من الاشتراك)** للدخول فوراً:"
    )
    buttons = []
    type_labels = {'channel': '📢', 'group': '👥', 'bot': '🤖'}
    for ch in missing_channels:
        lbl = type_labels.get(ch.get('channel_type', 'channel'), '📢')
        url = ch.get('link_or_username', '')
        if not url.startswith('http'):
            url = f"https://t.me/{url.replace('@', '')}"
        ch_title = (ch.get('title') or '').strip() or url.split('/')[-1]
        buttons.append([Button.url(f"{lbl} {ch_title}", url=url)])

    buttons.append([Button.inline("✅ تحقق من الاشتراك", data="check_sub")])
    return text, buttons
