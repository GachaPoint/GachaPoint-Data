import json
import os
import tempfile
import unittest
from unittest import mock

from scripts.parsers.fandom_parser import extract_source_url, parse_rewards_from_text, parse_section_rows
from scripts.parsers.official_codes_parser import (
    discover_official_codes,
    verify_code,
)
from scripts.sync import sync_promocodes
from scripts.sync.sync_promocodes import (
    apply_official_verification,
    import_scraped_codes,
    merge_quarantine,
    moderate_promocodes,
    quarantine_unverified_codes,
)
from scripts.tools.lint_data import lint_promocodes


def source(game_type, text, url="https://www.hoyolab.com/article/1", source_id="1"):
    return {
        "game_type": game_type,
        "title": "Official post",
        "url": url,
        "source_id": source_id,
        "text": text,
    }


class OfficialCodeVerificationTests(unittest.TestCase):
    def test_verified_when_official_text_has_rewards(self):
        text = (
            "Use promo code ABC123 to receive 60 Primogems and 10,000 Mora. "
            "The code is valid until 2026/11/24 23:59."
        )
        result = verify_code(0, "ABC123", [source(0, text)])
        self.assertEqual(result["status"], "verified")
        self.assertIn("60", result["rewards_description_en"])
        self.assertEqual(result["expires_at"], "2026-11-24T23:59:59Z")
        self.assertEqual(result["expiry_confidence"], "official")

    def test_ambiguous_when_code_found_without_rewards(self):
        result = verify_code(0, "ABC123", [source(0, "Use promo code ABC123 during the event.")])
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["rewards_description_en"])

    def test_not_found_when_code_is_absent(self):
        result = verify_code(0, "ABC123", [source(0, "No codes here.")])
        self.assertEqual(result["status"], "not_found")

    def test_ignores_other_games(self):
        result = verify_code(0, "ABC123", [source(1, "Promo code ABC123 gives 60 Stellar Jade.")])
        self.assertEqual(result["status"], "not_found")

    def test_discovery_requires_context_and_digit(self):
        text = (
            "Promo code: ZZZ12345. "
            "Redemption code: KEEPUPWITHMITYA. "
            "Redeem at https://hsr.hoyoverse.com/gift?code=AHABLESSYOU. "
            "The Version 3.3 update is live. "
            "Use code UPDATE for nothing."
        )
        codes = [entry["code"] for entry in discover_official_codes([source(2, text)])]
        self.assertIn("ZZZ12345", codes)
        self.assertIn("KEEPUPWITHMITYA", codes)
        self.assertIn("AHABLESSYOU", codes)
        self.assertNotIn("UPDATE", codes)

    def test_ignores_unrelated_previous_sentence_rewards(self):
        text = (
            "Participate in events to get a total of Polychrome ×2,480 and more! "
            "Redemption Code: ZZZHSRCOLLAB ▼YouTube ▼ Pre-Register for Version 3.4."
        )
        result = verify_code(2, "ZZZHSRCOLLAB", [source(2, text)])
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["rewards_description_en"])

    def test_primary_currency_parses_thousands_separator(self):
        desc_ru, desc_en, reward_types = parse_rewards_from_text("Polychrome ×2,480", 2)
        self.assertEqual(desc_ru, "2 480 Полихромов")
        self.assertEqual(desc_en, "2 480 Polychromes")
        self.assertEqual(reward_types, ["POLYCHROME"])

    def test_apply_official_verification_does_not_renotify_active_verified(self):
        data = {
            "codes": [{
                "id": "scraped_2_zzzhsrcollab",
                "game_type": 2,
                "code": "ZZZHSRCOLLAB",
                "rewards_description_ru": "50 Полихромов",
                "rewards_description_en": "50 Polychromes",
                "reward_types": ["POLYCHROME"],
                "status": "ACTIVE",
                "is_active": True,
                "verification_status": "verified",
                "source_type": "official",
            }]
        }
        results = [{
            "game_type": 2,
            "code": "ZZZHSRCOLLAB",
            "status": "verified",
            "rewards_description_ru": "50 Полихромов",
            "rewards_description_en": "50 Polychromes",
            "reward_types": ["POLYCHROME"],
            "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/167509",
            "source_id": "167509",
            "expiry_confidence": "unknown",
            "expires_at": None,
        }]
        _, verified_new, review = apply_official_verification(
            data, [], results, "2026-12-01T12:00:00Z"
        )
        self.assertEqual(verified_new, [])
        self.assertEqual(review, [])


class FandomSourceTests(unittest.TestCase):
    def test_extracts_official_source_url(self):
        row = (
            '{{Code Row|KeepUpWithMitya|G|Guide to Charity*3|2026-11-04|unknown'
            '|ref=<ref>Hoyoverse: [https://genshin.hoyoverse.com/en/news/detail/167189 Event]</ref>}}'
        )
        self.assertEqual(
            extract_source_url(row),
            "https://genshin.hoyoverse.com/en/news/detail/167189",
        )

    def test_ignores_non_official_source_url(self):
        row = '{{Code Row|TESTCODE123|G|Primogem*60|2026-11-01|unknown|ref=<ref>https://example.com</ref>}}'
        self.assertIsNone(extract_source_url(row))

    def test_parse_section_rows_keeps_source_url(self):
        row = (
            '{{Code Row|TESTCODE123|G|Primogem*60|2026-11-01|unknown'
            '|ref=<ref>[https://genshin.hoyoverse.com/en/news/detail/1]</ref>}}'
        )
        items = parse_section_rows(row, 0, is_section_expired=False, seen_codes=set())
        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0]["source_url"],
            "https://genshin.hoyoverse.com/en/news/detail/1",
        )
        self.assertEqual(items[0]["source_type"], "community")
        self.assertEqual(items[0]["verification_status"], "unverified")
        self.assertIsNone(items[0]["verified_at"])

    def test_import_scraped_codes_quarantines_community_even_if_marked_verified(self):
        data = {"schema_version": 1, "codes": []}
        scraped = [{
            "id": "scraped_0_fandomnew1",
            "game_type": 0,
            "code": "FANDOMNEW1",
            "rewards_description_ru": "60 Камней Истока",
            "rewards_description_en": "60 Primogems",
            "reward_types": ["PRIMOGEM"],
            "status": "ACTIVE",
            "expires_at": None,
            "created_at": "2026-12-02T00:00:00Z",
            "source_url": "https://genshin-impact.fandom.com/wiki/Promotional_Code",
            "source_type": "community",
            "verification_status": "verified",
            "verified_at": "2026-12-02T00:00:00Z",
            "is_stream": False,
            "is_active": True,
        }]
        added, pending = import_scraped_codes(data, scraped)
        self.assertEqual(added, [])
        self.assertEqual(data["codes"], [])
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["code"], "FANDOMNEW1")
        self.assertEqual(pending[0]["verification_status"], "unverified")
        self.assertNotIn("verified_at", pending[0])

    def test_permanent_codes_protected_from_community_overwrite_and_quarantine(self):
        data = {
            "schema_version": 1,
            "codes": [{
                "id": "hsr_farewell",
                "game_type": 1,
                "code": "FAREWELL",
                "status": "PERMANENT",
                "is_stream": False,
                "is_active": True,
                "rewards_description_ru": "60 Звёздного нефрита",
                "rewards_description_en": "60 Stellar Jade",
                "reward_types": ["JADE"],
                "created_at": "2025-04-10T12:00:00Z",
                "expires_at": None,
                "verification_status": "verified",
                "expiry_confidence": "unknown",
                "source_url": "https://honkai-star-rail.fandom.com/wiki/Redemption_Code",
                "source_type": "community",
                "verified_at": "2026-12-02T06:02:09Z",
            }],
        }
        import_scraped_codes(data, [{
            "id": "scraped_1_farewell",
            "game_type": 1,
            "code": "FAREWELL",
            "rewards_description_ru": "60 Звёздного нефрита",
            "rewards_description_en": "60 Stellar Jade",
            "status": "ACTIVE",
            "source_url": "https://honkai-star-rail.fandom.com/wiki/Redemption_Code",
            "source_type": "community",
            "verification_status": "verified",
        }])
        moderated = moderate_promocodes(data)
        entry = moderated["codes"][0]
        self.assertEqual(entry["status"], "PERMANENT")
        self.assertTrue(entry["is_active"])
        self.assertEqual(entry["verification_status"], "legacy")
        self.assertEqual(entry["expiry_confidence"], "official")
        self.assertNotIn("source_type", entry)
        self.assertNotIn("verified_at", entry)
        self.assertNotIn("source_url", entry)

        quarantined, _, _ = apply_official_verification(
            moderated,
            [],
            [{"game_type": 1, "code": "FAREWELL", "status": "not_found"}],
            "2026-12-02T10:00:00Z",
        )
        self.assertEqual(quarantined, [])
        self.assertEqual(quarantine_unverified_codes(moderated), [])
        self.assertEqual(len(moderated["codes"]), 1)

    def test_merge_quarantine_strips_verified_at(self):
        merged = merge_quarantine(
            [{
                "game_type": 1,
                "code": "4TKSX77Y58QK",
                "verification_status": "unverified",
                "verified_at": "2026-12-02T06:02:11Z",
            }],
            [],
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["verification_status"], "unverified")
        self.assertNotIn("verified_at", merged[0])

    def test_moderate_promocodes_restores_manual_in_game_and_quarantines_community_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "code_checks.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "schema_version": 1,
                    "results": [
                        {"game_type": 0, "code": "MIJIQ23V2437", "result": "ok"},
                    ],
                }, f)

            data = {
                "schema_version": 1,
                "codes": [
                    {
                        "id": "scraped_0_mijiq23v2437",
                        "game_type": 0,
                        "code": "MIJIQ23V2437",
                        "rewards_description_ru": "10 000 Моры",
                        "rewards_description_en": "10 000 Mora",
                        "status": "ACTIVE",
                        "expires_at": None,
                        "created_at": "2026-11-04T12:00:00Z",
                        "source_url": "https://genshin-impact.fandom.com/wiki/Promotional_Code",
                        "source_type": "community",
                        "verification_status": "verified",
                        "verified_at": "2026-12-02T06:02:09Z",
                        "is_active": True,
                    },
                    {
                        "id": "scraped_2_agentvrelease34",
                        "game_type": 2,
                        "code": "AGENTVRELEASE34",
                        "rewards_description_ru": "30 Полихромов",
                        "rewards_description_en": "30 Polychromes",
                        "status": "ACTIVE",
                        "expires_at": None,
                        "created_at": "2026-12-01T12:00:00Z",
                        "source_url": "https://zenless-zone-zero.fandom.com/wiki/Redemption_Code",
                        "source_type": "community",
                        "verification_status": "verified",
                        "verified_at": "2026-12-02T06:02:10Z",
                        "is_active": True,
                    },
                ],
            }

            with mock.patch.object(sync_promocodes, "ROOT_DIR", tmp):
                moderated = moderate_promocodes(data)
            quarantined = quarantine_unverified_codes(moderated)

            self.assertEqual(len(moderated["codes"]), 1)
            self.assertEqual(moderated["codes"][0]["code"], "MIJIQ23V2437")
            self.assertEqual(moderated["codes"][0]["source_type"], "manual_in_game")
            self.assertEqual(moderated["codes"][0]["verification_status"], "verified")

            self.assertEqual(len(quarantined), 1)
            self.assertEqual(quarantined[0]["code"], "AGENTVRELEASE34")
            self.assertEqual(quarantined[0]["verification_status"], "unverified")
            self.assertNotIn("verified_at", quarantined[0])

    def test_lint_promocodes_rejects_active_community_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "promocodes.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "schema_version": 1,
                    "codes": [
                        {
                            "game_type": 0,
                            "code": "GENSHINGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "50 Камней Истока",
                            "rewards_description_en": "50 Primogems",
                            "verification_status": "legacy",
                        },
                        {
                            "game_type": 1,
                            "code": "STARRAILGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "50 Звёздного нефрита",
                            "rewards_description_en": "50 Stellar Jade",
                            "verification_status": "legacy",
                        },
                        {
                            "game_type": 2,
                            "code": "ZENLESSGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "50 Полихромов",
                            "rewards_description_en": "50 Polychromes",
                            "verification_status": "legacy",
                        },
                        {
                            "game_type": 2,
                            "code": "AGENTVRELEASE34",
                            "status": "ACTIVE",
                            "rewards_description_ru": "30 Полихромов",
                            "rewards_description_en": "30 Polychromes",
                            "source_url": "https://zenless-zone-zero.fandom.com/wiki/Redemption_Code",
                            "source_type": "community",
                            "verification_status": "verified",
                            "verified_at": "2026-12-02T06:02:10Z",
                        },
                        {
                            "game_type": 0,
                            "code": "EXPIRED123",
                            "status": "EXPIRED",
                            "rewards_description_ru": "10 000 Моры",
                            "rewards_description_en": "10 000 Mora",
                            "verification_status": "legacy",
                        },
                    ],
                }, f)

            errors, _ = lint_promocodes(tmp)
            self.assertTrue(
                any("AGENTVRELEASE34" in err and "community" in err for err in errors),
                f"Expected community verified error, got: {errors}",
            )


if __name__ == "__main__":
    unittest.main()
