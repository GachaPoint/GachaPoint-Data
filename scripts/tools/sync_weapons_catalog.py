import argparse
import json
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from scripts.lib.wiki_assets import (
    FANDOM_HOSTS,
    download_and_format_avatar,
    fandom_image_candidates,
    fetch_fandom_image_url,
    fetch_fandom_langlinks,
    fetch_fandom_langlinks_for_titles,
    fetch_hoyowiki_catalog_entries,
    normalize_name,
    slugify,
)

CATALOG_PATH = os.path.join(ROOT_DIR, "game_catalog.json")


def _mirror_catalog(catalog: dict):
    android_assets_catalog = os.path.join(
        ROOT_DIR, "..", "GachaPoint", "app", "src", "main", "assets", "data", "game_catalog.json"
    )
    if os.path.isdir(os.path.dirname(android_assets_catalog)):
        with open(android_assets_catalog, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False, indent=2)
            f.write("\n")


def sync_catalog(
    sync_icons: bool = True,
    games: list = None,
    update_only: bool = False,
):
    target_games = set(games if games is not None else [0, 1, 2, 3])
    with open(CATALOG_PATH, "r", encoding="utf-8-sig") as f:
        catalog = json.load(f)

    zzz_fandom_ru = {}
    if 2 in target_games:
        try:
            zzz_fandom_ru = fetch_fandom_langlinks("zenless-zone-zero.fandom.com", "Category:W-Engines")
        except Exception as err:
            print(f"[Warning] Failed to load ZZZ Fandom langlinks: {err}")

    hi3_fandom_ru = {}
    if 3 in target_games:
        try:
            hi3_fandom_ru = fetch_fandom_langlinks("honkaiimpact3.fandom.com", "Category:Weapons")
        except Exception as err:
            print(f"[Warning] Failed to load HI3 Fandom langlinks: {err}")

    sources = {}
    for gt in (0, 1, 2):
        if gt not in target_games:
            continue
        try:
            sources[gt] = fetch_hoyowiki_catalog_entries(gt, "WEAPON")
        except Exception as err:
            print(f"[Warning] Failed to load HoYoWiki weapons for game {gt}: {err}")

    added_count = 0
    updated_ru_count = 0
    synced_icons_count = 0

    for g in catalog.get("games", []):
        gt = int(g.get("game_type", 0))
        if gt not in target_games:
            continue
        items = g.setdefault("items", [])

        if gt in sources:
            by_norm_en = {normalize_name(it.get("name_en", "")): it for it in items}
            used_ru = {it.get("name_ru", "").strip().lower() for it in items if it.get("name_ru")}
            hw_icons = {normalize_name(src["name_en"]): src.get("icon_url") for src in sources[gt] if src.get("icon_url")}

            for src in sources[gt]:
                if not src.get("rarity"):
                    continue
                en_name = src["name_en"]
                ru_name = src["name_ru"]
                if gt == 2 and ru_name == en_name:
                    ru_name = zzz_fandom_ru.get(en_name.lower(), ru_name)

                existing = by_norm_en.get(normalize_name(en_name))
                if existing:
                    cur_ru = (existing.get("name_ru") or "").strip()
                    if cur_ru == existing.get("name_en", "").strip() and ru_name != en_name:
                        if ru_name.lower() not in used_ru:
                            used_ru.discard(cur_ru.lower())
                            existing["name_ru"] = ru_name
                            used_ru.add(ru_name.lower())
                            aliases = existing.setdefault("aliases", [])
                            if ru_name not in aliases:
                                aliases.append(ru_name)
                            if en_name not in aliases:
                                aliases.append(en_name)
                            updated_ru_count += 1
                    continue

                if update_only or ru_name.lower() in used_ru:
                    continue
                new_item = {
                    "name_ru": ru_name,
                    "name_en": en_name,
                    "rarity": src["rarity"],
                    "type": "WEAPON",
                    "is_standard": False,
                    "icon_path": "",
                    "aliases": [ru_name, en_name] if ru_name != en_name else [en_name],
                }
                items.append(new_item)
                by_norm_en[normalize_name(en_name)] = new_item
                used_ru.add(ru_name.lower())
                added_count += 1

            if sync_icons:
                for it in items:
                    if it.get("type") != "WEAPON" or it.get("icon_path"):
                        continue
                    en_name = (it.get("name_en") or "").strip()
                    if not en_name:
                        continue
                    icon_url = hw_icons.get(normalize_name(en_name))
                    referer = "https://wiki.hoyolab.com/" if icon_url else None
                    if not icon_url and gt in FANDOM_HOSTS:
                        _, icon_url = fetch_fandom_image_url(
                            FANDOM_HOSTS[gt],
                            fandom_image_candidates(gt, "WEAPON", en_name),
                        )
                        if icon_url:
                            referer = f"https://{FANDOM_HOSTS[gt]}.fandom.com/"
                    if icon_url:
                        rel_path = f"avatars/{gt}/weapons/{slugify(en_name)}.png"
                        dest_path = os.path.join(ROOT_DIR, rel_path.replace("/", os.sep))
                        try:
                            download_and_format_avatar(icon_url, dest_path, referer=referer)
                            it["icon_path"] = rel_path
                            synced_icons_count += 1
                        except Exception as err:
                            print(f"[Warning] Failed to download icon for {en_name}: {err}")

        if gt == 3:
            used_ru = {it.get("name_ru", "").strip().lower() for it in items if it.get("name_ru")}
            missing_ru_titles = [
                (it.get("name_en") or "").strip()
                for it in items
                if it.get("type") == "WEAPON"
                and (it.get("name_ru") or "").strip() == (it.get("name_en") or "").strip()
                and (it.get("name_en") or "").strip()
                and (it.get("name_en") or "").strip().lower() not in hi3_fandom_ru
            ]
            if missing_ru_titles:
                try:
                    hi3_fandom_ru.update(
                        fetch_fandom_langlinks_for_titles("honkaiimpact3.fandom.com", missing_ru_titles)
                    )
                except Exception as err:
                    print(f"[Warning] HI3 direct langlinks lookup failed: {err}")

            for it in items:
                if it.get("type") != "WEAPON":
                    continue
                en_name = (it.get("name_en") or "").strip()
                cur_ru = (it.get("name_ru") or "").strip()
                if cur_ru == en_name:
                    ru_cand = hi3_fandom_ru.get(en_name.lower())
                    if ru_cand and ru_cand != en_name and ru_cand.lower() not in used_ru:
                        used_ru.discard(cur_ru.lower())
                        it["name_ru"] = ru_cand
                        used_ru.add(ru_cand.lower())
                        aliases = it.setdefault("aliases", [])
                        if ru_cand not in aliases:
                            aliases.append(ru_cand)
                        updated_ru_count += 1

                if sync_icons and not it.get("icon_path") and en_name:
                    _, icon_url = fetch_fandom_image_url(
                        FANDOM_HOSTS[3],
                        fandom_image_candidates(3, "WEAPON", en_name),
                    )
                    if icon_url:
                        rel_path = f"avatars/3/weapons/{slugify(en_name)}.png"
                        dest_path = os.path.join(ROOT_DIR, rel_path.replace("/", os.sep))
                        try:
                            download_and_format_avatar(
                                icon_url,
                                dest_path,
                                referer=f"https://{FANDOM_HOSTS[3]}.fandom.com/",
                            )
                            it["icon_path"] = rel_path
                            synced_icons_count += 1
                        except Exception as err:
                            print(f"[Warning] Failed to download HI3 icon for {en_name}: {err}")

    with open(CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")

    _mirror_catalog(catalog)
    print(f"Weapons catalog sync complete: added={added_count}, updated_ru={updated_ru_count}, synced_icons={synced_icons_count}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync weapons localization and icons into game_catalog.json")
    parser.add_argument("--skip-icons", action="store_true", help="Skip downloading missing weapon icons")
    parser.add_argument("--games", type=int, nargs="+", default=[0, 1, 2, 3], choices=[0, 1, 2, 3], help="Game types to sync")
    parser.add_argument("--update-only", action="store_true", help="Only update localization and icons for existing items")
    args = parser.parse_args()
    sync_catalog(
        sync_icons=not args.skip_icons,
        games=args.games,
        update_only=args.update_only,
    )
