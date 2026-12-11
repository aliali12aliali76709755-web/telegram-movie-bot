import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import database
import main
import metadata_enricher


class TestDedupAndFixes(unittest.TestCase):
    def setUp(self):
        self._orig_sqlite = database.DB_PATH
        self._orig_get_mongo = database.get_mongo_db
        database.get_mongo_db = lambda: None

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        database.DB_PATH = self.db_path
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("""
            CREATE TABLE media_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                is_series INTEGER DEFAULT 0,
                series_title TEXT,
                season_num INTEGER DEFAULT 1,
                episode_num INTEGER DEFAULT 0,
                title TEXT NOT NULL,
                clean_title TEXT,
                arabic_title TEXT,
                raw_caption TEXT,
                source_chat_id INTEGER,
                source_msg_id INTEGER,
                target_msg_id INTEGER,
                file_id TEXT,
                poster_url TEXT,
                backdrop_url TEXT,
                description TEXT,
                english_description TEXT,
                full_synopsis TEXT,
                release_year INTEGER,
                rating REAL,
                vote_count INTEGER DEFAULT 0,
                genres TEXT,
                director TEXT,
                cast_json TEXT,
                file_size INTEGER DEFAULT 0,
                duration INTEGER DEFAULT 0,
                quality TEXT DEFAULT '1080p',
                media_type TEXT DEFAULT 'video',
                is_transferred INTEGER DEFAULT 1,
                is_cartoon INTEGER DEFAULT 0,
                channel_id INTEGER DEFAULT 0,
                tmdb_id INTEGER,
                status TEXT DEFAULT 'published',
                age_rating TEXT DEFAULT '',
                language TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP
            )
        """)
        rows = [
            # Duplicate Big World (2024) 720p & 1080p
            (1, 0, None, 1, 0, "Big World (2024)", "Big World (2024)", "العالم الكبير", 1, 1, 1001, "https://image.tmdb.org/t/p/w500/bw.jpg", "https://image.tmdb.org/t/p/w1280/bw_bg.jpg", "وصف عربي", 2024, 8.8, 300, "دراما", 1200000000, 6600, "720p", 1, 0, 1278101, "published"),
            (2, 0, None, 1, 0, "Big World (2024)", "Big World (2024", "العالم الكبير", 1, 2, 1002, "https://image.tmdb.org/t/p/w500/bw.jpg", "https://image.tmdb.org/t/p/w1280/bw_bg.jpg", "وصف عربي", 2024, 8.8, 300, "دراما", 2100000000, 6600, "1080p", 1, 0, 1278101, "published"),
            # Duplicate Non-Stop without year & with year
            (3, 0, None, 1, 0, "Non stop 2014", "Non stop 2014", "", 1, 3, 1003, "https://image.tmdb.org/t/p/w500/ns.jpg", "", "فيلم اكشن", 2014, 6.8, 500, "أكشن", 900000000, 6000, "720p", 1, 0, 225574, "published"),
            (4, 0, None, 1, 0, "Non-Stop (2014)", "Non-Stop (2014)", "", 1, 4, 1004, "https://image.tmdb.org/t/p/w500/ns.jpg", "", "فيلم اكشن", 2014, 6.8, 500, "أكشن", 600000000, 6000, "480p", 1, 0, 225574, "published"),
            # Series episodes No Escape (same series, 3 episodes -> collapse to 1 in newest!)
            (5, 1, "No Escape", 1, 2, "No Escape | S01E02", "No Escape | S01E02", "", 1, 5, 1005, "https://image.tmdb.org/t/p/w500/ne.jpg", "", "تشويق", 2023, 7.1, 100, "دراما", 400000000, 2700, "1080p", 1, 0, 192141, "published"),
            (6, 1, "No Escape", 1, 3, "No Escape | S01E03", "No Escape | S01E03", "", 1, 6, 1006, "https://image.tmdb.org/t/p/w500/ne.jpg", "", "تشويق", 2023, 7.1, 100, "دراما", 410000000, 2700, "1080p", 1, 0, 192141, "published"),
            (7, 1, "No Escape", 1, 3, "No Escape | S01E03", "No Escape | S01E03", "", 1, 7, 1007, "https://image.tmdb.org/t/p/w500/ne.jpg", "", "تشويق", 2023, 7.1, 100, "دراما", 200000000, 2700, "720p", 1, 0, 192141, "published"),
            # Untransferred broken item (target_msg_id = 0) -> must NOT appear in Mini App!
            (8, 0, None, 1, 0, "Broken Untransferred", "Broken Untransferred", "", 1, 8, 0, "https://image.tmdb.org/t/p/w500/br.jpg", "", "desc", 2024, 9.5, 999, "أكشن", 100, 6000, "1080p", 0, 0, 999999, "published"),
            # Split hashed series variants ("#شارع الاعشى" & "شارع الاعشى")
            (9, 1, "#شارع الاعشى", 1, 1, "#شارع الاعشى | الحلقة 1", "#شارع الاعشى | الحلقة 1", "شارع الاعشى", 1, 9, 1009, "https://image.tmdb.org/t/p/w500/asha.jpg", "", "مسلسل سعودي", 2025, 8.9, 50, "دراما", 300000000, 2400, "1080p", 1, 0, 283620, "published"),
            (10, 1, "شارع الاعشى", 1, 2, "شارع الاعشى | الحلقة 2", "شارع الاعشى | الحلقة 2", "شارع الاعشى", 1, 10, 1010, "", "", "", 2025, None, 0, "", 300000000, 2400, "720p", 1, 0, 283620, "published"),
        ]
        c.executemany("""
            INSERT INTO media_items (
                id, is_series, series_title, season_num, episode_num, title, clean_title, arabic_title,
                source_chat_id, source_msg_id, target_msg_id, poster_url, backdrop_url, description,
                release_year, rating, vote_count, genres, file_size, duration, quality,
                is_transferred, is_cartoon, tmdb_id, status
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, rows)
        conn.commit()
        conn.close()
        database.invalidate_catalog_cache()

    def tearDown(self):
        database.get_mongo_db = self._orig_get_mongo
        database.DB_PATH = self._orig_sqlite
        database.invalidate_catalog_cache()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_clean_display_title_no_broken_parens_or_hashtags(self):
        self.assertEqual(metadata_enricher.clean_display_title("#شارع الاعشى"), "شارع الاعشى")
        self.assertEqual(metadata_enricher.clean_display_title("Watch Bewitched 2005 [1080p]"), "Bewitched 2005")
        self.assertEqual(metadata_enricher.clean_display_title("Big World (2024)"), "Big World (2024)")
        self.assertEqual(metadata_enricher.clean_display_title("Big World (2024"), "Big World (2024)")
        self.assertEqual(database.clean_display_title("Miss Congeniality (2000)"), "Miss Congeniality (2000)")

    def test_tmdb_title_verification_blocks_poisoning(self):
        wwe = {"title": "WWE Vengeance 2005", "original_title": "WWE Vengeance 2005", "release_date": "2005-06-26"}
        self.assertFalse(metadata_enricher.verify_tmdb_title_match("Bewitched 2005", wwe, is_series=False))
        self.assertFalse(metadata_enricher.verify_tmdb_title_match("Goal The Dream Begins 2005", wwe, is_series=False))
        self.assertFalse(metadata_enricher.verify_tmdb_title_match("Miss Congeniality 2: Armed and Fabulous", wwe, is_series=False))
        self.assertTrue(metadata_enricher.verify_tmdb_title_match("WWE Vengeance 2005", wwe, is_series=False))
        bw = {"title": "Big World", "original_title": "小小的我", "release_date": "2024-12-27"}
        self.assertTrue(metadata_enricher.verify_tmdb_title_match("Big World (2024)", bw, is_series=False))

    def test_miniapp_movies_dedup_and_excludes_untransferred(self):
        res = database.get_miniapp_movies(page=1, limit=24, sort="newest", content_type="all")
        items = res["items"]
        titles = [i["title"] for i in items]
        ids = [i["id"] for i in items]
        self.assertNotIn(8, ids, "Untransferred item must never show in public Mini App feed")
        # Big World should appear ONCE (with 1080p chosen over 720p)
        bw_items = [i for i in items if i.get("tmdb_id") == 1278101]
        self.assertEqual(len(bw_items), 1)
        self.assertEqual(bw_items[0]["quality"], "1080p")
        # Non-Stop should appear ONCE (720p chosen over 480p)
        ns_items = [i for i in items if i.get("tmdb_id") == 225574]
        self.assertEqual(len(ns_items), 1)
        self.assertEqual(ns_items[0]["quality"], "720p")
        # No Escape series episodes should collapse to 1 series card
        ne_items = [i for i in items if i.get("tmdb_id") == 192141]
        self.assertEqual(len(ne_items), 1)
        self.assertEqual(ne_items[0]["title"], "No Escape", f"Got {titles}")

    def test_movie_variants_and_merged_series_episodes(self):
        movie = database.get_movie_by_id(1, include_variants=True)
        self.assertIsNotNone(movie)
        variants = movie.get("variants") or []
        self.assertEqual([v["quality"] for v in variants], ["1080p", "720p"])

        series_res = database.get_miniapp_series(page=1, limit=24)
        s_items = series_res["items"]
        asha = [s for s in s_items if s.get("tmdb_id") == 283620]
        self.assertEqual(len(asha), 1, f"Split #شارع الاعشى / شارع الاعشى should merge cleanly: {s_items}")
        self.assertEqual(asha[0]["episodes_count"], 2)

        eps = database.get_series_episodes(9)
        self.assertEqual(len(eps), 2, f"Expected both S01E01 and S01E02 across aliases: {eps}")

        ne_eps = database.get_series_episodes("No Escape")
        self.assertEqual(len(ne_eps), 2, "Duplicate S01E03 qualities must deduplicate cleanly")
        self.assertEqual(ne_eps[1]["quality"], "1080p")

    def test_bot_search_deduplicates_movie_qualities(self):
        res = database.search_media("Big World", limit=10)
        bw = [r for r in res.get("movies", []) if r.get("tmdb_id") == 1278101]
        self.assertEqual(len(bw), 1, f"Bot search must deduplicate movie copies: {res}")

        res_ser = database.search_media("شارع الاعشى", limit=10)
        asha = [s for s in res_ser.get("series", []) if s.get("tmdb_id") == 283620]
        self.assertEqual(len(asha), 1, f"Bot search must merge split series titles: {res_ser}")

    def test_bot_logo_asset_exists_and_no_random_images_left(self):
        self.assertTrue(os.path.isfile(os.path.join(REPO, "webapp", "bot-logo.jpg")))
        for removed in ("custom_cover.jpg", "custom_thumb_320.jpg", "thumb_1368.jpg", "thumb_1445.jpg"):
            self.assertFalse(os.path.exists(os.path.join(REPO, removed)), f"{removed} should be removed")

    def test_cap_streaming_range_windows(self):
        # Initial moov/header fetch from 0 capped at 2MB for smooth playback on slow mobile
        self.assertEqual(
            main.cap_streaming_range("bytes=0-", 0, 800_000_000, is_download=False),
            2 * 1024 * 1024 - 1,
        )
        # Ongoing open-ended range capped at 4MB chunk window
        self.assertEqual(
            main.cap_streaming_range("bytes=1048576-", 1048576, 800_000_000, is_download=False),
            1048576 + 4 * 1024 * 1024 - 1,
        )
        # Explicit bounded range or download=1 stays uncapped
        self.assertEqual(
            main.cap_streaming_range("bytes=0-1000", 0, 1000, is_download=False),
            1000,
        )
        self.assertEqual(
            main.cap_streaming_range("bytes=0-", 0, 800_000_000, is_download=True),
            800_000_000,
        )
        # Fast-tail moov bypass (<= 16MB from EOF) serves cleanly to EOF without chopping moov atom
        self.assertEqual(
            main.cap_streaming_range("bytes=821264384-", 821_264_384, 828_702_478, is_download=False),
            828_702_478,
        )
        # Chunk offset alignment guarantees every Telegram getFile read stays inside a 1MB boundary
        aligned, skip = main.align_telegram_chunk_offset(821_264_384, 262_144)
        self.assertEqual(aligned % 262_144, 0)
        self.assertEqual(aligned + skip, 821_264_384)
        self.assertLess(skip, 262_144)
        self.assertEqual((aligned % 1_048_576) + 262_144 <= 1_048_576, True)

    def test_normalize_media_doc_separates_mixed_ar_en_title(self):
        norm = database._normalize_media_doc({
            "id": 42,
            "is_series": 0,
            "title": "Swapped في كل جسد حكاية",
            "clean_title": "Swapped في كل جسد حكاية",
            "arabic_title": "في كل جسد حكاية",
        })
        self.assertEqual(norm["title"], "Swapped")
        self.assertEqual(norm["arabic_title"], "في كل جسد حكاية")

    def test_fetch_tmdb_by_id_prefers_original_non_arabic_poster(self):
        ar_payload = {
            "id": 1184918,
            "title": "الروبوت البري",
            "original_title": "The Wild Robot",
            "original_language": "en",
            "poster_path": "/ar_poster.jpg",
            "backdrop_path": "/bg.jpg",
            "overview": "وصف الفيلم",
            "release_date": "2024-09-12",
            "genres": [{"id": 16, "name": "رسوم متحركة"}],
            "vote_average": 8.3,
            "vote_count": 5000,
            "credits": {"cast": [], "crew": []},
        }
        en_payload = {
            "id": 1184918,
            "title": "The Wild Robot",
            "original_title": "The Wild Robot",
            "original_language": "en",
            "poster_path": "/en_orig_poster.jpg",
            "backdrop_path": "/bg.jpg",
            "overview": "English overview",
            "release_date": "2024-09-12",
            "images": {
                "posters": [
                    {"iso_639_1": "ar", "file_path": "/ar_poster.jpg", "vote_average": 9.9, "vote_count": 20},
                    {"iso_639_1": "en", "file_path": "/en_orig_poster.jpg", "vote_average": 6.5, "vote_count": 4},
                ]
            },
            "credits": {"cast": [], "crew": []},
        }

        def fake_get(url, timeout=8):
            return en_payload if "language=en-US" in url else ar_payload

        with patch.object(metadata_enricher, "get_tmdb_key", return_value="dummykey"), \
             patch.object(metadata_enricher, "_tmdb_get_json", side_effect=fake_get):
            meta = metadata_enricher.fetch_tmdb_by_id(1184918, is_series=False)
            self.assertIsNotNone(meta)
            self.assertTrue(meta["poster_url"].endswith("/en_orig_poster.jpg"), f"Got {meta['poster_url']}")
            self.assertEqual(meta["clean_title"], "The Wild Robot")
            self.assertEqual(meta["arabic_title"], "الروبوت البري")

    def test_search_cleaning_and_prefix_corroborated_tmdb_scoring(self):
        self.assertEqual(metadata_enricher.clean_movie_search_title("Legally Blonde (2001) - 720"), "Legally Blonde")
        self.assertEqual(metadata_enricher.clean_movie_search_title("Immaculate (2024) - 2K"), "Immaculate")
        self.assertEqual(metadata_enricher.clean_movie_search_title("War m a.chine 2026"), "War Machine")
        self.assertEqual(metadata_enricher.clean_movie_search_title("بدون عنوان"), "")
        cands_ext = metadata_enricher.generate_candidate_queries("Extraction 1")
        self.assertIn("Extraction", cands_ext)

        hobbit_hit = {
            "title": "The Hobbit: The Battle of the Five Armies",
            "original_title": "The Hobbit: The Battle of the Five Armies",
            "release_date": "2014-12-10",
            "vote_count": 16101,
        }
        sc_h = metadata_enricher._score_tmdb_candidate(
            hobbit_hit, ["The Hobbit 3"], expected_year=2014, expected_part=3, is_series=False
        )
        self.assertGreater(sc_h, 52.0)

        strangelove_hit = {
            "title": "Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb",
            "original_title": "Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb",
            "release_date": "1964-01-29",
            "vote_count": 6542,
        }
        sc_s = metadata_enricher._score_tmdb_candidate(
            strangelove_hit, ["Dr Strangelove"], expected_year=1964, expected_part=1, is_series=False
        )
        self.assertGreater(sc_s, 52.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
