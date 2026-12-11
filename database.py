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
            media_col.create_index([('tmdb_id', 1)])
            media_col.create_index([('status', 1), ('is_series', 1), ('is_transferred', -1), ('rating', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('is_series', 1), ('rating', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('is_series', 1), ('release_year', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('is_series', 1), ('id', -1)])
            media_col.create_index([('status', 1), ('is_transferred', -1), ('rating', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('rating', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('release_year', -1), ('id', -1)])
            media_col.create_index([('status', 1), ('id', -1)])
            media_col.create_index([('status', 1), ('is_cartoon', 1), ('rating', -1), ('id', -1)])
            media_col.create_index([('is_transferred', 1), ('target_msg_id', 1), ('is_series', 1), ('status', 1), ('id', -1)])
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
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_is_series_title ON media_items(is_series, series_title);")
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

_DISPLAY_EMOJI_RE = re.compile(
    r'[\u2600-\u27bf\u2300-\u23ff\U0001f1e0-\U0001faff\U00010000-\U0010ffff]+'
)
_DISPLAY_VIDEO_EXT_RE = re.compile(r'\.(?:mp4|mkv|avi|mov|wmv|flv|webm)\b', re.I)
_DISPLAY_QUALITY_RE = re.compile(
    r'\b(?:1080p|720p|480p|360p|240p|4k|2160p|bluray|blu-ray|web-dl|webdl|webrip|hdrip|brrip|dvdrip|x264|x265|hevc|aac|h264|h265)\b',
    re.I,
)
_DISPLAY_SPAM_TAG_RE = re.compile(
    r'\[[^\]]*(?:@|UCVERSE|DAMIEN|Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|\*+)[^\]]*\]'
    r'|\([^\)]*(?:Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM)[^\)]*\)'
    r'|\[\s*\]'
    r'|\b(?:FaselHD|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|Akwam|UCVERSE|DAMIEN)\b(?:\.\w+)?'
    r'|(?:فاصل\s*إعلاني|فاصل\s*اتش\s*دي|ايجي\s*بست|ماي\s*سيما|وي\s*سيما|عرب\s*سيد|سيما\s*فور\s*يو|شاهد\s*فور\s*يو|أكوام|اكوام)',
    re.I,
)
_DESC_SPAM_RE = re.compile(
    r'(?:https?://\S+|\bt\.me/\S+|\bwww\.[a-z0-9.-]+\.[a-z]{2,}\S*|@\w+|(?:FaselHD|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|فاصل\s*إعلاني|فاصل\s*اتش\s*دي|ايجي\s*بست|ماي\s*سيما|وي\s*سيما|أكوام|اكوام|لمشاهدة\s+أحدث\s+الأفلام|لمشاهدة\s+احدث\s+الافلام)[^.\n]*)',
    re.I,
)


def clean_display_title(raw_title: str) -> str:
    if not raw_title:
        return ""
    text = str(raw_title).strip()
    text = re.sub(r'[\u200e\u200f\u202a-\u202e\ufeff]+', ' ', text)
    text = _DISPLAY_EMOJI_RE.sub(' ', text)
    text = re.sub(r'\*{2,}', lambda m: m.group(0) if len(m.group(0)) == 3 and re.search(r'[A-Za-z]\*{3}[A-Za-z]', text) else ' ', text)
    text = text.replace('__', ' ').replace('`', ' ')
    text = _DISPLAY_VIDEO_EXT_RE.sub(' ', text)
    text = _DISPLAY_SPAM_TAG_RE.sub(' ', text)
    text = re.sub(r'[\[\(]\s*$', ' ', text)
    text = re.sub(r'@\w+', ' ', text)
    text = re.sub(r'https?://\S+', ' ', text)
    text = re.sub(r't\.me/\S+', ' ', text, flags=re.I)
    text = re.sub(r'^\s*\d{1,3}\.\s+(?=[A-Za-z\u0600-\u06FF])', '', text)
    text = re.sub(r'(?<=[A-Za-z0-9])\.(?=(?:19\d\d|20[0-3]\d)\b)', ' ', text)
    if '.' in text and text.count('.') >= 2:
        text = re.sub(r'(?<=[A-Za-z0-9])\.(?=[A-Za-z0-9])', ' ', text)
    text = text.replace('_', ' ')
    text = _DISPLAY_QUALITY_RE.sub(' ', text)
    text = re.sub(r'\s*(?:مترجم(?:ة)?|مدبلج(?:ة)?|كامل(?:ة)?|#?الجودة|#?جودة|اون\s*لاين|اونلاين|حصريا|حصري)\b', ' ', text, flags=re.I)
    for _ in range(3):
        stripped = re.sub(
            r'^(?:فيلم|فلم|مسلسل|سلسلة|انمي|أنمي|كرتون|مشاهدة|تحميل|watch|stream|download)\s*(?:كوري|تركي|أجنبي|اجنبي|عربي|هندي|كرتون|أنمي|انمي)?\s*[:\-–—]?\s*',
            '',
            text.strip(),
            flags=re.I,
        )
        if stripped == text.strip():
            break
        text = stripped
    text = re.sub(r'\s*\|\|\s*', ' ', text)
    text = re.sub(r'["“”#]+', ' ', text)
    text = re.sub(r'\(\s*\)', ' ', text)
    text = re.sub(r'^\s*\(([^()]+)\)\s*(?=(?:19\d\d|20[0-3]\d)?\s*$)', r'\1 ', text)
    text = re.sub(r'\s+', ' ', text).strip(' -|:.,')
    text = re.sub(r'\((\d{4})$', r'(\1)', text)
    if text.count('(') > text.count(')'):
        text = text.replace('(', ' ')
    if text.count(')') > text.count('('):
        text = text.replace(')', ' ')
    if text.count('[') != text.count(']'):
        text = text.replace('[', ' ').replace(']', ' ')
    return re.sub(r'\s+', ' ', text).strip(' -|:.,')


def clean_series_name(raw_series: str) -> str:
    text = clean_display_title(raw_series)
    if not text:
        return ""
    text = re.sub(
        r'(?:\||\-|:)?\s*(?:الموسم|Season|S)\s*(?:الاول|الأول|الثاني|الثانى|الثالث|الرابع|الخامس|السادس|\d+).*$',
        '',
        text,
        flags=re.I,
    )
    text = re.sub(
        r'(?:\||\-|:)?\s*(?:الحلقة|حلقة|EP\.?|Episode)\s*(?:الاولى|الأولى|الثانية|الثالثة|الرابعة|الخامسة|\d+).*$',
        '',
        text,
        flags=re.I,
    )
    text = re.sub(r'(?:\||\-|:)?\s*الجودة.*$', '', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip(' -|:.,')


def clean_description_display(desc: str) -> str:
    if not desc:
        return ""
    text = re.sub(r'[\u200e\u200f\u202a-\u202e\ufeff]+', ' ', str(desc))
    text = _DISPLAY_EMOJI_RE.sub(' ', text)
    text = text.replace('**', ' ').replace('__', ' ').replace('`', ' ')
    text = _DESC_SPAM_RE.sub(' ', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip(' -|:\n\r\t')
    return text if len(text) >= 15 else ""


def parse_media_details(caption: str, file_name: str = None):
    clean_line = ""
    if caption:
        lines = [l.strip() for l in caption.splitlines() if l.strip()]
        if lines:
            first_line = lines[0]
            clean = re.sub(r'\[(.*?)\]\(.*?\)', r'\1', first_line)
            clean = re.sub(r'@\w+', '', clean)
            clean = re.sub(r'https?://\S+', '', clean)
            clean = _DISPLAY_EMOJI_RE.sub(' ', clean).replace('**', ' ').replace('__', ' ')
            clean_line = re.sub(r'\s+', ' ', clean).strip(" -|:")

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
        raw_series = re.sub(r'[sS]\d+\s*[eE]\d+.*', '', clean_line, flags=re.I)
        series_title = clean_series_name(raw_series) or clean_display_title(clean_line)
        return {
            'is_series': 1,
            'series_title': series_title,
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
        series_title = clean_series_name(clean_line)
        return {
            'is_series': 1,
            'series_title': series_title or clean_display_title(clean_line),
            'season_num': s_num,
            'episode_num': e_num,
            'clean_title': f"{series_title or clean_display_title(clean_line)} | الموسم {s_num} - الحلقة {e_num}",
            'quality': quality
        }

    movie_title = clean_display_title(clean_line)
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
                'is_transferred': is_transferred,
                'status': 'published'
            }
            mdb['media_items'].replace_one(
                {'source_chat_id': source_chat_id, 'source_msg_id': source_msg_id},
                doc,
                upsert=True
            )
        except Exception:
            pass

    invalidate_catalog_cache()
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

def _quality_rank(q: str) -> int:
    ql = str(q or '').strip().lower()
    if '4k' in ql or '2160' in ql:
        return 5
    if '1080' in ql or 'fhd' in ql:
        return 4
    if ql == 'hd' or 'web-dl' in ql or 'bluray' in ql:
        return 3
    if '720' in ql:
        return 2
    if '480' in ql:
        return 1
    return 0


def _base_dedup_title(title: str) -> str:
    t = clean_display_title(title or '')
    t = re.sub(r'\(\s*(?:19\d\d|20[0-3]\d)\s*\)', ' ', t)
    t_no_yr = re.sub(r'\b(?:19\d\d|20[0-3]\d)\b', ' ', t)
    if re.search(r'[A-Za-z\u0600-\u06FF]', re.sub(r'[\W_]+', '', t_no_yr)):
        t = t_no_yr
    t = re.sub(r'\b(?:chapter|part|vol|volume|season|الموسم|الجزء)\s*[0-9ivx]+\b', ' ', t, flags=re.I)
    t = re.sub(r'\b[2-9]\b', ' ', t)
    return normalize_arabic(clean_text(t))


def _canonical_work_key(doc: dict) -> tuple:
    is_ser = int(doc.get('is_series') or 0)
    tid = doc.get('tmdb_id')
    if is_ser == 1:
        if tid:
            return ('S', int(tid))
        st = clean_series_name(doc.get('series_title') or '') or clean_display_title(doc.get('clean_title') or doc.get('title') or '')
        return ('S_t', _base_dedup_title(st))
    if tid:
        return ('M', int(tid))
    t_raw = doc.get('clean_title') or doc.get('title') or ''
    part = extract_movie_part(t_raw)
    yr = int(doc.get('release_year') or 0) if doc.get('release_year') else 0
    return ('M_t', _base_dedup_title(t_raw), part, yr)


def deduplicate_movie_candidates(movies):
    """Deduplicates movie uploads at the real-work level (by tmdb_id or normalized base title + part + year)."""
    def preference_key(m):
        t = m.get('clean_title') or ''
        has_year = 1 if re.search(r'\b(19\d\d|20\d\d)\b', t) else 0
        has_poster = 1 if m.get('poster_url') else 0
        q_rk = _quality_rank(m.get('quality'))
        return (has_year, has_poster, q_rk, m.get('file_size', 0), m.get('id', 0))

    sorted_candidates = sorted(movies, key=preference_key, reverse=True)
    unique_movies = []
    seen = set()

    for m in sorted_candidates:
        tid = m.get('tmdb_id')
        if tid:
            sig = ('tmdb', int(tid))
        else:
            title = m.get('clean_title') or ''
            base = _base_dedup_title(title)
            part = extract_movie_part(title)
            yr_m = re.search(r'\b(19\d\d|20[0-3]\d)\b', title)
            yr = int(m.get('release_year') or (yr_m.group(1) if yr_m else 0) or 0)
            sig = ('txt', base, part, yr)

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
_CATALOG_REVALIDATING = False
_CATALOG_VERSION = 0
_MOVIES_LIST_CACHE = {}
_MOVIES_LIST_LOCK = threading.Lock()

def get_catalog_version() -> int:
    return _CATALOG_VERSION

def invalidate_catalog_cache():
    global _CATALOG_VERSION
    with _CATALOG_LOCK:
        _CATALOG_CACHE['last_refresh'] = 0.0
        _CATALOG_VERSION += 1
    with _MOVIES_LIST_LOCK:
        _MOVIES_LIST_CACHE.clear()

def refresh_catalog_cache(force: bool = False):
    global _CATALOG_REVALIDATING
    now = time.time()
    age = now - _CATALOG_CACHE['last_refresh']
    has_data = bool(_CATALOG_CACHE['movies'] or _CATALOG_CACHE['series'])
    if not force and has_data:
        if age < 300.0:
            return
        if age < 3600.0:
            if not _CATALOG_REVALIDATING:
                _CATALOG_REVALIDATING = True
                def _bg_refresh():
                    global _CATALOG_REVALIDATING
                    try:
                        refresh_catalog_cache(force=True)
                    finally:
                        _CATALOG_REVALIDATING = False
                threading.Thread(target=_bg_refresh, daemon=True).start()
            return

    with _CATALOG_LOCK:
        now = time.time()
        has_data = bool(_CATALOG_CACHE['movies'] or _CATALOG_CACHE['series'])
        if not force and (now - _CATALOG_CACHE['last_refresh']) < 300.0 and has_data:
            return

        raw_series = []
        loaded_movies = []

        mdb = get_mongo_db()
        if mdb is not None:
            col = mdb['media_items']
            # Load published transferred series summary
            pipeline = [
                {'$match': {'is_series': 1, 'target_msg_id': {'$gt': 0}, '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]}},
                {'$sort': {'poster_url': -1, 'rating': -1, 'id': 1}},
                {'$group': {
                    '_id': '$series_title',
                    'seasons_set': {'$addToSet': '$season_num'},
                    'episodes_count': {'$sum': 1},
                    'first_id': {'$min': '$id'},
                    'rating': {'$max': '$rating'},
                    'release_year': {'$max': '$release_year'},
                    'genres': {'$first': '$genres'},
                    'arabic_title': {'$first': '$arabic_title'},
                    'poster_url': {'$first': '$poster_url'},
                    'tmdb_id': {'$first': '$tmdb_id'},
                    'is_cartoon': {'$max': '$is_cartoon'},
                }}
            ]
            for doc in col.aggregate(pipeline):
                st = doc['_id']
                if st:
                    raw_series.append({
                        'is_series': 1,
                        'series_title': st,
                        'seasons_set': set(doc.get('seasons_set') or []),
                        'episodes_count': doc.get('episodes_count', 0),
                        'first_id': doc.get('first_id', 0),
                        'rating': doc.get('rating') or 0,
                        'release_year': doc.get('release_year') or 0,
                        'genres': doc.get('genres') or '',
                        'arabic_title': doc.get('arabic_title') or '',
                        'poster_url': doc.get('poster_url') or '',
                        'has_poster': 1 if doc.get('poster_url') else 0,
                        'tmdb_id': doc.get('tmdb_id'),
                        'is_cartoon': doc.get('is_cartoon') or 0,
                    })

            # Load transferred published movies
            m_docs = list(col.find(
                {'is_series': 0, 'target_msg_id': {'$gt': 0}, '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]},
                {'id': 1, 'clean_title': 1, 'arabic_title': 1, 'release_year': 1, 'tmdb_id': 1, 'poster_url': 1, 'quality': 1, 'file_size': 1, 'duration': 1, 'target_msg_id': 1}
            ))
            for m in m_docs:
                loaded_movies.append(m)
        else:
            conn = get_connection()
            c = conn.cursor()
            c.execute('''
                SELECT is_series, series_title, COUNT(DISTINCT season_num) as seasons_count,
                       COUNT(*) as episodes_count, MIN(id) as first_id,
                       MAX(rating) as rating, MAX(release_year) as release_year,
                       MAX(genres) as genres, MAX(arabic_title) as arabic_title,
                       MAX(poster_url) as poster_url, MAX(tmdb_id) as tmdb_id,
                       MAX(CASE WHEN poster_url IS NOT NULL AND poster_url != '' THEN 1 ELSE 0 END) as has_poster,
                       MAX(is_cartoon) as is_cartoon
                FROM media_items
                WHERE is_series = 1 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
                GROUP BY series_title
            ''')
            for r in c.fetchall():
                d = dict(r)
                if d.get('series_title'):
                    d['seasons_set'] = set(range(1, max(1, int(d.get('seasons_count') or 1)) + 1))
                    raw_series.append(d)

            c.execute('''
                SELECT id, clean_title, arabic_title, release_year, tmdb_id, poster_url, quality, file_size, duration, target_msg_id
                FROM media_items
                WHERE is_series = 0 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
            ''')
            loaded_movies = [dict(r) for r in c.fetchall()]
            conn.close()

        # Merge split series rows sharing same tmdb_id or normalized base series title (e.g. '#شارع الاعشى' & 'شارع الاعشى')
        merged_series = {}
        for s in raw_series:
            tid = s.get('tmdb_id')
            st_raw = str(s.get('series_title') or '').strip()
            if not st_raw:
                continue
            st_clean = clean_series_name(st_raw) or st_raw
            gkey = ('S', int(tid)) if tid else ('S_t', _base_dedup_title(st_clean))
            cur = merged_series.get(gkey)
            if not cur:
                cur = dict(s)
                cur['all_series_titles'] = [st_raw]
                cur['seasons_count'] = len(s.get('seasons_set') or {1})
                merged_series[gkey] = cur
            else:
                if st_raw not in cur['all_series_titles']:
                    cur['all_series_titles'].append(st_raw)
                cur['seasons_set'] = set(cur.get('seasons_set') or set()) | set(s.get('seasons_set') or set())
                cur['seasons_count'] = max(cur.get('seasons_count', 1), len(cur['seasons_set']))
                cur['episodes_count'] += s.get('episodes_count', 0)
                cur['rating'] = max(cur.get('rating') or 0, s.get('rating') or 0)
                cur['release_year'] = max(cur.get('release_year') or 0, s.get('release_year') or 0)
                cur['is_cartoon'] = max(cur.get('is_cartoon') or 0, s.get('is_cartoon') or 0)
                # Prefer cleaner representative title & populated poster/genres
                cur_st = str(cur.get('series_title') or '')
                if (s.get('has_poster') and not cur.get('has_poster')) or (len(st_clean) > 0 and '#' in cur_st and '#' not in st_raw):
                    cur['series_title'] = st_raw
                    cur['first_id'] = s.get('first_id', cur['first_id'])
                    if s.get('poster_url'):
                        cur['poster_url'] = s['poster_url']
                        cur['has_poster'] = 1
                    if s.get('arabic_title'):
                        cur['arabic_title'] = s['arabic_title']
                    if s.get('genres'):
                        cur['genres'] = s['genres']
                else:
                    cur['first_id'] = min(cur['first_id'], s.get('first_id', cur['first_id']))

        loaded_series = list(merged_series.values())

        # Precompute search metadata on all items for microsecond speed
        for s in loaded_series:
            combined_s = " ".join([s.get('series_title') or '', s.get('arabic_title') or '', " ".join(s.get('all_series_titles') or [])])
            s_norm = normalize_arabic(clean_text(combined_s))
            s['norm'] = s_norm
            s['words'] = list(dict.fromkeys(w for w in s_norm.split() if len(w) >= 2))
            s['words_core'] = [strip_ar_prefix(w) for w in s['words']]

        for m in loaded_movies:
            combined_m = f"{m.get('clean_title') or ''} {m.get('arabic_title') or ''}".strip()
            m_norm = normalize_arabic(clean_text(combined_m))
            m['norm'] = m_norm
            m['words'] = list(dict.fromkeys(w for w in m_norm.split() if len(w) >= 2))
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
    invalidate_catalog_cache()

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

_STATS_CACHE = {"data": None, "ts": 0.0}
_STATS_LOCK = threading.Lock()


def invalidate_stats_cache():
    with _STATS_LOCK:
        _STATS_CACHE["data"] = None
        _STATS_CACHE["ts"] = 0.0
        _GENRES_CACHE["data"] = None
        _GENRES_CACHE["ts"] = 0.0
        _YEARS_CACHE["data"] = None
        _YEARS_CACHE["ts"] = 0.0
        _FEATURED_CACHE["data"] = None
        _FEATURED_CACHE["ts"] = 0.0


_GENRES_CACHE = {"data": None, "ts": 0.0}
_YEARS_CACHE = {"data": None, "ts": 0.0}
_FEATURED_CACHE = {"data": None, "ts": 0.0}


def get_stats(force_refresh: bool = False):
    now = time.time()
    if not force_refresh and _STATS_CACHE["data"] is not None and (now - _STATS_CACHE["ts"]) < 15.0:
        return dict(_STATS_CACHE["data"])

    result = None
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            total = col.count_documents({}, maxTimeMS=4000)
            total_movies = col.count_documents({'is_series': 0}, maxTimeMS=4000)
            transferred = col.count_documents({'is_transferred': 1}, maxTimeMS=4000)
            agg = list(col.aggregate(
                [
                    {'$match': {'is_series': 1, 'series_title': {'$nin': [None, '']}}},
                    {'$group': {'_id': '$series_title'}},
                    {'$count': 'cnt'},
                ],
                maxTimeMS=4000,
            ))
            total_series = int(agg[0]['cnt']) if agg else 0
            result = {
                "total": int(total),
                "total_series": int(total_series),
                "total_movies": int(total_movies),
                "transferred": int(transferred),
            }
        except Exception as e:
            print(f"MongoDB get_stats fallback notice: {type(e).__name__}")
            result = None

    if result is None:
        try:
            conn = get_connection()
            cursor = conn.cursor()
            row = cursor.execute("""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN is_series = 0 THEN 1 ELSE 0 END), 0) AS total_movies,
                    COALESCE(SUM(CASE WHEN is_transferred = 1 THEN 1 ELSE 0 END), 0) AS transferred,
                    COUNT(DISTINCT CASE WHEN is_series = 1 AND series_title IS NOT NULL AND series_title != '' THEN series_title END) AS total_series
                FROM media_items
            """).fetchone()
            conn.close()
            result = {
                "total": int(row[0] or 0),
                "total_series": int(row[3] or 0),
                "total_movies": int(row[1] or 0),
                "transferred": int(row[2] or 0),
            }
        except Exception as e:
            print(f"SQLite get_stats notice: {e}")
            result = {"total": 0, "total_series": 0, "total_movies": 0, "transferred": 0}

    with _STATS_LOCK:
        _STATS_CACHE["data"] = dict(result)
        _STATS_CACHE["ts"] = time.time()
    return result


def update_media_metadata(item_id: int, meta: dict, series_title: str = None):
    """
    Updates rich metadata (poster, backdrop, arabic title, descriptions, year, rating,
    genres, director, cast, language, tmdb_id) in both MongoDB and SQLite.
    """
    import json

    def _clean_opt_str(val):
        if val is None:
            return None
        s = str(val).strip()
        return s if s else None

    cast_norm = _normalize_cast_list(meta.get('cast'), meta.get('cast_json')) if ('cast' in meta or 'cast_json' in meta) else None
    cast_json_str = json.dumps(cast_norm, ensure_ascii=False) if cast_norm else None

    poster_val = _clean_opt_str(meta.get('poster_url'))
    backdrop_val = _clean_opt_str(meta.get('backdrop_url'))
    arabic_title_val = _clean_opt_str(meta.get('arabic_title'))
    desc_val = _clean_opt_str(meta.get('description'))
    en_desc_val = _clean_opt_str(meta.get('english_description'))
    genres_val = _clean_opt_str(meta.get('genres'))
    director_val = _clean_opt_str(meta.get('director'))
    language_val = _clean_opt_str(meta.get('language'))
    age_rating_val = _clean_opt_str(meta.get('age_rating'))
    rel_year_val = meta.get('release_year')
    rating_val = meta.get('rating')
    vote_count_val = meta.get('vote_count')
    tmdb_id_val = meta.get('tmdb_id')
    is_cartoon_val = meta.get('is_cartoon')
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    # 1. Update MongoDB Atlas
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            update_fields = {'updated_at': now_str}
            scalar_map = {
                'poster_url': poster_val,
                'backdrop_url': backdrop_val,
                'arabic_title': arabic_title_val,
                'description': desc_val,
                'full_synopsis': desc_val,
                'english_description': en_desc_val,
                'release_year': rel_year_val,
                'rating': rating_val,
                'genres': genres_val,
                'vote_count': vote_count_val,
                'tmdb_id': tmdb_id_val,
                'director': director_val,
                'language': language_val,
                'age_rating': age_rating_val,
                'is_cartoon': int(is_cartoon_val) if is_cartoon_val is not None else None,
            }
            for k, v in scalar_map.items():
                if v is not None:
                    update_fields[k] = v
            if cast_norm:
                update_fields['cast'] = cast_norm
                update_fields['cast_json'] = cast_json_str

            if len(update_fields) > 1:
                if series_title:
                    mdb['media_items'].update_many(
                        {'is_series': 1, 'series_title': series_title},
                        {'$set': update_fields},
                    )
                else:
                    mdb['media_items'].update_one({'id': int(item_id)}, {'$set': update_fields})
        except Exception as e:
            print(f"MongoDB update_media_metadata notice: {e}")

    # 2. Update SQLite if available
    try:
        conn = get_connection()
        cursor = conn.cursor()
        params = (
            poster_val,
            backdrop_val,
            arabic_title_val,
            desc_val,
            en_desc_val,
            rel_year_val,
            rating_val,
            genres_val,
            vote_count_val,
            tmdb_id_val,
            director_val,
            cast_json_str,
            language_val,
            age_rating_val,
            now_str,
        )
        set_clause = """
            poster_url = COALESCE(?, poster_url),
            backdrop_url = COALESCE(?, backdrop_url),
            arabic_title = COALESCE(?, arabic_title),
            description = COALESCE(?, description),
            english_description = COALESCE(?, english_description),
            release_year = COALESCE(?, release_year),
            rating = COALESCE(?, rating),
            genres = COALESCE(?, genres),
            vote_count = COALESCE(?, vote_count),
            tmdb_id = COALESCE(?, tmdb_id),
            director = COALESCE(?, director),
            cast_json = COALESCE(?, cast_json),
            language = COALESCE(?, language),
            age_rating = COALESCE(?, age_rating),
            updated_at = ?
        """
        if series_title:
            cursor.execute(
                f"UPDATE media_items SET {set_clause} WHERE is_series = 1 AND series_title = ?",
                params + (series_title,),
            )
        else:
            cursor.execute(
                f"UPDATE media_items SET {set_clause} WHERE id = ?",
                params + (int(item_id),),
            )
        conn.commit()
        conn.close()
    except Exception:
        pass
    invalidate_catalog_cache()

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

_TMDB_PROFILE_BASE = "https://image.tmdb.org/t/p/w185"


def _normalize_profile_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    u = str(raw_url).strip()
    if not u:
        return ""
    if u.startswith("/") and re.search(r'\.(?:jpg|jpeg|png|webp)$', u, re.I):
        return f"{_TMDB_PROFILE_BASE}{u}"
    if u.startswith("https://"):
        return u
    return ""


def _normalize_cast_list(cast_data, cast_json=None) -> list:
    """
    Normalizes cast entries (structured dicts, JSON strings, or legacy strings/lists)
    into [{name, character, profile_url}] with only real TMDB/HTTPS profile URLs.
    """
    import json

    raw = cast_data
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith('[') or s.startswith('{'):
            try:
                raw = json.loads(s)
            except Exception:
                raw = [p.strip() for p in s.split(',') if p.strip()]
        else:
            raw = [p.strip() for p in s.split(',') if p.strip()]
    elif not raw and cast_json:
        if isinstance(cast_json, str):
            s = cast_json.strip()
            if s.startswith('[') or s.startswith('{'):
                try:
                    raw = json.loads(s)
                except Exception:
                    raw = []
            else:
                raw = [p.strip() for p in s.split(',') if p.strip()]
        elif isinstance(cast_json, list):
            raw = cast_json

    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []

    normalized = []
    seen_names = set()
    for entry in raw:
        if isinstance(entry, dict):
            name = str(entry.get('name') or entry.get('actor_name') or entry.get('original_name') or "").strip()
            if not name or name.lower() in seen_names:
                continue
            seen_names.add(name.lower())
            character = str(entry.get('character') or entry.get('role') or "").strip()
            raw_profile = entry.get('profile_url') or entry.get('avatar') or entry.get('profile_path') or ""
            normalized.append({
                "name": name,
                "character": character,
                "profile_url": _normalize_profile_url(raw_profile),
            })
        elif isinstance(entry, str):
            name = entry.strip()
            if not name or name.lower() in seen_names:
                continue
            seen_names.add(name.lower())
            normalized.append({
                "name": name,
                "character": "",
                "profile_url": "",
            })
    return normalized


def _normalize_media_doc(row: dict) -> dict:
    if not row:
        return {}
    genres_raw = row.get('genres') or ''
    genres_list = [g.strip() for g in genres_raw.split(',') if g.strip()] if isinstance(genres_raw, str) else (genres_raw or [])

    f_size = row.get('file_size') or 0
    if f_size > 1024 * 1024 * 1024:
        size_str = f"{f_size / (1024 * 1024 * 1024):.1f} GB"
    elif f_size > 0:
        size_str = f"{f_size / (1024 * 1024):.0f} MB"
    else:
        size_str = "HD"

    dur_sec = row.get('duration') or 0
    if dur_sec > 0:
        hrs = int(dur_sec // 3600)
        mins = int((dur_sec % 3600) // 60)
        dur_str = f"{hrs}h {mins}m" if hrs > 0 else f"{mins}m"
    else:
        dur_str = None

    cast_list = _normalize_cast_list(row.get('cast'), row.get('cast_json'))

    is_series = int(row.get('is_series') or 0)
    raw_series_title = row.get('series_title')
    cleaned_series = clean_series_name(raw_series_title) if raw_series_title else None

    raw_title = row.get('clean_title') or row.get('title') or ""
    if is_series and cleaned_series and ('|' in raw_title or 'S' in raw_title or 'الحلقة' in raw_title):
        s_num = int(row.get('season_num') or 1)
        e_num = int(row.get('episode_num') or 0)
        if e_num > 0:
            display_title = f"{cleaned_series} | S{s_num:02d}E{e_num:02d}"
        else:
            display_title = clean_display_title(raw_title) or cleaned_series
    else:
        display_title = clean_display_title(raw_title) or raw_title.strip() or "بدون عنوان"

    ar_title = (row.get('arabic_title') or "").strip()
    if not is_series and ar_title and re.search(r'[A-Za-z]', display_title) and re.search(r'[\u0600-\u06FF]', display_title):
        stripped_mixed = display_title.replace(ar_title, ' ').strip(' -|:.,()[]')
        stripped_mixed = re.sub(r'\s+', ' ', stripped_mixed).strip()
        if re.search(r'[A-Za-z]{2,}', stripped_mixed):
            display_title = stripped_mixed

    channel_id = row.get('channel_id') or get_channel_for_item(row)
    raw_desc = row.get('description') or row.get('full_synopsis') or ""
    en_desc = clean_description_display(row.get('english_description') or "")
    full_synopsis = clean_description_display(raw_desc) or en_desc

    return {
        "id": row.get('id'),
        "title": display_title,
        "arabic_title": ar_title,
        "poster_url": row.get('poster_url') or "",
        "backdrop_url": row.get('backdrop_url') or "",
        "description": full_synopsis,
        "full_synopsis": full_synopsis,
        "english_description": en_desc,
        "release_year": row.get('release_year'),
        "rating": round(float(row['rating']), 1) if row.get('rating') else None,
        "genres": genres_list,
        "director": (row.get('director') or "").strip(),
        "cast": cast_list,
        "quality": row.get('quality') or "1080p",
        "file_size": f_size,
        "size_str": size_str,
        "duration": dur_sec,
        "duration_str": dur_str,
        "is_series": is_series,
        "is_cartoon": row.get('is_cartoon', 0),
        "series_title": cleaned_series if is_series else None,
        "season_num": row.get('season_num', 1),
        "episode_num": row.get('episode_num', 0),
        "is_transferred": row.get('is_transferred', 0),
        "target_msg_id": row.get('target_msg_id'),
        "channel_id": channel_id,
        "tmdb_id": row.get('tmdb_id'),
        "status": row.get('status') or "published",
        "age_rating": row.get('age_rating') or "",
        "language": row.get('language') or ""
    }


def _dedup_ranked_media_rows(rows: list) -> list:
    """Collapse duplicate uploads/episodes into one best representative per canonical work while preserving sort rank."""
    order = []
    best = {}
    for row in rows:
        k = _canonical_work_key(row)
        pref = (
            1 if str(row.get('poster_url') or '').strip() else 0,
            _quality_rank(row.get('quality')),
            int(row.get('file_size') or 0),
            int(row.get('id') or 0),
        )
        if k not in best:
            order.append(k)
            best[k] = (pref, row)
        elif pref > best[k][0]:
            best[k] = (pref, row)
    return [best[k][1] for k in order]


def _finalize_collapsed_list_item(doc: dict) -> dict:
    item = format_movie_for_api(doc)
    if item.get('is_series') == 1 and item.get('series_title'):
        item['title'] = item['series_title']
    return item


def format_movie_for_api(row: dict) -> dict:
    return _normalize_media_doc(row)

def get_miniapp_movies(page: int = 1, limit: int = 24, query: str = None, 
                       genre: str = None, sort: str = 'featured', 
                       content_type: str = 'all', is_series: int = None,
                       year: int = None, language: str = None,
                       include_unpublished: bool = False) -> dict:
    """
    High-performance paginated API for the Telegram Mini App.
    Deduplicates movie quality copies and collapses series episodes while supporting MongoDB Atlas & SQLite.
    Supports content_type: 'all', 'movies', 'series', 'cartoons'.
    """
    if content_type == 'series' or is_series == 1:
        return get_miniapp_series(page=page, limit=limit, query=query, genre=genre, year=year, sort=sort)

    offset = max(0, (page - 1) * limit)
    cache_key = (
        str(content_type or 'all'),
        int(is_series) if is_series is not None else None,
        str(sort or 'featured'),
        str(query or '').strip().lower(),
        str(genre or '').strip().lower(),
        int(year) if year else None,
        str(language or '').strip().lower(),
        bool(include_unpublished),
    )

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            and_clauses = []
            if not include_unpublished:
                and_clauses.append({'$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}]})
                and_clauses.append({'is_transferred': 1, 'target_msg_id': {'$gt': 0}})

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

            mongo_filter = {'$and': and_clauses} if len(and_clauses) > 1 else (and_clauses[0] if and_clauses else {})

            def _compute_ordered_ids():
                light_proj = {
                    '_id': 0, 'id': 1, 'is_series': 1, 'series_title': 1,
                    'clean_title': 1, 'title': 1, 'tmdb_id': 1, 'release_year': 1,
                    'rating': 1, 'quality': 1, 'file_size': 1, 'poster_url': 1,
                }
                raw_rows = list(col.find(mongo_filter, light_proj))
                if sort == 'rating':
                    raw_rows.sort(key=lambda d: (float(d.get('rating') or 0), int(d.get('id') or 0)), reverse=True)
                elif sort == 'year':
                    raw_rows.sort(key=lambda d: (int(d.get('release_year') or 0), int(d.get('id') or 0)), reverse=True)
                elif sort == 'newest':
                    raw_rows.sort(key=lambda d: int(d.get('id') or 0), reverse=True)
                else:  # 'featured' - prioritize works with posters & higher rating in Python (avoids Atlas M0 32MB sort limit)
                    raw_rows.sort(key=lambda d: (
                        1 if str(d.get('poster_url') or '').strip() else 0,
                        float(d.get('rating') or 0),
                        int(d.get('id') or 0),
                    ), reverse=True)
                deduped = _dedup_ranked_media_rows(raw_rows)
                return [r['id'] for r in deduped if r.get('id') is not None]

            def _store_cached_ids(ids_list):
                with _MOVIES_LIST_LOCK:
                    if len(_MOVIES_LIST_CACHE) >= 128 and ('mongo', cache_key) not in _MOVIES_LIST_CACHE:
                        oldest_k = min(_MOVIES_LIST_CACHE.items(), key=lambda kv: kv[1].get('ts', 0))[0]
                        _MOVIES_LIST_CACHE.pop(oldest_k, None)
                    _MOVIES_LIST_CACHE[('mongo', cache_key)] = {'ts': time.time(), 'ids': ids_list, 'refreshing': False}

            now_ts = time.time()
            with _MOVIES_LIST_LOCK:
                cached = _MOVIES_LIST_CACHE.get(('mongo', cache_key))
            if cached and (now_ts - cached['ts']) < 3600.0:
                ordered_ids = cached['ids']
                if (now_ts - cached['ts']) >= 300.0 and not cached.get('refreshing'):
                    cached['refreshing'] = True
                    def _bg_list_refresh():
                        try:
                            _store_cached_ids(_compute_ordered_ids())
                        except Exception:
                            cached['refreshing'] = False
                    threading.Thread(target=_bg_list_refresh, daemon=True).start()
            else:
                ordered_ids = _compute_ordered_ids()
                _store_cached_ids(ordered_ids)

            total = len(ordered_ids)
            page_ids = ordered_ids[offset:offset + limit]
            if page_ids:
                docs_map = {d['id']: d for d in col.find({'id': {'$in': page_ids}}) if d.get('id') is not None}
                docs = [docs_map[mid] for mid in page_ids if mid in docs_map]
            else:
                docs = []
            items = [_finalize_collapsed_list_item(d) for d in docs]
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
        conditions.append("(status IS NULL OR status = 'published')")
        conditions.append("is_transferred = 1 AND target_msg_id > 0")
    if content_type == 'cartoons':
        conditions.append("(is_cartoon = 1 OR genres LIKE '%رسوم متحركة%' OR genres LIKE '%أنمي%' OR clean_title LIKE '%كرتون%')")
    elif content_type == 'movies' or is_series == 0:
        conditions.append("is_series = 0")

    if query and query.strip():
        q = f"%{query.strip()}%"
        conditions.append("(clean_title LIKE ? OR arabic_title LIKE ? OR title LIKE ? OR series_title LIKE ? OR director LIKE ? OR cast_json LIKE ?)")
        params.extend([q, q, q, q, q, q])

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

        select_sql = f"""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, season_num, episode_num, is_transferred, target_msg_id, tmdb_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items {where_clause} {order_clause}
        """
        cursor.execute(select_sql, params)
        rows = _dedup_ranked_media_rows([dict(r) for r in cursor.fetchall()])
        conn.close()

        total = len(rows)
        page_rows = rows[offset:offset + limit]
        items = [_finalize_collapsed_list_item(r) for r in page_rows]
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
        filtered = [
            s for s in series_list
            if (q_norm and q_norm in s.get('norm', ''))
            or q_low in (s.get('series_title') or '').lower()
            or q_low in (s.get('arabic_title') or '').lower()
        ]
    else:
        filtered = list(series_list)

    if genre and genre.strip() and genre.strip() != 'الكل':
        g_low = genre.strip().lower()
        filtered = [s for s in filtered if g_low in (s.get('genres') or '').lower()]

    if year:
        yr_int = int(year)
        filtered = [s for s in filtered if int(s.get('release_year') or 0) == yr_int]

    if sort == 'newest':
        filtered.sort(key=lambda x: x.get('first_id', 0), reverse=True)
    elif sort == 'rating':
        filtered.sort(key=lambda x: (x.get('rating') or 0, x.get('has_poster') or 0, x.get('first_id', 0)), reverse=True)
    elif sort == 'year':
        filtered.sort(key=lambda x: (x.get('release_year') or 0, x.get('rating') or 0, x.get('first_id', 0)), reverse=True)
    else:  # 'featured' - prioritize enriched series with posters & higher rating
        filtered.sort(key=lambda x: (x.get('has_poster') or 0, x.get('rating') or 0, x.get('episodes_count', 0), x.get('first_id', 0)), reverse=True)

    # Batch-fetch representative metadata for current page (covering merged title variants)
    total = len(filtered)
    offset = max(0, (page - 1) * limit)
    page_items = filtered[offset:offset + limit]
    titles = []
    for s in page_items:
        for t in (s.get('all_series_titles') or [s.get('series_title')]):
            if t and t not in titles:
                titles.append(t)

    rep_docs = {}
    mdb = get_mongo_db()
    if mdb is not None and titles:
        try:
            agg_docs = list(mdb['media_items'].aggregate([
                {'$match': {'is_series': 1, 'series_title': {'$in': titles}, 'target_msg_id': {'$gt': 0}}},
                {'$sort': {'poster_url': -1, 'rating': -1, 'id': 1}},
                {'$group': {
                    '_id': '$series_title',
                    'doc': {'$first': {
                        'id': '$id', 'series_title': '$series_title', 'arabic_title': '$arabic_title',
                        'poster_url': '$poster_url', 'backdrop_url': '$backdrop_url',
                        'rating': '$rating', 'description': '$description', 'full_synopsis': '$full_synopsis',
                        'english_description': '$english_description', 'director': '$director',
                        'cast': '$cast', 'cast_json': '$cast_json', 'release_year': '$release_year',
                        'is_cartoon': '$is_cartoon', 'channel_id': '$channel_id', 'genres': '$genres',
                        'status': '$status', 'age_rating': '$age_rating', 'language': '$language', 'tmdb_id': '$tmdb_id'
                    }}
                }}
            ]))
            for entry in agg_docs:
                st_key = entry.get('_id')
                d = entry.get('doc') or {}
                if st_key and d:
                    rep_docs[st_key] = d
        except Exception:
            pass
    elif titles:
        try:
            conn = get_connection()
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in titles)
            cursor.execute(f"""
                SELECT id, series_title, arabic_title, poster_url, backdrop_url, rating, description,
                       english_description, director, cast_json, release_year, tmdb_id,
                       is_cartoon, channel_id, genres, status, age_rating, language
                FROM media_items
                WHERE is_series = 1 AND target_msg_id > 0 AND series_title IN ({placeholders})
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
        display_st = clean_series_name(st) or st
        cand_titles = s.get('all_series_titles') or [st]
        first_doc = next((rep_docs[t] for t in cand_titles if t in rep_docs and rep_docs[t].get('poster_url')), None)
        if not first_doc:
            first_doc = next((rep_docs[t] for t in cand_titles if t in rep_docs), {})
        first_id = first_doc.get('id') or s.get('first_id', 0)
        g_raw = first_doc.get('genres') or ''
        genres = [g.strip() for g in g_raw.split(',') if g.strip()] if isinstance(g_raw, str) else (g_raw or [])
        cast_list = _normalize_cast_list(first_doc.get('cast'), first_doc.get('cast_json'))

        en_desc = clean_description_display(first_doc.get('english_description') or "")
        desc = clean_description_display(first_doc.get('description') or first_doc.get('full_synopsis') or "") or en_desc
        rating = round(float(first_doc['rating']), 1) if first_doc.get('rating') else None
        release_yr = first_doc.get('release_year') or None

        items.append({
            "id": first_id,
            "title": display_st,
            "clean_title": display_st,
            "arabic_title": (first_doc.get('arabic_title') or "").strip(),
            "series_title": display_st,
            "tmdb_id": first_doc.get('tmdb_id') or s.get('tmdb_id'),
            "poster_url": first_doc.get('poster_url') or "",
            "backdrop_url": first_doc.get('backdrop_url') or "",
            "description": desc,
            "full_synopsis": desc,
            "english_description": en_desc,
            "director": (first_doc.get('director') or "").strip(),
            "cast": cast_list,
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

def _dedup_episode_docs(docs: list, st_fallback: str) -> list:
    by_ep = {}
    for d in docs:
        s_num = int(d.get('season_num') or 1)
        e_num = int(d.get('episode_num') or 1)
        key = (s_num, e_num)
        pref = (
            1 if (d.get('target_msg_id') or 0) > 0 else 0,
            _quality_rank(d.get('quality')),
            int(d.get('file_size') or 0),
            int(d.get('id') or 0),
        )
        if key not in by_ep or pref > by_ep[key][0]:
            by_ep[key] = (pref, d)

    episodes = []
    for key in sorted(by_ep.keys()):
        d = by_ep[key][1]
        s_num, e_num = key
        ep_st = clean_series_name(d.get('series_title') or st_fallback) or st_fallback
        ep_t = clean_display_title(d.get('clean_title') or "") or f"الموسم {s_num} - الحلقة {e_num}"
        episodes.append({
            "id": d.get('id'),
            "series_title": ep_st,
            "season_num": s_num,
            "episode_num": e_num,
            "title": ep_t,
            "quality": d.get('quality') or "1080p",
            "file_size": d.get('file_size', 0),
            "duration": d.get('duration', 0),
            "stream_url": f"/api/stream/{d.get('id')}"
        })
    return episodes


def get_series_episodes(series_title_or_id):
    """
    Returns deduplicated episodes of a series grouped by season across merged title aliases, with stream links.
    """
    mdb = get_mongo_db()
    st = None
    item_tmdb = None
    if isinstance(series_title_or_id, int) or (isinstance(series_title_or_id, str) and series_title_or_id.isdigit()):
        item = get_movie_by_id(int(series_title_or_id))
        if item:
            st = item.get('series_title') or item.get('title')
            item_tmdb = item.get('tmdb_id')
    else:
        st = series_title_or_id

    if not st:
        return []

    candidate_titles = [st]
    try:
        refresh_catalog_cache()
        st_base = _base_dedup_title(clean_series_name(st) or st)
        for s in _CATALOG_CACHE.get('series', []):
            aliases = s.get('all_series_titles') or [s.get('series_title')]
            if (
                (item_tmdb and s.get('tmdb_id') and int(s['tmdb_id']) == int(item_tmdb))
                or st in aliases
                or _base_dedup_title(clean_series_name(s.get('series_title') or '')) == st_base
            ):
                for a in aliases:
                    if a and a not in candidate_titles:
                        candidate_titles.append(a)
    except Exception:
        pass

    if mdb is not None:
        try:
            col = mdb['media_items']
            proj = {
                'id': 1, 'series_title': 1, 'season_num': 1, 'episode_num': 1,
                'clean_title': 1, 'quality': 1, 'file_size': 1, 'duration': 1, 'target_msg_id': 1
            }
            docs = list(col.find(
                {'is_series': 1, 'series_title': {'$in': candidate_titles}, 'target_msg_id': {'$gt': 0}},
                proj
            ).sort([('season_num', 1), ('episode_num', 1)]))
            if not docs:
                docs = list(col.find(
                    {'is_series': 1, 'series_title': {'$in': candidate_titles}},
                    proj
                ).sort([('season_num', 1), ('episode_num', 1)]))
            return _dedup_episode_docs(docs, st)
        except Exception as e:
            print(f"MongoDB get_series_episodes error: {e}")

    try:
        conn = get_connection()
        cursor = conn.cursor()
        placeholders = ",".join("?" for _ in candidate_titles)
        cursor.execute(f"""
        SELECT id, series_title, season_num, episode_num, clean_title, quality, file_size, duration, target_msg_id
        FROM media_items
        WHERE is_series = 1 AND target_msg_id > 0 AND series_title IN ({placeholders})
        ORDER BY season_num ASC, episode_num ASC
        """, candidate_titles)
        rows = [dict(r) for r in cursor.fetchall()]
        if not rows:
            cursor.execute(f"""
            SELECT id, series_title, season_num, episode_num, clean_title, quality, file_size, duration, target_msg_id
            FROM media_items
            WHERE is_series = 1 AND series_title IN ({placeholders})
            ORDER BY season_num ASC, episode_num ASC
            """, candidate_titles)
            rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return _dedup_episode_docs(rows, st)
    except Exception:
        return []

def _format_variant_entry(row: dict) -> dict:
    f_size = row.get('file_size') or 0
    if f_size > 1024 * 1024 * 1024:
        size_str = f"{f_size / (1024 * 1024 * 1024):.1f} GB"
    elif f_size > 0:
        size_str = f"{f_size / (1024 * 1024):.0f} MB"
    else:
        size_str = "HD"
    dur_sec = row.get('duration') or 0
    if dur_sec > 0:
        hrs = int(dur_sec // 3600)
        mins = int((dur_sec % 3600) // 60)
        dur_str = f"{hrs}h {mins}m" if hrs > 0 else f"{mins}m"
    else:
        dur_str = None
    return {
        "id": row.get('id'),
        "quality": row.get('quality') or "HD",
        "file_size": f_size,
        "size_str": size_str,
        "duration_str": dur_str,
    }


def get_movie_variants(movie_doc: dict) -> list:
    """Returns distinct quality/file-size variants for a movie so details UI can offer a quality selector."""
    if not movie_doc or int(movie_doc.get('is_series') or 0) == 1:
        return []

    tid = movie_doc.get('tmdb_id')
    base = _base_dedup_title(movie_doc.get('clean_title') or movie_doc.get('title') or '')
    part = extract_movie_part(movie_doc.get('clean_title') or movie_doc.get('title') or '')
    yr = int(movie_doc.get('release_year') or 0) if movie_doc.get('release_year') else 0

    candidates = []
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            proj = {'_id': 0, 'id': 1, 'clean_title': 1, 'title': 1, 'release_year': 1, 'tmdb_id': 1, 'quality': 1, 'file_size': 1, 'duration': 1, 'target_msg_id': 1}
            if tid:
                candidates = list(col.find({'is_series': 0, 'tmdb_id': int(tid), 'target_msg_id': {'$gt': 0}}, proj))
            if not candidates and base:
                # Use cached catalog movies for fast alias/year matching across copies without full collection scan
                refresh_catalog_cache()
                cand_ids = [
                    m['id'] for m in _CATALOG_CACHE.get('movies', [])
                    if _canonical_work_key({**m, 'is_series': 0}) == ('M_t', base, part, yr)
                ]
                if cand_ids:
                    candidates = list(col.find({'id': {'$in': cand_ids}}, proj))
        except Exception:
            candidates = []
    else:
        try:
            conn = get_connection()
            cursor = conn.cursor()
            if tid:
                cursor.execute("""
                    SELECT id, clean_title, title, release_year, tmdb_id, quality, file_size, duration, target_msg_id
                    FROM media_items
                    WHERE is_series = 0 AND tmdb_id = ? AND target_msg_id > 0
                """, (int(tid),))
                candidates = [dict(r) for r in cursor.fetchall()]
            elif base:
                sql = "SELECT id, clean_title, title, release_year, tmdb_id, quality, file_size, duration, target_msg_id FROM media_items WHERE is_series = 0 AND target_msg_id > 0"
                params = []
                if yr:
                    sql += " AND release_year = ?"
                    params.append(yr)
                cursor.execute(sql, params)
                candidates = [
                    dict(r) for r in cursor.fetchall()
                    if _canonical_work_key({**dict(r), 'is_series': 0}) == ('M_t', base, part, yr)
                ]
            conn.close()
        except Exception:
            candidates = []

    if not any(c.get('id') == movie_doc.get('id') for c in candidates):
        candidates.append(movie_doc)

    # Deduplicate identical quality slots (keep largest file_size / matching current id)
    best_by_q = {}
    for c in candidates:
        q_norm = str(c.get('quality') or 'HD').strip().upper()
        cur_id = int(c.get('id') or 0)
        pref = (
            1 if cur_id == int(movie_doc.get('id') or 0) else 0,
            int(c.get('file_size') or 0),
            cur_id,
        )
        if q_norm not in best_by_q or pref > best_by_q[q_norm][0]:
            best_by_q[q_norm] = (pref, c)

    ranked = sorted(
        [v[1] for v in best_by_q.values()],
        key=lambda x: (_quality_rank(x.get('quality')), int(x.get('file_size') or 0), int(x.get('id') or 0)),
        reverse=True,
    )
    return [_format_variant_entry(c) for c in ranked]


def get_movie_by_id(item_id: int, include_variants: bool = False):
    doc = None
    mdb = get_mongo_db()
    if mdb is not None:
        try:
            doc = mdb['media_items'].find_one({'id': item_id})
        except Exception:
            doc = None

    if doc is None:
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
            SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
                   description, release_year, rating, genres, quality, file_size, duration,
                   is_series, series_title, season_num, episode_num, is_transferred, target_msg_id, tmdb_id,
                   director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
            FROM media_items WHERE id = ?
            """, (item_id,))
            row = cursor.fetchone()
            conn.close()
            if row:
                doc = dict(row)
        except Exception:
            doc = None

    if not doc:
        return None
    formatted = format_movie_for_api(doc)
    if include_variants:
        formatted['variants'] = get_movie_variants(doc)
    return formatted

def _dedup_featured_docs(docs: list, limit: int) -> list:
    picked = []
    seen_keys = set()
    for d in docs:
        wkey = _canonical_work_key(d)
        if wkey in seen_keys:
            continue
        seen_keys.add(wkey)
        picked.append(d)
        if len(picked) >= limit:
            break
    return picked


def get_featured_movies(limit: int = 6) -> list:
    """
    Fetches the highest rated unique published & transferred movies with real TMDB poster & backdrop for the top carousel.
    """
    now = time.time()
    if _FEATURED_CACHE["data"] is not None and (now - _FEATURED_CACHE["ts"]) < 60.0 and len(_FEATURED_CACHE["data"]) >= limit:
        return list(_FEATURED_CACHE["data"])[:limit]

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            col = mdb['media_items']
            fetch_n = max(limit * 8, 48)
            docs = list(col.find({
                'status': 'published',
                'is_transferred': 1,
                'target_msg_id': {'$gt': 0},
                'is_series': 0,
                'vote_count': {'$gte': 200},
                'backdrop_url': {'$nin': [None, '']},
                'poster_url': {'$nin': [None, '']},
                'description': {'$nin': [None, '']},
            }).sort([('rating', -1), ('id', -1)]).limit(fetch_n))
            docs = [d for d in docs if str(d.get('poster_url') or '').startswith('https://image.tmdb.org/')]
            picked = _dedup_featured_docs(docs, limit)

            if len(picked) < limit:
                existing_ids = [d.get('id') for d in picked]
                extra = list(col.find({
                    'status': 'published',
                    'is_transferred': 1,
                    'target_msg_id': {'$gt': 0},
                    'is_series': 0,
                    'id': {'$nin': existing_ids},
                    'poster_url': {'$nin': [None, '']},
                }).sort([('rating', -1), ('id', -1)]).limit(fetch_n))
                picked = _dedup_featured_docs(picked + extra, limit)

            if len(picked) < limit:
                existing_ids = [d.get('id') for d in picked]
                extra2 = list(col.find({
                    'status': 'published',
                    'is_transferred': 1,
                    'target_msg_id': {'$gt': 0},
                    'is_series': 0,
                    'id': {'$nin': existing_ids},
                }).sort([('id', -1)]).limit(fetch_n))
                picked = _dedup_featured_docs(picked + extra2, limit)

            res = [format_movie_for_api(d) for d in picked[:limit]]
            with _STATS_LOCK:
                _FEATURED_CACHE["data"] = list(res)
                _FEATURED_CACHE["ts"] = time.time()
            return res
        except Exception as e:
            print(f"MongoDB get_featured_movies error: {e}")

    # SQLite fallback
    try:
        conn = get_connection()
        cursor = conn.cursor()
        fetch_n = max(limit * 8, 48)
        cursor.execute("""
        SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
               description, release_year, rating, genres, quality, file_size, duration,
               is_series, series_title, is_transferred, target_msg_id, tmdb_id,
               director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
        FROM media_items 
        WHERE is_series = 0 AND is_transferred = 1 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
          AND poster_url IS NOT NULL AND poster_url != ''
          AND backdrop_url IS NOT NULL AND backdrop_url != ''
        ORDER BY (CASE WHEN vote_count >= 200 THEN 1 ELSE 0 END) DESC, rating DESC, vote_count DESC, id DESC
        LIMIT ?
        """, (fetch_n,))
        rows = _dedup_featured_docs([dict(r) for r in cursor.fetchall()], limit)

        if len(rows) < limit:
            existing_ids = {r['id'] for r in rows}
            cursor.execute("""
            SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url, 
                   description, release_year, rating, genres, quality, file_size, duration,
                   is_series, series_title, is_transferred, target_msg_id, tmdb_id,
                   director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
            FROM media_items 
            WHERE is_series = 0 AND is_transferred = 1 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
            ORDER BY (CASE WHEN poster_url IS NOT NULL AND poster_url != '' THEN 1 ELSE 0 END) DESC, rating DESC, id DESC LIMIT ?
            """, (fetch_n,))
            cand_rows = [dict(r) for r in cursor.fetchall() if r['id'] not in existing_ids]
            rows = _dedup_featured_docs(rows + cand_rows, limit)
        conn.close()

        return [format_movie_for_api(r) for r in rows[:limit]]
    except Exception:
        return []

def get_genres_summary() -> list:
    """
    Returns prominent movie genres with counts (cached 60s, single $facet query on MongoDB).
    """
    now = time.time()
    if _GENRES_CACHE["data"] is not None and (now - _GENRES_CACHE["ts"]) < 60.0:
        return list(_GENRES_CACHE["data"])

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
            facets = {
                f"g_{idx}": [
                    {'$match': {'genres': {'$regex': g}}},
                    {'$count': 'cnt'},
                ]
                for idx, g in enumerate(standard_genres)
            }
            agg_res = list(col.aggregate([
                {'$match': {'is_series': 0, 'genres': {'$nin': [None, '']}}},
                {'$facet': facets},
            ], maxTimeMS=4000))
            if agg_res:
                doc = agg_res[0]
                for idx, g in enumerate(standard_genres):
                    arr = doc.get(f"g_{idx}") or []
                    cnt = int(arr[0]['cnt']) if arr else 0
                    if cnt > 0:
                        results.append({"genre": g, "count": cnt})
                results.sort(key=lambda x: x['count'], reverse=True)
                with _STATS_LOCK:
                    _GENRES_CACHE["data"] = list(results)
                    _GENRES_CACHE["ts"] = time.time()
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
        with _STATS_LOCK:
            _GENRES_CACHE["data"] = list(results)
            _GENRES_CACHE["ts"] = time.time()
        return results
    except Exception:
        return [{"genre": g, "count": 0} for g in standard_genres[:6]]


def get_available_genres() -> list:
    return get_genres_summary()

def get_similar_media(item_id: int, limit: int = 8) -> list:
    """Returns similar published & deduplicated media items matching primary genres and type."""
    base = get_movie_by_id(item_id)
    if not base:
        return []
    genres = base.get('genres') or []
    is_series = base.get('is_series', 0)
    first_genre = genres[0] if genres else None
    base_key = _canonical_work_key(base)
    fetch_lim = max(limit * 6, 32)

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            q = {
                'id': {'$ne': int(item_id)},
                'is_series': is_series,
                'is_transferred': 1,
                'target_msg_id': {'$gt': 0},
                '$or': [{'status': {'$exists': False}}, {'status': None}, {'status': 'published'}],
            }
            if base.get('tmdb_id'):
                q['tmdb_id'] = {'$ne': int(base['tmdb_id'])}
            if first_genre:
                q['genres'] = {'$regex': re.escape(first_genre), '$options': 'i'}
            docs = list(mdb['media_items'].find(q).sort([('rating', -1), ('id', -1)]).limit(fetch_lim))
            deduped = [d for d in _dedup_ranked_media_rows(docs) if _canonical_work_key(d) != base_key][:limit]
            return [_finalize_collapsed_list_item(d) for d in deduped]
        except Exception:
            pass

    try:
        conn = get_connection()
        cursor = conn.cursor()
        if first_genre:
            cursor.execute("""
                SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url,
                       description, release_year, rating, genres, quality, file_size, duration,
                       is_series, series_title, is_transferred, target_msg_id, tmdb_id,
                       director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
                FROM media_items
                WHERE id != ? AND is_series = ? AND is_transferred = 1 AND target_msg_id > 0 AND genres LIKE ?
                  AND (status IS NULL OR status = 'published')
                ORDER BY (CASE WHEN rating IS NOT NULL THEN rating ELSE 0 END) DESC, id DESC
                LIMIT ?
            """, (int(item_id), is_series, f"%{first_genre}%", fetch_lim))
        else:
            cursor.execute("""
                SELECT id, title, clean_title, arabic_title, poster_url, backdrop_url,
                       description, release_year, rating, genres, quality, file_size, duration,
                       is_series, series_title, is_transferred, target_msg_id, tmdb_id,
                       director, cast_json, english_description, channel_id, is_cartoon, status, age_rating, language
                FROM media_items
                WHERE id != ? AND is_series = ? AND is_transferred = 1 AND target_msg_id > 0 AND (status IS NULL OR status = 'published')
                ORDER BY id DESC LIMIT ?
            """, (int(item_id), is_series, fetch_lim))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        deduped = [r for r in _dedup_ranked_media_rows(rows) if _canonical_work_key(r) != base_key][:limit]
        return [_finalize_collapsed_list_item(r) for r in deduped]
    except Exception:
        return []

def get_available_years(limit: int = 25) -> list:
    now = time.time()
    if _YEARS_CACHE["data"] is not None and (now - _YEARS_CACHE["ts"]) < 60.0:
        return list(_YEARS_CACHE["data"])[:limit]

    mdb = get_mongo_db()
    if mdb is not None:
        try:
            yrs = mdb['media_items'].distinct('release_year', {'release_year': {'$gt': 1950}})
            res = sorted([int(y) for y in yrs if y], reverse=True)
            with _STATS_LOCK:
                _YEARS_CACHE["data"] = list(res)
                _YEARS_CACHE["ts"] = time.time()
            return res[:limit]
        except Exception:
            pass
    try:
        conn = get_connection()
        c = conn.cursor()
        c.execute("SELECT DISTINCT release_year FROM media_items WHERE release_year IS NOT NULL AND release_year > 1950 ORDER BY release_year DESC LIMIT ?", (limit,))
        yrs = [int(r[0]) for r in c.fetchall() if r[0]]
        conn.close()
        with _STATS_LOCK:
            _YEARS_CACHE["data"] = list(yrs)
            _YEARS_CACHE["ts"] = time.time()
        return yrs
    except Exception:
        return []

if __name__ == "__main__":
    init_db()
    print("Database schema initialized!")
    print(get_stats())
