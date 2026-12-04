import concurrent.futures
import difflib
import json
import os
import re
import sys
import time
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
    r'\[[^\]]*(?:@|UCVERSE|DAMIEN|Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U|\*+)[^\]]*\]',
    r'\([^\)]*(?:Fasel|EgyBest|MyCima|WeCima|ArabSeed|Cima4U)[^\)]*\)',
    r'\[(?:1080p|720p|480p|360p|4k|2160p|webrip|web-dl|bluray|hdrip|brrip|dvdrip|hd|fhd)[^\]]*\]',
    r'\[\s*\]',
    r'@\w+',
    r'https?://\S+',
    r't\.me/\S+',
]

_QUALITY_NOISE_RE = re.compile(
    r'\b(?:1080p|720p|480p|360p|240p|4k|2160p|hd|fhd|uhd|bluray|blu-ray|web-dl|webdl|webrip|hdrip|brrip|dvdrip|x264|x265|hevc|aac|h264|h265)\b',
    re.I,
)

_AR_NOISE_WORDS_RE = re.compile(
    r'(?:^|\s)(?:مترجم(?:ة)?|مدبلج(?:ة)?|كامل(?:ة)?|اون\s*لاين|اونلاين|حصريا|حصري|نسخة\s+اصلية|جودة\s+عالية|#?جودة|فلر|مصري|بالعربي)(?=\s|$)',
    re.I,
)

_LEADING_LABEL_RE = re.compile(
    r'^(?:فيلم|فلم|مسلسل|سلسلة|انمي|أنمي|كرتون|مشاهدة|تحميل)\s*(?:كوري|تركي|أجنبي|اجنبي|عربي|هندي|كرتون|أنمي|انمي)?\s*[:\-–—]?\s*',
    re.I,
)

_SPAM_DESC_PATTERNS = [
    re.compile(r'https?://\S+', re.I),
    re.compile(r'\bt\.me/\S+', re.I),
    re.compile(r'\bwww\.[a-z0-9.-]+\.[a-z]{2,}\S*', re.I),
    re.compile(r'\b[a-z0-9.-]+\.(?:com|net|org|io|tv|me|cc)\b', re.I),
    re.compile(r'@\w+'),
    re.compile(
        r'(?:FaselHD|فاصل\s*إعلاني|فاصل\s*اتش\s*دي|ايجي\s*بست|ماي\s*سيما|وي\s*سيما|سيما\s*فور\s*يو|عرب\s*سيد|شاهد\s*فور\s*يو)',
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
    text = _EMOJI_RE.sub(' ', text)
    text = re.sub(r'\*{2,}', lambda m: m.group(0) if len(m.group(0)) == 3 and re.search(r'[A-Za-z]\*{3}[A-Za-z]', text) else ' ', text)
    text = text.replace('__', ' ').replace('`', ' ')
    for pat in _SPAM_TAG_PATTERNS:
        text = re.sub(pat, ' ', text, flags=re.I)
    # Strip trailing unclosed bracket/paren fragments such as "[WEBRip] ["
    text = re.sub(r'[\[\(]\s*$', ' ', text)
    text = re.sub(r'^\s*\d{1,3}\.\s+(?=[A-Za-z\u0600-\u06FF])', '', text)
    # Convert dot/underscore release formatting into spaces (preserve abbreviations like S.W.A.T or Mr.)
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
    text = re.sub(r'["“”]+', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(' -|:.,')
    # Reject purely numeric/year artifacts (e.g. "فيلم كامل مترجم 2015" -> "2015")
    if re.fullmatch(r'(?:19\d\d|20\d\d)', text):
        return ""
    return text


def clean_movie_search_title(raw_title: str) -> str:
    """Produces a clean search title (without year, part labels, or brackets) for TMDB lookup."""
    if not raw_title:
        return ""
    text = clean_display_title(raw_title)
    if not text:
        return ""
    text = re.sub(r'\(\s*(?:19\d\d|20\d\d)\s*\)', ' ', text)
    text = re.sub(r'\b(?:19\d\d|20\d\d)\b', ' ', text)
    text = re.sub(
        r'\b(?:الجزء|الموسم)\s+(?:الاول|الأول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|\d+)\b',
        ' ',
        text,
        flags=re.I,
    )
    text = re.sub(r'\b(?:Part|Season|Vol|Chapter)\s+[0-9ivx]+\b', ' ', text, flags=re.I)
    text = re.sub(r'\[.*?\]', ' ', text)
    text = re.sub(r'\(.*?\)', ' ', text)
    text = re.sub(r'[\|\-:]+', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if re.fullmatch(r'\d+', text):
        return ""
    return text


def clean_description_text(desc: str) -> str:
    """Removes spam ads, promotional channel links, and URLs from media descriptions."""
    if not desc:
        return ""
    text = str(desc).strip()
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
            and not re.fullmatch(r'\d+', c_clean)
            and c_clean.lower() not in seen
        ):
            seen.add(c_clean.lower())
            result.append(c_clean)

    return result


def _tmdb_get_json(url: str, timeout: int = 6):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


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
    s = re.sub(r'\b(?:19\d\d|20[0-3]\d)\b', ' ', s)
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
    votes = int(cand.get('vote_count') or 0)
    if votes >= 50:
        score += min(8.0, votes / 500.0)
    elif votes == 0 and sim < 0.85:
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
        for y in ([extracted_year, None] if extracted_year else [None]):
            for lang in ('ar', 'en-US'):
                if lang == 'ar' and not re.search(r'[\u0600-\u06FF]', q) and q == candidates[0]:
                    # Try ar first, then en-US
                    pass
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

    endpoint = "tv" if is_series else "movie"
    append_credits = "aggregate_credits" if is_series else "credits"
    key = get_tmdb_key()

    details = {}
    en_details = {}
    try:
        details = _tmdb_get_json(
            f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}?api_key={key}&language=ar&append_to_response={append_credits}",
            timeout=6,
        )
    except Exception:
        details = {}

    try:
        en_details = _tmdb_get_json(
            f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}?api_key={key}&language=en-US&append_to_response={append_credits}",
            timeout=6,
        )
    except Exception:
        en_details = {}

    if not details and not en_details:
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

    poster_path = details.get('poster_path') or en_details.get('poster_path') or best_match.get('poster_path')
    backdrop_path = details.get('backdrop_path') or en_details.get('backdrop_path') or best_match.get('backdrop_path')
    poster_url = f"{TMDB_IMAGE_BASE_POSTER}{poster_path}" if poster_path and str(poster_path).startswith('/') else ""
    backdrop_url = f"{TMDB_IMAGE_BASE_BACKDROP}{backdrop_path}" if backdrop_path and str(backdrop_path).startswith('/') else ""

    rel_date = details.get(date_key) or en_details.get(date_key) or best_match.get(date_key) or ''
    rel_year = int(rel_date[:4]) if len(rel_date) >= 4 and rel_date[:4].isdigit() else extracted_year

    vote_count = details.get('vote_count') or en_details.get('vote_count') or best_match.get('vote_count') or 0
    raw_rating = details.get('vote_average') or en_details.get('vote_average') or best_match.get('vote_average')
    rating = round(float(raw_rating), 1) if raw_rating and int(vote_count or 0) > 0 else None

    genres_src = details.get('genres') or en_details.get('genres') or []
    genres = [TMDB_GENRES.get(g['id'], g['name']) for g in genres_src if isinstance(g, dict)]
    if not genres:
        genre_ids = best_match.get('genre_ids') or []
        genres = [TMDB_GENRES[gid] for gid in genre_ids if gid in TMDB_GENRES]

    director_str, cast_list = _extract_cast_and_director(details, en_details, is_series=is_series)

    orig_lang = (en_details.get('original_language') or details.get('original_language') or '').strip()

    return {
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

    if not force_overwrite and movie.get('tmdb_id') and movie.get('poster_url') and movie.get('description'):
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
    if mdb is not None:
        try:
            col = mdb['media_items']
            if force_all:
                items = list(col.find(
                    {'is_series': 0},
                    {'id': 1, 'title': 1, 'clean_title': 1, 'is_series': 1, 'series_title': 1, 'release_year': 1, 'is_cartoon': 1, 'tmdb_id': 1, 'poster_url': 1, 'description': 1}
                ).sort([('id', -1)]).limit(limit))
            else:
                items = list(col.find(
                    {'is_series': 0, '$or': [{'poster_url': None}, {'poster_url': ''}, {'cast': None}, {'cast': []}]},
                    {'id': 1, 'title': 1, 'clean_title': 1, 'is_series': 1, 'series_title': 1, 'release_year': 1, 'is_cartoon': 1, 'tmdb_id': 1, 'poster_url': 1, 'description': 1}
                ).sort([('is_transferred', -1), ('id', -1)]).limit(limit))
        except Exception as e:
            print(f"MongoDB batch query notice: {e}")

    if not items:
        try:
            conn = database.get_connection()
            cursor = conn.cursor()
            if force_all:
                cursor.execute(
                    "SELECT id, title, clean_title, is_series, series_title, release_year, is_cartoon, tmdb_id, poster_url, description FROM media_items WHERE is_series = 0 ORDER BY id DESC LIMIT ?",
                    (limit,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, title, clean_title, is_series, series_title, release_year, is_cartoon, tmdb_id, poster_url, description
                    FROM media_items
                    WHERE is_series = 0 AND (poster_url IS NULL OR poster_url = '' OR cast_json IS NULL OR cast_json = '' OR cast_json = '[]')
                    ORDER BY is_transferred DESC, id DESC LIMIT ?
                    """,
                    (limit,),
                )
            items = [dict(r) for r in cursor.fetchall()]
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
