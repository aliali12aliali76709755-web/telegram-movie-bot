import concurrent.futures
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

dir_path = os.path.dirname(os.path.abspath(__file__))
if dir_path not in sys.path:
    sys.path.append(dir_path)

import database


def _load_tmdb_keys() -> list:
    raw = os.environ.get('TMDB_API_KEYS', '') or os.environ.get('TMDB_API_KEY', '')
    return [k.strip() for k in raw.split(',') if k.strip()]


TMDB_KEYS = _load_tmdb_keys()
TMDB_IMAGE_BASE_POSTER = "https://image.tmdb.org/t/p/w500"
TMDB_IMAGE_BASE_BACKDROP = "https://image.tmdb.org/t/p/w1280"
TMDB_IMAGE_BASE_PROFILE = "https://image.tmdb.org/t/p/w185"

TMDB_GENRES = {
    28: "أكشن",
    12: "مغامرة",
    16: "رسوم متحركة",
    35: "كوميديا",
    80: "جريمة",
    99: "وثائقي",
    18: "دراما",
    10751: "عائلي",
    14: "فانتازيا",
    36: "تاريخ",
    27: "رعب",
    10402: "موسيقى",
    9648: "غموض",
    10749: "رومانسي",
    878: "خيال علمي",
    10770: "تلفزيوني",
    53: "إثارة",
    10752: "حرب",
    37: "غرب أمريكي",
    10759: "أكشن ومغامرة",
    10762: "أطفال",
    10763: "أخبار",
    10764: "واقعي",
    10765: "خيال علمي وفانتازيا",
    10766: "مسلسلات طويلة",
    10767: "حواري",
    10768: "حرب وسياسة",
}

_EMOJI_RE = re.compile(
    r'[\u2600-\u27bf\u2300-\u23ff\U0001f1e0-\U0001faff\U00010000-\U0010ffff]+'
)

_SPAM_TAG_PATTERNS = [
    r'\[[^\]]*(?:@|UCVERSE|DAMIEN|Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|\*+)[^\]]*\]',
    r'\([^\)]*(?:Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM)[^\)]*\)',
    r'\[(?:1080p|720p|480p|360p|4k|2160p|webrip|web-dl|bluray|hdrip|brrip|dvdrip|hd|fhd)[^\]]*\]',
    r'\[\s*\]',
    r'@\w+',
    r'https?://\S+',
    r't\.me/\S+',
    r'\b(?:FaselHD|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|Akwam|UCVERSE|DAMIEN)\b(?:\.\w+)?',
    r'(?:فاصل\s*إعلاني|فاصل\s*اتش\s*دي|ايجي\s*بست|ماي\s*سيما|وي\s*سيما|عرب\s*سيد|سيما\s*فور\s*يو|شاهد\s*فور\s*يو|أكوام|اكوام)',
]

_VIDEO_EXT_RE = re.compile(r'\.(?:mp4|mkv|avi|mov|wmv|flv|webm)\b', re.I)

_QUALITY_NOISE_RE = re.compile(
    r'\b(?:(?:2160|1080|720|480|360|240)\s*p|[248]k|hd\s*(?:720|1080|480|360)\s*p?|hd|fhd|uhd|bluray|blu-ray|web-dl|webdl|webrip|hdrip|bdrip|brrip|dvdrip|dvd|hdtv|web|x264|x265|hevc|aac|h264|h265|\d+\s*fps)\b',
    re.I,
)

_AR_NOISE_WORDS_RE = re.compile(
    r'(?:^|\s)(?:مترجم(?:ة)?|مدبلج(?:ة)?|كامل(?:ة)?|اون\s*لاين|اونلاين|حصريا|حصري|نسخة\s+اصلية|نسخة|جودة\s+عالية|#?الجودة|#?جودة|عالية|متوسطة|منخفضة|فائقة|فلر|مصري|بالعربي)(?=\s|$)',
    re.I,
)

_IGNORED_PLACEHOLDER_TITLES = {
    'بدون عنوان', 'فيلم', 'فلم', 'مسلسل', 'نسخة مترجمة', 'مترجم', 'مدبلج',
    'الرومنسيه', 'الرومانسية', 'الاكشن والكوميديا', 'اكشن', 'دراما', 'رعب', 'كوميديا',
}

_LEADING_LABEL_RE = re.compile(
    r'^(?:فيلم|فلم|مسلسل|سلسلة|انمي|أنمي|كرتون|مشاهدة|تحميل|watch|stream|download)\s*(?:كوري|تركي|أجنبي|اجنبي|عربي|هندي|كرتون|أنمي|انمي)?\s*[:\-–—]?\s*',
    re.I,
)

_SPAM_DESC_PATTERNS = [
    re.compile(r'https?://\S+', re.I),
    re.compile(r'\bt\.me/\S+', re.I),
    re.compile(r'\bwww\.[a-z0-9.-]+\.[a-z]{2,}\S*', re.I),
    re.compile(r'\b[a-z0-9.-]+\.(?:com|net|org|io|tv|me|cc)\b', re.I),
    re.compile(r'@\w+'),
    re.compile(
        r'(?:FaselHD|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|AKWAM|فاصل\s*إعلاني|فاصل\s*اتش\s*دي|ايجي\s*بست|ماي\s*سيما|وي\s*سيما|سيما\s*فور\s*يو|عرب\s*سيد|شاهد\s*فور\s*يو|أكوام|اكوام)',
        re.I,
    ),
    re.compile(
        r'(?:لمشاهدة\s+أحدث\s+الأفلام|لمشاهدة\s+احدث\s+الافلام|اشترك\s+في\s+القناة|تابعونا\s+على|حصريا\s+على\s+موقع)[^.\n]*',
        re.I,
    ),
]

COMMON_FRANCHISE_MAP = {
    'كيف تدرب تنينك': 'How to Train Your Dragon',
    'عائلة كرودز': 'The Croods',
    'الكرودز': 'The Croods',
    'كرودز': 'The Croods',
    'كاسكو': "The Emperor's New Groove",
    'حياة الامبراطور الجديدة': "The Emperor's New Groove",
    'اليس في بلاد العجائب': 'Alice in Wonderland',
    'اطلانتس': 'Atlantis: The Lost Empire',
    'حياة حشرة': "A Bug's Life",
    'شركة المرعبين': 'Monsters, Inc.',
    'جامعة المرعبين': 'Monsters University',
    'البحث عن نيمو': 'Finding Nemo',
    'البحث عن دوري': 'Finding Dory',
    'خلطة بيطة بالصلصة': 'Ratatouille',
    'راتاتوي': 'Ratatouille',
    'الاسد الملك': 'The Lion King',
    'الجميلة والوحش': 'Beauty and the Beast',
    'علاء الدين': 'Aladdin',
    'مولان': 'Mulan',
    'طرزان': 'Tarzan',
    'بوكاهونتاس': 'Pocahontas',
    'بوكاهونتس': 'Pocahontas',
    'كوكو': 'Coco',
    'موانا': 'Moana',
    'فروزن': 'Frozen',
    'ملكة الثلج': 'Frozen',
    'توي ستوري': 'Toy Story',
    'قصة لعبة': 'Toy Story',
    'حكاية لعبة': 'Toy Story',
    'وال اي': 'WALL-E',
    'قلبا وقالبا': 'Inside Out',
    'لوكا': 'Luca',
    'انكانتو': 'Encanto',
    'رايا وآخر تنين': 'Raya and the Last Dragon',
    'زوتروبوليس': 'Zootopia',
    'زوتوبيا': 'Zootopia',
    'مدغشقر': 'Madagascar',
    'كونغ فو باندا': 'Kung Fu Panda',
    'كونج فو باندا': 'Kung Fu Panda',
    'شريك': 'Shrek',
    'ايس ايج': 'Ice Age',
    'العصر الجليدي': 'Ice Age',
    'انا الحقير': 'Despicable Me',
    'الحقير انا': 'Despicable Me',
    'المينيونز': 'Minions',
    'المتحولون': 'Transformers',
    'فاست اند فيوريس': 'Fast & Furious',
    'المهمة المستحيلة': 'Mission: Impossible',
    'مهمة مستحيلة': 'Mission: Impossible',
    'قراصنة الكاريبي': 'Pirates of the Caribbean',
    'حرب النجوم': 'Star Wars',
    'العاب الجوع': 'The Hunger Games',
    'سيد الخواتم': 'The Lord of the Rings',
    'الهوبيت': 'The Hobbit',
    'ديدبول': 'Deadpool',
    'الرجل الحديدي': 'Iron Man',
    'كابتن امريكا': 'Captain America',
    'المنتقمون': 'The Avengers',
    'افينجرز': 'The Avengers',
    'الرجل العنكبوت': 'Spider-Man',
    'الرجل الخفاش': 'Batman',
    'باتمان': 'Batman',
    'الرجل الخارق': 'Superman',
    'سوبرمان': 'Superman',
    'جوكر': 'Joker',
    'الجوكر': 'Joker',
    'جون ويك': 'John Wick',
    'بلو لوك ناغي': 'Blue Lock: Episode Nagi',
    'بلو لوك': 'Blue Lock',
    'ماتريكس': 'The Matrix',
    'الماتريكس': 'The Matrix',
    'ترمينيتور': 'The Terminator',
    'المبيد': 'The Terminator',
    'تيتانيك': 'Titanic',
    'افاتار': 'Avatar',
    'أفاتار': 'Avatar',
    'انترستيلر': 'Interstellar',
    'بين النجوم': 'Interstellar',
    'انسبشن': 'Inception',
    'استهلال': 'Inception',
    'هاري بوتر': 'Harry Potter',
    'موسم الصيد': 'Open Season',
    'ليلو وستيتش': 'Lilo & Stitch',
    'بيتر بان': 'Peter Pan',
    'الولد الخارق': 'Astro Boy',
    'مذكرات طفل جبان': 'Diary of a Wimpy Kid',
}

_ARABIC_PART_MAP = {
    'الاول': 1, 'الأول': 1,
    'الثاني': 2, 'الثانى': 2,
    'الثالث': 3,
    'الرابع': 4,
    'الخامس': 5,
    'السادس': 6,
    'السابع': 7,
    'الثامن': 8,
    'التاسع': 9,
    'العاشر': 10,
}

_ROMAN_PART_MAP = {
    'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5,
    'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9, 'x': 10,
}

_key_idx = 0


def get_tmdb_key() -> str:
    global _key_idx
    if not TMDB_KEYS:
        TMDB_KEYS.extend(_load_tmdb_keys())
    if not TMDB_KEYS:
        return ""
    k = TMDB_KEYS[_key_idx % len(TMDB_KEYS)]
    _key_idx += 1
    return k


def clean_display_title(raw_title: str) -> str:
    """Cleans markdown, emojis, spam tags, and release/quality noise from a display title."""
    if not raw_title:
        return ""
    text = str(raw_title).strip()
    text = re.sub(r'[\u200e\u200f\u202a-\u202e\ufeff]+', ' ', text)
    text = _EMOJI_RE.sub(' ', text)
    text = re.sub(r'\*{2,}', lambda m: m.group(0) if len(m.group(0)) == 3 and re.search(r'[A-Za-z]\*{3}[A-Za-z]', text) else ' ', text)
    text = text.replace('__', ' ').replace('`', ' ')
    for pat in _SPAM_TAG_PATTERNS:
        text = re.sub(pat, ' ', text, flags=re.I)
    # Strip trailing unclosed bracket/paren fragments such as "[WEBRip] ["
    text = re.sub(r'[\[\(]\s*$', ' ', text)
    text = re.sub(r'^\s*\d{1,3}\.\s+(?=[A-Za-z\u0600-\u06FF])', '', text)
    # Convert dot/underscore release formatting into spaces before stripping video extension (preserve S.W.A.T or Mr.)
    text = _VIDEO_EXT_RE.sub(' ', text)
    text = re.sub(r'(?<=[A-Za-z0-9])\.(?=(?:19\d\d|20[0-3]\d)\b)', ' ', text)
    if '.' in text and text.count('.') >= 2:
        text = re.sub(r'(?<=[A-Za-z0-9])\.(?=[A-Za-z0-9])', ' ', text)
    text = text.replace('_', ' ')
    text = _QUALITY_NOISE_RE.sub(' ', text)
    text = _AR_NOISE_WORDS_RE.sub(' ', text)
    # Remove repeated leading labels such as "فيلم: فيلم ..."
    for _ in range(3):
        stripped = _LEADING_LABEL_RE.sub('', text.strip())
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
    text = re.sub(r'\s+', ' ', text).strip(' -|:.,')
    # Strip trailing empty parens left after year/tag removal
    text = re.sub(r'\(\s*\)\s*$', '', text).strip()
    # Reject purely numeric/year artifacts (e.g. "فيلم كامل مترجم 2015" -> "2015"), while keeping real year-titled films
    if (
        re.fullmatch(r'(?:19\d\d|20\d\d)', text)
        and text not in {'1917', '1984', '2012', '2001', '1900', '1408'}
        and not re.fullmatch(r'(?:19\d\d|20\d\d)', str(raw_title).strip())
    ):
        return ""
    return text


def clean_movie_search_title(raw_title: str) -> str:
    """Produces a clean search title (without year, part labels, or brackets) for TMDB lookup."""
    if not raw_title:
        return ""
    text = clean_display_title(raw_title)
    if not text:
        return ""
    text = re.sub(r'\(\s*(?:19\d\d|20[0-3]\d)\s*\)', ' ', text)
    text = re.sub(r'\[.*?\]', ' ', text)
    text = re.sub(r'\(.*?\)', ' ', text)
    # Strip release year only when non-year title text remains (preserves "1917", "2012", "1984")
    without_years = re.sub(r'\b(?:19\d\d|20[0-3]\d)\b', ' ', text)
    without_years_clean = re.sub(r'[\|\-:\s]+', ' ', without_years).strip()
    if re.search(r'[A-Za-z\u0600-\u06FF]', without_years_clean):
        text = without_years
    else:
        # Keep first numeric title if there's a trailing release year (e.g. "1917 2019" -> "1917")
        yrs = re.findall(r'\b(?:19\d\d|20[0-3]\d)\b', text)
        if len(yrs) >= 2:
            text = yrs[0]
    text = re.sub(
        r'(?:الجزء|الموسم)\s+(?:الاول|الأول|الثاني|الثانى|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|\d+)',
        ' ',
        text,
        flags=re.I,
    )
    text = re.sub(r'\b(?:Part|Season|Vol|Chapter)\s+[0-9ivx]+\b', ' ', text, flags=re.I)
    text = re.sub(r'\bS\d{1,2}\s*E\d{1,2}\b', ' ', text, flags=re.I)
    # Strip trailing standalone resolution numbers (e.g. "Legally Blonde (2001) - 720") when real title precedes them
    text = re.sub(r'(?<=\S)\s*[\-–|]?\s*\b(?:2160|1080|720|480|360|240)\b\s*$', '', text)
    text = re.sub(r'\bm\s+a\.?chine\b', 'Machine', text, flags=re.I)
    text = re.sub(r'[\|\-:]+', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if text.lower() in _IGNORED_PLACEHOLDER_TITLES or re.fullmatch(r'[\[\(〖【\s]*(?:نسخة\s*مترجمة|بدون\s*عنوان)[\]\)〗】\s]*', text):
        return ""
    if re.fullmatch(r'\d+', text) and text not in {'1917', '1984', '2012', '2001', '1900', '1408', '300', '21'}:
        return ""
    return text


def clean_description_text(desc: str) -> str:
    """Removes spam ads, promotional channel links, and URLs from media descriptions."""
    if not desc:
        return ""
    text = str(desc).strip()
    text = re.sub(r'[\u200e\u200f\u202a-\u202e\ufeff]+', ' ', text)
    text = _EMOJI_RE.sub(' ', text)
    text = text.replace('**', ' ').replace('__', ' ').replace('`', ' ')
    for pat in _SPAM_DESC_PATTERNS:
        text = pat.sub(' ', text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip(' -|:\n\r\t')
    # If text contains URL/ad remnant or is too short to be a real synopsis, discard
    if len(text) < 15:
        return ""
    return text


def extract_year_from_text(text: str):
    if not text:
        return None
    matches = re.findall(r'\b(19\d\d|20[0-3]\d)\b', str(text))
    if not matches:
        return None
    # Prefer the last year in title (e.g. "2001: A Space Odyssey (1968)" -> 1968, "Blade Runner 2049 (2017)")
    return int(matches[-1])


def extract_part_number(text: str) -> int:
    if not text:
        return 1
    t = str(text).lower()
    m_ar = re.search(
        r'(?:الجزء|جزء)\s*(الاول|الأول|الثاني|الثانى|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|\d+)',
        t,
    )
    if m_ar:
        val = m_ar.group(1)
        return _ARABIC_PART_MAP.get(val, int(val) if val.isdigit() else 1)

    m_en = re.search(r'\b(?:part|chapter|vol|volume)\.?\s*([0-9]+|[ivx]+)\b', t, re.I)
    if m_en:
        val = m_en.group(1).lower()
        return _ROMAN_PART_MAP.get(val, int(val) if val.isdigit() else 1)

    # Trailing roman numeral at end of title (e.g. "Rocky II", "Taxi III")
    m_rom = re.search(r'\b(ii|iii|iv|v|vi|vii|viii)\b\s*$', t, re.I)
    if m_rom:
        return _ROMAN_PART_MAP.get(m_rom.group(1).lower(), 1)

    # Standalone sequel digit (exclude years and resolutions)
    cleaned_no_year = re.sub(r'\b(?:19\d\d|20[0-3]\d)\b', ' ', t)
    m_digit = re.search(r'(?<!^)\b([2-9])\b(?!\s*(?:p|k|fps|bit|min|hr|gb|mb|hours|days|years|seconds))', cleaned_no_year)
    if m_digit:
        return int(m_digit.group(1))
    return 1


def generate_candidate_queries(raw_title: str) -> list:
    """
    Generates ordered, safe TMDB search variants from most specific to clean bilingual alternatives.
    Never generates single-character/tiny ambiguous truncations that cause false matches.
    """
    display_clean = clean_display_title(raw_title)
    clean_q = clean_movie_search_title(raw_title)
    if not clean_q:
        return []

    candidates = [clean_q]
    # Also try stripping trailing " 1" for part-1 titles (e.g. "Extraction 1" -> "Extraction", "Chucky 1" -> "Chucky")
    if re.search(r'\s+1$', clean_q):
        candidates.append(re.sub(r'\s+1$', '', clean_q).strip())

    # Preserve sequel digit if clean_movie_search_title kept it or if raw_title had Arabic part
    part_num = extract_part_number(display_clean or raw_title)

    # Check franchise mappings
    norm_q = re.sub(r'[أإآا]', 'ا', clean_q).lower()
    for ar_k, en_v in COMMON_FRANCHISE_MAP.items():
        ar_k_norm = re.sub(r'[أإآا]', 'ا', ar_k).lower()
        if ar_k_norm in norm_q:
            candidates.append(f"{en_v} {part_num}" if part_num >= 2 else en_v)
            if en_v not in candidates:
                candidates.append(en_v)
            break

    if hasattr(database, 'map_arabic_query'):
        try:
            for mapped in database.map_arabic_query(clean_q):
                if mapped:
                    candidates.append(f"{mapped} {part_num}" if part_num >= 2 else mapped)
                    candidates.append(mapped)
        except Exception:
            pass

    # Split mixed English and Arabic queries cleanly
    en_words = re.findall(r"[a-zA-Z0-9']+", clean_q)
    ar_words = re.findall(r'[\u0600-\u06FF0-9]+', clean_q)

    en_phrase = " ".join(en_words).strip()
    ar_phrase = " ".join(ar_words).strip()
    if en_phrase and len(re.sub(r'[^a-zA-Z]', '', en_phrase)) >= 2:
        candidates.append(en_phrase)
    if ar_phrase and len(re.sub(r'[^\u0600-\u06FF]', '', ar_phrase)) >= 3 and len(ar_words) >= 2:
        candidates.append(ar_phrase)

    # Hamza normalization
    norm_hamza = re.sub(r'[أإآ]', 'ا', clean_q)
    if norm_hamza != clean_q:
        candidates.append(norm_hamza)

    seen = set()
    result = []
    for c in candidates:
        c_clean = re.sub(r'\s+', ' ', c).strip()
        if (
            c_clean
            and len(c_clean) >= 2
            and (not re.fullmatch(r'\d+', c_clean) or c_clean in {'1917', '1984', '2012', '2001', '1900', '1408', '300', '21'})
            and c_clean.lower() not in seen
        ):
            seen.add(c_clean.lower())
            result.append(c_clean)

    return result


def _tmdb_get_json(url: str, timeout: int = 8):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                retry_after = float(e.headers.get('Retry-After', 1.2) or 1.2)
                time.sleep(min(3.0, max(0.5, retry_after)))
                continue
            raise
        except Exception:
            if attempt == 0:
                time.sleep(0.4)
                continue
            raise


def query_tmdb_api(query_str: str, year: int = None, language: str = 'ar', is_series: bool = False):
    key = get_tmdb_key()
    if not key or not query_str:
        return []
    endpoint = "tv" if is_series else "movie"
    url = (
        f"https://api.themoviedb.org/3/search/{endpoint}"
        f"?api_key={key}&query={urllib.parse.quote(query_str)}&language={language}"
    )
    if year:
        year_param = "first_air_date_year" if is_series else "year"
        url += f"&{year_param}={int(year)}"
    try:
        data = _tmdb_get_json(url, timeout=6)
        return data.get('results', []) or []
    except Exception:
        return []


def _norm_compare_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r'[أإآ]', 'ا', s).replace('ة', 'ه').replace('ى', 'ي')
    s_no_yr = re.sub(r'\b(?:19\d\d|20[0-3]\d)\b', ' ', s)
    if re.search(r'[A-Za-z\u0600-\u06FF]', s_no_yr):
        s = s_no_yr
    s = re.sub(r'[^\w\s\u0600-\u06FF]', ' ', s.lower())
    return re.sub(r'\s+', ' ', s).strip()


def _title_similarity(query_variants: list, cand: dict, is_series: bool) -> float:
    cand_titles = [
        cand.get('name' if is_series else 'title') or '',
        cand.get('original_name' if is_series else 'original_title') or '',
    ]
    cand_norms = [_norm_compare_text(ct) for ct in cand_titles if ct]
    if not cand_norms:
        return 0.0

    best = 0.0
    for q in query_variants:
        qn = _norm_compare_text(q)
        if not qn:
            continue
        q_tokens = set(t for t in qn.split() if len(t) >= 2)
        for cn in cand_norms:
            if not cn:
                continue
            if qn == cn:
                return 1.0
            seq = difflib.SequenceMatcher(None, qn, cn).ratio()
            c_tokens = set(t for t in cn.split() if len(t) >= 2)
            tok_ov = 0.0
            if q_tokens and c_tokens:
                inter = len(q_tokens & c_tokens)
                tok_ov = inter / max(len(q_tokens), len(c_tokens))
                if q_tokens.issubset(c_tokens) or c_tokens.issubset(q_tokens):
                    tok_ov = max(tok_ov, 0.85 * (min(len(q_tokens), len(c_tokens)) / max(len(q_tokens), len(c_tokens))))
            best = max(best, seq, tok_ov)
    return best


def _score_tmdb_candidate(
    cand: dict,
    query_variants: list,
    expected_year: int = None,
    expected_part: int = 1,
    is_series: bool = False,
    is_cartoon: bool = False,
) -> float:
    """
    Validates and scores a TMDB search result against title, year, part number, and type.
    Returns -1.0 if the candidate fails hard validation rules.
    """
    title_a = (cand.get('name' if is_series else 'title') or '').strip()
    title_b = (cand.get('original_name' if is_series else 'original_title') or '').strip()
    if not title_a and not title_b:
        return -1.0

    # Reject pure 4-digit year titles (e.g. movie literally named "2008" or "2015") when query has letters
    has_letters = any(re.search(r'[a-zA-Z\u0600-\u06FF]', q) for q in query_variants)
    if has_letters and (re.fullmatch(r'(?:19\d\d|20[0-3]\d)', title_a) or re.fullmatch(r'(?:19\d\d|20[0-3]\d)', title_b)):
        return -1.0

    date_str = cand.get('first_air_date' if is_series else 'release_date') or ''
    cand_year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None

    if expected_year is not None:
        if cand_year is None:
            return -1.0
        year_diff = abs(cand_year - int(expected_year))
        if year_diff > 1:
            return -1.0
    else:
        year_diff = None

    sim = _title_similarity(query_variants, cand, is_series=is_series)
    # Allow iconic prefix/franchise matches when exact release year & high TMDB vote count corroborate it
    # (e.g. "Dr Strangelove (1964)" -> "Dr. Strangelove or: How I Learned...", "The Hobbit 3 (2014)" -> "The Hobbit: Battle...")
    votes = int(cand.get('vote_count') or 0)
    prefix_corroborated = False
    if sim < 0.52 and year_diff == 0 and votes >= 150:
        for q in query_variants:
            qn_words = [w for w in _norm_compare_text(q).split() if not w.isdigit()]
            for ct in (title_a, title_b):
                cn_words = [w for w in _norm_compare_text(ct).split() if not w.isdigit()]
                if not qn_words or not cn_words:
                    continue
                if len(qn_words) >= 2 and cn_words[:len(qn_words)] == qn_words:
                    prefix_corroborated = True
                    break
                if qn_words[0] == cn_words[0] and len(qn_words[0]) >= 4 and set(qn_words).issubset(set(cn_words)):
                    prefix_corroborated = True
                    break
                if len(cn_words) <= len(qn_words) and cn_words == qn_words[:len(cn_words)] and len(cn_words[0]) >= 4:
                    prefix_corroborated = True
                    break
            if prefix_corroborated:
                break
        if prefix_corroborated:
            sim = max(sim, 0.72)

    if sim < 0.52:
        return -1.0

    score = sim * 70.0

    # Year bonus / slight 1-year tolerance penalty
    if year_diff == 0:
        score += 30.0
    elif year_diff == 1:
        score -= 5.0

    # Part / sequel consistency check
    cand_part = max(extract_part_number(title_a), extract_part_number(title_b))
    if expected_part >= 2:
        if cand_part == expected_part:
            score += 20.0
        elif year_diff == 0 and (prefix_corroborated or votes >= 500):
            score += 10.0
        elif year_diff == 0:
            score += 5.0
        else:
            # Explicit sequel query should not match Part 1 unless year matches exactly
            return -1.0
    elif cand_part >= 2 and expected_part == 1:
        score -= 20.0

    # Cartoon / Animation genre check
    genre_ids = set(cand.get('genre_ids') or [])
    if is_cartoon:
        if 16 in genre_ids:
            score += 18.0
        elif 10751 in genre_ids:
            score += 6.0
        else:
            score -= 18.0

    # Popularity/vote tie-breaker (bounded so obscure 1937 films don't beat main works, nor vice versa)
    if votes >= 50:
        score += min(8.0, votes / 500.0)
    elif votes <= 2 and sim < 0.92:
        score -= 10.0

    return score if score >= 52.0 else -1.0


def _pick_best_tmdb_candidate(
    query_variants: list,
    results: list,
    expected_year: int = None,
    expected_part: int = 1,
    is_series: bool = False,
    is_cartoon: bool = False,
):
    best_cand = None
    best_score = -1.0
    for cand in (results or [])[:10]:
        sc = _score_tmdb_candidate(
            cand,
            query_variants=query_variants,
            expected_year=expected_year,
            expected_part=expected_part,
            is_series=is_series,
            is_cartoon=is_cartoon,
        )
        if sc > best_score:
            best_score = sc
            best_cand = cand
    return best_cand, best_score


def _extract_cast_and_director(details: dict, en_details: dict, is_series: bool):
    # Director / Creator
    directors = []
    for src in (details, en_details):
        if not src:
            continue
        if is_series:
            creators = [c.get('name') for c in (src.get('created_by') or []) if c.get('name')]
            if creators:
                directors = creators
                break
            crew = (src.get('aggregate_credits') or src.get('credits') or {}).get('crew') or []
            dirs = [c.get('name') for c in crew if c.get('name') and 'Direct' in str(c.get('jobs', []) or c.get('job', ''))]
            if dirs:
                directors = dirs
                break
        else:
            crew = (src.get('credits') or {}).get('crew') or []
            dirs = [c.get('name') for c in crew if c.get('name') and c.get('job') == 'Director']
            if dirs:
                directors = dirs
                break
    director_str = ", ".join(dict.fromkeys(directors[:2]))

    # Cast: up to 10 members with real TMDB profile_path ONLY
    raw_cast = []
    for src in (details, en_details):
        if not src:
            continue
        cred = src.get('aggregate_credits') or src.get('credits') or {}
        if cred.get('cast'):
            raw_cast = cred['cast'][:10]
            break

    cast_list = []
    for c in raw_cast:
        c_name = (c.get('name') or '').strip()
        if not c_name:
            continue
        profile_path = (c.get('profile_path') or '').strip()
        profile_url = (
            f"{TMDB_IMAGE_BASE_PROFILE}{profile_path}"
            if profile_path.startswith('/')
            else ""
        )
        char_name = ""
        if c.get('roles') and isinstance(c['roles'], list):
            char_name = (c['roles'][0].get('character') or '').strip()
        else:
            char_name = (c.get('character') or '').strip()

        cast_list.append({
            "name": c_name,
            "character": char_name,
            "profile_url": profile_url,
        })

    return director_str, cast_list


def fetch_from_tmdb(
    query_title: str,
    is_series: bool = False,
    year: int = None,
    is_cartoon: bool = False,
):
    """
    Searches TMDB for a movie or TV series using strict title+year+part+type validation.
    Returns rich metadata dict (including full Arabic/English overviews, cast with profile_url, director) or None.
    """
    if not query_title or not get_tmdb_key():
        return None

    display_clean = clean_display_title(query_title)
    candidates = generate_candidate_queries(query_title)
    if not candidates:
        return None

    extracted_year = int(year) if year else extract_year_from_text(query_title)
    expected_part = extract_part_number(display_clean or query_title)
    cartoon_hint = is_cartoon or bool(re.search(r'(?:كرتون|أنمي|انمي|animation|anime)', query_title, re.I))

    best_match = None
    best_score = -1.0

    for q in candidates:
        has_ar = bool(re.search(r'[\u0600-\u06FF]', q))
        langs = ('ar', 'en-US') if has_ar else ('en-US',)
        for y in ([extracted_year, None] if extracted_year else [None]):
            for lang in langs:
                results = query_tmdb_api(q, year=y, language=lang, is_series=is_series)
                if results:
                    cand, sc = _pick_best_tmdb_candidate(
                        candidates,
                        results,
                        expected_year=extracted_year,
                        expected_part=expected_part,
                        is_series=is_series,
                        is_cartoon=cartoon_hint,
                    )
                    if cand is not None and sc > best_score:
                        best_match = cand
                        best_score = sc
                        if sc >= 92.0:
                            break
            if best_match is not None and best_score >= 92.0:
                break
        if best_match is not None and best_score >= 92.0:
            break

    if not best_match:
        return None

    tmdb_id = best_match.get('id')
    if not tmdb_id:
        return None

    return fetch_tmdb_by_id(
        int(tmdb_id),
        is_series=is_series,
        expected_year=extracted_year,
        is_cartoon=cartoon_hint,
        fallback_match=best_match,
        expected_title=query_title,
    )


def verify_tmdb_title_match(raw_title: str, tmdb_doc: dict, is_series: bool = False) -> bool:
    """Ensures a TMDB payload actually matches the catalog item title rather than a random year collision."""
    if not raw_title or not tmdb_doc:
        return False
    display_clean = clean_display_title(raw_title)
    if not display_clean or 'بدون عنوان' in display_clean:
        return False
    variants = generate_candidate_queries(raw_title)
    if not variants:
        return False
    cand_doc = {
        'title': tmdb_doc.get('title') or tmdb_doc.get('arabic_title') or '',
        'original_title': tmdb_doc.get('original_title') or tmdb_doc.get('clean_title') or '',
        'name': tmdb_doc.get('name') or tmdb_doc.get('arabic_title') or '',
        'original_name': tmdb_doc.get('original_name') or tmdb_doc.get('clean_title') or '',
    }
    sim = _title_similarity(variants, cand_doc, is_series=is_series)
    if sim >= 0.45:
        return True
    # Allow corroborated prefix matches (e.g. "Dr Strangelove" in "Dr. Strangelove or: ...", "Goal The Dream Begins" in "Goal!")
    for q in variants:
        qw = [w for w in _norm_compare_text(q).split() if not w.isdigit()]
        if not qw:
            continue
        for ct in cand_doc.values():
            cw = [w for w in _norm_compare_text(ct).split() if not w.isdigit()]
            if not cw:
                continue
            if (len(qw) >= 2 and cw[:len(qw)] == qw) or (len(cw[0]) >= 4 and cw == qw[:len(cw)]):
                return True
    return False


def fetch_tmdb_by_id(
    tmdb_id: int,
    is_series: bool = False,
    expected_year: int = None,
    is_cartoon: bool = False,
    fallback_match: dict = None,
    expected_title: str = None,
):
    """Fetches full Arabic/English TMDB metadata and cast profile photos for a known tmdb_id."""
    if not tmdb_id or not get_tmdb_key():
        return None
    best_match = fallback_match or {}
    endpoint = "tv" if is_series else "movie"
    append_credits = "aggregate_credits" if is_series else "credits"
    key = get_tmdb_key()

    details = {}
    en_details = {}
    try:
        details = _tmdb_get_json(
            f"https://api.themoviedb.org/3/{endpoint}/{int(tmdb_id)}?api_key={key}&language=ar&append_to_response={append_credits}",
            timeout=8,
        )
    except Exception:
        details = {}

    try:
        en_details = _tmdb_get_json(
            f"https://api.themoviedb.org/3/{endpoint}/{int(tmdb_id)}?api_key={key}&language=en-US&append_to_response={append_credits},images&include_image_language=en,null,ja,ko,tr,hi,zh,fr,es,de,it,ru,ar",
            timeout=8,
        )
    except Exception:
        en_details = {}

    if not details and not en_details:
        return None

    if expected_title:
        probe_doc = en_details or details
        if not verify_tmdb_title_match(expected_title, probe_doc, is_series=is_series):
            # Also allow Arabic title comparison when details has Arabic title
            if not (details and verify_tmdb_title_match(expected_title, details, is_series=is_series)):
                return None

    title_key = 'name' if is_series else 'title'
    orig_key = 'original_name' if is_series else 'original_title'
    date_key = 'first_air_date' if is_series else 'release_date'

    ar_title_raw = (details.get(title_key) or best_match.get(title_key) or '').strip()
    en_title_raw = (en_details.get(title_key) or '').strip()
    orig_title_raw = (
        en_details.get(orig_key)
        or details.get(orig_key)
        or best_match.get(orig_key)
        or en_title_raw
        or ar_title_raw
    ).strip()

    # Avoid replacing a Latin/Arabic title with random CJK characters when English title exists
    if ar_title_raw and re.search(r'[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]', ar_title_raw):
        ar_title = en_title_raw or orig_title_raw
    else:
        ar_title = ar_title_raw or en_title_raw

    clean_title = en_title_raw or orig_title_raw or ar_title

    ar_overview = clean_description_text(details.get('overview') or best_match.get('overview') or '')
    en_overview = clean_description_text(en_details.get('overview') or '')
    final_overview = ar_overview if ar_overview else en_overview

    orig_lang = (en_details.get('original_language') or details.get('original_language') or '').strip().lower()

    def _select_original_poster_path() -> str:
        posters_pool = (en_details.get('images') or {}).get('posters') or []
        if posters_pool and isinstance(posters_pool, list):
            def _poster_rank(p: dict) -> tuple:
                iso = (p.get('iso_639_1') or '').strip().lower()
                votes = float(p.get('vote_average') or 0)
                cnt = int(p.get('vote_count') or 0)
                if orig_lang == 'ar':
                    lang_pri = 4 if iso == 'ar' else (3 if iso in ('', 'null') else (2 if iso == 'en' else 1))
                else:
                    # Strictly prefer original / English / textless posters; push Arabic localized posters to last resort
                    if iso and orig_lang and iso == orig_lang:
                        lang_pri = 4
                    elif iso == 'en':
                        lang_pri = 3
                    elif not iso:
                        lang_pri = 2
                    elif iso == 'ar':
                        lang_pri = 0
                    else:
                        lang_pri = 1
                return (lang_pri, cnt > 0, votes, cnt)

            best_p = max(posters_pool, key=_poster_rank)
            if best_p.get('file_path'):
                return best_p['file_path']

        if orig_lang == 'ar':
            return details.get('poster_path') or en_details.get('poster_path') or best_match.get('poster_path') or ''
        return en_details.get('poster_path') or details.get('poster_path') or best_match.get('poster_path') or ''

    poster_path = _select_original_poster_path()
    backdrop_path = en_details.get('backdrop_path') or details.get('backdrop_path') or best_match.get('backdrop_path')
    poster_url = f"{TMDB_IMAGE_BASE_POSTER}{poster_path}" if poster_path and str(poster_path).startswith('/') else ""
    backdrop_url = f"{TMDB_IMAGE_BASE_BACKDROP}{backdrop_path}" if backdrop_path and str(backdrop_path).startswith('/') else ""

    rel_date = details.get(date_key) or en_details.get(date_key) or best_match.get(date_key) or ''
    rel_year = int(rel_date[:4]) if len(rel_date) >= 4 and rel_date[:4].isdigit() else expected_year

    vote_count = details.get('vote_count') or en_details.get('vote_count') or best_match.get('vote_count') or 0
    raw_rating = details.get('vote_average') or en_details.get('vote_average') or best_match.get('vote_average')
    rating = round(float(raw_rating), 1) if raw_rating and int(vote_count or 0) > 0 else None

    genres_src = details.get('genres') or en_details.get('genres') or []
    genres = [TMDB_GENRES.get(g['id'], g['name']) for g in genres_src if isinstance(g, dict)]
    genre_ids_all = {g['id'] for g in genres_src if isinstance(g, dict) and g.get('id')}
    if not genres:
        genre_ids = best_match.get('genre_ids') or []
        genre_ids_all.update(genre_ids)
        genres = [TMDB_GENRES[gid] for gid in genre_ids if gid in TMDB_GENRES]

    director_str, cast_list = _extract_cast_and_director(details, en_details, is_series=is_series)

    orig_lang = (en_details.get('original_language') or details.get('original_language') or '').strip()

    res_dict = {
        "tmdb_id": int(tmdb_id),
        "arabic_title": ar_title if ar_title and ar_title != clean_title else (ar_title if re.search(r'[\u0600-\u06FF]', ar_title or '') else ""),
        "clean_title": clean_title,
        "poster_url": poster_url,
        "backdrop_url": backdrop_url,
        "description": final_overview,
        "english_description": en_overview,
        "release_year": rel_year,
        "rating": rating,
        "vote_count": int(vote_count) if vote_count else None,
        "genres": ", ".join(dict.fromkeys(genres)) if genres else "",
        "director": director_str,
        "cast": cast_list,
        "language": orig_lang,
    }
    title_cartoon_hint = bool(expected_title and re.search(r'(?:كرتون|أنمي|انمي|animation|anime)', expected_title, re.I))
    res_dict["is_cartoon"] = 1 if (16 in genre_ids_all or title_cartoon_hint) else 0
    return res_dict


def enrich_single_movie(movie: dict, force_overwrite: bool = False):
    """
    Enriches a single movie or series entry using validated TMDB metadata only.
    Never overwrites existing valid tmdb_id/poster_url unless force_overwrite=True.
    """
    m_id = movie['id']
    is_series = bool(int(movie.get('is_series') or 0))
    is_cartoon = bool(int(movie.get('is_cartoon') or 0))
    series_title = movie.get('series_title') if is_series else None
    raw_title = (series_title if is_series else None) or movie.get('clean_title') or movie.get('title') or ""

    has_tmdb_poster = bool(movie.get('poster_url') and 'image.tmdb.org' in str(movie.get('poster_url')))
    has_cast = bool(movie.get('cast') or movie.get('cast_json'))
    if not force_overwrite and movie.get('tmdb_id') and has_tmdb_poster and movie.get('description') and has_cast:
        return m_id, False, raw_title, movie.get('poster_url')

    meta = fetch_from_tmdb(
        raw_title,
        is_series=is_series,
        year=movie.get('release_year'),
        is_cartoon=is_cartoon,
    )
    if not meta:
        return m_id, False, raw_title, None

    # Do not overwrite clean_title of catalog item on update_media_metadata; preserve catalog title
    update_payload = dict(meta)
    update_payload.pop('clean_title', None)

    database.update_media_metadata(m_id, update_payload, series_title=series_title)
    return m_id, True, meta.get('arabic_title') or meta.get('clean_title') or raw_title, meta.get('poster_url')


def run_enrichment_batch(limit: int = 50, force_all: bool = False):
    items = []
    mdb = database.get_mongo_db()
    proj = {
        'id': 1, 'title': 1, 'clean_title': 1, 'is_series': 1, 'series_title': 1,
        'release_year': 1, 'is_cartoon': 1, 'tmdb_id': 1, 'poster_url': 1,
        'description': 1, 'cast': 1, 'cast_json': 1,
    }
    if mdb is not None:
        try:
            col = mdb['media_items']
            if force_all:
                items = list(col.find({'is_series': 0}, proj).sort([('id', -1)]).limit(limit))
            else:
                items = list(col.find(
                    {'is_series': 0, '$or': [{'poster_url': None}, {'poster_url': ''}, {'cast': None}, {'cast': []}, {'cast.0': {'$exists': False}}]},
                    proj,
                ).sort([('is_transferred', -1), ('id', -1)]).limit(limit))
                if len(items) < limit:
                    rem = limit - len(items)
                    ser_agg = list(col.aggregate([
                        {'$match': {'is_series': 1, 'series_title': {'$nin': [None, '']}, '$or': [{'poster_url': None}, {'poster_url': ''}, {'cast': None}, {'cast': []}, {'cast.0': {'$exists': False}}]}},
                        {'$group': {'_id': '$series_title', 'doc': {'$first': '$$ROOT'}}},
                        {'$limit': rem},
                    ]))
                    for s in ser_agg:
                        d = s.get('doc') or {}
                        if d.get('id'):
                            items.append({k: d.get(k) for k in proj})
        except Exception as e:
            print(f"MongoDB batch query notice: {e}")

    if not items:
        try:
            conn = database.get_connection()
            cursor = conn.cursor()
            if force_all:
                cursor.execute(
                    "SELECT id, title, clean_title, is_series, series_title, release_year, is_cartoon, tmdb_id, poster_url, description, cast_json FROM media_items WHERE is_series = 0 ORDER BY id DESC LIMIT ?",
                    (limit,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, title, clean_title, is_series, series_title, release_year, is_cartoon, tmdb_id, poster_url, description, cast_json
                    FROM media_items
                    WHERE is_series = 0 AND (poster_url IS NULL OR poster_url = '' OR cast_json IS NULL OR cast_json = '' OR cast_json = '[]')
                    ORDER BY is_transferred DESC, id DESC LIMIT ?
                    """,
                    (limit,),
                )
            items = [dict(r) for r in cursor.fetchall()]
            if len(items) < limit and not force_all:
                rem = limit - len(items)
                cursor.execute(
                    """
                    SELECT MIN(id) as id, title, clean_title, is_series, series_title, release_year, is_cartoon, tmdb_id, poster_url, description, cast_json
                    FROM media_items
                    WHERE is_series = 1 AND series_title IS NOT NULL AND series_title != ''
                      AND (poster_url IS NULL OR poster_url = '' OR cast_json IS NULL OR cast_json = '' OR cast_json = '[]')
                    GROUP BY series_title
                    ORDER BY id DESC LIMIT ?
                    """,
                    (rem,),
                )
                items.extend([dict(r) for r in cursor.fetchall()])
            conn.close()
        except Exception as e:
            print(f"SQLite batch query notice: {e}")
            return 0

    if not items:
        print("No unenriched movies found in database.")
        return 0

    print(f"Starting enrichment batch for {len(items)} items...")
    success_count = 0
    t0 = time.time()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(enrich_single_movie, m, force_all): m for m in items}
        for future in concurrent.futures.as_completed(futures):
            m_id, success, title, poster = future.result()
            if success:
                success_count += 1
                p_disp = "has poster" if poster else "no poster"
                print(f"  [+] #{m_id} {str(title)[:32]} ({p_disp})")
            else:
                print(f"  [-] #{m_id} {str(title)[:32]} (skipped/not found)")

    elapsed = round(time.time() - t0, 1)
    print(f"\nBatch complete: {success_count}/{len(items)} enriched in {elapsed}s.")
    return success_count


def background_enrichment_loop():
    """
    Continuous background daemon that periodically enriches media items in batches.
    """
    time.sleep(12)
    print("🎬 Background movie metadata enrichment worker started!", flush=True)
    while True:
        try:
            enriched = run_enrichment_batch(limit=25, force_all=False)
            time.sleep(60 if enriched == 0 else 10)
        except Exception as e:
            print(f"Enrichment worker notice: {e}", flush=True)
            time.sleep(15)


def start_background_enrichment_worker():
    import threading
    t = threading.Thread(target=background_enrichment_loop, daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 25
    run_enrichment_batch(limit=limit)
