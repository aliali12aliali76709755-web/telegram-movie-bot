import sqlite3
import os
import re
import difflib
import threading
import time
from datetime import datetime

def _get_mongo_uri() -> str:
    uri = os.environ.get("MONGO_URI", "").strip()
    if not uri:
        for p in ['mongo_uri.txt', os.path.join(os.path.dirname(__file__), 'mongo_uri.txt')]:
            if os.path.exists(p):
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        uri = f.read().strip()
                        if uri:
                            break
                except Exception:
                    pass
    return uri

DB_PATH = os.path.join(os.path.dirname(__file__), "movies.db")

_mongo_client = None
_mongo_retry_after = 0.0
_mongo_lock = threading.Lock()

def get_mongo_db():
    global _mongo_client, _mongo_retry_after
    if os.environ.get("FORCE_SQLITE", "").strip() == "1":
        return None
    mongo_uri = _get_mongo_uri()
    if not mongo_uri:
        return None
    now = time.time()
    if _mongo_client is None and now < _mongo_retry_after:
        return None
    with _mongo_lock:
        if _mongo_client is None:
            if time.time() < _mongo_retry_after:
                return None
            try:
                from pymongo import MongoClient
                try:
                    import certifi
                    ca_file = certifi.where()
                    _mongo_client = MongoClient(mongo_uri, tlsCAFile=ca_file, tlsAllowInvalidCertificates=True, serverSelectionTimeoutMS=5000)
                except Exception:
                    _mongo_client = MongoClient(mongo_uri, tlsAllowInvalidCertificates=True, serverSelectionTimeoutMS=5000)
                _mongo_client.admin.command('ping')
            except Exception as e:
                print(f"MongoDB connection notice (falling back to SQLite for 60s): {type(e).__name__}")
                _mongo_client = None
                _mongo_retry_after = time.time() + 60.0
                return None
    return _mongo_client['telegram_movie_bot']

def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            media_col = mdb['media_items']
            media_col.create_index([('id', 1)], unique=True)
            media_col.create_index([('clean_title', 1)])
            media_col.create_index([('series_title', 1), ('season_num', 1), ('episode_num', 1)])
            media_col.create_index([('is_series', 1)])
            media_col.create_index([('is_transferred', 1)])
            media_col.create_index([('rating', -1)])
            media_col.create_index([('release_year', -1)])
            media_col.create_index([('genres', 1)])
            media_col.create_index([('poster_url', 1)])
            media_col.create_index([('status', 1)])
            media_col.create_index([('is_cartoon', 1)])
            mdb['user_library'].create_index([('user_id', 1), ('media_id', 1), ('list_type', 1)], unique=True)
            mdb['watch_progress'].create_index([('user_id', 1), ('media_id', 1)], unique=True)
            mdb['watch_progress'].create_index([('user_id', 1), ('updated_at', -1)])
            mdb['watch_history'].create_index([('user_id', 1), ('watched_at', -1)])
            mdb['notifications'].create_index([('user_id', 1), ('created_at', -1)])
            mdb['admin_roles'].create_index([('user_id', 1)], unique=True)
            mdb['audit_logs'].create_index([('created_at', -1)])
            mdb['revoked_sessions'].create_index([('jti', 1)], unique=True)
            print("MongoDB Atlas collections and indexes ready.")
        except Exception as e:
            print(f"MongoDB init_db notice: {e}")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS media_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        is_series INTEGER DEFAULT 0,
        series_title TEXT,
        season_num INTEGER DEFAULT 1,
        episode_num INTEGER DEFAULT 0,
        title TEXT NOT NULL,
        clean_title TEXT NOT NULL,
        raw_caption TEXT,
        source_chat_id INTEGER NOT NULL,
        source_msg_id INTEGER NOT NULL,
        target_msg_id INTEGER,
        file_id TEXT,
        file_size INTEGER,
        duration INTEGER,
        quality TEXT,
        media_type TEXT,
        is_transferred INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(source_chat_id, source_msg_id)
    )
    """)
    cursor.execute("PRAGMA table_info(media_items)")
    existing_cols = [r[1] for r in cursor.fetchall()]
    if 'is_series' not in existing_cols:
        cursor.execute("ALTER TABLE media_items ADD COLUMN is_series INTEGER DEFAULT 0;")
    if 'series_title' not in existing_cols:
        cursor.execute("ALTER TABLE media_items ADD COLUMN series_title TEXT;")
    if 'season_num' not in existing_cols:
        cursor.execute("ALTER TABLE media_items ADD COLUMN season_num INTEGER DEFAULT 1;")
    if 'episode_num' not in existing_cols:
        cursor.execute("ALTER TABLE media_items ADD COLUMN episode_num INTEGER DEFAULT 0;")
    if 'has_custom_cover' not in existing_cols:
        cursor.execute("ALTER TABLE media_items ADD COLUMN has_custom_cover INTEGER DEFAULT 0;")

    # Mini App rich metadata & lifecycle columns (backward-compatible)
    extra_metadata_cols = [
        ('poster_url', 'TEXT'),
        ('backdrop_url', 'TEXT'),
        ('arabic_title', 'TEXT'),
        ('description', 'TEXT'),
        ('release_year', 'INTEGER'),
        ('rating', 'REAL'),
        ('genres', 'TEXT'),
        ('vote_count', 'INTEGER'),
        ('tmdb_id', 'INTEGER'),
        ('channel_id', 'INTEGER'),
        ('is_cartoon', 'INTEGER DEFAULT 0'),
        ('director', 'TEXT'),
        ('cast_json', 'TEXT'),
        ('english_description', 'TEXT'),
        ('status', "TEXT DEFAULT 'published'"),
        ('age_rating', 'TEXT'),
        ('language', 'TEXT'),
        ('updated_at', 'TIMESTAMP')
    ]
    for col_name, col_type in extra_metadata_cols:
        if col_name not in existing_cols:
            cursor.execute(f"ALTER TABLE media_items ADD COLUMN {col_name} {col_type};")

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_title ON media_items(clean_title);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_series ON media_items(series_title, season_num, episode_num);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_transferred ON media_items(is_transferred);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_rating ON media_items(rating DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_year ON media_items(release_year DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_genres ON media_items(genres);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_status ON media_items(status);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_cartoon ON media_items(is_cartoon);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_media_pub_trans_rat ON media_items(status, is_series, is_transferred DESC, rating DESC, id DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_media_pub_rat ON media_items(status, is_series, rating DESC, id DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_media_pub_yr ON media_items(status, is_series, release_year DESC, id DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_media_pub_id ON media_items(status, is_series, id DESC);")

    # Ensure legacy rows with NULL status are normalized once so index scans stay fast
    has_null_status = cursor.execute("SELECT 1 FROM media_items WHERE status IS NULL LIMIT 1").fetchone()
    if has_null_status:
        cursor.execute("UPDATE media_items SET status = 'published' WHERE status IS NULL;")

    # Fix mandatory_channels missing is_active column in legacy SQLite DBs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS mandatory_channels (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        link_or_username TEXT,
        chat_id TEXT,
        channel_type TEXT DEFAULT 'channel',
        is_active INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    cursor.execute("PRAGMA table_info(mandatory_channels)")
    mc_cols = [r[1] for r in cursor.fetchall()]
    if 'is_active' not in mc_cols:
        cursor.execute("ALTER TABLE mandatory_channels ADD COLUMN is_active INTEGER DEFAULT 1;")

    # Platform User & RBAC Tables
    cursor.executescript("""
    CREATE TABLE IF NOT EXISTS bot_users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        last_name TEXT,
        first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_subscribed INTEGER DEFAULT 0,
        is_blocked INTEGER DEFAULT 0,
        has_interacted INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER PRIMARY KEY,
        language TEXT DEFAULT 'ar',
        theme TEXT DEFAULT 'dark',
        notifications_enabled INTEGER DEFAULT 1,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS user_library (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        media_id INTEGER NOT NULL,
        list_type TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, media_id, list_type)
    );
    CREATE INDEX IF NOT EXISTS idx_user_library_uid ON user_library(user_id, list_type);
    CREATE TABLE IF NOT EXISTS watch_progress (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        media_id INTEGER NOT NULL,
        series_title TEXT,
        season_num INTEGER DEFAULT 1,
        episode_num INTEGER DEFAULT 0,
        position_sec REAL DEFAULT 0,
        duration_sec REAL DEFAULT 0,
        completed INTEGER DEFAULT 0,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, media_id)
    );
    CREATE INDEX IF NOT EXISTS idx_watch_progress_uid ON watch_progress(user_id, updated_at DESC);
    CREATE TABLE IF NOT EXISTS watch_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        media_id INTEGER NOT NULL,
        series_title TEXT,
        position_sec REAL DEFAULT 0,
        watched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_watch_history_uid ON watch_history(user_id, watched_at DESC);
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        media_id INTEGER,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        is_read INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_notifications_uid ON notifications(user_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS admin_roles (
        user_id INTEGER PRIMARY KEY,
        role TEXT NOT NULL DEFAULT 'user',
        granted_by INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_id INTEGER NOT NULL,
        actor_role TEXT,
        action TEXT NOT NULL,
        target_type TEXT,
        target_id TEXT,
        details TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(created_at DESC);
    CREATE TABLE IF NOT EXISTS revoked_sessions (
        jti TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        revoked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        expires_at INTEGER NOT NULL
    );
    """)

    # Seed initial owners idempotently
    raw_owners = os.environ.get("OWNER_IDS", "8625825633,6641619062")
    for oid_str in raw_owners.split(","):
        oid_str = oid_str.strip()
        if oid_str.isdigit():
            cursor.execute(
                "INSERT OR IGNORE INTO admin_roles (user_id, role, granted_by) VALUES (?, 'owner', ?)",
                (int(oid_str), int(oid_str)),
            )

    conn.commit()
    conn.close()

def parse_media_details(caption: str, file_name: str = None):
    clean_line = ""
    if caption:
        lines = [l.strip() for l in caption.splitlines() if l.strip()]
        if lines:
            first_line = lines[0]
            clean = re.sub(r'\[(.*?)\]\(.*?\)', r'\1', first_line)
            clean = re.sub(r'@\w+', '', clean)
            clean = re.sub(r'https?://\S+', '', clean)
            clean = re.sub(r'[\U0001F1E6-\U0001F1FF]{2}', '', clean)
            clean_line = clean.strip(" -|:")

    if not clean_line and file_name:
        clean_line = os.path.splitext(file_name)[0]
        clean_line = re.sub(r'[\._]', ' ', clean_line)

    quality = "HD"
    text_to_check = f"{caption or ''} {file_name or ''}"
    if re.search(r'\b1080p?\b', text_to_check, re.I):
        quality = "1080p"
    elif re.search(r'\b720p?\b', text_to_check, re.I):
        quality = "720p"
    elif re.search(r'\b480p?\b', text_to_check, re.I):
        quality = "480p"
    elif re.search(r'\b4k|2160p?\b', text_to_check, re.I):
        quality = "4K"

    s_match = re.search(r'[sS](\d+)\s*[eE](\d+)', clean_line)
    if not s_match:
        s_match = re.search(r'[sS](\d+)\s*[eE](\d+)', text_to_check)

    if s_match:
        s_num = int(s_match.group(1))
        e_num = int(s_match.group(2))
        series_title = re.sub(r'[sS]\d+\s*[eE]\d+.*', '', clean_line, flags=re.I).strip(" -|:")
        return {
            'is_series': 1,
            'series_title': series_title or clean_line,
            'season_num': s_num,
            'episode_num': e_num,
            'clean_title': f"{series_title} | S{s_num:02d}E{e_num:02d}",
            'quality': quality
        }

    ep_match = re.search(r'(?:EP\.?|Episode|الحلقة|حلقة)\s*(\d+)', clean_line, re.I)
    if ep_match:
        e_num = int(ep_match.group(1))
        season_match = re.search(r'(?:S|Season|الموسم)\s*(\d+)', clean_line, re.I)
        s_num = int(season_match.group(1)) if season_match else 1
        
        series_title = re.sub(r'(?:\||\-)?\s*(?:S|Season|الموسم)\s*\d+', '', clean_line, flags=re.I)
        series_title = re.sub(r'(?:\||\-)?\s*(?:EP\.?|Episode|الحلقة|حلقة)\s*\d+', '', series_title, flags=re.I)
        series_title = series_title.strip(" -|:")

        return {
            'is_series': 1,
            'series_title': series_title,
            'season_num': s_num,
            'episode_num': e_num,
            'clean_title': f"{series_title} | الموسم {s_num} - الحلقة {e_num}",
            'quality': quality
        }

    movie_title = clean_line
    movie_title = re.sub(r'\b(1080p|720p|480p|2160p|4k|bluray|web-dl|webrip|hdrip|x264|x265|hevc|aac)\b', '', movie_title, flags=re.I).strip(" -|:")
    
    return {
        'is_series': 0,
        'series_title': None,
        'season_num': 1,
        'episode_num': 0,
        'clean_title': movie_title or "بدون عنوان",
        'quality': quality
    }

def add_media_item(parsed_data, raw_caption, source_chat_id, source_msg_id, 
                   file_size=0, duration=0, media_type="video", target_msg_id=None, is_transferred=0):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO media_items (
        is_series, series_title, season_num, episode_num,
        title, clean_title, raw_caption, source_chat_id, source_msg_id,
        target_msg_id, file_size, duration, quality, media_type, is_transferred
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(source_chat_id, source_msg_id) DO UPDATE SET
        is_series=excluded.is_series,
        series_title=excluded.series_title,
        season_num=excluded.season_num,
        episode_num=excluded.episode_num,
        title=excluded.title,
        clean_title=excluded.clean_title,
        raw_caption=excluded.raw_caption,
        file_size=excluded.file_size,
        duration=excluded.duration,
        quality=excluded.quality
    """, (
        parsed_data['is_series'],
        parsed_data['series_title'],
        parsed_data['season_num'],
        parsed_data['episode_num'],
        parsed_data['clean_title'],
        parsed_data['clean_title'],
        raw_caption,
        source_chat_id,
        source_msg_id,
        target_msg_id,
        file_size,
        duration,
        parsed_data['quality'],
        media_type,
        is_transferred
    ))
    conn.commit()
    item_id = cursor.lastrowid
    conn.close()

    # Also update MongoDB if connected
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            doc = {
                'id': item_id,
                'is_series': parsed_data['is_series'],
                'series_title': parsed_data['series_title'],
                'season_num': parsed_data['season_num'],
                'episode_num': parsed_data['episode_num'],
                'title': parsed_data['clean_title'],
                'clean_title': parsed_data['clean_title'],
                'raw_caption': raw_caption,
                'source_chat_id': source_chat_id,
                'source_msg_id': source_msg_id,
                'target_msg_id': target_msg_id,
                'file_size': file_size,
                'duration': duration,
                'quality': parsed_data['quality'],
                'media_type': media_type,
                'is_transferred': is_transferred
            }
            mdb['media_items'].replace_one(
                {'source_chat_id': source_chat_id, 'source_msg_id': source_msg_id},
                doc,
                upsert=True
            )
        except Exception:
            pass

    return item_id

ARABIC_MAPPINGS = {
    'بريكنج باد': 'breaking bad',
    'بريكينج باد': 'breaking bad',
    'صراع العروش': 'game of thrones',
    'قيم اوف ثرونز': 'game of thrones',
    'جيم اوف ثرونز': 'game of thrones',
    'بيكي بلايندرز': 'peaky blinders',
    'بيكي بلاندرز': 'peaky blinders',
    'باتمان': 'batman',
    'سبايدرمان': 'spider',
    'سبايدر مان': 'spider',
    'سوبرمان': 'superman',
    'سوبر مان': 'superman',
    'تيتانيك': 'titanic',
    'انسبشن': 'inception',
    'إنسيبشن': 'inception',
    'انترستيلر': 'interstellar',
    'إنترستيلار': 'interstellar',
    'بين النجوم': 'interstellar',
    'فريندز': 'friends',
    'فريندس': 'friends',
    'شيرلوك': 'sherlock',
    'شارلوك': 'sherlock',
    'سكويد جيم': 'squid game',
    'لعبة الحبار': 'squid game',
    'لا كاسا دي بابيل': 'la casa de papel',
    'لا كاسا': 'la casa de papel',
    'البروفيسور': 'la casa de papel',
    'لوكي': 'loki',
    'دارك': 'dark',
    'هانيبال': 'hannibal',
    'ديكستر': 'dexter',
    'مستر روبوت': 'mr robot',
    'اوزارك': 'ozark',
    'ذا ويتشر': 'the witcher',
    'ويتشر': 'the witcher',
    'ذا بويز': 'the boys',
    'بويز': 'the boys',
    'ذا اوفيس': 'the office',
    'اوفيس': 'the office',
    'شوجون': 'shogun',
    'فول اوت': 'fallout',
    'ريتشر': 'reacher',
    'ناركوس': 'narcos',
    'سوات': 's.w.a.t',
    'الموتى السائرون': 'the walking dead',
    'فايكنج': 'vikings',
    'فايكنجز': 'vikings',
    'جلاديتور': 'gladiator',
    'المصارع': 'gladiator',
    'سترينجر ثينقز': 'stranger things',
    'سترينجر ثينقس': 'stranger things',
    'اشياء غريبة': 'stranger things',
    'أشياء غريبة': 'stranger things',
    'افاتار': 'avatar',
    'أفاتار': 'avatar',
    'ونزداي': 'wednesday',
    'وينزداي': 'wednesday',
    'وينزدي': 'wednesday',
    'بريزون بريك': 'prison break',
    'فاست اند فيورس': 'fast',
    'ماد ماكس': 'mad max',
    'جون ويك': 'john wick',
    'امريكان كرايم ستوري': 'american crime story',
    'امريكان هورور ستوري': 'american horror story',
    'هاوس اوف دراجون': 'house of the dragon',
    'ال تشابو': 'el chapo',
    'ذا لاست اوف اس': 'the last of us',
    'لاست اوف اس': 'the last of us',
    'افينجرز': 'avengers',
    'المنتقمون': 'avengers',
    'ايرون مان': 'iron man',
    'الرجل الحديدي': 'iron man',
    'كابتن امريكا': 'captain america',
    'ديدبول': 'deadpool',
    'جوكر': 'joker',
    'الجوكر': 'joker',
    'هاري بوتر': 'harry potter',
    'سيد الخواتم': 'lord of the rings',
    'ماتريكس': 'matrix',
    'الماتريكس': 'matrix',
    'ترمينيتور': 'terminator',
    'المبيد': 'terminator'
}

def normalize_arabic(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r'[إأآا]', 'ا', text)
    text = re.sub(r'ة', 'ه', text)
    text = re.sub(r'ى', 'ي', text)
    text = re.sub(r'[\u064B-\u065F\u0670]', '', text)
    return text.strip().lower()

def strip_ar_prefix(w: str) -> str:
    if w.startswith("ال") and len(w) > 3:
        return w[2:]
    return w

def clean_text(text: str) -> str:
    if not text:
        return ""
    t = re.sub(r'[\u2600-\u27bf\u2300-\u23ff\U0001f300-\U0001faff\U00010000-\U0010ffff]', ' ', text)
    t = re.sub(r'[*_~`#\[\]\(\)\|:!?,.\"/\\-]+', ' ', t)
    t = re.sub(r'@\w+', ' ', t)
    t = re.sub(r'^(فيلم|فلم|مسلسل|سلسلة|انمي|أنمي|movie|series)\s+', '', t.strip(), flags=re.I)
    t = re.sub(r'\b(1080p|720p|480p|4k|2160p|hd|fhd|bluray|web-dl|webrip|x264|x265)\b', ' ', t, flags=re.I)
    t = re.sub(r'\b(19\d\d|20\d\d)\b', ' ', t)
    return ' '.join(t.split()).strip().lower()

def normalize_ar_key(text: str) -> str:
    norm = normalize_arabic(clean_text(text))
    words = [strip_ar_prefix(w) for w in norm.split() if len(w) >= 2]
    return ' '.join(words)

CORE_MAPPINGS = {normalize_ar_key(k): v.lower() for k, v in ARABIC_MAPPINGS.items()}

def map_arabic_query(q: str) -> list:
    q_norm = normalize_ar_key(q)
    if not q_norm:
        return []
    mapped = []
    if q_norm in CORE_MAPPINGS:
        mapped.append(CORE_MAPPINGS[q_norm])
    for k, v in CORE_MAPPINGS.items():
        if k in q_norm or q_norm in k:
            if v not in mapped:
                mapped.append(v)
    if not mapped:
        for k, v in CORE_MAPPINGS.items():
            if difflib.SequenceMatcher(None, q_norm, k).ratio() >= 0.78:
                if v not in mapped:
                    mapped.append(v)
                break
    return mapped

def phonetic_skeleton(w: str) -> str:
    w = re.sub(r'(ea|ee|ei|ie|ey|y)', 'i', w)
    w = re.sub(r'oo|ou', 'u', w)
    w = re.sub(r'ph', 'f', w)
    w = re.sub(r'ck', 'k', w)
    return re.sub(r'(.)\1+', r'\1', w)

def word_similarity(w1: str, w2: str) -> float:
    if w1 == w2:
        return 1.0
    l1, l2 = len(w1), len(w2)
    diff = abs(l1 - l2)
    if diff > 3:
        if min(l1, l2) >= 4 and (w1.startswith(w2) or w2.startswith(w1)):
            return min(l1, l2) / max(l1, l2)
        return 0.0

    # Fast character overlap guard
    common = sum(min(w1.count(c), w2.count(c)) for c in set(w1))
    if common < max(l1, l2) - 2:
        return 0.0

    # Phonetic check
    sk1 = phonetic_skeleton(w1)
    sk2 = phonetic_skeleton(w2)
    if sk1 == sk2:
        return 0.92

    # Fast Levenshtein distance
    prev = list(range(l2 + 1))
    for i, c1 in enumerate(w1):
        curr = [i + 1] * (l2 + 1)
        for j, c2 in enumerate(w2):
            cost = 0 if c1 == c2 else 1
            curr[j + 1] = min(curr[j] + 1, prev[j + 1] + 1, prev[j] + cost)
        prev = curr
    dist = prev[l2]
    max_len = max(l1, l2)
    lev_ratio = 1.0 - (dist / max_len)

    seq_ratio = difflib.SequenceMatcher(None, w1, w2).ratio()
    sk_ratio = difflib.SequenceMatcher(None, sk1, sk2).ratio()
    return max(lev_ratio, seq_ratio, sk_ratio * 0.90)

def score_candidate(q_norm: str, q_words: list, item: dict) -> float:
    t_norm = item['norm']
    t_words = item['words']
    t_words_core = item['words_core']

    if not t_norm or not q_norm:
        return 0.0

    # 1. Exact match
    if q_norm == t_norm:
        return 100.0

    # 2. Phrase contains
    if q_norm in t_norm:
        return 92.0 + min(6.0, (len(q_norm) / len(t_norm)) * 6.0)

    # 3. Token match
    matched_count = 0
    sim_scores = []
    has_exact_long_word = False
    for qw in q_words:
        qw_core = strip_ar_prefix(qw)
        best_sim = 0.0
        for tw, tw_core in zip(t_words, t_words_core):
            if qw == tw or qw_core == tw_core:
                best_sim = 1.0
                if len(qw) >= 5:
                    has_exact_long_word = True
                break
            s = word_similarity(qw, tw)
            s_core = word_similarity(qw_core, tw_core)
            m_s = max(s, s_core)
            if m_s > best_sim:
                best_sim = m_s

        threshold = 0.60 if has_exact_long_word else 0.70
        if best_sim >= threshold:
            matched_count += 1
            sim_scores.append(best_sim)

    if matched_count == len(q_words):
        avg_sim = sum(sim_scores) / len(sim_scores)
        return 78.0 + (avg_sim * 16.0)

    # 4. Long keyword match
    if has_exact_long_word and len(q_words) >= 2 and matched_count >= 1:
        avg_sim = sum(sim_scores) / len(sim_scores)
        return 72.0 + (avg_sim * 12.0)

    # 5. Multi-word partial query match (3+ words)
    if len(q_words) >= 3 and matched_count >= len(q_words) - 1:
        avg_sim = sum(sim_scores) / len(sim_scores)
        return 68.0 + (avg_sim * 12.0)

    # 6. Global single word fallback
    if len(q_words) == 1 and len(q_norm) >= 4:
        sim = difflib.SequenceMatcher(None, q_norm, t_norm).ratio()
        if sim >= 0.72:
            return sim * 85.0

    return 0.0

def extract_movie_part(title: str) -> int:
    t = (title or "").lower()
    m_ar = re.search(r'الجزء\s*(الاول|الأول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|\d+)', t)
    if m_ar:
        ar_map = {
            'الاول': 1, 'الأول': 1, 'الثاني': 2, 'الثالث': 3, 'الرابع': 4, 'الخامس': 5,
            'السادس': 6, 'السابع': 7, 'الثامن': 8, 'التاسع': 9, 'العاشر': 10
        }
        val = m_ar.group(1)
        return ar_map.get(val, int(val) if val.isdigit() else 1)

    m_en = re.search(r'\b(?:part|chapter|vol|volume)\.?\s*([0-9]+|[ivx]+)\b', t, re.I)
    if m_en:
        val = m_en.group(1).lower()
        roman = {'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9, 'x': 10}
        return roman.get(val, int(val) if val.isdigit() else 1)

    m_digit = re.search(r'\b([2-9])\b(?!\s*(?:p|k|fps|bit|min|hr|gb|mb))', t)
    if m_digit:
        return int(m_digit.group(1))

    return 1

def deduplicate_movie_candidates(movies):
    def preference_key(m):
        t = m['clean_title']
        has_year = 1 if re.search(r'\b(19\d\d|20\d\d)\b', t) else 0
        return (has_year, m.get('file_size', 0))

    sorted_candidates = sorted(movies, key=preference_key, reverse=True)
    unique_movies = []
    seen = set()

    for m in sorted_candidates:
        title = m['clean_title']
        size_bytes = m.get('file_size', 0)
        size_mb = round(size_bytes / (1024 * 1024))

        base = clean_text(re.sub(r'\b(19\d\d|20\d\d)\b', '', title))
        base = re.sub(r'\b(chapter|part|vol|volume|الجزء)\s*[0-9ivx]+\b', '', base, flags=re.I).strip()
        base = re.sub(r'\b[2-9]\b', '', base).strip()

        part = extract_movie_part(title)
        size_bucket = round(size_mb / 40.0) * 40 if size_mb > 0 else 0

        sig = (base, part, size_bucket)
        if sig in seen:
            continue

        seen.add(sig)
        unique_movies.append(m)

    return unique_movies

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# IN-MEMORY CATALOG CACHE (LIGHTWEIGHT & HIGH-SPEED SEARCH)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
_CATALOG_CACHE = {
    'series': [],
    'movies': [],
    'last_refresh': 0.0
}
_CATALOG_LOCK = threading.Lock()

def refresh_catalog_cache(force: bool = False):
    now = time.time()
    if not force and (now - _CATALOG_CACHE['last_refresh']) < 300.0 and _CATALOG_CACHE['movies']:
        return

    with _CATALOG_LOCK:
        # Double-check inside lock
        if not force and (now - _CATALOG_CACHE['last_refresh']) < 300.0 and _CATALOG_CACHE['movies']:
            return

        loaded_series = []
        loaded_movies = []

        mdb = get_mongo_db()
        if mdb is not None:
            col = mdb['media_items']
            # Load published series summary
            pipeline = [
                {'$match': {'is_series': 1, '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]}},
                {'$group': {
                    '_id': '$series_title',
                    'seasons_count': {'$addToSet': '$season_num'},
                    'episodes_count': {'$sum': 1},
                    'first_id': {'$min': '$id'}
                }}
            ]
            for doc in col.aggregate(pipeline):
                st = doc['_id']
                if st:
                    loaded_series.append({
                        'is_series': 1,
                        'series_title': st,
                        'seasons_count': len(doc.get('seasons_count', [])),
                        'episodes_count': doc.get('episodes_count', 0),
                        'first_id': doc.get('first_id', 0)
                    })

            # Load transferred published movies
            m_docs = list(col.find(
                {'is_series': 0, 'target_msg_id': {'$gt': 0}, '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]},
                {'id': 1, 'clean_title': 1, 'quality': 1, 'file_size': 1, 'duration': 1, 'target_msg_id': 1}
            ))
            for m in m_docs:
                loaded_movies.append(m)
        else:
            conn = get_connection()
            c = conn.cursor()
            c.execute('''
                SELECT is_series, series_title, COUNT(DISTINCT season_num) as seasons_count, COUNT(*) as episodes_count, MIN(id) as first_id
                FROM media_items
                WHERE is_series = 1 AND (status IS NULL OR status = 'published')
                GROUP BY series_title
            ''')
            loaded_series = [dict(r) for r in c.fetchall()]

            c.execute('''
                SELECT id, clean_title, quality, file_size, duration, target_msg_id
                FROM media_items
                WHERE is_series = 0 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
            ''')
            loaded_movies = [dict(r) for r in c.fetchall()]
            conn.close()

        # Precompute search metadata on all items for microsecond speed
        for s in loaded_series:
            s_norm = normalize_arabic(clean_text(s['series_title']))
            s['norm'] = s_norm
            s['words'] = [w for w in s_norm.split() if len(w) >= 2]
            s['words_core'] = [strip_ar_prefix(w) for w in s['words']]

        for m in loaded_movies:
            m_norm = normalize_arabic(clean_text(m['clean_title']))
            m['norm'] = m_norm
            m['words'] = [w for w in m_norm.split() if len(w) >= 2]
            m['words_core'] = [strip_ar_prefix(w) for w in m['words']]

        _CATALOG_CACHE['series'] = loaded_series
        _CATALOG_CACHE['movies'] = loaded_movies
        _CATALOG_CACHE['last_refresh'] = time.time()

def get_search_prefixes(q_words: list) -> list:
    prefixes = set()
    for w in q_words:
        if len(w) >= 2:
            prefixes.add(w[:2])
        if len(w) >= 3:
            prefixes.add(w[:3])
            prefixes.add(w[-3:])
        if len(w) >= 4:
            prefixes.add(w[1:4])
    return list(prefixes)

def search_media(query: str, limit: int = 15):
    # Ensure cache is hot
    refresh_catalog_cache()

    # Expand query with Arabic canonical mappings
    terms = [query]
    mapped = map_arabic_query(query)
    for m in mapped:
        if m not in terms:
            terms.append(m)

    scored_series = {}
    scored_movies = {}

    series_catalog = _CATALOG_CACHE['series']
    movies_catalog = _CATALOG_CACHE['movies']

    for term in terms:
        q_clean = clean_text(term)
        q_norm = normalize_arabic(q_clean)
        q_words = [w for w in q_norm.split() if len(w) >= 2]
        if not q_words:
            continue

        prefixes = get_search_prefixes(q_words)

        # 1. Series Candidates
        s_cands = [s for s in series_catalog if any(p in s['norm'] for p in prefixes)]
        for s in s_cands:
            sc = score_candidate(q_norm, q_words, s)
            if sc >= 60.0:
                cur = scored_series.get(s['series_title'])
                if not cur or sc > cur['score']:
                    item_copy = dict(s)
                    item_copy['score'] = sc
                    scored_series[s['series_title']] = item_copy

        # 2. Movie Candidates
        m_cands = [m for m in movies_catalog if any(p in m['norm'] for p in prefixes)]
        for m in m_cands:
            sc = score_candidate(q_norm, q_words, m)
            if sc >= 60.0:
                cur = scored_movies.get(m['id'])
                if not cur or sc > cur['score']:
                    item_copy = dict(m)
                    item_copy['score'] = sc
                    scored_movies[m['id']] = item_copy

    series_list = sorted(scored_series.values(), key=lambda x: x['score'], reverse=True)

    # Intelligent deduplication of duplicate movie uploads
    deduped_movies = deduplicate_movie_candidates(list(scored_movies.values()))

    # Sort franchise movies by tight score tier (3-pt buckets), sequential part, and size
    deduped_movies.sort(key=lambda x: (
        round(x['score'] / 3.0),
        -extract_movie_part(x['clean_title']),
        x.get('file_size', 0)
    ), reverse=True)

    return {"series": series_list[:limit], "movies": deduped_movies[:limit]}

def get_media_item_by_id(item_id: int):
    mdb = get_mongo_db()
    if mdb is not None:
        doc = mdb['media_items'].find_one({'id': int(item_id)})
        return doc

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM media_items WHERE id = ?", (item_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_series_seasons(series_title: str):
    mdb = get_mongo_db()
    if mdb is not None:
        return sorted(mdb['media_items'].distinct('season_num', {'is_series': 1, 'series_title': series_title}))

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT DISTINCT season_num FROM media_items
    WHERE is_series = 1 AND series_title = ?
    ORDER BY season_num ASC
    """, (series_title,))
    seasons = [r['season_num'] for r in cursor.fetchall()]
    conn.close()
    return seasons

def get_season_episodes(series_title: str, season_num: int):
    mdb = get_mongo_db()
    if mdb is not None:
        docs = list(mdb['media_items'].find(
            {'is_series': 1, 'series_title': series_title, 'season_num': season_num}
        ).sort('episode_num', 1))
        return docs

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT MIN(id) as id, episode_num, quality, MAX(file_size) as file_size, duration, target_msg_id, is_transferred
    FROM media_items
    WHERE is_series = 1 AND series_title = ? AND season_num = ?
    GROUP BY episode_num
    ORDER BY episode_num ASC
    """, (series_title, season_num))
    episodes = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return episodes

def mark_transferred(source_chat_id: int, source_msg_id: int, target_msg_id: int, file_id: str = None):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE media_items 
    SET is_transferred = 1, target_msg_id = ?, file_id = ?
    WHERE source_chat_id = ? AND source_msg_id = ?
    """, (target_msg_id, file_id, source_chat_id, source_msg_id))
    conn.commit()
    conn.close()

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            mdb['media_items'].update_one(
                {'source_chat_id': source_chat_id, 'source_msg_id': source_msg_id},
                {'$set': {'is_transferred': 1, 'target_msg_id': target_msg_id, 'file_id': file_id}}
            )
        except Exception:
            pass

def get_next_episode(series_title: str, season_num: int, current_ep: int):
    mdb = get_mongo_db()
    if mdb is not None:
        doc = mdb['media_items'].find_one(
            {'is_series': 1, 'series_title': series_title, 'season_num': season_num, 'episode_num': {'$gt': current_ep}},
            sort=[('episode_num', 1)]
        )
        return doc

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, episode_num, quality, file_size
    FROM media_items
    WHERE is_series = 1 AND series_title = ? AND season_num = ? AND episode_num > ?
    ORDER BY episode_num ASC LIMIT 1
    """, (series_title, season_num, current_ep))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_stats():
    mdb = get_mongo_db()
    if mdb is not None:
        col = mdb['media_items']
        return {
            "total": col.count_documents({}), 
            "total_series": len(col.distinct('series_title', {'is_series': 1})), 
            "total_movies": col.count_documents({'is_series': 0}), 
            "transferred": col.count_documents({'is_transferred': 1})
        }

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM media_items")
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(DISTINCT series_title) FROM media_items WHERE is_series = 1")
    total_series = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM media_items WHERE is_series = 0")
    total_movies = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM media_items WHERE is_transferred = 1")
    transferred = cursor.fetchone()[0]
    conn.close()
    return {
        "total": total, 
        "total_series": total_series, 
        "total_movies": total_movies, 
        "transferred": transferred
    }

def update_media_metadata(item_id: int, meta: dict):
    """
    Updates rich metadata (poster, backdrop, arabic title, description, year, rating, genres)
    in both MongoDB and SQLite.
    """
    # 1. Update MongoDB Atlas
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            update_fields = {}
            for k in ['poster_url', 'backdrop_url', 'arabic_title', 'description', 
                      'release_year', 'rating', 'genres', 'vote_count', 'tmdb_id']:
                if k in meta and meta[k] is not None:
                    update_fields[k] = meta[k]
            if update_fields:
                mdb['media_items'].update_one({'id': item_id}, {'$set': update_fields})
        except Exception as e:
            print(f"MongoDB update_media_metadata notice: {e}")

    # 2. Update SQLite if available
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
        UPDATE media_items SET
            poster_url = COALESCE(?, poster_url),
            backdrop_url = COALESCE(?, backdrop_url),
            arabic_title = COALESCE(?, arabic_title),
            description = COALESCE(?, description),
            release_year = COALESCE(?, release_year),
            rating = COALESCE(?, rating),
            genres = COALESCE(?, genres),
            vote_count = COALESCE(?, vote_count),
            tmdb_id = COALESCE(?, tmdb_id)
        WHERE id = ?
        """, (
            meta.get('poster_url'),
            meta.get('backdrop_url'),
            meta.get('arabic_title'),
            meta.get('description'),
            meta.get('release_year'),
            meta.get('rating'),
            meta.get('genres'),
            meta.get('vote_count'),
            meta.get('tmdb_id'),
            item_id
        ))
        conn.commit()
        conn.close()
    except Exception:
        pass

MOVIES_CHANNEL = -1004477353424
SERIES_CHANNEL = -1004453601662
CARTOON_MOVIES_CHANNEL = -1003901894816
CARTOON_SERIES_CHANNEL = -1004402755149
TURKISH_CHANNEL = -1004406749578
KOREAN_CHANNEL = -1004440175699

def get_channel_for_item(item: dict) -> int:
    if not item:
        return MOVIES_CHANNEL
    cid = item.get('channel_id')
    if cid:
        return cid
    raw = item.get('raw_caption', '') or ''
    genres = str(item.get('genres', '') or '')
    title = item.get('clean_title', '') or ''
    is_series = item.get('is_series', 0)
    is_cartoon = item.get('is_cartoon', 0)
    if is_cartoon or 'كرتون' in raw or 'أنمي' in raw or 'انمي' in raw or 'رسوم متحركة' in genres or 'كرتون' in title:
        return CARTOON_SERIES_CHANNEL if is_series else CARTOON_MOVIES_CHANNEL
    if 'تركي' in raw or 'تركية' in raw or 'تركي' in title:
        return TURKISH_CHANNEL
    return SERIES_CHANNEL if is_series else MOVIES_CHANNEL

def format_movie_for_api(row: dict) -> dict:
    if not row:
        return {}
    genres_raw = row.get('genres') or ''
    genres_list = [g.strip() for g in genres_raw.split(',') if g.strip()] if isinstance(genres_raw, str) else (genres_raw or [])
    
    # Human readable size in MB/GB
    f_size = row.get('file_size') or 0
    if f_size > 1024 * 1024 * 1024:
        size_str = f"{f_size / (1024 * 1024 * 1024):.1f} GB"
    elif f_size > 0:
        size_str = f"{f_size / (1024 * 1024):.0f} MB"
    else:
        size_str = "HD"

    # Human readable duration
    dur_sec = row.get('duration') or 0
    if dur_sec > 0:
        hrs = int(dur_sec // 3600)
        mins = int((dur_sec % 3600) // 60)
        dur_str = f"{hrs}h {mins}m" if hrs > 0 else f"{mins}m"
    else:
        dur_str = None

    # Cast handling
    cast_data = row.get('cast')
    if isinstance(cast_data, str) and (cast_data.startswith('[') or cast_data.startswith('{')):
        try:
            import json
            cast_data = json.loads(cast_data)
        except Exception:
            pass
    elif not cast_data and row.get('cast_json'):
        try:
            import json
            cast_data = json.loads(row.get('cast_json'))
        except Exception:
            pass
    if not isinstance(cast_data, list):
        cast_data = []

    cast_list = []
    for c in cast_data:
        if isinstance(c, dict):
            p_url = c.get('profile_url') or c.get('avatar') or ""
            cast_list.append({
                "name": c.get('name') or c.get('actor_name') or "",
                "character": c.get('character') or c.get('role') or "",
                "profile_url": p_url,
                "avatar": p_url
            })
        elif isinstance(c, str):
            cast_list.append({
                "name": c,
                "character": "شخصية رئيسية",
                "profile_url": "",
                "avatar": ""
            })

    # Channel resolution
    channel_id = row.get('channel_id') or get_channel_for_item(row)
    full_synopsis = row.get('description') or row.get('full_synopsis') or ""

    return {
        "id": row.get('id'),
        "title": row.get('clean_title') or row.get('title') or "بدون عنوان",
        "arabic_title": row.get('arabic_title') or "",
        "poster_url": row.get('poster_url') or "",
        "backdrop_url": row.get('backdrop_url') or "",
        "description": full_synopsis,
        "full_synopsis": full_synopsis,
        "english_description": row.get('english_description') or "",
        "release_year": row.get('release_year'),
        "rating": round(float(row['rating']), 1) if row.get('rating') else None,
        "genres": genres_list,
        "director": row.get('director') or "",
        "cast": cast_list,
        "quality": row.get('quality') or "1080p",
        "file_size": f_size,
        "size_str": size_str,
        "duration": dur_sec,
        "duration_str": dur_str,
        "is_series": row.get('is_series', 0),
        "is_cartoon": row.get('is_cartoon', 0),
        "series_title": row.get('series_title'),
        "season_num": row.get('season_num', 1),
        "episode_num": row.get('episode_num', 0),
        "is_transferred": row.get('is_transferred', 0),
        "target_msg_id": row.get('target_msg_id'),
        "channel_id": channel_id,
        "status": row.get('status') or "published",
        "age_rating": row.get('age_rating') or "",
        "language": row.get('language') or ""
    }

def get_miniapp_movies(page: int = 1, limit: int = 24, query: str = None, 
                       genre: str = None, sort: str = 'featured', 
                       content_type: str = 'all', is_series: int = None,
                       year: int = None, language: str = None,
                       include_unpublished: bool = False) -> dict:
    """
    High-performance paginated API for the Telegram Mini App.
    Seamlessly works with MongoDB Atlas (primary on Render) and SQLite (local).
    Supports content_type: 'all', 'movies', 'series', 'cartoons'.
    """
    if content_type == 'series' or is_series == 1:
        return get_miniapp_series(page=page, limit=limit, query=query, genre=genre, year=year, sort=sort)

    offset = max(0, (page - 1) * limit)
    mdb = get_mongo_db()

    if mdb is not None:
        try:
            col = mdb['media_items']
            and_clauses = []
            if not include_unpublished:
                and_clauses.append({'$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]})

            if content_type == 'cartoons':
                and_clauses.append({'$or': [
                    {'is_cartoon': 1},
                    {'genres': {'$regex': 'رسوم متحركة|أنمي|كرتون', '$options': 'i'}}
                ]})
            elif content_type == 'movies' or is_series == 0:
                and_clauses.append({'is_series': 0})

            if query and query.strip():
                escaped_q = re.escape(query.strip())
                and_clauses.append({'$or': [
                    {'clean_title': {'$regex': escaped_q, '$options': 'i'}},
                    {'arabic_title': {'$regex': escaped_q, '$options': 'i'}},
                    {'title': {'$regex': escaped_q, '$options': 'i'}},
                    {'series_title': {'$regex': escaped_q, '$options': 'i'}},
                    {'director': {'$regex': escaped_q, '$options': 'i'}},
                    {'cast.name': {'$regex': escaped_q, '$options': 'i'}}
                ]})
            
            if genre and genre.strip() and genre.strip() != 'الكل':
                escaped_g = re.escape(genre.strip())
                and_clauses.append({'genres': {'$regex': escaped_g, '$options': 'i'}})

            if year:
                and_clauses.append({'release_year': int(year)})

            if language and language.strip() and language.strip() != 'الكل':
                and_clauses.append({'language': {'$regex': re.escape(language.strip()), '$options': 'i'}})

            mongo_filter = {'$and': and_clauses} if and_clauses else {}
            total = col.count_documents(mongo_filter)

            if sort == 'rating':
                sort_spec = [('rating', -1), ('id', -1)]
            elif sort == 'year':
                sort_spec = [('release_year', -1), ('id', -1)]
            elif sort == 'newest':
                sort_spec = [('id', -1)]
            else:  # 'featured' - balances quality, transfer status and variety
                sort_spec = [('is_transferred', -1), ('rating', -1), ('id', -1)]

            docs = list(col.find(mongo_filter).sort(sort_spec).skip(offset).limit(limit))
            items = [format_movie_for_api(d) for d in docs]
            total_pages = max(1, (total + limit - 1) // limit) if total > 0 else 1

            return {
                "items": items,
                "movies": items,
                "total": total,
                "page": page,
                "limit": limit,
                "total_pages": total_pages,
                "has_more": page < total_pages
            }
        except Exception as e:
            print(f"MongoDB get_miniapp_movies error, falling back to SQLite: {e}")

    # Fallback to SQLite
    conditions = []
    params = []
    if not include_unpublished:
        conditions.append("status = 'published'")
    if content_type == 'cartoons':
        conditions.append("(is_cartoon = 1 OR genres LIKE '%رسوم متحركة%' OR genres LIKE '%أنمي%' OR clean_title LIKE '%كرتون%')")
    elif content_type == 'movies' or is_series == 0:
        conditions.append("is_series = 0")
    elif content_type == 'series' or is_series == 1:
        conditions.append("is_series = 1")

    if query and query.strip():
        q = f"%{query.strip()}%"
        conditions.append("(clean_title LIKE ? OR arabic_title LIKE ? OR title LIKE ? OR director LIKE ?)")
        params.extend([q, q, q, q])

    if genre and genre.strip() and genre.strip() != 'الكل':
        conditions.append("genres LIKE ?")
        params.append(f"%{genre.strip()}%")

    if year:
        conditions.append("release_year = ?")
        params.append(int(year))

    if language and language.strip() and language.strip() != 'الكل':
        conditions.append("language LIKE ?")
        params.append(f"%{language.strip()}%")

    where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""

    if sort == 'rating':
        order_clause = "ORDER BY rating DESC, id DESC"
    elif sort == 'year':
        order_clause = "ORDER BY release_year DESC, id DESC"
    elif sort == 'newest':
        order_clause = "ORDER BY id DESC"
    else:  # 'featured'
        order_clause = "ORDER BY is_transferred DESC, rating DESC, id DESC"

    try:
        conn = get_connection()
        cursor = conn.cursor()

        count_sql = f"SELECT COUNT(*) FROM media_items {where_clause}"
        cursor.execute(count_sql, params)
        total = cursor.fetchone()[0]

        select_sql = f"""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, season_num, episode_num, is_transferred, target_msg_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items {where_clause} {order_clause} LIMIT ? OFFSET ?
        """
        query_params = params + [limit, offset]
        cursor.execute(select_sql, query_params)
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()

        items = [format_movie_for_api(r) for r in rows]
        total_pages = max(1, (total + limit - 1) // limit) if total > 0 else 1

        return {
            "items": items,
            "movies": items,
            "total": total,
            "page": page,
            "limit": limit,
            "total_pages": total_pages,
            "has_more": page < total_pages
        }
    except Exception:
        return {
            "items": [],
            "movies": [],
            "total": 0,
            "page": page,
            "limit": limit,
            "total_pages": 1,
            "has_more": False,
        }

def get_miniapp_series(page: int = 1, limit: int = 24, query: str = None,
                       genre: str = None, year: int = None, sort: str = 'featured') -> dict:
    """
    Returns high-speed paginated list of series with season/episode counts.
    Eliminates N+1 queries via single batch metadata lookup and avoids fabricated fields.
    """
    refresh_catalog_cache()
    series_list = _CATALOG_CACHE.get('series', [])

    if query and query.strip():
        q_norm = normalize_arabic(clean_text(query.strip()))
        q_low = query.strip().lower()
        filtered = [s for s in series_list if q_norm in s.get('norm', '') or q_low in (s.get('series_title') or '').lower()]
    else:
        filtered = list(series_list)

    if sort == 'newest':
        filtered.sort(key=lambda x: x.get('first_id', 0), reverse=True)

    # Batch-fetch representative metadata for current page (+ extra window if filtering by genre/year)
    total = len(filtered)
    offset = max(0, (page - 1) * limit)
    page_items = filtered[offset:offset + limit]
    titles = [s.get('series_title') for s in page_items if s.get('series_title')]

    rep_docs = {}
    mdb = get_mongo_db()
    if mdb is not None and titles:
        try:
            docs = list(mdb['media_items'].find(
                {'is_series': 1, 'series_title': {'$in': titles}},
                {'id': 1, 'series_title': 1, 'poster_url': 1, 'backdrop_url': 1,
                 'rating': 1, 'description': 1, 'english_description': 1,
                 'director': 1, 'cast': 1, 'cast_json': 1, 'release_year': 1,
                 'is_cartoon': 1, 'channel_id': 1, 'genres': 1, 'status': 1,
                 'age_rating': 1, 'language': 1}
            ).sort([('poster_url', -1), ('id', 1)]))
            for d in docs:
                st_key = d.get('series_title')
                if st_key and st_key not in rep_docs:
                    rep_docs[st_key] = d
                elif st_key and not rep_docs[st_key].get('poster_url') and d.get('poster_url'):
                    rep_docs[st_key] = d
        except Exception:
            pass
    elif titles:
        try:
            conn = get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in titles)
            cursor.execute(f"""
                SELECT id, series_title, poster_url, backdrop_url, rating, description,
                       english_description, director, cast_json, release_year,
                       is_cartoon, channel_id, genres, status, age_rating, language
                FROM media_items
                WHERE is_series = 1 AND series_title IN ({placeholders})
                  AND (status IS NULL OR status = 'published')
                ORDER BY (CASE WHEN poster_url IS NOT NULL AND poster_url != '' THEN 0 ELSE 1 END), id ASC
            """, titles)
            for row in cursor.fetchall():
                d = dict(row)
                st_key = d.get('series_title')
                if st_key and st_key not in rep_docs:
                    rep_docs[st_key] = d
            conn.close()
        except Exception:
            pass

    items = []
    for s in page_items:
        st = s.get('series_title')
        first_doc = rep_docs.get(st, {})
        first_id = first_doc.get('id') or s.get('first_id', 0)
        g_raw = first_doc.get('genres') or ''
        genres = [g.strip() for g in g_raw.split(',') if g.strip()] if isinstance(g_raw, str) else (g_raw or [])
        cast_raw = first_doc.get('cast') or []
        if not cast_raw and first_doc.get('cast_json'):
            try:
                import json
                cast_raw = json.loads(first_doc['cast_json'])
            except Exception:
                cast_raw = []

        desc = first_doc.get('description') or ""
        rating = round(float(first_doc['rating']), 1) if first_doc.get('rating') else None
        release_yr = first_doc.get('release_year') or None

        items.append({
            "id": first_id,
            "title": st,
            "clean_title": st,
            "arabic_title": first_doc.get('arabic_title') or "",
            "series_title": st,
            "poster_url": first_doc.get('poster_url') or "",
            "backdrop_url": first_doc.get('backdrop_url') or "",
            "description": desc,
            "full_synopsis": desc,
            "english_description": first_doc.get('english_description') or "",
            "director": first_doc.get('director') or "",
            "cast": cast_raw if isinstance(cast_raw, list) else [],
            "rating": rating,
            "release_year": release_yr,
            "genres": genres,
            "is_series": 1,
            "is_cartoon": first_doc.get('is_cartoon', 0),
            "channel_id": first_doc.get('channel_id') or get_channel_for_item(first_doc),
            "seasons_count": s.get('seasons_count', 1),
            "episodes_count": s.get('episodes_count', 1),
            "quality": "HD",
            "file_size": 0,
            "size_str": f"{s.get('seasons_count', 1)} مواسم",
            "duration": 0,
            "duration_str": f"{s.get('episodes_count', 1)} حلقة",
            "is_transferred": 1,
            "status": first_doc.get('status') or "published",
            "age_rating": first_doc.get('age_rating') or "",
            "language": first_doc.get('language') or "",
        })

    total_pages = max(1, (total + limit - 1) // limit) if total > 0 else 1
    return {
        "items": items,
        "series": items,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "has_more": page < total_pages
    }

def get_series_episodes(series_title_or_id):
    """
    Returns all episodes of a series grouped by season, with stream links.
    """
    mdb = get_mongo_db()
    st = None
    if isinstance(series_title_or_id, int) or (isinstance(series_title_or_id, str) and series_title_or_id.isdigit()):
        item = get_movie_by_id(int(series_title_or_id))
        if item:
            st = item.get('series_title') or item.get('title')
    else:
        st = series_title_or_id

    if not st:
        return []

    episodes = []
    if mdb is not None:
        try:
            col = mdb['media_items']
            docs = list(col.find(
                {'is_series': 1, 'series_title': st},
                {'id': 1, 'series_title': 1, 'season_num': 1, 'episode_num': 1, 'clean_title': 1, 
                 'quality': 1, 'file_size': 1, 'duration': 1, 'target_msg_id': 1}
            ).sort([('season_num', 1), ('episode_num', 1)]))
            for d in docs:
                episodes.append({
                    "id": d.get('id'),
                    "series_title": d.get('series_title'),
                    "season_num": d.get('season_num', 1),
                    "episode_num": d.get('episode_num', 1),
                    "title": d.get('clean_title') or f"الموسم {d.get('season_num', 1)} - الحلقة {d.get('episode_num', 1)}",
                    "quality": d.get('quality') or "1080p",
                    "file_size": d.get('file_size', 0),
                    "duration": d.get('duration', 0),
                    "stream_url": f"/api/stream/{d.get('id')}"
                })
            return episodes
        except Exception as e:
            print(f"MongoDB get_series_episodes error: {e}")

    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
        SELECT id, series_title, season_num, episode_num, clean_title, quality, file_size, duration, target_msg_id
        FROM media_items
        WHERE is_series = 1 AND series_title = ?
        ORDER BY season_num ASC, episode_num ASC
        """, (st,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        for r in rows:
            episodes.append({
                "id": r.get('id'),
                "series_title": r.get('series_title'),
                "season_num": r.get('season_num', 1),
                "episode_num": r.get('episode_num', 1),
                "title": r.get('clean_title') or f"الموسم {r.get('season_num', 1)} - الحلقة {r.get('episode_num', 1)}",
                "quality": r.get('quality') or "1080p",
                "file_size": r.get('file_size', 0),
                "duration": r.get('duration', 0),
                "stream_url": f"/api/stream/{r.get('id')}"
            })
    except Exception:
        pass

    return episodes

def get_movie_by_id(item_id: int):
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb['media_items'].find_one({'id': item_id})
            if doc:
                return format_movie_for_api(doc)
        except Exception:
            pass

    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, season_num, episode_num, is_transferred, target_msg_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items WHERE id = ?
        """, (item_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return format_movie_for_api(dict(row))
    except Exception:
        pass
    return None

def get_featured_movies(limit: int = 6) -> list:
    """
    Fetches the highest rated movies with poster & backdrop for the top carousel.
    """
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            docs = list(col.find({
                'is_series': 0, 
                'poster_url': {'$nin': [None, '']}
            }).sort([('backdrop_url', -1), ('rating', -1), ('id', -1)]).limit(limit))
            
            if len(docs) < limit:
                needed = limit - len(docs)
                existing_ids = [d.get('id') for d in docs]
                extra = list(col.find({
                    'is_series': 0,
                    'id': {'$nin': existing_ids}
                }).sort([('id', -1)]).limit(needed))
                docs.extend(extra)
            
            return [format_movie_for_api(d) for d in docs]
        except Exception as e:
            print(f"MongoDB get_featured_movies error: {e}")

    # SQLite fallback
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, is_transferred, target_msg_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items 
        WHERE is_series = 0 AND status = 'published'
          AND poster_url IS NOT NULL AND poster_url != ''
        ORDER BY rating DESC, id DESC
        LIMIT ?
        """, (limit,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()

        if len(rows) < limit:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
            SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
                   description, release_year, rating, genres, quality, file_size, duration,
                   is_series, series_title, is_transferred, target_msg_id,
                   director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
            FROM media_items 
            WHERE is_series = 0 AND (status IS NULL OR status = 'published')
            ORDER BY id DESC LIMIT ?
            """, (limit,))
            rows = [dict(r) for r in cursor.fetchall()]
            conn.close()

        return [format_movie_for_api(r) for r in rows]
    except Exception:
        return []

def get_genres_summary() -> list:
    """
    Returns prominent movie genres with counts.
    """
    standard_genres = [
        "أكشن", "مغامرة", "دراما", "كوميديا", "خيال علمي",
        "رعب", "إثارة", "جريمة", "رسوم متحركة", "فانتازيا",
        "غموض", "رومانسي", "وثائقي", "عائلي", "حرب"
    ]
    results = []

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            for g in standard_genres:
                count = col.count_documents({'is_series': 0, 'genres': {'$regex': g}})
                if count > 0:
                    results.append({"genre": g, "count": count})
            results.sort(key=lambda x: x['count'], reverse=True)
            return results
        except Exception as e:
            print(f"MongoDB get_genres_summary error: {e}")

    try:
        conn = get_connection()
        cursor = conn.cursor()
        for g in standard_genres:
            cursor.execute("SELECT COUNT(*) FROM media_items WHERE is_series = 0 AND genres LIKE ?", (f"%{g}%",))
            count = cursor.fetchone()[0]
            if count > 0:
                results.append({"genre": g, "count": count})
        conn.close()
        results.sort(key=lambda x: x['count'], reverse=True)
        return results
    except Exception:
        return [{"genre": g, "count": 0} for g in standard_genres[:6]]

def get_similar_media(item_id: int, limit: int = 8) -> list:
    """Returns similar published media items matching primary genres and type."""
    base = get_movie_by_id(item_id)
    if not base:
        return []
    genres = base.get('genres') or []
    is_series = base.get('is_series', 0)
    first_genre = genres[0] if genres else None

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            q = {
                'id': {'$ne': int(item_id)},
                'is_series': is_series,
                '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}],
            }
            if first_genre:
                q['genres'] = {'$regex': re.escape(first_genre), '$options': 'i'}
            docs = list(mdb['media_items'].find(q).sort([('rating', -1), ('id', -1)]).limit(limit))
            return [format_movie_for_api(d) for d in docs]
        except Exception:
            pass

    try:
        conn = get_connection()
        cursor = conn.cursor()
        if first_genre:
            cursor.execute("""
                SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url,
                       description, release_year, rating, genres, quality, file_size, duration,
                       is_series, series_title, is_transferred, target_msg_id,
                       director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
                FROM media_items
                WHERE id != ? AND is_series = ? AND genres LIKE ?
                  AND (status IS NULL OR status = 'published')
                ORDER BY (CASE WHEN rating IS NOT NULL THEN rating ELSE 0 END) DESC, id DESC
                LIMIT ?
            """, (int(item_id), is_series, f"%{first_genre}%", limit))
        else:
            cursor.execute("""
                SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url,
                       description, release_year, rating, genres, quality, file_size, duration,
                       is_series, series_title, is_transferred, target_msg_id,
                       director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
                FROM media_items
                WHERE id != ? AND is_series = ? AND (status IS NULL OR status = 'published')
                ORDER BY id DESC LIMIT ?
            """, (int(item_id), is_series, limit))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return [format_movie_for_api(r) for r in rows]
    except Exception:
        return []

def get_available_years(limit: int = 25) -> list:
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            yrs = mdb['media_items'].distinct('release_year', {'release_year': {'$gt': 1950}})
            return sorted([int(y) for y in yrs if y], reverse=True)[:limit]
        except Exception:
            pass
    try:
        conn = get_connection()
        c = conn.cursor()
        c.execute("SELECT DISTINCT release_year FROM media_items WHERE release_year IS NOT NULL AND release_year > 1950 ORDER BY release_year DESC LIMIT ?", (limit,))
        yrs = [int(r[0]) for r in c.fetchall() if r[0]]
        conn.close()
        return yrs
    except Exception:
        return []

if __name__ == "__main__":
    init_db()
    print("Database schema initialized!")
    print(get_stats())
