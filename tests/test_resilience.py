import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from scripts.parsers import fandom_parser
from scripts.sync import sync_promocodes


def _fake_http_response(payload: dict, status: int = 200):
    raw = json.dumps(payload).encode("utf-8")
    resp = mock.MagicMock()
    resp.status = status
    resp.read.return_value = raw
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


def _seed_workspace(tmp_dir: str, old_created_at: str):
    promo_payload = {
        "schema_version": 1,
        "updated_at": "2026-10-01T00:00:00Z",
        "codes": [
            {
                "id": "genshin_genshingift",
                "game_type": 0,
                "code": "GENSHINGIFT",
                "status": "PERMANENT",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "50 Камней Истока, 3 Опыта героя",
                "rewards_description_en": "50 Primogems, 3 Hero's Wit",
                "reward_types": ["PRIMOGEM", "EXP"],
                "created_at": "2020-09-28T00:00:00Z",
                "expires_at": None,
                "verification_status": "legacy",
                "expiry_confidence": "official",
            },
            {
                "id": "hsr_starrailgift",
                "game_type": 1,
                "code": "STARRAILGIFT",
                "status": "PERMANENT",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "100 Звёздного нефрита",
                "rewards_description_en": "100 Stellar Jade",
                "reward_types": ["JADE"],
                "created_at": "2023-04-26T00:00:00Z",
                "expires_at": None,
                "verification_status": "legacy",
                "expiry_confidence": "official",
            },
            {
                "id": "zzz_zenlessgift",
                "game_type": 2,
                "code": "ZENLESSGIFT",
                "status": "PERMANENT",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "50 Полихромов",
                "rewards_description_en": "50 Polychromes",
                "reward_types": ["POLYCHROME"],
                "created_at": "2024-07-04T00:00:00Z",
                "expires_at": None,
                "verification_status": "legacy",
                "expiry_confidence": "official",
            },
            {
                "id": "hi3_honkaigift",
                "game_type": 3,
                "code": "HONKAIGIFT",
                "status": "PERMANENT",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "50 Кристаллов",
                "rewards_description_en": "50 Crystals",
                "reward_types": ["CRYSTAL"],
                "created_at": "2021-01-01T00:00:00Z",
                "expires_at": None,
                "verification_status": "legacy",
                "expiry_confidence": "official",
            },
            {
                "id": "official_0_longlived",
                "game_type": 0,
                "code": "LONGLIVED1",
                "status": "ACTIVE",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "60 Камней Истока",
                "rewards_description_en": "60 Primogems",
                "reward_types": ["PRIMOGEM"],
                "created_at": old_created_at,
                "expires_at": None,
                "verification_status": "verified",
                "expiry_confidence": "unknown",
                "source_type": "official",
                "source_url": "https://genshin.hoyoverse.com/en/news/detail/1",
                "verified_at": old_created_at,
            },
        ],
    }
    banners_payload = {
        "schema_version": 1,
        "updated_at": "2026-10-01T00:00:00Z",
        "games": [
            {
                "game_type": 0,
                "banners": [
                    {
                        "id": "genshin_1_0_1",
                        "type": "CHARACTER",
                        "version": "1.0",
                        "phase": 1,
                        "start_date": "2020-09-28",
                        "end_date": "2020-10-18",
                        "status": "EXPIRED",
                        "featured_five_stars_ru": ["Венти"],
                        "featured_five_stars_en": ["Venti"],
                        "featured_four_stars_ru": [],
                        "featured_four_stars_en": [],
                    }
                ],
                "patches": [],
            }
        ],
    }
    weapon_payload = {
        "schema_version": 1,
        "updated_at": "2026-10-01T00:00:00Z",
        "games": [
            {
                "game_type": 0,
                "banners": [
                    {
                        "id": "genshin_weapon_1_0_1",
                        "type": "WEAPON",
                        "version": "1.0",
                        "phase": 1,
                        "start_date": "2020-09-28",
                        "end_date": "2020-10-18",
                        "status": "EXPIRED",
                        "featured_five_stars_ru": ["Лук Амоса"],
                        "featured_five_stars_en": ["Amos' Bow"],
                        "featured_four_stars_ru": [],
                        "featured_four_stars_en": [],
                    }
                ],
            }
        ],
    }
    for name, payload in (
        ("promocodes.json", promo_payload),
        ("banners_schedule.json", banners_payload),
        ("weapon_banners.json", weapon_payload),
        ("quarantine_codes.json", {"schema_version": 1, "updated_at": "2026-10-01T00:00:00Z", "codes": []}),
        ("pending_banners.json", {"schema_version": 1, "updated_at": "2026-10-01T00:00:00Z", "banners": []}),
        ("game_catalog.json", {"schema_version": 1, "games": [{"game_type": i, "items": []} for i in range(4)]}),
    ):
        with open(os.path.join(tmp_dir, name), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")


class FandomRetryTests(unittest.TestCase):
    def test_fetch_page_wikitext_retries_dns_and_5xx_with_exponential_backoff(self):
        http_503 = urllib.error.HTTPError("https://example.com", 503, "Unavailable", {}, None)
        dns_err = urllib.error.URLError("Name resolution failed")
        ok_resp = _fake_http_response({"parse": {"wikitext": {"*": "wiki-content"}}})

        with mock.patch("urllib.request.urlopen", side_effect=[dns_err, http_503, ok_resp]) as urlopen_mock, \
             mock.patch("time.sleep") as sleep_mock:
            result = fandom_parser.fetch_page_wikitext("genshin-impact", "Promotional_Code", max_attempts=3, base_delay=1.0)

        self.assertEqual(result, "wiki-content")
        self.assertEqual(urlopen_mock.call_count, 3)
        sleep_mock.assert_has_calls([mock.call(1.0), mock.call(2.0)])

    def test_fetch_page_wikitext_does_not_retry_404_and_returns_none_after_exhaustion(self):
        http_404 = urllib.error.HTTPError("https://example.com", 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=[http_404]) as urlopen_mock, \
             mock.patch("time.sleep") as sleep_mock:
            result = fandom_parser.fetch_page_wikitext("genshin-impact", "Missing_Page", max_attempts=3, base_delay=1.0)

        self.assertIsNone(result)
        self.assertEqual(urlopen_mock.call_count, 1)
        sleep_mock.assert_not_called()

        http_429 = urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=[http_429, http_429, http_429]) as urlopen_mock, \
             mock.patch("time.sleep") as sleep_mock:
            result = fandom_parser.fetch_page_wikitext("genshin-impact", "Promotional_Code", max_attempts=3, base_delay=0.5)

        self.assertIsNone(result)
        self.assertEqual(urlopen_mock.call_count, 3)
        sleep_mock.assert_has_calls([mock.call(0.5), mock.call(1.0)])


class FailClosedSyncTests(unittest.TestCase):
    def test_partial_scraper_failure_emits_warning_and_disables_absence_expiry(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)

            new_ennead_code = {
                "id": "ennead_0_freshcode1",
                "game_type": 0,
                "code": "FRESHCODE1",
                "rewards_description_ru": "60 Камней Истока",
                "rewards_description_en": "60 Primogems",
                "reward_types": ["PRIMOGEM"],
                "status": "ACTIVE",
                "expires_at": None,
                "expiry_confidence": "unknown",
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source_url": "https://api.ennead.cc/mihoyo/genshin/codes",
                "source_type": "trusted_api",
                "verification_status": "verified",
                "verified_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "is_stream": False,
                "is_active": True,
            }

            stdout_buf = io.StringIO()
            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sync_promocodes, "parse_all_games", side_effect=RuntimeError("Fandom DNS down")), \
                 mock.patch.object(sync_promocodes, "parse_ennead_codes", return_value=[new_ennead_code]), \
                 mock.patch.object(sync_promocodes, "verify_candidates", return_value=[]), \
                 mock.patch.object(sync_promocodes, "parse_all_official_data", return_value={"banners": [], "weapon_banners": [], "patches": {}, "errors": {}}), \
                 mock.patch.object(sync_promocodes, "parse_ennead_banners", return_value=[]), \
                 mock.patch.object(sync_promocodes, "notify_new_codes"), \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py"]), \
                 redirect_stdout(stdout_buf):
                sync_promocodes.main()

            self.assertIn("::warning::", stdout_buf.getvalue())
            with open(os.path.join(tmp_dir, "promocodes.json"), "r", encoding="utf-8") as f:
                saved = json.load(f)
            by_code = {c["code"]: c for c in saved["codes"]}
            self.assertEqual(by_code["LONGLIVED1"]["status"], "ACTIVE")
            self.assertTrue(by_code["LONGLIVED1"]["is_active"])
            self.assertIn("FRESHCODE1", by_code)

    def test_no_scrape_disables_absence_expiry(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)
            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py", "--no-scrape", "--no-verify"]):
                sync_promocodes.main()

            with open(os.path.join(tmp_dir, "promocodes.json"), "r", encoding="utf-8") as f:
                saved = json.load(f)
            by_code = {c["code"]: c for c in saved["codes"]}
            self.assertEqual(by_code["LONGLIVED1"]["status"], "ACTIVE")
            self.assertTrue(by_code["LONGLIVED1"]["is_active"])

    def test_total_promo_source_failure_aborts_without_modifying_files(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)
            promo_path = os.path.join(tmp_dir, "promocodes.json")
            with open(promo_path, "rb") as f:
                before_bytes = f.read()

            stderr_buf = io.StringIO()
            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sync_promocodes, "parse_all_games", side_effect=RuntimeError("Fandom down")), \
                 mock.patch.object(sync_promocodes, "parse_ennead_codes", side_effect=RuntimeError("Ennead down")), \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py"]), \
                 redirect_stderr(stderr_buf):
                with self.assertRaises(SystemExit) as ctx:
                    sync_promocodes.main()

            self.assertEqual(ctx.exception.code, 1)
            self.assertIn("::error::", stderr_buf.getvalue())
            with open(promo_path, "rb") as f:
                after_bytes = f.read()
            self.assertEqual(before_bytes, after_bytes)

    def test_critical_banner_failure_aborts_without_overwriting_any_json(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)
            promo_path = os.path.join(tmp_dir, "promocodes.json")
            banners_path = os.path.join(tmp_dir, "banners_schedule.json")
            with open(promo_path, "rb") as f:
                promo_before = f.read()
            with open(banners_path, "rb") as f:
                banners_before = f.read()

            stderr_buf = io.StringIO()
            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sync_promocodes, "parse_all_games", return_value=[]), \
                 mock.patch.object(sync_promocodes, "parse_ennead_codes", return_value=[]), \
                 mock.patch.object(sync_promocodes, "verify_candidates", return_value=[]), \
                 mock.patch.object(
                     sync_promocodes,
                     "parse_all_official_data",
                     return_value={"banners": [], "weapon_banners": [], "patches": {}, "errors": {0: "e0", 1: "e1", 2: "e2", 3: "e3"}},
                 ), \
                 mock.patch.object(sync_promocodes, "parse_ennead_banners", return_value=[]), \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py"]), \
                 redirect_stderr(stderr_buf):
                with self.assertRaises(SystemExit) as ctx:
                    sync_promocodes.main()

            self.assertEqual(ctx.exception.code, 1)
            self.assertIn("::error::", stderr_buf.getvalue())
            with open(promo_path, "rb") as f:
                self.assertEqual(promo_before, f.read())
            with open(banners_path, "rb") as f:
                self.assertEqual(banners_before, f.read())


class ScopeIsolationTests(unittest.TestCase):
    def test_scope_codes_ignores_banners_and_never_calls_banner_scrapers(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)
            banners_path = os.path.join(tmp_dir, "banners_schedule.json")
            weapon_path = os.path.join(tmp_dir, "weapon_banners.json")
            pending_banners_path = os.path.join(tmp_dir, "pending_banners.json")
            with open(banners_path, "rb") as f:
                banners_before = f.read()
            with open(weapon_path, "rb") as f:
                weapon_before = f.read()
            with open(pending_banners_path, "rb") as f:
                pending_before = f.read()

            new_code = {
                "id": "ennead_0_scopetest1",
                "game_type": 0,
                "code": "SCOPETEST1",
                "rewards_description_ru": "60 Камней Истока",
                "rewards_description_en": "60 Primogems",
                "reward_types": ["PRIMOGEM"],
                "status": "ACTIVE",
                "expires_at": None,
                "expiry_confidence": "unknown",
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source_url": "https://api.ennead.cc/mihoyo/genshin/codes",
                "source_type": "trusted_api",
                "verification_status": "verified",
                "verified_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "is_stream": False,
                "is_active": True,
            }

            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sync_promocodes, "parse_all_games", return_value=[]), \
                 mock.patch.object(sync_promocodes, "parse_ennead_codes", return_value=[new_code]), \
                 mock.patch.object(sync_promocodes, "verify_candidates", return_value=[]), \
                 mock.patch.object(sync_promocodes, "notify_new_codes"), \
                 mock.patch.object(sync_promocodes, "parse_all_official_data") as official_mock, \
                 mock.patch.object(sync_promocodes, "parse_ennead_banners") as ennead_banners_mock, \
                 mock.patch.object(sync_promocodes, "moderate_banners") as mod_banners_mock, \
                 mock.patch.object(sync_promocodes, "save_pending_banners") as save_pending_mock, \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py", "--scope", "codes"]):
                sync_promocodes.main()

            official_mock.assert_not_called()
            ennead_banners_mock.assert_not_called()
            mod_banners_mock.assert_not_called()
            save_pending_mock.assert_not_called()

            with open(banners_path, "rb") as f:
                self.assertEqual(banners_before, f.read())
            with open(weapon_path, "rb") as f:
                self.assertEqual(weapon_before, f.read())
            with open(pending_banners_path, "rb") as f:
                self.assertEqual(pending_before, f.read())

            with open(os.path.join(tmp_dir, "promocodes.json"), "r", encoding="utf-8") as f:
                saved_promos = json.load(f)
            self.assertIn("SCOPETEST1", {c["code"] for c in saved_promos["codes"]})

    def test_scope_banners_ignores_promocodes_and_never_calls_promo_scrapers(self):
        old_created = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as tmp_dir:
            _seed_workspace(tmp_dir, old_created)
            promo_path = os.path.join(tmp_dir, "promocodes.json")
            quarantine_path = os.path.join(tmp_dir, "quarantine_codes.json")
            with open(promo_path, "rb") as f:
                promo_before = f.read()
            with open(quarantine_path, "rb") as f:
                quarantine_before = f.read()

            today = date.today()
            official_banner = {
                "id": "genshin_9_9_1",
                "type": "CHARACTER",
                "game_type": 0,
                "version": "9.9",
                "phase": 1,
                "start_date": (today + timedelta(days=10)).isoformat(),
                "end_date": (today + timedelta(days=31)).isoformat(),
                "status": "ANNOUNCED",
                "featured_five_stars_ru": ["Тестовый персонаж"],
                "featured_five_stars_en": ["Test Character"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_url": "https://genshin.hoyoverse.com/en/news/detail/999",
                "source_id": "999",
                "source_type": "official",
                "verification_status": "verified",
                "verified_at": f"{(today - timedelta(days=6)).isoformat()}T00:00:00Z",
            }

            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp_dir), \
                 mock.patch.object(sync_promocodes, "parse_all_games") as fandom_mock, \
                 mock.patch.object(sync_promocodes, "parse_ennead_codes") as ennead_codes_mock, \
                 mock.patch.object(sync_promocodes, "verify_candidates") as verify_mock, \
                 mock.patch.object(sync_promocodes, "moderate_promocodes") as mod_promos_mock, \
                 mock.patch.object(sync_promocodes, "save_quarantined_codes") as save_quarantine_mock, \
                 mock.patch.object(
                     sync_promocodes,
                     "parse_all_official_data",
                     return_value={"banners": [official_banner], "weapon_banners": [], "patches": {}, "errors": {}},
                 ), \
                 mock.patch.object(sync_promocodes, "parse_ennead_banners", return_value=[]), \
                 mock.patch.object(sync_promocodes, "notify_new_banners"), \
                 mock.patch.object(sys, "argv", ["sync_promocodes.py", "--scope", "banners"]):
                sync_promocodes.main()

            fandom_mock.assert_not_called()
            ennead_codes_mock.assert_not_called()
            verify_mock.assert_not_called()
            mod_promos_mock.assert_not_called()
            save_quarantine_mock.assert_not_called()

            with open(promo_path, "rb") as f:
                self.assertEqual(promo_before, f.read())
            with open(quarantine_path, "rb") as f:
                self.assertEqual(quarantine_before, f.read())
            self.assertFalse(os.path.exists(os.path.join(tmp_dir, "QUARANTINE_CODES.md")))

            with open(os.path.join(tmp_dir, "banners_schedule.json"), "r", encoding="utf-8") as f:
                saved_banners = json.load(f)
            banner_ids = {b["id"] for b in saved_banners["games"][0]["banners"]}
            self.assertIn("genshin_9_9_1", banner_ids)


if __name__ == "__main__":
    unittest.main()
