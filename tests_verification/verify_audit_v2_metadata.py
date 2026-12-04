import json
import os
import shutil
import sys
import tempfile
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

TMP_DIR = tempfile.mkdtemp(prefix="cj_meta_v2_")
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

import metadata_enricher
import repository


def test_cleaners_and_tmdb_validation():
    # 1. Title & Description cleaning (no spam, no bare years)
    assert metadata_enricher.clean_display_title("🎬 **37. Gladiator (2000)** [1080p] @UCVERSE") == "Gladiator (2000)"
    assert metadata_enricher.clean_movie_search_title("فيلم كامل مترجم 2015") == ""
    assert metadata_enricher.clean_movie_search_title("Taxi 3 (2003) 1080p BluRay") == "Taxi 3"

    dirty_desc = "لمشاهدة أحدث الأفلام انضم لقناتنا @FaselHD https://t.me/spam"
    assert metadata_enricher.clean_description_text(dirty_desc) == ""
    clean_desc = "رجل شرطة يطارد عصابة في شوارع مارسيليا خلال موسم الأعياد."
    assert metadata_enricher.clean_description_text(clean_desc) == clean_desc

    # 2. Strict TMDB candidate scoring (Taxi 3 2003 vs Taxi 1998 vs unrelated)
    cands = [
        {"id": 1, "title": "Taxi", "original_title": "Taxi", "release_date": "1998-04-08", "vote_count": 2500, "genre_ids": [28, 35]},
        {"id": 2, "title": "Taxi 3", "original_title": "Taxi 3", "release_date": "2003-01-29", "vote_count": 1800, "genre_ids": [28, 35]},
        {"id": 3, "title": "2003", "original_title": "2003", "release_date": "2003-01-01", "vote_count": 100, "genre_ids": [18]},
    ]
    best, score = metadata_enricher._pick_best_tmdb_candidate(
        query_variants=["Taxi 3"],
        results=cands,
        expected_year=2003,
        expected_part=3,
        is_series=False,
    )
    assert best is not None and best["id"] == 2 and score > 0, f"Expected Taxi 3 (id=2), got {best} ({score})"

    # Numeric-only result must be rejected when query has letters
    num_only = [{"id": 99, "title": "2015", "original_title": "2015", "release_date": "2015-05-01", "vote_count": 500}]
    best_num, _ = metadata_enricher._pick_best_tmdb_candidate(["Gladiator"], num_only, expected_year=2015)
    assert best_num is None, f"Numeric-only TMDB title should be rejected, got {best_num}"

    # 3. Cast & Director extraction from TMDB payload (no fabricated placeholders)
    fake_tmdb = {
        "credits": {
            "crew": [{"name": "Gérard Krawczyk", "job": "Director"}],
            "cast": [
                {"name": "Samy Naceri", "character": "Daniel Morales", "profile_path": "/samy.jpg"},
                {"name": "Frédéric Diefenthal", "character": "", "profile_path": None},
            ],
        }
    }
    director, cast = metadata_enricher._extract_cast_and_director(fake_tmdb, {}, is_series=False)
    assert director == "Gérard Krawczyk"
    assert len(cast) == 2
    assert cast[0] == {
        "name": "Samy Naceri",
        "character": "Daniel Morales",
        "profile_url": "https://image.tmdb.org/t/p/w185/samy.jpg",
    }
    assert cast[1] == {
        "name": "Frédéric Diefenthal",
        "character": "",
        "profile_url": "",
    }
    print("  [PASS] metadata_enricher cleaners, strict TMDB scoring & real cast extraction")


def test_cast_normalization_and_roundtrip():
    # Legacy strings, dicts, JSON strings, no fabricated placeholders
    norm_legacy = database._normalize_cast_list("Actor One, Actor Two")
    assert norm_legacy == [
        {"name": "Actor One", "character": "", "profile_url": ""},
        {"name": "Actor Two", "character": "", "profile_url": ""},
    ]
    norm_mixed = database._normalize_cast_list([
        {"name": "Jane Doe", "character": "Hero", "profile_path": "/jane.png"},
        {"name": "Bad URL", "role": "Villain", "profile_url": "http://insecure.example/x.jpg"},
    ])
    assert norm_mixed == [
        {"name": "Jane Doe", "character": "Hero", "profile_url": "https://image.tmdb.org/t/p/w185/jane.png"},
        {"name": "Bad URL", "character": "Villain", "profile_url": ""},
    ]

    # Round-trip through repository.admin_create_media -> database.get_movie_by_id
    sample_cast = [
        {"name": "Test Star", "character": "Lead", "profile_url": "https://image.tmdb.org/t/p/w185/star.jpg"},
        {"name": "No Photo Actor", "character": "", "profile_url": ""},
    ]
    created = repository.admin_create_media({
        "title": "Audit Cast Movie",
        "description": "وصف نظيف للفيلم التجريبي لاختبار الحفظ والاسترجاع.",
        "release_year": 2024,
        "rating": 8.4,
        "poster_url": "https://image.tmdb.org/t/p/w500/poster.jpg",
        "director": "Test Director",
        "cast": sample_cast,
        "status": "published",
        "target_msg_id": 888881,
    })
    assert created and created["id"]
    fetched = database.get_movie_by_id(created["id"])
    assert fetched["cast"] == sample_cast, f"Round-trip cast mismatch: {fetched['cast']}"
    assert fetched["director"] == "Test Director"
    assert "شخصية رئيسية" not in json.dumps(fetched["cast"], ensure_ascii=False)

    # Also test update_media_metadata round-trip for a series
    created_ep = repository.admin_create_media({
        "title": "Audit Series | S01E01",
        "series_title": "Audit Series",
        "is_series": 1,
        "season_num": 1,
        "episode_num": 1,
        "status": "published",
        "target_msg_id": 888882,
    })
    database.update_media_metadata(created_ep["id"], {
        "cast": sample_cast,
        "director": "Series Creator",
        "description": "سلسلة تجريبية للتحقق من حفظ طاقم التمثيل.",
    }, series_title="Audit Series")
    ser_res = database.get_miniapp_series(page=1, limit=10, query="Audit Series")
    assert ser_res["items"], "Expected Audit Series in get_miniapp_series"
    assert ser_res["items"][0]["cast"] == sample_cast
    print("  [PASS] Cast {name, character, profile_url} normalization & DB round-trip (movies + series)")


def test_sqlite_db_cleanliness_and_speed():
    t0 = time.time()
    database.invalidate_stats_cache()
    stats = database.get_stats(force_refresh=True)
    cold_sec = time.time() - t0
    assert stats["total"] > 0 and stats["total_movies"] > 0 and stats["total_series"] > 0
    assert cold_sec < 2.0, f"get_stats() too slow: {cold_sec:.3f}s"

    t1 = time.time()
    stats_cached = database.get_stats()
    warm_sec = time.time() - t1
    assert stats_cached == stats and warm_sec < 0.05

    # Verify DB rows have no spam/dirty artifacts and valid poster/description formatting
    conn = database.get_connection()
    dirty_titles = conn.execute(
        "SELECT COUNT(*) FROM media_items WHERE clean_title LIKE '%**%' OR clean_title LIKE '%🎬%'"
    ).fetchone()[0]
    spam_descs = conn.execute(
        "SELECT COUNT(*) FROM media_items WHERE description LIKE '%t.me/%' OR description LIKE '%FaselHD%'"
    ).fetchone()[0]
    conn.close()
    assert dirty_titles == 0, f"Found {dirty_titles} dirty titles in movies.db"
    assert spam_descs == 0, f"Found {spam_descs} spam descriptions in movies.db"

    t_q = time.time()
    res = database.get_miniapp_movies(page=1, limit=24, content_type="movies")
    q_sec = time.time() - t_q
    assert len(res["items"]) == 24 and q_sec < 1.0, f"Query slow or empty: {q_sec:.3f}s"
    for it in res["items"]:
        assert isinstance(it["cast"], list)
        for c in it["cast"]:
            assert set(c.keys()) == {"name", "character", "profile_url"}
        if it["poster_url"]:
            assert it["poster_url"].startswith("https://")
    print(f"  [PASS] Fast SQLite stats ({cold_sec:.3f}s cold / {warm_sec:.4f}s cached) & clean catalog check")


if __name__ == "__main__":
    print("=== AUDIT V2 METADATA & DATABASE VERIFICATION ===")
    try:
        test_cleaners_and_tmdb_validation()
        test_cast_normalization_and_roundtrip()
        test_sqlite_db_cleanliness_and_speed()
        print(">>> METADATA & DATABASE VERIFICATION PASSED 100% <<<")
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
