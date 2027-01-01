import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

from scripts.parsers import ennead_parser, official_banners_parser
from scripts.parsers.ennead_parser import normalize_ennead_rewards, parse_ennead_banners
from scripts.parsers.fandom_parser import fix_mojibake, parse_rewards_from_text, parse_section_rows
from scripts.parsers.official_banners_parser import (
    GS_CHAR_RE,
    GS_WEAPON_RE,
    HSR_DATE_RANGE_RE,
    HSR_FIVE_RU_RE,
    HSR_FOUR_RU_BLOCK_RE,
    HSR_LC_RE,
    HSR_NAME_RU_RE,
    ZZZ_WENGINE_RE,
    extract_hi3_weapons_by_rarity,
    extract_hoyolab_text,
    extract_zzz_four_agents,
    make_banner,
    normalize_name,
    parse_date,
    parse_genshin_data,
    parse_genshin_dates,
    parse_hsr_banner_content,
    parse_month_day,
    parse_zzz_data,
    resolve_item,
)
from scripts.sync.sync_promocodes import (
    import_scraped_banners,
    import_scraped_codes,
    is_placeholder_reward,
    resolve_and_quarantine_banners,
    save_pending_banners,
)
from scripts.tools.lint_data import lint_banners, lint_quarantine


class FandomRewardParsingTests(unittest.TestCase):
    def test_keep_up_with_mitya_rewards(self):
        row = (
            '{{Code Row|KeepUpWithMitya|G|'
            'Guide to Charity*3;"Energy-Replenishing Meal"*3;Kristallfold*3|'
            '2026-11-04|unknown}}'
        )
        desc_ru, desc_en, reward_types = parse_rewards_from_text(row, 0)
        self.assertIn("Указания о «Милосердии»", desc_ru)
        self.assertIn("Кристаллический гриб-зонтик", desc_ru)
        self.assertIn("Энергетический обед", desc_ru)
        self.assertIn("Guide to Charity", desc_en)
        self.assertNotIn("PRIMOGEM", reward_types)

    def test_unknown_rewards_do_not_fall_back_to_primary_currency(self):
        desc_ru, desc_en, reward_types = parse_rewards_from_text("Unknown Item*3", 0)
        self.assertIn("Unknown Item", desc_ru)
        self.assertIn("Unknown Item", desc_en)
        self.assertNotIn("PRIMOGEM", reward_types)
        self.assertIn("ITEM", reward_types)

    def test_unknown_expiry_is_not_synthesized(self):
        row = "{{Code Row|TESTCODE123|G|Primogem*60|2026-11-01|unknown}}"
        items = parse_section_rows(row, 0, is_section_expired=False, seen_codes=set())
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0]["expires_at"])
        self.assertEqual(items[0]["expiry_confidence"], "unknown")

    def test_bare_currency_is_a_placeholder(self):
        self.assertTrue(is_placeholder_reward("Камни Истока"))
        self.assertTrue(is_placeholder_reward("Внутриигровые награды"))
        self.assertFalse(is_placeholder_reward("60 Камней Истока"))
        self.assertFalse(is_placeholder_reward("Указания о «Милосердии» x3"))

    def test_mixed_currency_exp_and_items_without_duplicates(self):
        desc_ru, desc_en, reward_types = parse_rewards_from_text(
            "Stellar Jade x100; Traveler's Guide x4; Bottled Soda x5; Credit x50,000",
            1,
        )
        self.assertEqual(
            desc_ru,
            "100 Звёздного нефрита, 50 000 Кредитов, 4 Путеводителей, 5 Бутылочная газировка",
        )
        self.assertEqual(
            desc_en,
            "100 Stellar Jade, 50 000 Credits, 4 Traveler's Guides, 5 Bottled Soda",
        )
        self.assertEqual(reward_types, ["JADE", "CREDIT", "EXP", "FOOD"])

        desc_ru, desc_en, reward_types = parse_rewards_from_text(
            "Stellar Jade x60; Fuel x1; Heroic Variable x1",
            1,
        )
        self.assertEqual(desc_ru, "60 Звёздного нефрита, 1 Топливо, 1 Героическая переменная")
        self.assertEqual(desc_en, "60 Stellar Jade, 1 Fuel, 1 Heroic Variable")
        self.assertEqual(reward_types, ["JADE", "MATERIAL", "ITEM"])

    def test_hi3_item_rewards_translated_without_latin(self):
        desc_ru, desc_en, reward_types = parse_rewards_from_text(
            "Asterite ×500; Stamina Potion ×1; HOHO Vacation Tickets ×4",
            3,
        )
        self.assertEqual(desc_ru, "500 Астерита, 1 Зелье выносливости, 4 Билета отпуска ХОХО")
        self.assertEqual(desc_en, "500 Asterite, 1 Stamina Potion, 4 HOHO Vacation Tickets")
        self.assertEqual(reward_types, ["ASTERITE", "MATERIAL", "ITEM"])

    def test_ennead_mojibake_and_junk_placeholder_handling(self):
        self.assertEqual(fix_mojibake("Primogem Ã—60"), "Primogem ×60")
        desc_ru, desc_en, reward_types, is_placeholder = normalize_ennead_rewards(
            ["Traveler's Guide Ã—3", "Aeon Balloon Ã—2"],
            1,
        )
        self.assertFalse(is_placeholder)
        self.assertEqual(desc_ru, "3 Путеводителей, 2 Воздушный шар Эона")
        self.assertEqual(desc_en, "3 Traveler's Guides, 2 Aeon Balloon")
        self.assertEqual(reward_types, ["EXP", "ITEM"])

        desc_ru, desc_en, reward_types, is_placeholder = normalize_ennead_rewards(
            ["Free items", "Stellar Jade Ã—60"],
            1,
        )
        self.assertFalse(is_placeholder)
        self.assertEqual(desc_ru, "60 Звёздного нефрита")
        self.assertEqual(desc_en, "60 Stellar Jade")
        self.assertEqual(reward_types, ["JADE"])

        desc_ru, desc_en, reward_types, is_placeholder = normalize_ennead_rewards(
            ["Free items"],
            1,
        )
        self.assertTrue(is_placeholder)
        self.assertEqual(desc_ru, "Внутриигровые награды")
        self.assertEqual(desc_en, "In-game rewards")
        self.assertEqual(reward_types, [])


class CodeMergeTests(unittest.TestCase):
    def test_existing_placeholder_is_repaired(self):
        data = {
            "schema_version": 1,
            "codes": [{
                "id": "scraped_0_keepupwithmitya",
                "game_type": 0,
                "code": "KEEPUPWITHMITYA",
                "rewards_description_ru": "Камни Истока",
                "rewards_description_en": "Primogems",
                "reward_types": ["PRIMOGEM"],
                "status": "ACTIVE",
                "expires_at": "2026-12-09T12:00:00Z",
                "created_at": "2026-11-04T12:00:00Z",
                "is_stream": False,
                "is_active": True,
            }],
        }
        scraped = [{
            "id": "scraped_0_keepupwithmitya",
            "game_type": 0,
            "code": "KEEPUPWITHMITYA",
            "rewards_description_ru": "Указания о «Милосердии» x3",
            "rewards_description_en": "Guide to Charity x3",
            "reward_types": ["TALENT_BOOK"],
            "status": "ACTIVE",
            "expires_at": "2026-11-15T16:00:00Z",
            "created_at": "2026-11-04T04:00:00Z",
            "is_stream": False,
            "is_active": True,
            "verification_status": "verified",
            "source_url": "https://genshin.hoyoverse.com/ru/news/detail/167189",
        }]
        import_scraped_codes(data, scraped)
        entry = data["codes"][0]
        self.assertEqual(entry["rewards_description_ru"], "Указания о «Милосердии» x3")
        self.assertEqual(entry["reward_types"], ["TALENT_BOOK"])


class OfficialParserHelpersTests(unittest.TestCase):
    def test_short_official_name_resolves_from_catalog(self):
        lookup = {2: {normalize_name("Severian Lowell"): {"name_en": "Severian Lowell"}}}
        self.assertIsNotNone(resolve_item("Severian", lookup[2]))

    def test_genshin_character_regex(self):
        content = (
            '"Rules Set at Naught" Mitya (Electro) '
            '"Fort Fulguration" Valeriy (Electro) '
            '"Lens of Verity" Charlotte (Cryo) '
            '"Thorny Benevolence" Rosaria (Cryo)'
        )
        names = GS_CHAR_RE.findall(content)
        self.assertEqual([entry[1] for entry in names], ["Mitya", "Valeriy", "Charlotte", "Rosaria"])

    def test_date_helpers(self):
        self.assertEqual(parse_date("2026/11/24 17:59"), "2026-11-24")
        self.assertEqual(parse_month_day("OCT", "22", 2026), "2026-10-22")
        self.assertEqual(parse_month_day("DEC", "24", 2026), "2026-12-24")

    def test_hsr_ru_banner_text(self):
        content = (
            "Временно повышается шанс получения эксклюзивного персонажа 5★ Жемчуг (Радость: Ледяной) "
            "и следующих персонажей 4★: Цинцюэ (Эрудиция: Квантовый), Сюэи (Разрушение: Квантовый), "
            "Миша (Разрушение: Ледяной) и Световых конусов 4★: «Беседа после операции» (Изобилие). "
            "Время Прыжка: с выхода версии 4.6 2026/09/28 до 2026/11/10 15:00 (время сервера). "
            "Возвращение эксклюзивного персонажа 5★ Мортенакс Блэйд (Небытие: Огненный). "
            "Время Прыжка: 2026/10/21 12:00 - 2026/11/10 15:00 (время сервера)."
        )
        self.assertEqual(
            [name.strip() for name in HSR_FIVE_RU_RE.findall(content)],
            ["Жемчуг", "Мортенакс Блэйд"],
        )
        block = HSR_FOUR_RU_BLOCK_RE.search(content)
        self.assertIsNotNone(block)
        self.assertEqual(
            [name.strip() for name in HSR_NAME_RU_RE.findall(block.group(1))],
            ["Цинцюэ", "Сюэи", "Миша"],
        )
        self.assertEqual(HSR_DATE_RANGE_RE.findall(content)[-1], ("2026/10/21", "2026/11/10"))

    def test_make_banner_uses_catalog_names(self):
        lookup = {
            0: {
                normalize_name("Mitya"): {"name_ru": "Митя", "name_en": "Mitya"},
                normalize_name("Valeriy"): {"name_ru": "Валерий", "name_en": "Valeriy"},
            }
        }
        banner = make_banner(
            0, "7.2", 1, "2026-11-04", "2026-11-24",
            ["Mitya"], ["Valeriy"], "https://genshin.hoyoverse.com/en/news", "1", lookup,
        )
        self.assertEqual(banner["id"], "genshin_7_2_1")
        self.assertEqual(banner["featured_five_stars_ru"], ["Митя"])
        self.assertEqual(banner["verification_status"], "verified")

    def test_make_banner_trusted_api_source(self):
        lookup = {
            0: {
                normalize_name("Mitya"): {"name_ru": "Митя", "name_en": "Mitya"},
            }
        }
        banner = make_banner(
            0, "7.2", 2, "2026-11-24", "2026-12-15",
            ["Mitya"], [], "https://api.ennead.cc/mihoyo/genshin/calendar", "ennead_7_2_2", lookup,
            source_type="trusted_api", verification_status="verified",
        )
        self.assertEqual(banner["id"], "genshin_7_2_2")
        self.assertEqual(banner["source_type"], "trusted_api")
        self.assertEqual(banner["verification_status"], "verified")

    def test_hsr_4_7_en_structured_banner_parsing(self):
        post = {
            "content": "en-us",
            "structured_content": (
                '[{"insert":"The drop rates for the limited 5-star character Aeon ★ Aha (Elation: Quantum) '
                'will be boosted. The drop rates for the 4-star characters Asta (Harmony: Fire), '
                'Lynx (Abundance: Quantum), and Yukong (Harmony: Imaginary), as well as the 4-star Light Cones '
                'will be boosted. The Warp period is from after the Version 4.7 update on '
                '2026/11/11 – 2026/12/22 15:00 (server time). '
                'The limited 5-star characters Silver Wolf LV.999 (Elation: Imaginary), '
                'Sparxie (Elation: Fire), and Yao Guang (Elation: Physical) will return. '
                'The Warp period is from after the Version 4.7 update on '
                '2026/11/11 – 2026/12/02 11:59 (server time). '
                'During the \\"A Comedy of Stars\\" Character Event Warp, the drop rates of the limited 5-star character Aeon ★ Aha (Elation: Quantum) and 4-star characters Asta (Harmony: Fire), Lynx (Abundance: Quantum), and Yukong (Harmony: Imaginary) will be boosted. '
                'During the \\"Indelible Coterie: Silver Wolf LV.999\\" Character Event Warp, the drop rates of the limited 5-star character Silver Wolf LV.999 (Elation: Imaginary) and 4-star characters Asta (Harmony: Fire), Lynx (Abundance: Quantum), and Yukong (Harmony: Imaginary) will be boosted. '
                'During the \\"Indelible Coterie: Sparxie\\" Character Event Warp, the drop rates of the limited 5-star character Sparxie (Elation: Fire) and 4-star characters Asta (Harmony: Fire), Lynx (Abundance: Quantum), and Yukong (Harmony: Imaginary) will be boosted. '
                'During the \\"Indelible Coterie: Yao Guang\\" Character Event Warp, the drop rates of the limited 5-star character Yao Guang (Elation: Physical) and 4-star characters Asta (Harmony: Fire), Lynx (Abundance: Quantum), and Yukong (Harmony: Imaginary) will be boosted."}]'
            ),
        }
        text = extract_hoyolab_text(post)
        start_date, end_date, five_names, four_names = parse_hsr_banner_content(text, 1)
        self.assertEqual(start_date, "2026-11-11")
        self.assertEqual(end_date, "2026-12-02")
        self.assertEqual(five_names, ["Aeon ★ Aha", "Silver Wolf LV.999", "Sparxie", "Yao Guang"])
        self.assertEqual(four_names, ["Asta", "Lynx", "Yukong"])

    def test_hsr_4_7_ru_dates_and_characters(self):
        content = (
            "Временно повышается шанс получения эксклюзивного персонажа 5★ Эон ★ Аха (Радость: Квантовый). "
            "Кроме того, временно повышается шанс получения персонажей 4★ Аста (Гармония: Огненный), "
            "Рысь (Изобилие: Квантовый) и Юйкун (Гармония: Мнимый), а также Световых конусов 4★. "
            "Время Прыжка: с выхода версии 4.7 11 ноября 2026 до 22 декабря 2026 15:00 (время сервера). "
            "Время Прыжка: с выхода версии 4.7 11 ноября 2026 до 2 декабря 2026 11:59 (время сервера)."
        )
        start_date, end_date, five_names, four_names = parse_hsr_banner_content(content, 1)
        self.assertEqual(start_date, "2026-11-11")
        self.assertEqual(end_date, "2026-12-02")
        self.assertEqual(five_names, ["Эон ★ Аха"])
        self.assertEqual(four_names, ["Аста", "Рысь", "Юйкун"])

    def test_genshin_phase_2_dates_use_both_bounds(self):
        self.assertEqual(
            parse_genshin_dates("After the Version 7.2 update — 2026/11/24 17:59", "2026-11-04"),
            ("2026-11-04", "2026-11-24"),
        )
        self.assertEqual(
            parse_genshin_dates("2026/11/24 18:00 — 2026/12/15 14:59", "2026-11-04"),
            ("2026-11-24", "2026-12-15"),
        )

    def test_hi3_short_month_date_parsed(self):
        row = "|'''QPAS261QC8'''||Oct 31, 26||[https://x.com/HonkaiImpact3rd/status/1 Event]||{{Item|Asterite|quantity=500}}"
        items = parse_section_rows(row, 3, is_section_expired=False, seen_codes=set())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["created_at"], "2026-10-31T12:00:00Z")

    def test_zzz_default_a_rank_agents_parsed(self):
        content = (
            'During the event, the limited S-Rank Agent Roxy (Wind - Stun) '
            'and default A-Rank Agents Corin (Physical - Attack) & Billy (Physical - Attack) '
            'have significantly boosted reception rates!'
        )
        lookup = {
            normalize_name("Corin Wickes"): {"name_en": "Corin Wickes"},
            normalize_name("Billy Kid"): {"name_en": "Billy Kid"},
        }
        self.assertEqual(extract_zzz_four_agents(content, ["Roxy"], lookup), ["Corin", "Billy"])
        self.assertEqual(extract_zzz_four_agents("The A-Rank Rate Up feature allows Proxies to select 2 A-Rank Agents.", ["Severian"], lookup), [])


class BannerMergeTests(unittest.TestCase):
    def test_trusted_api_does_not_mutate_official_banner_characters(self):
        data = {
            "schema_version": 1,
            "games": [{
                "game_type": 0,
                "banners": [{
                    "id": "genshin_7_2_2",
                    "type": "CHARACTER",
                    "version": "7.2",
                    "phase": 2,
                    "start_date": "2026-11-24",
                    "end_date": "2026-12-15",
                    "status": "CURRENT",
                    "featured_five_stars_ru": ["Цзы Бай", "Линнея"],
                    "featured_five_stars_en": ["Zibai", "Linnea"],
                    "source_url": "https://genshin.hoyoverse.com/en/news/detail/21980",
                    "source_id": "21980,21981",
                    "source_type": "official",
                    "verification_status": "verified",
                    "verified_at": "2026-11-21T13:04:40Z",
                }]
            }]
        }
        scraped = [{
            "id": "ennead_genshin_7_2_2",
            "type": "CHARACTER",
            "game_type": 0,
            "version": "7.2",
            "phase": 2,
            "start_date": "2026-11-24",
            "end_date": "2026-12-15",
            "featured_five_stars_ru": ["Вареса", "Часка", "Шилонен", "Муалани", "Кинич"],
            "featured_five_stars_en": ["Varesa", "Chasca", "Xilonen", "Mualani", "Kinich"],
            "source_url": "https://api.ennead.cc/mihoyo/genshin/calendar",
            "source_type": "trusted_api",
            "verification_status": "verified",
        }]
        import_scraped_banners(data, scraped)
        banner = data["games"][0]["banners"][0]
        self.assertEqual(banner["featured_five_stars_ru"], ["Цзы Бай", "Линнея"])
        self.assertEqual(banner["featured_five_stars_en"], ["Zibai", "Linnea"])

    def test_co_running_official_banners_merge_in_hsr(self):
        data = {
            "schema_version": 1,
            "games": [{
                "game_type": 1,
                "banners": [{
                    "id": "hsr_4_7_1",
                    "type": "CHARACTER",
                    "version": "4.7",
                    "phase": 1,
                    "start_date": "2026-11-11",
                    "end_date": "2026-12-02",
                    "status": "CURRENT",
                    "featured_five_stars_ru": ["Эон ★ Аха"],
                    "featured_five_stars_en": ["Aeon ★ Aha"],
                    "source_url": "https://hsr.hoyoverse.com/en-us/news",
                    "source_type": "official",
                    "verification_status": "verified",
                }]
            }]
        }
        scraped = [{
            "id": "hsr_4_7_1_silverwolf",
            "type": "CHARACTER",
            "game_type": 1,
            "version": "4.7",
            "phase": 1,
            "start_date": "2026-11-11",
            "end_date": "2026-12-02",
            "featured_five_stars_ru": ["Серебряный Волк LV.999", "Спаркси", "Яо Гуан"],
            "featured_five_stars_en": ["Silver Wolf LV.999", "Sparxie", "Yao Guang"],
            "source_url": "https://hsr.hoyoverse.com/en-us/news",
            "source_type": "official",
            "verification_status": "verified",
        }]
        import_scraped_banners(data, scraped)
        banner = data["games"][0]["banners"][0]
        self.assertEqual(
            banner["featured_five_stars_ru"],
            ["Эон ★ Аха", "Серебряный Волк LV.999", "Спаркси", "Яо Гуан"]
        )

    def test_weapon_banner_regexes_and_make_banner(self):
        gs_text = "Lightbearing Moonshard (Sword) Golden Frostbound Oath (Bow) Sacrificial Sword (Sword)"
        self.assertEqual(
            [m[0].strip() for m in GS_WEAPON_RE.findall(gs_text)],
            ["Lightbearing Moonshard", "Golden Frostbound Oath", "Sacrificial Sword"],
        )
        hsr_text = '"Upon the First Echo of \'Aha\' (Elation)" and "Welcome to the Cosmic City (Elation),"'
        self.assertEqual(len(HSR_LC_RE.findall(hsr_text)), 2)
        zzz_text = "limited S-Rank W-Engine Dragonfire Mirage (Armorer) is significantly boosted"
        self.assertEqual(ZZZ_WENGINE_RE.findall(zzz_text), ["Dragonfire Mirage"])

        lookup = {
            0: {
                normalize_name("Lightbearing Moonshard"): {"name_ru": "Лунный осколок", "name_en": "Lightbearing Moonshard", "rarity": "5★"},
                normalize_name("Sacrificial Sword"): {"name_ru": "Церемониальный меч", "name_en": "Sacrificial Sword", "rarity": "4★"},
            }
        }
        wb = make_banner(
            0, "7.2", 2, "2026-11-24", "2026-12-15",
            ["Lightbearing Moonshard"], ["Sacrificial Sword"],
            "https://genshin.hoyoverse.com/en/news/detail/21982", "21982",
            lookup, banner_type="WEAPON",
        )
        self.assertEqual(wb["id"], "genshin_weapon_7_2_2")
        self.assertEqual(wb["type"], "WEAPON")
        self.assertEqual(wb["featured_five_stars_ru"], ["Лунный осколок"])
        self.assertEqual(wb["featured_four_stars_ru"], ["Церемониальный меч"])

    def test_merge_updates_newly_translated_catalog_entity_without_length_mismatch(self):
        data = {
            "schema_version": 1,
            "games": [{
                "game_type": 2,
                "banners": [{
                    "id": "zzz_3_4_1",
                    "type": "CHARACTER",
                    "version": "3.4",
                    "phase": 1,
                    "start_date": "2026-12-02",
                    "end_date": "2027-01-12",
                    "status": "CURRENT",
                    "featured_five_stars_ru": ["Санбрингер", "Robin"],
                    "featured_five_stars_en": ["Sunbringer", "Robin"],
                    "featured_four_stars_ru": ["Бен Биггер", "Люси"],
                    "featured_four_stars_en": ["Ben Bigger", "Lucy"],
                    "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/167503",
                    "source_id": "167503",
                    "source_type": "official",
                    "verification_status": "verified",
                }]
            }]
        }
        scraped = [{
            "id": "zzz_3_4_1",
            "type": "CHARACTER",
            "game_type": 2,
            "version": "3.4",
            "phase": 1,
            "start_date": "2026-12-02",
            "end_date": "2027-01-12",
            "featured_five_stars_ru": ["Санбрингер", "Зарянка"],
            "featured_five_stars_en": ["Sunbringer", "Robin"],
            "featured_four_stars_ru": ["Бен Биггер", "Люси"],
            "featured_four_stars_en": ["Ben Bigger", "Luciana de Montefio"],
            "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/167503",
            "source_id": "167503",
            "source_type": "official",
            "verification_status": "verified",
        }]
        import_scraped_banners(data, scraped)
        banner = data["games"][0]["banners"][0]
        self.assertEqual(banner["featured_five_stars_ru"], ["Санбрингер", "Зарянка"])
        self.assertEqual(banner["featured_five_stars_en"], ["Sunbringer", "Robin"])
        self.assertEqual(banner["featured_four_stars_ru"], ["Бен Биггер", "Люси"])
        self.assertEqual(banner["featured_four_stars_en"], ["Ben Bigger", "Luciana de Montefio"])

        weapon_data = {
            "schema_version": 1,
            "games": [{
                "game_type": 2,
                "banners": [{
                    "id": "zzz_weapon_3_4_1",
                    "type": "WEAPON",
                    "version": "3.4",
                    "phase": 1,
                    "start_date": "2026-12-02",
                    "end_date": "2027-01-12",
                    "status": "CURRENT",
                    "featured_five_stars_ru": ["Scorching Breath"],
                    "featured_five_stars_en": ["Scorching Breath"],
                    "featured_four_stars_ru": ["Ten Ton Top"],
                    "featured_four_stars_en": ["Ten Ton Top"],
                    "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/167503",
                    "source_id": "167503",
                    "source_type": "official",
                    "verification_status": "verified",
                }]
            }]
        }
        weapon_scraped = [{
            "id": "zzz_weapon_3_4_1",
            "type": "WEAPON",
            "game_type": 2,
            "version": "3.4",
            "phase": 1,
            "start_date": "2026-12-02",
            "end_date": "2027-01-12",
            "featured_five_stars_ru": ["Опаляющее дыхание"],
            "featured_five_stars_en": ["Scorching Breath"],
            "featured_four_stars_ru": ["Десятитонный волчок"],
            "featured_four_stars_en": ["Ten Ton Top"],
            "source_url": "https://zenless.hoyoverse.com/en-us/news/detail/167503",
            "source_id": "167503",
            "source_type": "official",
            "verification_status": "verified",
        }]
        import_scraped_banners(weapon_data, weapon_scraped)
        w_banner = weapon_data["games"][0]["banners"][0]
        self.assertEqual(w_banner["featured_five_stars_ru"], ["Опаляющее дыхание"])
        self.assertEqual(w_banner["featured_five_stars_en"], ["Scorching Breath"])
        self.assertEqual(w_banner["featured_four_stars_ru"], ["Десятитонный волчок"])
        self.assertEqual(w_banner["featured_four_stars_en"], ["Ten Ton Top"])

    def test_make_banner_deduplicates_ru_en_synchronously(self):
        lookup = {
            2: {
                normalize_name("Robin"): {"name_ru": "Зарянка", "name_en": "Robin", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Зарянка"): {"name_ru": "Зарянка", "name_en": "Robin Alias", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Lucy"): {"name_ru": "Люси", "name_en": "Luciana de Montefio", "type": "CHARACTER", "rarity": "A"},
                normalize_name("Luciana de Montefio"): {"name_ru": "Люси Аналог", "name_en": "Luciana de Montefio", "type": "CHARACTER", "rarity": "A"},
            }
        }
        banner = make_banner(
            2, "3.4", 1, "2026-12-02", "2027-01-12",
            ["Robin", "Зарянка"], ["Lucy", "Luciana de Montefio"],
            "https://zenless.hoyoverse.com/en-us/news/detail/167503", "167503",
            lookup,
        )
        self.assertEqual(banner["featured_five_stars_ru"], ["Зарянка"])
        self.assertEqual(banner["featured_five_stars_en"], ["Robin"])
        self.assertEqual(banner["featured_four_stars_ru"], ["Люси"])
        self.assertEqual(banner["featured_four_stars_en"], ["Luciana de Montefio"])


class Stage5BannerParserSnapshotTests(unittest.TestCase):
    def test_zzz_ch288_pagination_robin_unknown_a_ranks_and_no_catalog_mutation(self):
        lookup = {
            2: {
                normalize_name("Sunbringer"): {"name_ru": "Санбрингер", "name_en": "Sunbringer", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Robin (Bangboo)"): {"name_ru": "Робинбу", "name_en": "Robin (Bangboo)", "type": "BANGBOO", "rarity": "S"},
                normalize_name("Robinboo"): {"name_ru": "Робинбу", "name_en": "Robin (Bangboo)", "type": "BANGBOO", "rarity": "S"},
                normalize_name("Dragonfire Mirage"): {"name_ru": "Огнедышащий мираж", "name_en": "Dragonfire Mirage", "type": "WEAPON", "rarity": "S"},
            }
        }
        page1 = [
            {"iInfoId": 123483, "dtStartTime": "2024-07-04 10:00:00", "sTitle": "Signal Search Probability Details"},
            {"iInfoId": 167559, "dtStartTime": "2026-12-02 07:00:00", "sTitle": 'Version 3.4 "The Finality of the Day" Update Announcement'},
        ] + [
            {"iInfoId": 900000 + i, "dtStartTime": "2026-12-01 00:00:00", "sTitle": f"Filler Event {i}"}
            for i in range(48)
        ]
        page2 = [
            {"iInfoId": 167503, "dtStartTime": "2026-11-30 12:10:00", "sTitle": "V3.4 Limited-Time Channels"},
        ]

        channel_34_html = (
            "<p>After the Version 3.4 Update – 2027/01/12 14:59 (server time).</p>"
            "<p>During the event, the reception rate for the limited S-Rank Agent Sunbringer (Genesis Flare - Armorer) "
            "and A-Rank Agents Unknown Agent A (Fire - Stun) & Unknown Agent B (Ice - Support) have significantly boosted reception rates!</p>"
            "<p>During the event, the reception rate for the limited S-Rank Agent Robin (Ether - Defense) is significantly boosted!</p>"
            "<p>During the event, the reception rate for the limited S-Rank W-Engine Dragonfire Mirage (Armorer) "
            "and A-Rank W-Engines Unknown Engine X (Armorer) & Unknown Engine Y (Defense) will be significantly boosted!</p>"
        )
        update_34_html = "<p>Version 3.4 will run for 42 days, ending on 2027/01/13 06:00 (UTC+8).</p>"

        def fake_fetch_json(url, lang=None, timeout=10, use_cache=True):
            if "getContentList" in url:
                if "iPage=1" in url:
                    return {"data": {"list": page1}}
                if "iPage=2" in url:
                    return {"data": {"list": page2}}
                return {"data": {"list": []}}
            if "iInfoId=167503" in url:
                return {"data": {"sContent": channel_34_html}}
            if "iInfoId=167559" in url:
                return {"data": {"sContent": update_34_html}}
            return {"data": {}}

        with tempfile.TemporaryDirectory() as tmp_dir:
            catalog_file = os.path.join(tmp_dir, "game_catalog.json")
            catalog_payload = {"schema_version": 1, "games": [{"game_type": 2, "items": []}]}
            with open(catalog_file, "w", encoding="utf-8") as f:
                json.dump(catalog_payload, f)
            with open(catalog_file, "rb") as f:
                before_bytes = f.read()

            with mock.patch.object(official_banners_parser, "fetch_json", side_effect=fake_fetch_json):
                banners, patches = parse_zzz_data(lookup, catalog_path=catalog_file)

            with open(catalog_file, "rb") as f:
                self.assertEqual(before_bytes, f.read())

        char_banners = [b for b in banners if b["type"] == "CHARACTER"]
        weapon_banners = [b for b in banners if b["type"] == "WEAPON"]
        self.assertEqual(len(char_banners), 1)
        self.assertEqual(char_banners[0]["featured_five_stars_en"], ["Sunbringer", "Robin"])
        self.assertEqual(char_banners[0]["featured_four_stars_en"], [])
        self.assertEqual(len(weapon_banners), 1)
        self.assertEqual(weapon_banners[0]["featured_four_stars_en"], [])
        self.assertEqual(patches["3.4"]["title"], "The Finality of the Day")
        self.assertEqual(patches["3.4"]["start_date"], "2026-12-02")
        self.assertEqual(patches["3.4"]["end_date"], "2027-01-13")

    def test_zzz_splits_inline_phase_sections(self):
        lookup = {2: {}}
        html_content = (
            "<p>Phase I 2026/12/02 12:00 – 2026/12/23 11:59 (server time) "
            "limited S-Rank Agent Sunbringer (Fire - Armorer) is significantly boosted!</p>"
            "<p>Phase II 2026/12/23 12:00 – 2027/01/12 14:59 (server time) "
            "limited S-Rank Agent Robin (Ether - Defense) is significantly boosted!</p>"
        )

        def fake_fetch_json(url, lang=None, timeout=10, use_cache=True):
            if "getContentList" in url:
                if "iPage=1" in url:
                    return {"data": {"list": [{"iInfoId": 777, "dtStartTime": "2026-12-02 12:00:00", "sTitle": "V3.4 Limited-Time Channels"}]}}
                return {"data": {"list": []}}
            if "iInfoId=777" in url:
                return {"data": {"sContent": html_content}}
            return {"data": {}}

        with mock.patch.object(official_banners_parser, "fetch_json", side_effect=fake_fetch_json):
            banners, _ = parse_zzz_data(lookup)

        self.assertEqual(len(banners), 2)
        self.assertEqual((banners[0]["phase"], banners[0]["start_date"], banners[0]["end_date"]), (1, "2026-12-02", "2026-12-23"))
        self.assertEqual((banners[1]["phase"], banners[1]["start_date"], banners[1]["end_date"]), (2, "2026-12-23", "2027-01-12"))

    def test_zzz_channel_blocks_exclude_manual_collab_dates(self):
        lookup = {
            2: {
                normalize_name("Kafka"): {"name_en": "Kafka", "name_ru": "Кафка", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Alice"): {"name_en": "Alice", "name_ru": "Элис Таймфилд", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Requiem Araneae"): {"name_en": "Requiem Araneae", "name_ru": "Requiem Araneae", "type": "WEAPON", "rarity": "S"},
                normalize_name("Practiced Perfection"): {"name_en": "Practiced Perfection", "name_ru": "Всесторонняя отточенность", "type": "WEAPON", "rarity": "S"},
            }
        }
        html_content = (
            '<p>"Final Act\'s Nocturne" Signal Search Details Event Duration: '
            '2027/01/01 12:00 (server time) – 2027/01/21 14:59 (server time) '
            'During the event, the reception rate for the limited S-Rank Agent Kafka (Electric - Anomaly) is significantly boosted!</p>'
            '<p>"Requiem Araneae" Signal Search Details Event Duration: '
            '2027/01/01 12:00 (server time) – 2027/01/21 14:59 (server time) '
            'During the event, the reception rate for the limited S-Rank W-Engine Requiem Araneae (Anomaly) is significantly boosted!</p>'
            '<p>"Sworn to Noble Courage" Signal Search Details Event Duration: '
            '2027/01/01 12:00 (server time) – 2027/01/12 14:59 (server time) '
            'During the event, the reception rate for the limited S-Rank Agent Alice (Physical - Anomaly) is significantly boosted!</p>'
            '<p>"Practiced Perfection" Signal Search Details Event Duration: '
            '2027/01/01 12:00 (server time) – 2027/01/12 14:59 (server time) '
            'During the event, the reception rate for the limited S-Rank W-Engine Practiced Perfection (Anomaly) is significantly boosted!</p>'
            '<p>※ Notice text.</p>'
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            catalog_file = os.path.join(tmpdir, "game_catalog.json")
            with open(catalog_file, "w", encoding="utf-8") as cf:
                json.dump({"games": []}, cf)
            with open(os.path.join(tmpdir, "manual_banners.json"), "w", encoding="utf-8") as mf:
                json.dump(
                    {
                        "banners_schedule": [
                            {
                                "id": "zzz_3_4_collab",
                                "game_type": 2,
                                "type": "COLLAB",
                                "version": "3.4",
                                "phase": 2,
                                "featured_five_stars_en": ["Kafka"],
                            }
                        ],
                        "weapon_banners": [
                            {
                                "id": "zzz_weapon_3_4_collab",
                                "game_type": 2,
                                "type": "WEAPON",
                                "version": "3.4",
                                "phase": 2,
                                "featured_five_stars_en": ["Requiem Araneae"],
                            }
                        ],
                    },
                    mf,
                )

            def fake_fetch_json(url, lang=None, timeout=10, use_cache=True):
                if "getContentList" in url:
                    if "iPage=1" in url:
                        return {
                            "data": {
                                "list": [
                                    {
                                        "iInfoId": 168538,
                                        "dtStartTime": "2026-12-30 05:00:00",
                                        "sTitle": "V3.4 Limited-Time Channels (Phase II)",
                                    }
                                ]
                            }
                        }
                    return {"data": {"list": []}}
                if "iInfoId=168538" in url:
                    return {"data": {"sContent": html_content}}
                return {"data": {}}

            with mock.patch.object(official_banners_parser, "fetch_json", side_effect=fake_fetch_json):
                banners, _ = parse_zzz_data(lookup, catalog_path=catalog_file)

        self.assertEqual(len(banners), 2)
        char_banner = next(b for b in banners if b["type"] == "CHARACTER")
        weapon_banner = next(b for b in banners if b["type"] == "WEAPON")
        self.assertEqual((char_banner["start_date"], char_banner["end_date"]), ("2027-01-01", "2027-01-12"))
        self.assertEqual(char_banner["featured_five_stars_en"], ["Alice"])
        self.assertEqual((weapon_banner["start_date"], weapon_banner["end_date"]), ("2027-01-01", "2027-01-12"))
        self.assertEqual(weapon_banner["featured_five_stars_en"], ["Practiced Perfection"])

    def test_hi3_weapons_extract_new_and_split_s_a_rarities(self):
        lookup = {
            normalize_name("Key of Mirroring"): {"name_en": "Key of Mirroring", "type": "WEAPON", "rarity": "A"},
            normalize_name("Blue Thunder Shuttle: Protocol One"): {"name_en": "Blue Thunder Shuttle: Protocol One", "type": "WEAPON", "rarity": "S"},
            normalize_name("Blue Thunder Shuttle EX19"): {"name_en": "Blue Thunder Shuttle EX19", "type": "WEAPON", "rarity": "A"},
        }
        v91_text = (
            "2. Equipment Supply is available for a limited time! Recommended for Herrscher of Time: "
            "Drive core Key of Mirroring and Let Time Be Your Name stigma set have increased drop rates for a limited time! "
            "3. Login event begins."
        )
        five, four = extract_hi3_weapons_by_rarity(v91_text, lookup)
        self.assertEqual(five, ["Key of Mirroring"])
        self.assertEqual(four, [])

        both_text = (
            "2. Equipment Supply is available! Recommended: Blue Thunder Shuttle: Protocol One "
            "and Blue Thunder Shuttle EX19 have increased drop rates."
        )
        five_both, four_both = extract_hi3_weapons_by_rarity(both_text, lookup)
        self.assertEqual(five_both, ["Blue Thunder Shuttle: Protocol One"])
        self.assertEqual(four_both, ["Blue Thunder Shuttle EX19"])

        new_text = (
            "2. Equipment Supply is available! Recommended for Starry Valkyrie: "
            "Trick Staff Celestial Compass and Horizon stigma set have increased drop rates."
        )
        five_new, four_new = extract_hi3_weapons_by_rarity(new_text, lookup)
        self.assertEqual(five_new, ["Celestial Compass"])
        self.assertEqual(four_new, [])

        divine_key_text = (
            'New AstralOp Vita debuts. Divine Key "Feather-Decked Terminal" and '
            '"Composer of the Stars Above" stigma set will be available in Equipment Supply. '
            "3. Featured event begins."
        )
        five_dk, four_dk = extract_hi3_weapons_by_rarity(divine_key_text, lookup)
        self.assertEqual(five_dk, ["Feather-Decked Terminal"])
        self.assertEqual(four_dk, [])

    def test_hi3_patch_without_battlesuit_and_hoyolab_prerelease(self):
        lookup = {
            0: {},
            1: {},
            2: {},
            3: {
                normalize_name("Feather-Decked Terminal"): {
                    "name_ru": "Feather-Decked Terminal",
                    "name_en": "Feather-Decked Terminal",
                    "type": "WEAPON",
                    "rarity": "S",
                },
            },
        }
        v92_list = [
            {
                "iInfoId": 200001,
                "dtStartTime": "2026-12-24 11:00:00",
                "sTitle": "v9.2 Alone in the Vast Beyond Update Announcement",
            }
        ]
        v92_detail = {
            "dtStartTime": "2026-12-24 11:00:00",
            "sContent": (
                "<p>Welcome to v9.2: Alone in the Vast Beyond (DEC 24, 2026 ~ FEB 25, 2027)!</p>"
                "<p>★ New AstralOp Vita debuts! Grants Equipment Supply Card x2.</p>"
                '<p>1. Equipment Supply is available! Divine Key "Feather-Decked Terminal" will be available.</p>'
            ),
        }
        with mock.patch.object(official_banners_parser, "fetch_content_list", return_value=v92_list), \
             mock.patch.object(official_banners_parser, "fetch_content_detail", return_value=v92_detail), \
             mock.patch.object(official_banners_parser, "fetch_hi3_hoyolab_posts", return_value=[]):
            banners, patches = official_banners_parser.parse_hi3_data(lookup)

        self.assertEqual(
            patches["9.2"],
            {"start_date": "2026-12-24", "end_date": "2027-02-25", "title": "Alone in the Vast Beyond"},
        )
        self.assertEqual(len(banners), 2)
        self.assertEqual(banners[0]["id"], "hi3_9_2_1")
        self.assertEqual(banners[0]["featured_five_stars_en"], ["Vita (AstralOp)"])
        self.assertEqual(banners[1]["id"], "hi3_weapon_9_2_1")
        self.assertEqual(banners[1]["featured_five_stars_en"], ["Feather-Decked Terminal"])

        v91_list = [
            {
                "iInfoId": 166943,
                "dtStartTime": "2026-10-22 11:00:00",
                "sTitle": "v9.1 A New Page in Time Update Announcement",
            }
        ]
        v91_detail = {
            "dtStartTime": "2026-10-22 11:00:00",
            "sContent": "<p>Welcome to v9.1 (OCT 22 ~ DEC 24)!</p>",
        }
        hoyolab_list = [
            {
                "post": {
                    "post_id": "47821414",
                    "subject": "v9.2 Maintenance Announcement and New Events Preview",
                    "created_at": 1797600000,
                }
            }
        ]
        hoyolab_post = {
            "created_at": 1797600000,
            "content": (
                "Hyperion will undergo server maintenance from 10:00 to 16:00, DEC 24 (UTC+8). "
                "Hyperion will be updated to v9.2 Alone in the Vast Beyond after the maintenance."
            ),
        }
        with mock.patch.object(official_banners_parser, "fetch_content_list", return_value=v91_list), \
             mock.patch.object(official_banners_parser, "fetch_content_detail", return_value=v91_detail), \
             mock.patch.object(official_banners_parser, "fetch_hi3_hoyolab_posts", return_value=hoyolab_list), \
             mock.patch.object(official_banners_parser, "fetch_hi3_hoyolab_post", return_value=hoyolab_post):
            banners_pre, patches_pre = official_banners_parser.parse_hi3_data(lookup)

        self.assertEqual(banners_pre, [])
        self.assertIn("9.1", patches_pre)
        self.assertEqual(
            patches_pre["9.2"],
            {"start_date": "2026-12-24", "end_date": "", "title": "Alone in the Vast Beyond"},
        )

    def test_ennead_zzz_wengines_and_filtering(self):
        lookup = {
            0: {},
            1: {},
            2: {
                normalize_name("Sunbringer"): {"name_ru": "Санбрингер", "name_en": "Sunbringer", "type": "CHARACTER", "rarity": "S"},
                normalize_name("Alice Thymefield"): {"name_ru": "Элис Таймфилд", "name_en": "Alice Thymefield", "type": "CHARACTER", "rarity": "S"},
            },
        }
        zzz_calendar = {
            "banners": [
                {
                    "banner_type": "GACHA_TYPE_CHARACTER_UP",
                    "version": "3.4",
                    "agents": [
                        {"full_name": "Sunbringer", "rarity": "S"},
                        {"full_name": "", "name": "", "rarity": "S"},
                    ],
                    "w_engines": [],
                    "start_time": 1796173200,
                    "end_time": 1799737199,
                },
                {
                    "banner_type": "GACHA_TYPE_CHARACTER_UP",
                    "version": "3.4~3.5",
                    "agents": [{"full_name": "", "name": "", "rarity": "S"}],
                    "w_engines": [],
                    "start_time": 1798776000,
                    "end_time": 1800514799,
                },
                {
                    "banner_type": "GACHA_TYPE_CHARACTER_UP",
                    "version": "3.4",
                    "agents": [{"full_name": "Alice Thymefield", "rarity": "S"}],
                    "w_engines": [],
                    "start_time": 1798776000,
                    "end_time": 1799737199,
                },
                {
                    "banner_type": "GACHA_TYPE_WEAPON_UP",
                    "version": "3.4~3.5",
                    "agents": [],
                    "w_engines": [{"name": "A Thousand Silken Threads", "rarity": "S"}],
                    "start_time": 1798776000,
                    "end_time": 1800514799,
                },
                {
                    "banner_type": "GACHA_TYPE_WEAPON_UP",
                    "version": "3.4",
                    "agents": [],
                    "w_engines": [
                        {"name": "Scorching Breath", "rarity": "S"},
                        {"name": "Ten Ton Top", "rarity": "A"},
                    ],
                    "start_time": 1796173200,
                    "end_time": 1799737199,
                },
                {
                    "banner_type": "GACHA_TYPE_WEAPON_UP",
                    "version": "3.4",
                    "agents": [],
                    "w_engines": [
                        {"name": "Gift of Stardust", "rarity": "S"},
                        {"name": "Collision Potential", "rarity": "A"},
                        {"name": "Standard Blocking Technique", "rarity": "A"},
                    ],
                    "start_time": 1798776000,
                    "end_time": 1799737199,
                },
            ]
        }

        def fake_fetch(url, timeout=10):
            if "zenless/calendar" in url:
                return zzz_calendar
            return {"banners": []}

        with mock.patch.object(ennead_parser, "fetch_json_safe", side_effect=fake_fetch):
            banners = parse_ennead_banners(lookup)

        chars = [b for b in banners if b["type"] == "CHARACTER"]
        weapons = [b for b in banners if b["type"] == "WEAPON"]
        self.assertEqual(len(chars), 2)
        self.assertEqual(chars[0]["phase"], 1)
        self.assertEqual(chars[1]["phase"], 2)
        self.assertEqual(chars[1]["featured_five_stars_en"], ["Alice Thymefield"])

        self.assertEqual(len(weapons), 2)
        self.assertEqual(weapons[0]["phase"], 1)
        self.assertEqual(weapons[0]["featured_five_stars_en"], ["Scorching Breath"])
        self.assertEqual(weapons[0]["featured_four_stars_en"], [])
        self.assertEqual(weapons[1]["phase"], 2)
        self.assertEqual(weapons[1]["featured_five_stars_en"], ["Gift of Stardust"])
        self.assertEqual(weapons[1]["featured_four_stars_en"], [])

    def test_phase_one_end_date_trimmed_to_phase_two_start_unless_explicit_full_patch(self):
        char_data = {
            "schema_version": 1,
            "games": [
                {
                    "game_type": 2,
                    "banners": [
                        {
                            "id": "zzz_3_4_1",
                            "type": "CHARACTER",
                            "version": "3.4",
                            "phase": 1,
                            "start_date": "2026-12-02",
                            "end_date": "2027-01-12",
                            "status": "CURRENT",
                            "featured_five_stars_ru": ["Санбрингер"],
                            "featured_five_stars_en": ["Sunbringer"],
                            "featured_four_stars_ru": [],
                            "featured_four_stars_en": [],
                            "source_type": "official",
                            "verification_status": "verified",
                        }
                    ],
                }
            ],
        }
        scraped_chars = [
            {
                "id": "zzz_3_4_1",
                "type": "CHARACTER",
                "game_type": 2,
                "version": "3.4",
                "phase": 1,
                "start_date": "2026-12-02",
                "end_date": "2027-01-12",
                "featured_five_stars_ru": ["Санбрингер"],
                "featured_five_stars_en": ["Sunbringer"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_type": "official",
                "verification_status": "verified",
            },
            {
                "id": "zzz_3_4_2",
                "type": "CHARACTER",
                "game_type": 2,
                "version": "3.4",
                "phase": 2,
                "start_date": "2027-01-01",
                "end_date": "2027-01-12",
                "featured_five_stars_ru": ["Элис Таймфилд"],
                "featured_five_stars_en": ["Alice Thymefield"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_type": "trusted_api",
                "verification_status": "verified",
            },
        ]
        import_scraped_banners(char_data, scraped_chars)
        by_id = {b["id"]: b for b in char_data["games"][0]["banners"]}
        self.assertEqual(by_id["zzz_3_4_1"]["end_date"], "2027-01-01")
        self.assertEqual(by_id["zzz_3_4_2"]["start_date"], "2027-01-01")

        _added, updated_again = import_scraped_banners(char_data, [scraped_chars[0]])
        self.assertEqual(updated_again, [])
        self.assertEqual(char_data["games"][0]["banners"][0]["end_date"], "2027-01-01")

        weapon_data = {"schema_version": 1, "games": [{"game_type": 2, "banners": []}]}
        scraped_weapons = [
            {
                "id": "zzz_weapon_3_4_1",
                "type": "WEAPON",
                "game_type": 2,
                "version": "3.4",
                "phase": 1,
                "start_date": "2026-12-02",
                "end_date": "2027-01-12",
                "featured_five_stars_ru": ["Огнедышащий мираж"],
                "featured_five_stars_en": ["Dragonfire Mirage"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_type": "official",
                "verification_status": "verified",
            },
            {
                "id": "zzz_weapon_3_4_2",
                "type": "WEAPON",
                "game_type": 2,
                "version": "3.4",
                "phase": 2,
                "start_date": "2027-01-01",
                "end_date": "2027-01-12",
                "featured_five_stars_ru": ["Gift of Stardust"],
                "featured_five_stars_en": ["Gift of Stardust"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_type": "trusted_api",
                "verification_status": "verified",
            },
        ]
        import_scraped_banners(weapon_data, scraped_weapons)
        w_by_id = {b["id"]: b for b in weapon_data["games"][0]["banners"]}
        self.assertEqual(w_by_id["zzz_weapon_3_4_1"]["end_date"], "2027-01-01")

        explicit_data = {"schema_version": 1, "games": [{"game_type": 2, "banners": []}]}
        explicit_banners = [
            {**scraped_chars[0], "_full_patch_duration": True},
            scraped_chars[1],
        ]
        import_scraped_banners(explicit_data, explicit_banners)
        ex_by_id = {b["id"]: b for b in explicit_data["games"][0]["banners"]}
        self.assertEqual(ex_by_id["zzz_3_4_1"]["end_date"], "2027-01-12")
        self.assertNotIn("_full_patch_duration", ex_by_id["zzz_3_4_1"])


class GenshinEarlyNewsAndQuarantineTests(unittest.TestCase):
    def test_parse_genshin_data_from_news_and_after_update_resolution(self):
        catalog_lookup = {
            0: {
                "columbina": {"name_ru": "Коломбина", "name_en": "Columbina", "type": "CHARACTER", "rarity": "5★"},
                "fischl": {"name_ru": "Фишль", "name_en": "Fischl", "type": "CHARACTER", "rarity": "4★"},
                "bennett": {"name_ru": "Беннет", "name_en": "Bennett", "type": "CHARACTER", "rarity": "4★"},
            }
        }
        content_list = [
            {"iInfoId": "73001", "sTitle": "Version 7.3 Special Program Preview", "dtStartTime": "2026-12-07 12:00:00"},
            {"iInfoId": "73002", "sTitle": "Version 7.3 Event Wish Notice", "dtStartTime": "2026-12-08 12:00:00"},
        ]
        content_details = {
            "73001": {
                "sContent": "<p>Version 7.3 update will be available on 2026/12/16. Stay tuned!</p>",
                "dtStartTime": "2026-12-07 12:00:00",
            },
            "73002": {
                "sContent": (
                    "<p>Event Wish Duration: After the Version 7.3 update - 2027/01/06 17:59</p>"
                    '<p>Boosted 5-Star: "Damselette" Columbina (Hydro) and "Prinzessin" Fischl (Electro)</p>'
                ),
                "dtStartTime": "2026-12-08 12:00:00",
            },
        }
        with mock.patch.object(official_banners_parser, "fetch_content_list", return_value=content_list), \
                mock.patch.object(official_banners_parser, "fetch_content_detail", side_effect=lambda app, cid, lang: content_details[cid]), \
                mock.patch.object(official_banners_parser, "_fetch_genshin_hoyolab_posts", return_value=[]), \
                mock.patch.object(official_banners_parser, "fetch_json", return_value={"data": {"list": []}}):
            banners, patches = parse_genshin_data(catalog_lookup)

        self.assertEqual(patches["7.3"]["start_date"], "2026-12-16")
        self.assertEqual(len(banners), 1)
        banner = banners[0]
        self.assertEqual(banner["version"], "7.3")
        self.assertEqual(banner["phase"], 1)
        self.assertEqual(banner["start_date"], "2026-12-16")
        self.assertEqual(banner["end_date"], "2027-01-06")
        self.assertEqual(banner["source_type"], "official")
        self.assertEqual(banner["source_url"], "https://genshin.hoyoverse.com/en/news/detail/73002")
        self.assertEqual(banner["featured_five_stars_ru"], ["Коломбина"])

        ingame_ann = {
            "data": {
                "list": [
                    {
                        "ann_id": 99001,
                        "title": "Event Wish 'Winter Tide'",
                        "content": (
                            "<p>After the Version 7.3 update - 2027/01/07 17:59</p>"
                            '<p>"Damselette" Columbina (Hydro), "Prinzessin" Fischl (Electro), "Trial by Fire" Bennett (Pyro)</p>'
                        ),
                    }
                ]
            }
        }
        ingame_list = {
            "data": {
                "list": [
                    {
                        "list": [
                            {
                                "ann_id": 99000,
                                "title": "Version 7.3 Update Details",
                                "start_time": "2026-12-16 06:00:00",
                                "end_time": "2027-01-27 06:00:00",
                            }
                        ]
                    }
                ]
            }
        }

        def fake_fetch_json(url, lang=None, timeout=10, use_cache=True):
            if "getAnnContent" in url:
                return ingame_ann
            if "getAnnList" in url:
                return ingame_list
            return {"data": {"list": []}}

        with mock.patch.object(official_banners_parser, "fetch_content_list", return_value=content_list), \
                mock.patch.object(official_banners_parser, "fetch_content_detail", side_effect=lambda app, cid, lang: content_details[cid]), \
                mock.patch.object(official_banners_parser, "_fetch_genshin_hoyolab_posts", return_value=[]), \
                mock.patch.object(official_banners_parser, "fetch_json", side_effect=fake_fetch_json):
            banners_override, patches_override = parse_genshin_data(catalog_lookup)

        self.assertEqual(patches_override["7.3"]["end_date"], "2027-01-27")
        self.assertEqual(len(banners_override), 1)
        self.assertEqual(banners_override[0]["end_date"], "2027-01-07")
        self.assertEqual(banners_override[0]["featured_four_stars_ru"], ["Фишль", "Беннет"])

    def test_resolve_and_quarantine_banners_catalog_cascade_and_lint(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmpdir:
            avatar_rel = "avatars/0/characters/columbina.png"
            avatar_abs = os.path.join(tmpdir, avatar_rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(avatar_abs), exist_ok=True)
            Image.new("RGBA", (256, 256), (0, 0, 0, 255)).save(avatar_abs, "PNG")

            catalog_path = os.path.join(tmpdir, "game_catalog.json")
            catalog_data = {
                "schema_version": 1,
                "games": [
                    {
                        "game_type": 0,
                        "items": [
                            {
                                "name_ru": "Коломбина",
                                "name_en": "Columbina",
                                "rarity": "5★",
                                "type": "CHARACTER",
                                "is_standard": False,
                                "icon_path": avatar_rel,
                                "aliases": ["Columbina", "Коломбина"],
                            }
                        ],
                    }
                ],
            }
            with open(catalog_path, "w", encoding="utf-8") as f:
                json.dump(catalog_data, f, ensure_ascii=False, indent=2)

            today = date.today()
            verified_at = f"{(today - timedelta(days=6)).isoformat()}T12:00:00Z"
            known_banner = {
                "id": "genshin_7_3_1",
                "type": "CHARACTER",
                "game_type": 0,
                "version": "7.3",
                "phase": 1,
                "start_date": today.isoformat(),
                "end_date": (today + timedelta(days=21)).isoformat(),
                "status": "CURRENT",
                "featured_five_stars_ru": ["Коломбина"],
                "featured_five_stars_en": ["Columbina"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_url": "https://genshin.hoyoverse.com/en/news/detail/73002",
                "source_id": "73002",
                "source_type": "official",
                "verification_status": "verified",
                "verified_at": verified_at,
            }
            missing_banner = {
                "id": "genshin_7_3_2",
                "type": "CHARACTER",
                "game_type": 0,
                "version": "7.3",
                "phase": 2,
                "start_date": (today + timedelta(days=21)).isoformat(),
                "end_date": (today + timedelta(days=42)).isoformat(),
                "status": "ANNOUNCED",
                "featured_five_stars_ru": ["UnknownHero"],
                "featured_five_stars_en": ["UnknownHero"],
                "featured_four_stars_ru": [],
                "featured_four_stars_en": [],
                "source_url": "https://genshin.hoyoverse.com/en/news/detail/73003",
                "source_id": "73003",
                "source_type": "official",
                "verification_status": "verified",
                "verified_at": verified_at,
            }

            with mock.patch("scripts.sync.sync_promocodes.add_catalog_entity", return_value=False):
                resolved, quarantined, _ = resolve_and_quarantine_banners(
                    [known_banner, missing_banner], tmpdir, catalog_path
                )

            self.assertEqual([b["id"] for b in resolved], ["genshin_7_3_1"])
            self.assertEqual([b["id"] for b in quarantined], ["genshin_7_3_2"])
            self.assertEqual(quarantined[0]["quarantine_reason"], "missing_catalog_entity:UnknownHero")

            no_icon_banner = {
                **missing_banner,
                "id": "genshin_7_3_3",
                "featured_five_stars_ru": ["NoIconHero"],
                "featured_five_stars_en": ["NoIconHero"],
            }
            def _fake_add_no_icon(**kw):
                catalog_data["games"][0]["items"].append({
                    "name_ru": kw["name_ru"],
                    "name_en": kw["name_en"],
                    "rarity": kw["rarity"],
                    "type": kw["item_type"],
                    "is_standard": False,
                    "icon_path": "",
                    "aliases": [kw["name_en"]],
                })
                with open(catalog_path, "w", encoding="utf-8") as cf:
                    json.dump(catalog_data, cf, ensure_ascii=False)
                return False

            with mock.patch(
                "scripts.sync.sync_promocodes.add_catalog_entity",
                side_effect=_fake_add_no_icon,
            ):
                resolved_no_icon, quarantined_no_icon, _ = resolve_and_quarantine_banners(
                    [no_icon_banner], tmpdir, catalog_path
                )
            self.assertEqual([b["id"] for b in resolved_no_icon], ["genshin_7_3_3"])
            self.assertEqual(quarantined_no_icon, [])

            banners_schedule_path = os.path.join(tmpdir, "banners_schedule.json")
            with open(banners_schedule_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema_version": 1,
                        "games": [
                            {
                                "game_type": 0,
                                "banners": [{k: v for k, v in known_banner.items() if k != "game_type"}],
                            }
                        ],
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            with open(os.path.join(tmpdir, "weapon_banners.json"), "w", encoding="utf-8") as f:
                json.dump({"schema_version": 1, "games": [{"game_type": 0, "banners": []}]}, f)
            save_pending_banners(tmpdir, quarantined, {(0, "genshin_7_3_1")})

            cat_lookup = {0: {"columbina": catalog_data["games"][0]["items"][0], "коломбина": catalog_data["games"][0]["items"][0]}, 1: {}, 2: {}, 3: {}}
            b_errors, b_warnings = lint_banners(tmpdir, cat_lookup, "banners_schedule.json")
            q_errors, q_warnings = lint_quarantine(tmpdir)
            self.assertEqual(b_errors, [])
            self.assertEqual(b_warnings, [])
            self.assertEqual(q_errors, [])
            self.assertEqual(q_warnings, [])

    def test_five_star_and_unknown_never_leak_into_four_stars(self):
        catalog_lookup = {
            0: {
                "columbina": {"name_ru": "Коломбина", "name_en": "Columbina", "type": "CHARACTER", "rarity": "5★"},
                "furina": {"name_ru": "Фурина", "name_en": "Furina", "type": "CHARACTER", "rarity": "5★"},
                "escoffier": {"name_ru": "Эскофье", "name_en": "Escoffier", "type": "CHARACTER", "rarity": "5★"},
                "fischl": {"name_ru": "Фишль", "name_en": "Fischl", "type": "CHARACTER", "rarity": "4★"},
            }
        }
        banner = make_banner(
            0,
            "7.3",
            1,
            "2026-12-16",
            "2027-01-06",
            ["Columbina"],
            ["Furina", "Escoffier", "UnknownFour", "Fischl"],
            "https://genshin.hoyoverse.com/en/news/detail/73002",
            "73002",
            catalog_lookup,
            source_priority=1,
        )
        self.assertIsNotNone(banner)
        self.assertEqual(banner["featured_five_stars_en"], ["Columbina"])
        self.assertEqual(banner["featured_four_stars_en"], ["Fischl"])
        self.assertEqual(banner["featured_four_stars_ru"], ["Фишль"])

    def test_news_priority_one_does_not_overwrite_verified_ingame_banner(self):
        data = {
            "schema_version": 1,
            "games": [
                {
                    "game_type": 0,
                    "banners": [
                        {
                            "id": "genshin_7_2_1",
                            "type": "CHARACTER",
                            "version": "7.2",
                            "phase": 1,
                            "start_date": "2026-11-03",
                            "end_date": "2026-11-24",
                            "status": "EXPIRED",
                            "featured_five_stars_ru": ["Тиори"],
                            "featured_five_stars_en": ["Chiori"],
                            "featured_four_stars_ru": ["Фишль"],
                            "featured_four_stars_en": ["Fischl"],
                            "source_url": "https://genshin.hoyoverse.com/en/news/detail/21997",
                            "source_id": "21997,21998",
                            "source_type": "official",
                            "verification_status": "verified",
                            "verified_at": "2026-11-03T06:00:00Z",
                        }
                    ],
                }
            ],
        }
        news_banner = {
            "id": "genshin_7_2_1",
            "type": "CHARACTER",
            "game_type": 0,
            "version": "7.2",
            "phase": 1,
            "start_date": "2026-11-03",
            "end_date": "2026-11-24",
            "status": "EXPIRED",
            "featured_five_stars_ru": ["Фурина"],
            "featured_five_stars_en": ["Furina"],
            "featured_four_stars_ru": ["Беннет"],
            "featured_four_stars_en": ["Bennett"],
            "source_url": "https://genshin.hoyoverse.com/en/news/detail/167139",
            "source_id": "167139",
            "source_type": "official",
            "verification_status": "verified",
            "verified_at": "2026-12-10T12:00:00Z",
            "_source_priority": 1,
        }
        newly_added, updated = import_scraped_banners(data, [news_banner])
        self.assertEqual(newly_added, [])
        self.assertEqual(updated, [])
        saved = data["games"][0]["banners"][0]
        self.assertEqual(saved["source_url"], "https://genshin.hoyoverse.com/en/news/detail/21997")
        self.assertEqual(saved["source_id"], "21997,21998")
        self.assertEqual(saved["featured_five_stars_en"], ["Chiori"])
        self.assertEqual(saved["featured_four_stars_en"], ["Fischl"])

    def test_extract_genshin_showcase_candidate_and_ru_name(self):
        from scripts.parsers.official_banners_parser import (
            _extract_genshin_ru_name_from_showcase,
            _extract_genshin_showcase_candidate,
        )

        patches = {}
        cand = _extract_genshin_showcase_candidate(
            'The "Darkest Night Turns to Dawn" Event Wish will be available after the Version 7.3 update on December 16. '
            'During this event, "Frostcrown Revival" Anastasya (Cryo) will receive a huge drop rate boost!',
            "167566",
            "https://genshin.hoyoverse.com/en/news/detail/167566",
            "2026-12-06",
            patches,
            {0: {}},
        )
        self.assertIsNotNone(cand)
        self.assertEqual(cand["version"], "7.3")
        self.assertEqual(cand["phase_hint"], 1)
        self.assertEqual(cand["start_date"], "2026-12-16")
        self.assertEqual(cand["end_date"], "2027-01-06")
        self.assertEqual(cand["five_names"], ["Anastasya"])
        self.assertEqual(patches["7.3"], {"start_date": "2026-12-16", "end_date": "2027-01-27"})
        self.assertEqual(
            _extract_genshin_ru_name_from_showcase('Демонстрация навыков персонажа: «Возрождение морозного венца» Анастасия'),
            "Анастасия",
        )

    def test_auto_register_catalog_character_with_ru(self):
        import json
        import tempfile
        from scripts.parsers.official_banners_parser import auto_register_catalog_character

        with tempfile.TemporaryDirectory() as tmpdir:
            cat_path = os.path.join(tmpdir, "game_catalog.json")
            with open(cat_path, "w", encoding="utf-8") as f:
                json.dump({"schema_version": 1, "games": [{"game_type": 0, "items": []}]}, f)
            lookup = {0: {}}
            item = auto_register_catalog_character(
                "Anastasya",
                0,
                True,
                lookup,
                catalog_path=cat_path,
                name_ru="Анастасия",
            )
            self.assertEqual(item["name_en"], "Anastasya")
            self.assertEqual(item["name_ru"], "Анастасия")
            self.assertIn("Анастасия", item["aliases"])
            self.assertIn("анастасия", lookup[0])
            with open(cat_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            saved_item = saved["games"][0]["items"][0]
            self.assertEqual(saved_item["name_ru"], "Анастасия")
            self.assertEqual(saved_item["name_en"], "Anastasya")

    def test_genshin_phase_2_with_one_day_overlap(self):
        import json
        import tempfile
        from unittest import mock
        from scripts.parsers import official_banners_parser

        with tempfile.TemporaryDirectory() as tmpdir:
            cat_path = os.path.join(tmpdir, "game_catalog.json")
            banners_path = os.path.join(tmpdir, "banners_schedule.json")
            with open(cat_path, "w", encoding="utf-8") as f:
                json.dump({"schema_version": 1, "games": [{"game_type": 0, "items": []}]}, f)
            with open(banners_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "schema_version": 1,
                        "games": [
                            {
                                "game_type": 0,
                                "patches": [
                                    {"version": "7.3", "start_date": "2026-12-16", "end_date": "2027-01-27"}
                                ],
                                "banners": [
                                    {
                                        "id": "genshin_7_3_1",
                                        "type": "CHARACTER",
                                        "version": "7.3",
                                        "phase": 1,
                                        "start_date": "2026-12-16",
                                        "end_date": "2027-01-06",
                                    }
                                ],
                            }
                        ],
                    },
                    f,
                )

            catalog_lookup = {
                0: {
                    "furina": {"name_ru": "Фурина", "name_en": "Furina", "rarity": "5★", "type": "CHARACTER"},
                    "charlotte": {"name_ru": "Шарлотта", "name_en": "Charlotte", "rarity": "4★", "type": "CHARACTER"},
                    "splendor of tranquil waters": {
                        "name_ru": "Блеск тихих вод",
                        "name_en": "Splendor of Tranquil Waters",
                        "rarity": "5★",
                        "type": "WEAPON",
                    },
                }
            }
            fake_ann_payload = {
                "data": {
                    "list": [
                        {
                            "ann_id": 22100,
                            "title": 'Event Wish "Chanson of Many Waters" - Boosted Drop Rate for Furina!',
                            "content": (
                                "Version 7.3 Event Wish Duration: 2027/01/05 18:00:00 – 2027/01/26 14:59:59. "
                                'Event-exclusive 5-star character "Endless Solo of Solitude" Furina (Hydro) '
                                'and 4-star character "Lens of Verity" Charlotte (Cryo).'
                            ),
                        },
                        {
                            "ann_id": 22101,
                            "title": 'Event Wish "Epitome Invocation" - Boosted Drop Rate for Splendor of Tranquil Waters!',
                            "content": (
                                "Version 7.3 Event Wish Duration: 2027/01/05 18:00:00 – 2027/01/26 14:59:59. "
                                "Splendor of Tranquil Waters (Sword)."
                            ),
                        },
                    ]
                }
            }

            with mock.patch.object(official_banners_parser, "fetch_content_list", return_value=[]), \
                    mock.patch.object(official_banners_parser, "_fetch_genshin_hoyolab_posts", return_value=[]), \
                    mock.patch.object(
                        official_banners_parser,
                        "fetch_json",
                        side_effect=lambda url, **kw: fake_ann_payload if "getAnnContent" in url else {"data": {"list": []}},
                    ):
                banners, _ = parse_genshin_data(catalog_lookup, catalog_path=cat_path)

            by_type = {b["type"]: b for b in banners}
            self.assertIn("CHARACTER", by_type)
            self.assertEqual(by_type["CHARACTER"]["id"], "genshin_7_3_2")
            self.assertEqual(by_type["CHARACTER"]["phase"], 2)
            self.assertIn("WEAPON", by_type)
            self.assertEqual(by_type["WEAPON"]["id"], "genshin_weapon_7_3_2")
            self.assertEqual(by_type["WEAPON"]["phase"], 2)


if __name__ == "__main__":
    unittest.main()
