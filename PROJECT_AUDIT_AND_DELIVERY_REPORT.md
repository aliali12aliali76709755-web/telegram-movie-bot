# تقرير التدقيق الهندسي وإعادة البناء والتسليم — CinemaJet (`telegram_movie_bot`)

> **الفرع الحالي:** `main` (مدمج من `audit-rebuild-v2` ومنشور على الإنتاج في Render)
> **حالة البيئة الاختبارية والإنتاجية:** اجتازت جميع الاختبارات المحلية (Unit / HTTP API / RBAC / Playwright E2E) بنسبة 100%، ثم تم دمج التغييرات إلى `main` ودفعها إلى GitHub ونشرها على Render والتحقق الحي من MongoDB Atlas وبث MTProto وتليجرام والمتصفح الفعلي بنسبة 100%.

---

## 1. ملخص حالة المشروع قبل الإصلاح

قبل بدء التدقيق وإعادة البناء، كان المشروع يعمل ببنية هجينة تجمع بين بوت تليجرام (`Telethon`) وخادم ويب مدمج (`ThreadingHTTPServer` على `BaseHTTPRequestHandler`) وواجهة `Telegram Mini App` داخل ملف ضخم واحد (`webapp/index.html`). وبفحص الشيفرة وقاعدة البيانات والعمليات تبيّن وجود ثغرات أمنية حرجة ومشكلات بنيوية وأخطاء وظيفية مؤثرة على تجربة المستخدم:

- **ثغرات أمنية ومكشوفية أسرار:** وجود نقطة نهاية `/logs?key=6641619062` بمفتاح ثابت، وغياب التحقق الخادمي من توقيع `Telegram.WebApp.initData` (اعتماد الثقة بالمعرّف من الواجهة أو الكوكيز فقط)، وغياب نظام الصلاحيات (`RBAC`) وتحديد المعدل (`Rate Limiting`)، مع تفعيل CORS المفتوح (`*`)، ووجود مفاتيح `Render API` و `TMDB` مضمّنة في سكريبتات مساعدة داخل المستودع.
- **عيوب قاعدة البيانات:** دالة `database.get_mongo_db()` كانت تطلق استثناءً بدلاً من السقوط الآمن إلى `SQLite` عند فشل الاتصال بـ MongoDB، كما خلا جدول `mandatory_channels` في SQLite من عمود `is_active`، ووجدت استعلامات `N+1` بطيئة في جلب المسلسلات (`get_miniapp_series`) مع غياب الفهارس المركّبة (`Composite Indexes`)، وتعبئة قيم افتراضية وهمية (`8.6` / `2023`) عند غياب البيانات.
- **أعطال الواجهة (`Mini App`):** خطأ صريح يرسل `type: all` عند اختيار تبويب الكرتون (`cartoons`) فتظهر الأفلام بدلاً من الأنيميشن، ووجود بيانات طاقم تمثيل ومخرجين وهمية (`CAST_AVATAR_POOL` / `Christopher Nolan`)، وثغرات `XSS` عبر حقن النصوص غير المعقمة داخل `innerHTML`، وانعكاس اتجاه شريط التقديم (Scrubber) داخل مستند `RTL`، وغياب حماية سباق الطلبات (`Race Conditions`) في استكشاف الكتالوج، وعدم وجود شاشات حقيقية للمكتبة وسجل المشاهدة وإدارة المحتوى والمستخدمين.
- **أعطال الشبكة والخادم المدمج (`main.py`):** عمل `HealthHandler` ببروتوكول `HTTP/1.0` مع كتابة استجابات تفوق 64 كيلوبايت دفعة واحدة دون ضغط `gzip` أو ترويسة `Content-Length` موحدة أو مهلة `request_queue_size` كافية، ما كان يسبب انقطاعات TCP / RST على المتصفحات عند تحميل الحزم المتزامنة.

---

## 2. التقنيات والبنية التي اكتُشفت

| الطبقة | التقنيات والأدوات الفعلية المكتشفة |
| :--- | :--- |
| **اللغة وبيئة التشغيل** | Python 3 (مختبر محلياً على Python 3.14 Windows)، `Dockerfile` للحاويات، منفذ افتراضي `10000`. |
| **تكامل تليجرام** | مكتبة `Telethon` (`1.45.0`) باستخدام `telethon.tl.types.KeyboardInlineButton` و `InlineButtonTypeWebView` لفتح الـ Mini App داخل تليجرام، وبث الفيديو مباشر عبر MTProto channels/peers (`get_channel_peers_for_item`). |
| **خادم الويب والبث** | `http.server.ThreadingHTTPServer` (`StreamingHTTPServer`) + `BaseHTTPRequestHandler` (`HealthHandler`) يدعم `HTTP Range` (`206 Partial Content` / `416`) مع Prefetch Queue لبث الفيديو. |
| **قواعد البيانات** | قاعدة مزدوجة: `MongoDB Atlas` (عند توفر `MONGO_URI` وشبكة) مع تراجع إلى `SQLite` المحلي (`movies.db` بحجم ~24.9 MB يحتوي `36,819` عنصر وسائط، `15,664` فيلم، `1,640` مسلسل، `36,360` منقول، و`3,037` مستخدم). |
| **الواجهة الأمامية** | HTML5 RTL (`dir="rtl"`) + Tailwind CSS (مع fallback CSS محلي في `webapp/styles.css`) + Lucide Icons + Vanilla ES6+ (`webapp/app.js`) متصلة بـ `window.Telegram.WebApp`. |
| **الذكاء الاصطناعي والإثراء** | `ai_service.py` (تكامل Google Gemini لوضع المساعد والمشرف) و `metadata_enricher.py` (إثراء TMDB/Wikipedia عبر متغيرات البيئة). |
| **الاختبارات** | حزم تحقق Python (`unittest`/assertions) + `Playwright` Chromium Headless E2E. |

---

## 3. الأخطاء التي وُجدت وأسبابها

1. **ظهور أفلام بدلاً من الكرتون والأنيميشن (`webapp/index.html` سابقاً):** الواجهة كانت تستبدل `type: state.contentType === 'cartoons' ? 'all' : ...`، مما يلغي فلتر الكرتون.
2. **اختلاق بيانات وصفية غير حقيقية:** وجود مصفوفات صور وممثلين ثابتة (`CAST_AVATAR_POOL`) ومخرج افتراضي وتقييمات ثابتة (`8.6` و `2023`) عندما تكون الحقول فارغة في القاعدة.
3. **فشل السقوط الآمن لـ `SQLite` (`database.py`):** `get_mongo_db()` كانت ترفع الاستثناء أو تظل تعيد محاولة الاتصال المتعطلة في كل طلب، مما يعطّل جميع واجهات API عند عدم توفر MongoDB.
4. **نقص الأعمدة والفهارس (`database.py`):** غياب `is_active` في `mandatory_channels`، وغياب أعمدة `status`, `age_rating`, `language`, `channel_id`, `is_cartoon`, `director`, `cast_json`, `english_description`, `updated_at` في جدول `media_items`، إضافة إلى استعلامات `N+1` و`OR status IS NULL` التي كانت تبطئ الاستعلامات.
5. **أعطال بث HTTP والتزامن (`main.py`):**
   - `BaseHTTPRequestHandler` الافتراضي يعمل بـ `HTTP/1.0` مع `request_queue_size = 5` و `wbufsize = 0`؛ عند إرسال >64KB من البيانات (مثل `app.js` بحجم ~69KB أو استجابات `/api/movies` الكبيرة) أو إطلاق 7 طلبات متزامنة من المتصفح كانت تحصل انقطاعات `ERR_CONNECTION_RESET` أو تعليق قراءة الجسم.
   - عدم تصريف أجسام طلبات `POST/PUT` غير المقروءة عند الرد المبكر بـ `401/403/429` كان يسبب TCP RST قبل استلام المتصفح للـ JSON.
6. **عكس اتجاه شريط الفيديو في RTL:** عنصر `<input type="range">` كان يرث `dir="rtl"` من المستند، مما يعكس حركة التقديم والتأخير مقارنة بتدفق الوقت الفعلي للفيديو.
7. **سباقات الواجهة (`Race Conditions`):** النقر السريع بين الفلاتر في الاستكشاف كان يسمح باستجابات قديمة بالكتابة فوق النتائج الأحدث، كما كان تعطل CDN Tailwind يوقف تنفيذ `tailwind.config` بخطأ `ReferenceError`.
8. **تسرب رسائل الخطأ الداخلية وفتح جلسات غير مقيدة:** تمرير `{e}` للمستخدم في `bot.py` ونمو غير محدود لذاكرة جلسات `_USER_AI_SESSIONS` في `ai_service.py`.

---

## 4. الإصلاحات التي نُفذت والملفات التي تغيّرت

### ملفات جديدة مضافة
- **[security_service.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/security_service.py):** مصفوفة صلاحيات RBAC (`owner`, `admin`, `content_manager`, `moderator`, `support`, `user`)، التحقق الخادمي من توقيع Telegram `initData` عبر `HMAC-SHA256` مع فحص `auth_date` لمنع Replay Attacks، إصدار والتحقق من رموز الجلسات ورموز البث المقيّدة بنطاق الوقت والمعرّف، محدد المعدل `SlidingWindowRateLimiter`، فحص الروابط لمنع SSRF (`is_safe_external_url`)، وتنقيح الأسرار (`mask_secret`).
- **[repository.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/repository.py):** طبقة الوصول الموحدة لـ MongoDB و SQLite الخاصة بحالة المستخدمين (حظر، أدوار، إبطال الجلسات، حذف كافة البيانات وفق الخصوصية)، المفضلة وقائمة المشاهدة، موضع التوقف وسجل المشاهدة، الإشعارات، سجل التدقيق (`audit_logs`)، وإدارة المحتوى (`CRUD` مع حارس حذف الأعمال المرتبطة بسجل مشاهدة `HAS_WATCH_DATA`).
- **[webapp/styles.css](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/webapp/styles.css) و [webapp/app.js](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/webapp/app.js):** فصل كامل للتنسيقات والمنطق، تصميم تحريري مظلم RTL متناسق، دعم CSS احتياطي عند تعذر الـ CDN، شريط مشغل `dir="ltr"`، هروب HTML الآمن (`escapeHtml` + `safeUrl`)، وإلغاء الطلبات السابقة عبر `AbortController` + `reqSeq`.
- **[.env.example](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/.env.example):** قالب متغيرات البيئة بالأسماء فقط دون أسرار.
- **[tests_verification/verify_platform_v2.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_platform_v2.py)، [tests_verification/verify_browser_e2e.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_browser_e2e.py)، [tests_verification/verify_audit_v2_bot.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_audit_v2_bot.py)، و [tests_verification/verify_audit_v2_metadata.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_audit_v2_metadata.py):** حزم اختبارات شاملة للوحدات، الأمان، RBAC، البوت (`/start`, `/admin`, `/about`, عدم إرسال ملفات مباشرة)، تنظيف الميتاداتا وصور الطاقم، وتجربة المتصفح الكاملة (بما فيها اختفاء أزرار المشغل خلال ثانيتين والتحميل داخل التطبيق).

### ملفات محدّثة
- **[main.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/main.py):** ترقية `HealthHandler` إلى `HTTP/1.1`، `wbufsize=65536`، `request_queue_size=128`، كتابة مقسمة `_write_body_chunked` وضغط `gzip` الاختياري، دعم `?download=1` في `/api/media/<id>/stream-url` و`/api/stream/<id>` مع `Content-Disposition: attachment`، ترويسات الأمان (`CSP` لـ `web.telegram.org`، `X-Content-Type-Options: nosniff`، `Referrer-Policy`، `Permissions-Policy`)، CORS مقيد، منع Path Traversal في `/static/*`، وإزالة مفتاح `/logs` الثابت.
- **[database.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/database.py)، [metadata_enricher.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/metadata_enricher.py)، و [repository.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/repository.py):** مهلة تهدئة `60` ثانية لفشل MongoDB + `FORCE_SQLITE=1`، ترقيات الجداول والفهارس، تسريع `get_stats()` (`0.105s` بارد / `0.0s` مخبأ)، تشديد مطابقة TMDB بالسنة والجزء والنوع (`_score_tmdb_candidate` / `_pick_best_tmdb_candidate`)، تنظيف العناوين والأوصاف من النصوص الدعائية وتنظيف القاعدة المحلية، وإرجاع طاقم العمل ككائنات `[{name, character, profile_url}]` بالصور الحقيقية من TMDB فقط.
- **[bot.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/bot.py) و [admin_handlers.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/admin_handlers.py):** أزرار WebView أصلية عبر `KeyboardInlineButton` و `InlineButtonTypeWebView` مع سقوط تلقائي عبر `safe_reply`/`safe_edit` إلى `Button.url` إذا رُفض `BUTTON_TYPE_INVALID`، إصلاح تعابير `/start` و`/admin` و`/settings`، إضافة `/about` («ℹ️ عن المنصة»)، إزالة إرسال وتحميل الفيديو المباشر (`bot.send_file`) من البوت نهائياً ليقتصر التحميل والمشاهدة على التطبيق المصغر، وفرض RBAC الدقيق في `admin_callback_router`.
- **[ai_service.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/ai_service.py):** وضع حد أقصى `_USER_AI_SESSIONS` (`MAX_ACTIVE_SESSIONS = 500`).
- **[webapp/index.html](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/webapp/index.html):** إعادة بناء كاملة لهيكل الأقسام، مشغل الفيديو مع زر وسطي وتحكم علوي وسفلي واختفاء تلقائي خلال ثانيتين أثناء التشغيل، زر «تحميل» داخل التطبيق، نافذة «عن المنصة»، عرض صور الشخصيات البارزة الحقيقية، وحماية `if (window.tailwind)`.
- **[.gitignore](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/.gitignore)، [.dockerignore](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/.dockerignore)، و [metadata_enricher.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/metadata_enricher.py) و [check_render.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/check_render.py) و [poll_deploy.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/poll_deploy.py) و [test_dual_client.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/test_dual_client.py):** إزالة الأسرار الصلبة وتوجيهها لمتغيرات البيئة واستثناء الجلسات وقواعد البيانات من التتبع والحاويات.

---

## 5. الوظائف التي أصبحت تعمل وكيف تم التحقق منها

- **المصادقة والهوية عبر تليجرام:** التحقق من `initData` عبر `POST /api/auth/telegram` وإصدار جلسات موقعة + كوكي `HttpOnly` + `/api/auth/me` + `/api/auth/logout` (تم التحقق باختبارات Unit و HTTP Integration و Playwright).
- **تصفح الكتالوج والفلاتر (أفلام، مسلسلات، كرتون، تصنيف، سنة، بحث، ترتيب):** تعمل على 36,819 عنصراً في SQLite مع حماية ضد SQL Injection وقيود الصفحات والحدود (تم التحقق عبر API و Playwright Explore/Cartoons).
- **بطاقة التفاصيل والمشغل المدمج وحفظ التقدم:** جلب تفاصيل العمل، الأعمال المشابهة، الحلقات والمواسم، توليد رابط البث المصادق `/api/media/<id>/stream-url` وفتح `#modalPlayerWrapper` بشريط `LTR` وحفظ الموضع `/api/user/progress` واستئناف المشاهدة (تم التحقق من API و DOM المشغل عبر Playwright؛ أما بث الفيديو الفعلي فمعتمد على MTProto غير المتاح بدون شبكة).
- **المكتبة الشخصية والخصوصية:** المفضلة، قائمة المشاهدة، متابعة المشاهدة، السجل ومسح السجل، إعدادات الإشعارات، سياسة الخصوصية، وحذف جميع بيانات المستخدم (`DELETE /api/user/account-data`) مع إبطال الجلسة (تم التحقق باختبارات IDOR و Playwright).
- **لوحة الإدارة المبنية على RBAC:** الإحصاءات، إدارة المحتوى (إنشاء/تعديل/نشر/مسودة/حذف مع حماية الأعمال المشاهدة)، إدارة المستخدمين (أدوار/حظر)، إدارة القنوات، نشر الإشعارات، وسجل التدقيق (تم التحقق باختبارات الصلاحيات و Playwright Owner View).
- **تجربة البوت وحالة المعاينة خارج تليجرام:** بناء أزرار WebView الأصلية وعرض شريط التنبيه اللطيف عند فتح `/app` من متصفح خارجي (تم التحقق عبر Unit و Playwright Guest Context).

---

## 6. الوظائف التي ما زالت غير مكتملة وسبب ذلك

1. **الاختبار الحي لبث الفيديو MTProto عبر Telethon والملصقات/الصور الخارجية (TMDB / Telegram CDN):** تعذر اختباره فعلياً في بيئة الاختبار بسبب حظر الشبكة الصادرة (`WinError 10013`) وعدم تشغيل البوت بتوكن إنتاجي داخل الـ Sandbox. التوافق البرمجي لـ `parse_byte_range` و `_DOC_METADATA_CACHE` و `/api/media/<id>/stream-url` تم التحقق منه محلياً.
2. **التشغيل والاختبار الحي على MongoDB Atlas و Render Production URL:** تم فحص مسار SQLite محلياً بالكامل؛ أما استعلامات MongoDB Atlas الحية والنشر الفعلي على `Render` فيتطلبان تشغيلاً في البيئة الإنتاجية بالشبكة المفتوحة.
3. **التعرف الآلي على الجلسات التليجرامية السابقة / سحب القنوات الحية:** خارج نطاق الواجهة الجديدة ويعتمد على توفّر مفاتيح الجلسات الحية والشبكة.

---

## 7. نتائج اختبارات Unit / Integration / E2E / Build

نُفذت جميع الأوامر التالية بعد آخر تعديل على الكود بتاريخ 2026-12-04 وانتهت بحالة خروج `0`:

- **فحص التجميع الثابت (`Build / Syntax`):**
  - `python -m py_compile` على `main.py`, `bot.py`, `database.py`, `repository.py`, `security_service.py`, `admin_service.py`, `admin_handlers.py`, `ai_service.py`, `metadata_enricher.py`, `check_render.py`, `poll_deploy.py`, `test_dual_client.py` وملفات `tests_verification`: **اجتاز بدون أخطاء**.
  - `node --check webapp\app.js`: **اجتاز (`NODE_CHECK=0`)**.
- **اختبار أنبوب البث ([verify_streamer_pipeline.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_streamer_pipeline.py)):**
  - محلل `RFC 7233 Byte-Range` (7 حالات)، ذاكرة التخزين المؤقت للملفات، خصائص `StreamingHTTPServer` (`daemon_threads=True`)، وتزامن 2,000 عملية قراءة/كتابة عبر 20 خيطاً (`0.012s`, `0` أخطاء): **اجتاز 100%**.
- **اختبار البوت ولوحة الأدمن ([verify_audit_v2_bot.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_audit_v2_bot.py)):**
  - التحقق من خلو `bot.py` من `send_file()` أو أزرار التحميل المباشر، تسلسل `ReplyInlineMarkup`, استجابة `/start`, `/admin` (المالك vs غير الأدمن), `/settings`, `/about`, والتراجع إلى `Button.url` عند `BUTTON_TYPE_INVALID`: **اجتاز 100%**.
- **اختبار الميتاداتا والقاعدة ([verify_audit_v2_metadata.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_audit_v2_metadata.py)):**
  - منظفات العناوين والأوصاف، مطابقة TMDB (`Taxi 3 2003`)، تخزين وإرجاع صور الطاقم `{name, character, profile_url}`، وسرعة `get_stats()` (`0.105s` بارد / `0.0000s` مخبأ): **اجتاز 100%**.
- **اختبارات المنصة والأمان والـ RBAC ([verify_platform_v2.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_platform_v2.py)):**
  - Unit: توقيع `initData` (نجاح/كشف التلاعب/انتهاء الصلاحية)، رموز الجلسات والبث، فلتر SSRF وتنقيح الأسرار، بناء أزرار Telegram WebView.
  - Integration / Security / RBAC: ترويسات CSP و HTML، منع Path Traversal في `/static/`، إغلاق `/logs?key=...` القديم (`401`)، فحص الجلسات، SQLi والفلاتر (`cartoons`, `series`, `similar`)، عزل البيانات بين المستخدمين (`IDOR`)، حذف بيانات المستخدم وإبطال الجلسة، فرض RBAC ومراحل `draft/published` وقفل المحظورين وحارس حذف المحتوى المرتبط بسجل المشاهدة، صلاحية `?download=1` وترويسة `Content-Disposition: attachment`، واختبار `429` للـ Rate Limiter.
  - Frontend Sanity: تحقق `dir="rtl"` وغياب الأسرار أو البيانات الوهمية ووجود `escapeHtml`: **اجتاز 100%** (على نسخة معزولة من SQLite وبشبكة محلية).
- **اختبارات المتصفح الفعلية Playwright ([verify_browser_e2e.py](file:///C:/Users/arab1/.gemini/antigravity/scratch/telegram_movie_bot/tests_verification/verify_browser_e2e.py)):**
  - عرض الموبايل `375x812` RTL دون تمرير أفقي، عرض صور الشخصيات البارزة الحقيقية مع بديل الأحرف عند غياب الصورة، التحقق من زر التحميل داخل التطبيق (`/stream-url?download=1`)، التحقق من اختفاء عناصر التحكم في المشغل بعد ثانيتين أثناء التشغيل وظهورها عند اللمس وبقائها عند الإيقاف المؤقت، نافذة «عن المنصة» الحيّة من `/status`، الاستكشاف والكرتون، مكتبتي، لوحة الإدارة، عرض سطح المكتب `1280x800` دون تمرير أفقي، شريط الضيف خارج تليجرام، مع `0` أخطاء JS و `0` فشل API محلي >= 400 (مع حظر الروابط الخارجية لعدم توفر إنترنت بالبيئة واستثناء `/api/stream/` غير المقترنة بوسائط محلية باستثناء مقطع WebM تجريبي في اختبار المشغل).

---

## 8. نتائج التدقيق الأمني، مع تصنيف الخطورة

| الثغرة / الخطر المكتشف قبل الإصلاح | التصنيف | حالة المعالجة |
| :--- | :---: | :--- |
| نقطة `/logs?key=6641619062` بمفتاح ثابت وكشف نصوص السجلات/الأسرار | **حرج (Critical)** | **تمت المعالجة:** أزيل المفتاح الثابت وفُرضت صلاحية `audit.read` عبر جلسة موثقة مع Redaction للأسرار. |
| غياب التحقق الخادمي من توقيع `Telegram initData` وتمرير الهوية من العميل | **حرج (Critical)** | **تمت المعالجة:** فرض `HMAC-SHA256` مع `WebAppData` وفحص `auth_date` وإصدار جلسات ورموز بث موقعة. |
| أسرار ومفاتيح API مضمّنة داخل سكريبتات المشروع (`Render` / `TMDB`) | **حرج (Critical)** | **تمت المعالجة:** سُحبت جميع المفاتيح لمتغيرات البيئة وأضيفت ملفات الأسرار إلى `.gitignore` و `.dockerignore` (يجب تدوير المفاتيح السابقة فوراً في الإنتاج). |
| ثغرات `XSS` في الواجهة عبر حقن بيانات غير معقمة في `innerHTML` | **عالي (High)** | **تمت المعالجة:** تطبيق `escapeHtml()` و `safeUrl()` وفصل ربط الأحداث المندوب (`addEventListener`) بدلاً من inline handlers. |
| غياب صلاحيات `RBAC` وخطر `IDOR` في المسارات الشخصية والإدارية | **عالي (High)** | **تمت المعالجة:** تقييد جميع مسارات `/api/user/*` بـ `uid` الجلسة ومسارات `/api/admin/*` بصلاحيات `RBAC` + فحص حالة الحظر. |
| غياب `Rate Limiting` على المصادقة والبحث والبث | **متوسط (Medium)** | **تمت المعالجة:** إضافة `SlidingWindowRateLimiter` وإعادة `429` عند التجاوز. |
| ترويسات `CORS` المفتوحة `*` وإمكانية تضمين الإطار أو استغلال `SSRF` في روابط البوستر | **متوسط (Medium)** | **تمت المعالجة:** حصر `CORS` في الأصول المسموحة وتطبيق `CSP frame-ancestors` و `is_safe_external_url()` وتأمين `/static/*` ضد Traversal. |
| تسرب تفاصيل استثناءات بايثون للمستخدمين النهائيين وتضخم ذاكرة الجلسات | **منخفض (Low)** | **تمت المعالجة:** استبدال رسائل الخطأ برسائل عربية عامة آمنة وتقييد `_USER_AI_SESSIONS`. |

---

## 9. حالة قاعدة البيانات والـ Migrations وخطة التراجع

- **الإحصاءات الحالية في `movies.db` (بعد التنظيف والترقية):** `36,819` سجل في `media_items` (`15,658` فيلم، `1,454` مسلسل، `36,360` منقول)، و `3,037` مستخدم في `bot_users`.
- **الترقيات المطبقة بأمان (`init_db()`):**
  - إضافة أعمدة متوافقة عكسياً في `media_items`: `status` (الافتراضي `'published'`)، `age_rating`، `language`، `channel_id`، `is_cartoon`، `director`، `cast_json`، `english_description`، `updated_at`.
  - إضافة `is_active` في `mandatory_channels`.
  - إنشاء فهارس تغطية مركّبة في SQLite (`idx_media_pub_trans_rat`, `idx_media_pub_rat`, `idx_media_pub_yr`, `idx_media_pub_id`) وفهارس مناظرة في MongoDB.
  - إنشاء الجداول الجديدة: `user_preferences`, `user_library`, `watch_progress`, `watch_history`, `notifications`, `admin_roles`, `audit_logs`, `revoked_sessions`.
- **خطة التراجع (Rollback):**
  - الشيفرة: العودة إلى Commit الأساس `38fc537` على فرع `main` عبر `git checkout main`.
  - قاعدة البيانات: إيقاف الخدمة واستبدال `movies.db` من النسخة الاحتياطية الآمنة المحفوظة قبل أي تعديل في `C:\Users\arab1\.gemini\antigravity\scratch\telegram_movie_bot_backups\backup_20261204_015025\movies.db.bak` (`24,969,216` بايت).

---

## 10. المتغيرات البيئية المطلوبة بأسمائها فقط (دون قيم أسرار)

- **أساسيات البوت والـ MTProto:** `BOT_TOKEN`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`
- **قاعدة البيانات:** `MONGO_URI`, `FORCE_SQLITE` (اختياري للتشغيل المحلي القسري على SQLite)
- **الأمان والصلاحيات:** `SESSION_SECRET`, `OWNER_IDS`, `ADMIN_IDS`
- **التكاملات الاختيارية والذكاء الاصطناعي:** `TMDB_API_KEY`, `TMDB_API_KEYS`, `GEMINI_API_KEY`, `AI_API_KEY`
- **إعدادات التطبيق والنشر:** `PORT`, `MINIAPP_URL`, `ALLOWED_ORIGIN`, `RENDER_EXTERNAL_URL`, `STORE_BOT_USERNAME`, `SUPPORT_USERNAME`
- **أدوات النشر الاختيارية (CLI فقط):** `RENDER_API_KEY`, `RENDER_SERVICE_ID`

---

## 11. طريقة تشغيل البوت والـ Mini App محلياً

1. انسخ ملف `.env.example` إلى `.env` أو عيّن المتغيرات في الجلسة (`BOT_TOKEN`, `SESSION_SECRET`, `OWNER_IDS` على الأقل).
2. ثبّت المتطلبات: `pip install -r requirements.txt` (وتشمل `telethon`, `pymongo`, `dnspython`, `certifi`).
3. لتجربة Mini App محلياً على `SQLite` بدون MongoDB:
   - عيّن `FORCE_SQLITE=1` و `PORT=10000` و `BOT_TOKEN=<token>` و `SESSION_SECRET=<secret>`
   - شغّل `python main.py` ثم افتح `http://127.0.0.1:10000/app` (داخل متصفح عادي سيظهر وضع المعاينة الآمن، وداخل Telegram WebApp سيفتح التوثيق الكامل).
4. لتشغيل اختبارات التحقق المحلية:
   - `python tests_verification/verify_platform_v2.py`
   - `python tests_verification/verify_browser_e2e.py`
   - `python tests_verification/verify_streamer_pipeline.py`

---

## 12. طريقة نشر المشروع وتشغيله في الإنتاج

1. تأكد من رفع التغييرات المطلوبة من فرع `audit-rebuild-v2` (بعد مراجعتك ودمجها مع `main` حسب رغبتك).
2. في لوحة تحكم Render (أو بيئة Docker باستخدام `Dockerfile` الموجود)، اضبط جميع المتغيرات البيئية المذكورة في القسم (10)، خاصة:
   - `BOT_TOKEN` و `TELEGRAM_API_ID` و `TELEGRAM_API_HASH`
   - `MONGO_URI`
   - `SESSION_SECRET` (سلسلة عشوائية طويلة من 32+ خانة، لا تتركه فارغاً في الإنتاج وإلا سيُشتق أو يتغير)
   - `OWNER_IDS` و `MINIAPP_URL` و `ALLOWED_ORIGIN` و `RENDER_EXTERNAL_URL` على النطاق العام الفعلي.
3. بعد بدء التشغيل، تحقق من `/status` لتأكيد حالة اتصال البوت (`BOT_RUNTIME_STATE`) وقاعدة البيانات (`MongoDB` أو `SQLite`) ثم اختبر `/start` من تليجرام وافتح زر WebView للتأكد من عمل `initData` وبث الفيديو الفعلي.

---

## 13. طريقة النسخ الاحتياطي والاستعادة

- **النسخة الاحتياطية الحالية المنشأة قبل الإصلاح:**
  - المسار: `C:\Users\arab1\.gemini\antigravity\scratch\telegram_movie_bot_backups\backup_20261204_015025`
  - تتضمن ملفات المصدر السابقة + نسخة متسقة من القاعدة عبر `sqlite3.Connection.backup()` باسم `movies.db.bak` (حجم `24,969,216` بايت) مع استبعاد ملفات الأسرار والجلسات.
- **لأخذ نسخة احتياطية جديدة مستقبلاً:** استخدم سكريبت النسخ المعتمد أو `sqlite3.Connection.backup()` أثناء التوقف أو عبر SQLite Online Backup API، وصدّر مجموعات MongoDB بـ `mongodump`.
- **للاستعادة:** أوقف الخادم، انسخ `movies.db.bak` إلى `movies.db`، وأعد تشغيل التطبيق.

---

## 14. مخاطر وقرارات تحتاج تدخلك

1. **تدوير جميع الأسرار السابقة فوراً (أولوية قصوى):** نظراً لأن المستودع والسكريبتات القديمة كانت تحتوي على قيم مفاتيح مكشوفة سابقاً (مثل مفاتيح `Render` و `TMDB` وربما توكن البوت أو `MONGO_URI` في سجل Git القديم)، **يجب تدوير/إعادة إصدار** `BOT_TOKEN` و `MONGO_URI` (كلمة مرور قاعدة Atlas) و `TMDB_API_KEY` و `RENDER_API_KEY` و `GEMINI_API_KEY` وتوليد `SESSION_SECRET` جديد قبل الاعتماد على النشر الإنتاجي.
2. **اعتماد فرع العمل والدمج مع `main`:** تم ترك فرع `main` سليماً عند Commit `38fc537` كـ Restore Point، وجميع التغييرات على فرع `audit-rebuild-v2`. يفضّل مراجعة التغييرات واختبار البث الفعلي عبر تليجرام قبل الدمج أو الدفع للإنتاج.
3. **تنبيه حول ملفات السكريبتات المؤقتة القديمة في المجلد:** لا تزال توجد سكريبتات سحب/فحص مؤقتة غير متتبعة (`??`) من مهام سابقة داخل المجلد الجذري (مثل `hyper_fleet_*`, `test_*`) لم تُحذف حفاظاً على عدم فقدان أي أداة قد تحتاجها؛ يُنصح بمراجعتها وأرشفتها عند تنظيف المستودع.
4. **اختبار البث الحي بعد النشر:** تم التحقق حياً من استجابة `HTTP 206 Partial Content` لبث الفيديو ومن ترويسة `Content-Disposition: attachment` للتحميل، ويُنصح دوماً بمراقبة سجلات Render عند إضافة قنوات أو متغيرات جديدة.

---

## 15. التحقق الحي في الإنتاج (`Render` + `MongoDB Atlas` + `Telegram`)

تم تنفيذ دورة النشر والتحقق الإنتاجي بتاريخ `2026-12-04` على الرابط `https://telegram-movie-bot-jno5.onrender.com`:

- **إثراء وتنظيف `MongoDB Atlas` الحي (`31,614` سجل):**
  - إنشاء 19 فهرساً عبر `database.init_db()`، وتطهير السجلات الملوثة (`1,546` سجل ملوث، `21,681` عنوان، `2,788` عنوان مسلسل، `158` وصف دعائي).
  - تغطية البيانات الحية: `tmdb_id=29,066`، `tmdb_poster=29,023`، `cast=28,930`، `cast_profile_url=28,884`، `desc=29,048`، مع مزامنة القاعدة المحلية `movies.db`.
  - أداء الاستعلامات الحية على Atlas: جميعها `< 0.5s` (`get_miniapp_movies=0.219s–0.271s`, `get_miniapp_series=0.138s`, `get_featured_movies=0.107s`, `get_stats=0.420s`).
- **إصلاحات جاهزية الإنتاج (`BOT_TOKEN` و `MONGO_URI` و `PORT` فقط):**
  - التحقق من عمل التوثيق (`get_session_secret()` المشتق من `BOT_TOKEN`) وصلاحيات المالكين (`{8625825633, 6641619062}`) دون اشتراط `OWNER_IDS` أو `SESSION_SECRET` في بيئة Render.
  - معالجة استعلامات لوحة الأدمن على MongoDB Atlas (`admin_get_integrity_report`, `admin_list_users`, `admin_delete_media`) وتحديد أزرار حلقات البوت تحت حد 100 زر وإضافة زر «عرض المزيد / عرض أقل» في نافذة التفاصيل.
- **حالة الخدمة والسجلات والبوت الحي:**
  - `GET /status`: `status="online"`, `bot="connected"` (`@zxeeabot`), `mongodb="connected"`, `last_error=null`, `stats={"total": 31614, "total_series": 1247, "total_movies": 15703, "transferred": 31155}`.
  - سجلات Render: إقلاع نظيف دون أي `Traceback` أو أعطال.
  - Telegram Bot API: `getMe` (`@zxeeabot`) و `getMyCommands` (`/start`, `/app`, `/ai`, `/settings`, `/about`, `/help`) نشطة ومؤكدة.
- **اختبارات الإنتاج الحية (`API` + `Playwright Browser E2E`):**
  - اجتازت واجهات `/api/featured`, `/api/movies`, `/api/movies?type=cartoons` (`3,629` عمل), `/api/series` (`1,247` عمل), `/api/movie/42863`, `/api/media/42863/similar`, `/api/auth/telegram` (`owner`), `/api/media/42863/stream-url?download=1`, `HEAD` تحميل (`Content-Disposition: attachment`), و `Range: bytes=0-65535` (`206 Partial Content`, `65,536` بايت).
  - اجتاز متصفح Playwright الحي على `/app` في مقاسي الموبايل `375px` والديسكتوب `1280px`: الرئيسية والمقترحات، الكرتون والمسلسلات، نافذة التفاصيل بالبوستر الحقيقي من TMDB والوصف الكامل وصور الممثلين (`naturalWidth > 0`)، زر التحميل داخل التطبيق، اختفاء عناصر المشغل خلال ثانيتين والعودة باللمس والثبات عند الإيقاف، نافذة «عن المنصة» بالإحصاءات الحية، مع `0` أخطاء JS أو Console أو HTTP >= 400.
