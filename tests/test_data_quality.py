import json
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from scripts.lib import wiki_assets
from scripts.lib.permanent_codes import get_permanent_allowlist, load_permanent_codes
from scripts.sync import sync_promocodes
from scripts.tools import lint_data

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPLACEMENT_RE = re.compile(r"\?{2,}|\ufffd")
PERMANENT_ALLOWLIST = get_permanent_allowlist(BASE_DIR)


def load(name):
    with open(os.path.join(BASE_DIR, name), "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


class DataQualityTests(unittest.TestCase):
    def test_no_replacement_characters(self):
        for name in ("promocodes.json", "banners_schedule.json", "game_catalog.json"):
            raw = json.dumps(load(name), ensure_ascii=False)
            self.assertIsNone(REPLACEMENT_RE.search(raw), f"Broken characters in {name}")

    def test_expired_codes_have_no_future_expiry(self):
        now = datetime.now(timezone.utc)
        for entry in load("promocodes.json")["codes"]:
            if entry.get("status") != "EXPIRED":
                continue
            expires_at = parse_iso(entry.get("expires_at"))
            if expires_at is not None:
                self.assertLessEqual(
                    expires_at,
                    now,
                    f"{entry.get('code')} is EXPIRED but expires in the future",
                )

    def test_active_codes_have_source_or_manual_check(self):
        for entry in load("promocodes.json")["codes"]:
            if entry.get("status") not in ("ACTIVE", "STREAM", "NEW"):
                continue
            self.assertEqual(
                entry.get("verification_status"),
                "verified",
                f"{entry.get('code')} is active but not verified",
            )
            self.assertTrue(
                entry.get("source_url") or entry.get("source_type") in ("manual_in_game", "community", "trusted_api"),
                f"{entry.get('code')} has no source",
            )

    def test_permanent_codes_are_allowlisted(self):
        for entry in load("promocodes.json")["codes"]:
            if entry.get("status") != "PERMANENT":
                continue
            key = (entry.get("game_type"), entry.get("code"))
            self.assertIn(key, PERMANENT_ALLOWLIST)

    def test_current_banners_are_verified(self):
        for game in load("banners_schedule.json")["games"]:
            for banner in game.get("banners", []):
                if banner.get("status") not in ("CURRENT", "ANNOUNCED"):
                    continue
                self.assertEqual(
                    banner.get("verification_status"),
                    "verified",
                    f"{banner.get('id')} is not verified",
                )
                self.assertTrue(banner.get("source_url"), f"{banner.get('id')} has no source")
                self.assertTrue(banner.get("source_id"), f"{banner.get('id')} has no source_id")
                self.assertTrue(banner.get("verified_at"), f"{banner.get('id')} has no verified_at")

    def test_quarantine_does_not_contain_published_codes(self):
        published = {
            (entry.get("game_type"), entry.get("code"))
            for entry in load("promocodes.json")["codes"]
        }
        path = os.path.join(BASE_DIR, "quarantine_codes.json")
        if not os.path.exists(path):
            return
        for entry in load("quarantine_codes.json").get("codes", []):
            self.assertNotIn((entry.get("game_type"), entry.get("code")), published)

    def test_banner_dates_are_ordered(self):
        for name in ("banners_schedule.json", "weapon_banners.json"):
            for game in load(name).get("games", []):
                for banner in game.get("banners", []):
                    start_date = banner.get("start_date")
                    end_date = banner.get("end_date")
                    if start_date and end_date:
                        self.assertGreaterEqual(
                            end_date,
                            start_date,
                            f"{banner.get('id')} in {name} has end_date < start_date",
                        )


class Stage1ValidationTests(unittest.TestCase):
    def test_validate_dataset_rejects_empty_weapon_banners(self):
        with self.assertRaises(ValueError):
            sync_promocodes.validate_dataset_before_save(
                "weapon_banners.json",
                {"schema_version": 1, "games": [{"game_type": 0, "banners": []}]},
            )

    def test_validate_dataset_rejects_mismatched_ru_en_banner_lists(self):
        with self.assertRaises(ValueError):
            sync_promocodes.validate_dataset_before_save(
                "banners_schedule.json",
                {
                    "schema_version": 1,
                    "games": [{
                        "game_type": 2,
                        "banners": [{
                            "id": "zzz_3_4_1",
                            "featured_five_stars_ru": ["Санбрингер", "Robin", "Зарянка"],
                            "featured_five_stars_en": ["Sunbringer", "Robin"],
                            "featured_four_stars_ru": [],
                            "featured_four_stars_en": [],
                        }],
                    }],
                },
            )

        with self.assertRaises(ValueError):
            sync_promocodes.validate_dataset_before_save(
                "weapon_banners.json",
                {
                    "schema_version": 1,
                    "games": [{
                        "game_type": 2,
                        "banners": [{
                            "id": "zzz_weapon_3_4_1",
                            "featured_five_stars_ru": ["Опаляющее дыхание"],
                            "featured_five_stars_en": ["Scorching Breath"],
                            "featured_four_stars_ru": ["A", "B"],
                            "featured_four_stars_en": ["A"],
                        }],
                    }],
                },
            )

    def test_save_json_mirrors_conditionally_to_gachapoint_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub_dir = os.path.join(tmp, "GachaPoint-Data")
            assets_dir = os.path.join(tmp, "GachaPoint", "app", "src", "main", "assets", "data")
            os.makedirs(hub_dir)
            os.makedirs(assets_dir)
            target_file = os.path.join(hub_dir, "weapon_banners.json")
            payload = {
                "schema_version": 1,
                "games": [{"game_type": 0, "banners": [{"id": "b1"}]}],
            }
            with mock.patch.object(sync_promocodes, "ROOT_DIR", hub_dir):
                saved = sync_promocodes.save_json(target_file, payload)
            self.assertTrue(saved)
            self.assertTrue(os.path.exists(os.path.join(assets_dir, "weapon_banners.json")))

        with tempfile.TemporaryDirectory() as tmp_no_android:
            hub_dir = os.path.join(tmp_no_android, "GachaPoint-Data")
            os.makedirs(hub_dir)
            target_file = os.path.join(hub_dir, "weapon_banners.json")
            payload = {
                "schema_version": 1,
                "games": [{"game_type": 0, "banners": [{"id": "b1"}]}],
            }
            with mock.patch.object(sync_promocodes, "ROOT_DIR", hub_dir):
                saved = sync_promocodes.save_json(target_file, payload)
            self.assertTrue(saved)

    def test_lint_reports_debt_as_non_blocking_advisories_and_checks_weapon_banners(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "game_catalog.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "schema_version": 1,
                    "games": [{
                        "game_type": 0,
                        "items": [{
                            "name_ru": "Key of Mirroring",
                            "name_en": "Key of Mirroring",
                            "rarity": "5★",
                            "type": "WEAPON",
                            "is_standard": False,
                            "icon_path": "",
                            "aliases": ["Key of Mirroring"],
                        }],
                    }],
                }, f)
            with open(os.path.join(tmp, "weapon_banners.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "schema_version": 1,
                    "games": [{
                        "game_type": 0,
                        "banners": [{
                            "id": "wb_1",
                            "type": "CHARACTER",
                            "version": "1.0",
                            "phase": 1,
                            "start_date": "2020-01-01",
                            "end_date": "2020-01-20",
                            "status": "EXPIRED",
                            "featured_five_stars_ru": ["Key of Mirroring"],
                            "featured_five_stars_en": ["Key of Mirroring"],
                            "featured_four_stars_ru": [],
                            "featured_four_stars_en": [],
                        }],
                    }],
                }, f)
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
                        },
                        {
                            "game_type": 1,
                            "code": "STARRAILGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "50 Звёздного нефрита",
                            "rewards_description_en": "50 Stellar Jade",
                        },
                        {
                            "game_type": 2,
                            "code": "ZENLESSGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "50 Полихромов",
                            "rewards_description_en": "50 Polychromes",
                        },
                        {
                            "game_type": 3,
                            "code": "HONKAIGIFT",
                            "status": "PERMANENT",
                            "rewards_description_ru": "30 Кристаллов",
                            "rewards_description_en": "30 Crystals",
                        },
                        {
                            "game_type": 3,
                            "code": "FLAVOR2",
                            "status": "EXPIRED",
                            "rewards_description_ru": "4 HOHO Vacation Tickets",
                            "rewards_description_en": "4 HOHO Vacation Tickets",
                        },
                    ],
                }, f)

            advisories = []
            lookup, cat_err, cat_warn = lint_data.lint_catalog(tmp, advisories=advisories)
            wb_err, wb_warn = lint_data.lint_banners(
                tmp, lookup, "weapon_banners.json", advisories=advisories
            )
            promo_err, promo_warn = lint_data.lint_promocodes(tmp, advisories=advisories)

            self.assertEqual(cat_err, [])
            self.assertEqual(cat_warn, [])
            self.assertEqual(promo_err, [])
            self.assertEqual(promo_warn, [])
            self.assertEqual(wb_warn, [])
            self.assertTrue(any("expected type 'WEAPON'" in e for e in wb_err))
            self.assertTrue(any("missing 'icon_path'" in a for a in advisories))
            self.assertTrue(any("untranslated name_ru == name_en" in a for a in advisories))
            self.assertTrue(any("untranslated Latin text" in a for a in advisories))

    def test_permanent_codes_loaded_from_single_config(self):
        cfg_map, mandatory = load_permanent_codes(BASE_DIR)
        self.assertEqual(set(sync_promocodes.PERMANENT_CODES.keys()), set(cfg_map.keys()))
        self.assertEqual(sync_promocodes.MANDATORY_PERMANENT_CODES, mandatory)
        self.assertEqual(PERMANENT_ALLOWLIST, set(cfg_map.keys()))
        self.assertEqual(
            mandatory,
            {(0, "GENSHINGIFT"), (1, "STARRAILGIFT"), (2, "ZENLESSGIFT"), (3, "HONKAIGIFT")},
        )

    def test_unresolved_banner_entity_is_blocking_warning(self):
        today = date.today()
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "banners_schedule.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "schema_version": 1,
                    "games": [{
                        "game_type": 2,
                        "banners": [{
                            "id": "zzz_9_9_1",
                            "type": "CHARACTER",
                            "version": "9.9",
                            "phase": 1,
                            "start_date": (today + timedelta(days=10)).isoformat(),
                            "end_date": (today + timedelta(days=31)).isoformat(),
                            "status": "ANNOUNCED",
                            "featured_five_stars_ru": ["Unknown"],
                            "featured_five_stars_en": ["Unknown"],
                            "featured_four_stars_ru": [],
                            "featured_four_stars_en": [],
                            "verification_status": "verified",
                            "source_type": "official",
                            "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/123",
                            "source_id": "123",
                            "verified_at": f"{(today - timedelta(days=6)).isoformat()}T00:00:00Z",
                        }],
                    }],
                }, f)

            advisories = []
            errors, warnings = lint_data.lint_banners(
                tmp, {0: {}, 1: {}, 2: {}, 3: {}}, "banners_schedule.json", advisories=advisories
            )
            self.assertEqual(warnings, [])
            self.assertEqual(advisories, [])
            self.assertTrue(any("not found in game_catalog.json" in e for e in errors))

    def test_wiki_assets_hoyowiki_primary_and_fandom_fallback(self):
        with mock.patch.object(
            wiki_assets,
            "fetch_hoyowiki_menu",
            side_effect=[
                {"100": {"entry_page_id": "100", "name": "Furina", "icon_url": "https://hw.example/furina.png"}},
                {"100": {"entry_page_id": "100", "name": "Фурина"}},
            ],
        ), mock.patch.object(wiki_assets, "fetch_fandom_image_url") as fandom_img_mock:
            meta = wiki_assets.resolve_entity_metadata(0, "CHARACTER", "Furina")

        self.assertEqual(meta["name_ru"], "Фурина")
        self.assertEqual(meta["icon_url"], "https://hw.example/furina.png")
        self.assertEqual(meta["source"], "hoyowiki")
        fandom_img_mock.assert_not_called()

        with mock.patch.object(
            wiki_assets,
            "fetch_hoyowiki_menu",
            side_effect=[
                {"1229": {"entry_page_id": "1229", "name": "Robin", "icon_url": "https://hw.example/robin_skewed.png"}},
                {},
            ],
        ), mock.patch.object(wiki_assets, "fetch_hoyowiki_entry_name", return_value="Зарянка"), \
             mock.patch.object(
                 wiki_assets,
                 "fetch_fandom_image_url",
                 return_value=("File:Agent Robin Icon.png", "https://fandom.example/robin_icon.png"),
             ) as fandom_img_mock:
            zzz_meta = wiki_assets.resolve_entity_metadata(2, "CHARACTER", "Robin")

        self.assertEqual(zzz_meta["name_ru"], "Зарянка")
        self.assertEqual(zzz_meta["icon_url"], "https://fandom.example/robin_icon.png")
        self.assertEqual(zzz_meta["source"], "hoyowiki")
        self.assertFalse(hasattr(wiki_assets, "fetch_hoyowiki_entry_portrait"))
        fandom_img_mock.assert_called_once()
        self.assertEqual(
            fandom_img_mock.call_args[0][1],
            ["File:Agent Robin Icon.png", "File:Robin Icon.png"],
        )
        self.assertEqual(
            wiki_assets.fandom_image_candidates(2, "CHARACTER", "Anby (Soldier 0)"),
            ["File:Agent Soldier 0 - Anby Icon.png", "File:Soldier 0 - Anby Icon.png"],
        )

        with mock.patch.object(wiki_assets, "fetch_hoyowiki_menu", return_value={}), \
             mock.patch.object(wiki_assets, "fetch_fandom_image_url", return_value=("File:A.png", "https://fandom.example/a.png")), \
             mock.patch.object(wiki_assets, "fetch_fandom_langlinks_for_titles", return_value={}):
            fallback_meta = wiki_assets.resolve_entity_metadata(3, "WEAPON", "Burn the Long Night: Luminare")

        self.assertEqual(fallback_meta["icon_url"], "https://fandom.example/a.png")
        self.assertEqual(fallback_meta["source"], "fandom")
        cands = wiki_assets.fandom_image_candidates(3, "WEAPON", "Burn the Long Night: Luminare")
        self.assertIn("File:Burn the Long Night - Luminare (5) (Icon).png", cands)

    def test_is_skewed_zzz_card_detects_parallelogram_alpha(self):
        from PIL import Image, ImageDraw

        skewed = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw = ImageDraw.Draw(skewed)
        for y in range(256):
            x0 = 10 + int(y * 0.25)
            x1 = min(255, x0 + 184)
            draw.line([(x0, y), (x1, y)], fill=(255, 255, 255, 255))
        self.assertTrue(wiki_assets.is_skewed_zzz_card(skewed))

        square = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw_sq = ImageDraw.Draw(square)
        draw_sq.rectangle([10, 0, 245, 255], fill=(255, 255, 255, 255))
        self.assertFalse(wiki_assets.is_skewed_zzz_card(square))

        robin_path = os.path.join(BASE_DIR, "avatars", "2", "characters", "robin.png")
        with Image.open(robin_path) as robin_im:
            self.assertEqual(robin_im.format, "PNG")
            self.assertEqual(robin_im.mode, "RGBA")
            self.assertEqual(robin_im.size, (256, 256))
            self.assertFalse(wiki_assets.is_skewed_zzz_card(robin_im))
            self.assertFalse(wiki_assets.is_splash_or_faded_portrait(robin_im))

    def test_is_splash_or_faded_portrait_rejects_faded_and_sparse_images(self):
        import io
        from PIL import Image, ImageDraw

        faded = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw_faded = ImageDraw.Draw(faded)
        draw_faded.rectangle([16, 0, 240, 191], fill=(255, 255, 255, 255))
        for y in range(192, 256):
            alpha_val = max(20, 240 - (y - 192) * 3)
            draw_faded.line([(16, y), (240, y)], fill=(255, 255, 255, alpha_val))
        self.assertTrue(wiki_assets.is_splash_or_faded_portrait(faded))

        sparse = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw_sparse = ImageDraw.Draw(sparse)
        draw_sparse.rectangle([96, 64, 160, 255], fill=(255, 255, 255, 255))
        self.assertTrue(wiki_assets.is_splash_or_faded_portrait(sparse))

        closeup = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw_close = ImageDraw.Draw(closeup)
        draw_close.rectangle([16, 0, 240, 255], fill=(255, 255, 255, 255))
        self.assertFalse(wiki_assets.is_splash_or_faded_portrait(closeup))

        buf = io.BytesIO()
        faded.save(buf, format="PNG")
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "faded.png")
            with mock.patch.object(wiki_assets, "urlopen_with_retry", return_value=buf.getvalue()):
                with self.assertRaises(ValueError):
                    wiki_assets.download_and_format_avatar(
                        "https://example.com/faded.png",
                        dest,
                        item_type="CHARACTER",
                    )

    def test_avatar_override_copies_valid_png_without_network(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            override_file = os.path.join(tmp, "overrides", "avatars", "2", "characters", "sunbringer.png")
            dest_file = os.path.join(tmp, "avatars", "2", "characters", "sunbringer.png")
            os.makedirs(os.path.dirname(override_file), exist_ok=True)
            img = Image.new("RGBA", (256, 256), (12, 34, 56, 255))
            img.save(override_file, format="PNG")
            with open(override_file, "rb") as f:
                expected_bytes = f.read()

            with mock.patch.object(wiki_assets, "urlopen_with_retry") as net_mock:
                size = wiki_assets.download_and_format_avatar(
                    "https://example.com/remote.png",
                    dest_file,
                    base_dir=tmp,
                )
            net_mock.assert_not_called()
            self.assertEqual(size, len(expected_bytes))
            with open(dest_file, "rb") as f:
                self.assertEqual(f.read(), expected_bytes)

    def test_avatar_override_rejects_invalid_size_or_mode(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            override_file = os.path.join(tmp, "overrides", "avatars", "2", "characters", "bad.png")
            dest_file = os.path.join(tmp, "avatars", "2", "characters", "bad.png")
            os.makedirs(os.path.dirname(override_file), exist_ok=True)
            Image.new("RGB", (256, 256), (12, 34, 56)).save(override_file, format="PNG")
            with self.assertRaises(ValueError):
                wiki_assets.download_and_format_avatar(
                    "https://example.com/remote.png",
                    dest_file,
                    base_dir=tmp,
                )

            Image.new("RGBA", (128, 128), (12, 34, 56, 255)).save(override_file, format="PNG")
            with self.assertRaises(ValueError):
                wiki_assets.download_and_format_avatar(
                    "https://example.com/remote.png",
                    dest_file,
                    base_dir=tmp,
                )

    def test_build_contact_sheet_warns_on_invalid_png(self):
        from PIL import Image
        from scripts.build_contact_sheet import build_contact_sheet

        with tempfile.TemporaryDirectory() as tmp:
            icons_dir = os.path.join(tmp, "icons")
            os.makedirs(icons_dir, exist_ok=True)
            Image.new("RGBA", (256, 256), (10, 20, 30, 255)).save(os.path.join(icons_dir, "ok.png"))
            Image.new("RGB", (128, 128), (200, 10, 10)).save(os.path.join(icons_dir, "bad.png"))
            out_path = os.path.join(tmp, "sheet.png")
            saved_path, count, warnings = build_contact_sheet(icons_dir, output_path=out_path, columns=2)
            self.assertEqual(saved_path, out_path)
            self.assertEqual(count, 2)
            self.assertEqual(len(warnings), 1)
            self.assertIn("bad.png", warnings[0])
            self.assertTrue(os.path.isfile(out_path))

    def test_character_portrait_rejects_low_res_and_elongated_and_avoids_squashing(self):
        from PIL import Image, ImageDraw

        low_res = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(low_res, item_type="CHARACTER", source_url="test://low")

        padded_low = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(padded_low).rectangle([80, 80, 170, 170], fill=(255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(padded_low, item_type="CHARACTER", source_url="test://padded_low")

        tall_splash = Image.new("RGBA", (200, 320), (255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(tall_splash, item_type="CHARACTER", source_url="test://tall")
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(tall_splash, item_type="ASTRAL_OP", source_url="test://tall_astral")

        wide_banner = Image.new("RGBA", (320, 200), (255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(wide_banner, item_type="CHARACTER", source_url="test://wide")

        portrait = Image.new("RGBA", (300, 200), (20, 20, 20, 255))
        ImageDraw.Draw(portrait).rectangle([100, 50, 199, 149], fill=(255, 255, 255, 255))
        fitted = wiki_assets.format_avatar_image(portrait, item_type="CHARACTER", source_url="test://fit")
        self.assertEqual(fitted.size, (256, 256))
        white_xs = [x for x in range(256) if fitted.getpixel((x, 128))[0] > 200]
        white_ys = [y for y in range(256) if fitted.getpixel((128, y))[0] > 200]
        self.assertGreater(len(white_xs), 120)
        self.assertAlmostEqual(len(white_xs), len(white_ys), delta=4)

    def test_weapon_icon_preserves_aspect_ratio_and_rejects_low_res(self):
        from PIL import Image

        low_square = Image.new("RGBA", (90, 90), (255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(low_square, item_type="WEAPON", source_url="test://low_sq")

        low_short = Image.new("RGBA", (128, 80), (255, 255, 255, 255))
        with self.assertRaises(ValueError):
            wiki_assets.format_avatar_image(low_short, item_type="WEAPON", source_url="test://low_short")

        hi3_weapon = Image.new("RGBA", (128, 113), (10, 120, 220, 255))
        fitted_hi3 = wiki_assets.format_avatar_image(hi3_weapon, item_type="WEAPON", source_url="test://hi3_wpn")
        self.assertEqual(fitted_hi3.size, (256, 256))
        self.assertEqual(fitted_hi3.getpixel((128, 128)), (10, 120, 220, 255))

        wide_weapon = Image.new("RGBA", (400, 200), (255, 0, 0, 255))
        contained = wiki_assets.format_avatar_image(wide_weapon, item_type="WEAPON", source_url="test://wide_wpn")
        self.assertEqual(contained.size, (256, 256))
        self.assertEqual(contained.getpixel((128, 10))[3], 0)
        self.assertEqual(contained.getpixel((128, 128)), (255, 0, 0, 255))
        self.assertEqual(contained.getpixel((128, 245))[3], 0)

    def test_download_and_format_avatar_records_report_entries(self):
        import io
        from PIL import Image

        ok_buf = io.BytesIO()
        Image.new("RGBA", (200, 200), (10, 20, 30, 255)).save(ok_buf, format="PNG")
        bad_buf = io.BytesIO()
        Image.new("RGBA", (100, 100), (10, 20, 30, 255)).save(bad_buf, format="PNG")

        report = []
        with tempfile.TemporaryDirectory() as tmp:
            ok_dest = os.path.join(tmp, "ok.png")
            bad_dest = os.path.join(tmp, "bad.png")
            with mock.patch.object(wiki_assets, "urlopen_with_retry", return_value=ok_buf.getvalue()):
                wiki_assets.download_and_format_avatar(
                    "https://example.com/ok.png",
                    ok_dest,
                    item_type="CHARACTER",
                    base_dir=tmp,
                    report=report,
                )
            with mock.patch.object(wiki_assets, "urlopen_with_retry", return_value=bad_buf.getvalue()):
                with self.assertRaises(ValueError):
                    wiki_assets.download_and_format_avatar(
                        "https://example.com/bad.png",
                        bad_dest,
                        item_type="CHARACTER",
                        base_dir=tmp,
                        report=report,
                    )
            report_file = wiki_assets.save_assets_report(report, report_path=os.path.join(tmp, "assets_report.json"))
            with open(report_file, "r", encoding="utf-8") as handle:
                saved = json.load(handle)

        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0]["status"], "ok")
        self.assertEqual((saved[0]["orig_width"], saved[0]["orig_height"]), (200, 200))
        self.assertEqual(saved[1]["status"], "rejected")
        self.assertEqual((saved[1]["orig_width"], saved[1]["orig_height"]), (100, 100))
        self.assertIn("128px", saved[1]["reason"])

    def test_manual_banners_merge_by_id_and_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            manual_payload = {
                "banners": [
                    {
                        "id": "genshin_7_2_2",
                        "game_type": 0,
                        "type": "CHARACTER",
                        "version": "7.2",
                        "phase": 2,
                        "start_date": "2026-11-24",
                        "end_date": "2026-12-16",
                        "featured_five_stars_ru": ["Цзы Бай"],
                        "featured_five_stars_en": ["Zibai"],
                    },
                    {
                        "id": "zzz_weapon_3_4_2",
                        "game_type": 2,
                        "type": "WEAPON",
                        "version": "3.4",
                        "phase": 2,
                        "start_date": "2027-01-01",
                        "end_date": "2027-01-12",
                        "featured_five_stars_ru": ["Дар звёзд"],
                        "featured_five_stars_en": ["Gift of Stardust"],
                    },
                ]
            }
            with open(os.path.join(tmp, "manual_banners.json"), "w", encoding="utf-8") as handle:
                json.dump(manual_payload, handle)

            sched_entries, weapon_entries = sync_promocodes.load_manual_banners(tmp)
            self.assertEqual(len(sched_entries), 1)
            self.assertEqual(len(weapon_entries), 1)

            sched_data = {
                "schema_version": 1,
                "games": [{"game_type": 0, "banners": [{"id": "genshin_7_2_2", "end_date": "2026-12-15"}]}],
            }
            weapon_data = {"schema_version": 1, "games": [{"game_type": 2, "banners": []}]}
            sync_promocodes.merge_manual_banners(sched_data, sched_entries)
            sync_promocodes.merge_manual_banners(weapon_data, weapon_entries)

            self.assertEqual(sched_data["games"][0]["banners"][0]["end_date"], "2026-12-16")
            self.assertEqual(weapon_data["games"][0]["banners"][0]["id"], "zzz_weapon_3_4_2")

    def test_validate_dataset_rejects_per_game_drop_over_20_percent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "banners_schedule.json")
            existing = {
                "schema_version": 1,
                "games": [
                    {"game_type": 0, "banners": [{"id": f"g0_{i}"} for i in range(10)]},
                    {"game_type": 1, "banners": [{"id": f"g1_{i}"} for i in range(10)]},
                ],
            }
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(existing, handle)

            shrunk = {
                "schema_version": 1,
                "games": [
                    {"game_type": 0, "banners": [{"id": f"g0_{i}"} for i in range(7)]},
                    {"game_type": 1, "banners": [{"id": f"g1_{i}"} for i in range(10)]},
                ],
            }
            with self.assertRaises(ValueError):
                sync_promocodes.validate_dataset_before_save(path, shrunk)

    def test_lint_banners_enforces_duration_and_catalog_icons(self):
        with tempfile.TemporaryDirectory() as tmp:
            icon_rel = "avatars/0/characters/hero.png"
            icon_abs = os.path.join(tmp, icon_rel)
            os.makedirs(os.path.dirname(icon_abs), exist_ok=True)
            with open(icon_abs, "wb") as handle:
                handle.write(b"png")

            catalog_lookup = {
                0: {
                    "герой": {"name_ru": "Герой", "name_en": "Hero", "icon_path": icon_rel},
                    "hero": {"name_ru": "Герой", "name_en": "Hero", "icon_path": icon_rel},
                    "безиконки": {"name_ru": "БезИконки", "name_en": "NoIcon", "icon_path": ""},
                    "noicon": {"name_ru": "БезИконки", "name_en": "NoIcon", "icon_path": ""},
                },
                3: {
                    "валькирия": {"name_ru": "Валькирия", "name_en": "Valkyrie", "icon_path": icon_rel},
                    "valkyrie": {"name_ru": "Валькирия", "name_en": "Valkyrie", "icon_path": icon_rel},
                },
            }
            payload = {
                "schema_version": 1,
                "games": [
                    {
                        "game_type": 0,
                        "banners": [
                            {
                                "id": "b_bad_dur",
                                "type": "CHARACTER",
                                "version": "1.0",
                                "phase": 1,
                                "start_date": "2020-01-01",
                                "end_date": "2020-01-05",
                                "status": "EXPIRED",
                                "featured_five_stars_ru": ["Герой"],
                                "featured_five_stars_en": ["Hero"],
                            },
                            {
                                "id": "b_no_icon",
                                "type": "CHARACTER",
                                "version": "1.0",
                                "phase": 2,
                                "start_date": "2020-01-06",
                                "end_date": "2020-01-26",
                                "status": "EXPIRED",
                                "featured_five_stars_ru": ["БезИконки"],
                                "featured_five_stars_en": ["NoIcon"],
                            },
                        ],
                    },
                    {
                        "game_type": 3,
                        "banners": [
                            {
                                "id": "hi3_ok_63d",
                                "type": "CHARACTER",
                                "version": "9.1",
                                "phase": 1,
                                "start_date": "2020-01-01",
                                "end_date": "2020-03-04",
                                "status": "EXPIRED",
                                "featured_five_stars_ru": ["Валькирия"],
                                "featured_five_stars_en": ["Valkyrie"],
                            }
                        ],
                    },
                ],
            }
            with open(os.path.join(tmp, "banners_schedule.json"), "w", encoding="utf-8") as handle:
                json.dump(payload, handle)

            advisories = []
            errors, _warnings = lint_data.lint_banners(
                tmp, catalog_lookup, "banners_schedule.json", advisories=advisories
            )
            self.assertTrue(any("b_bad_dur" in err and "duration" in err for err in errors))
            self.assertFalse(any("b_no_icon" in err for err in errors))
            self.assertTrue(any("b_no_icon" in adv and "icon_path" in adv for adv in advisories))
            self.assertFalse(any("hi3_ok_63d" in err for err in errors))

    def test_lint_data_parse_args_and_scope_codes(self):
        self.assertEqual(lint_data.parse_args(["--strict", "--scope", "codes"]), (True, "codes"))
        self.assertEqual(lint_data.parse_args(["--scope=banners"]), (False, "banners"))
        with self.assertRaises(ValueError):
            lint_data.parse_args(["--scope", "invalid"])


if __name__ == "__main__":
    unittest.main()
