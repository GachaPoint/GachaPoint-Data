#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from scripts.lib.wiki_assets import (
    FANDOM_HOSTS,
    apply_avatar_override,
    download_and_format_avatar,
    resolve_entity_metadata,
    slugify,
)

CATALOG_PATH = os.path.join(BASE_DIR, "game_catalog.json")

GAME_CONFIG = {
    0: {"name": "Genshin Impact", "subdir": "0", "target_size": (256, 256)},
    1: {"name": "Honkai: Star Rail", "subdir": "1", "target_size": (256, 256)},
    2: {"name": "Zenless Zone Zero", "subdir": "2", "target_size": (256, 256)},
    3: {"name": "Honkai Impact 3rd", "subdir": "3", "target_size": (256, 256)},
}


def add_catalog_entity(
    game_type: int,
    name_ru: str,
    name_en: str,
    rarity: str,
    item_type: str,
    is_standard: bool,
    aliases: list = None,
    custom_file: str = None,
    icon_url: str = None,
    skip_lint: bool = False,
    base_dir: str = None,
    only_if_icon: bool = False,
):
    root_dir = base_dir or BASE_DIR
    catalog_path = os.path.join(root_dir, "game_catalog.json")
    cfg = GAME_CONFIG[game_type]
    file_stem = custom_file or (slugify(name_en) + ".png")
    sub_map = {
        "CHARACTER": "characters",
        "WEAPON": "weapons",
        "BANGBOO": "bangboo",
        "ELF": "elves",
        "ASTRAL_OP": "astral_ops",
    }
    subfolder = sub_map.get(item_type, "characters")
    dest_dir = os.path.join(root_dir, "avatars", cfg["subdir"], subfolder)
    os.makedirs(dest_dir, exist_ok=True)
    dest_path = os.path.join(dest_dir, file_stem)

    meta = resolve_entity_metadata(game_type, item_type, name_en, fallback_icon_url=icon_url)
    effective_ru = name_ru
    if (not effective_ru or effective_ru.strip() == name_en.strip()) and meta.get("name_ru"):
        effective_ru = meta["name_ru"]
    effective_ru = effective_ru or name_en

    print(f"[{cfg['name']}] Processing {effective_ru} / {name_en} ({rarity}, {item_type})...")

    candidate_urls = []
    if meta.get("icon_url"):
        candidate_urls.append((meta["icon_url"], meta.get("source")))
    if icon_url and icon_url != meta.get("icon_url"):
        candidate_urls.append((icon_url, "custom"))

    override_size = apply_avatar_override(dest_path, cfg["target_size"], base_dir=root_dir)
    has_icon = override_size is not None or (os.path.exists(dest_path) and os.path.getsize(dest_path) > 500)
    if override_size is not None:
        print(f"Using override avatar: {dest_path} ({override_size} bytes)")
    else:
        for img_url, src_label in candidate_urls:
            referer = None
            if "wikia" in img_url or "fandom" in img_url:
                referer = f"https://{FANDOM_HOSTS[game_type]}.fandom.com/"
            elif "hoyoverse" in img_url or "hoyolab" in img_url:
                referer = "https://wiki.hoyolab.com/"
            try:
                size = download_and_format_avatar(
                    img_url,
                    dest_path,
                    cfg["target_size"],
                    referer=referer,
                    reject_skewed=(game_type == 2 and item_type == "CHARACTER"),
                    item_type=item_type,
                )
                has_icon = True
                print(f"Found icon ({src_label}): {img_url}")
                print(f"Saved avatar: {dest_path} ({size} bytes)")
                break
            except Exception as err:
                print(f"Warning: Failed icon download from {src_label} ({img_url}): {err}")
    if not has_icon:
        print(f"Warning: Could not resolve icon for {name_en} (HoYoWiki or Fandom).")
        if only_if_icon:
            return False

    with open(catalog_path, "r", encoding="utf-8-sig") as f:
        catalog = json.load(f)

    icon_path = f"avatars/{cfg['subdir']}/{subfolder}/{file_stem}" if has_icon else ""
    all_aliases = list(dict.fromkeys([a for a in ([effective_ru, name_en] + (aliases or [])) if a]))

    target_game = None
    for g in catalog.get("games", []):
        if g.get("game_type") == game_type:
            target_game = g
            break

    if target_game is None:
        raise ValueError(f"Game type {game_type} not found in catalog")

    updated = False
    for it in target_game.get("items", []):
        if it.get("name_en") == name_en or it.get("name_ru") == effective_ru:
            it["name_ru"] = effective_ru
            it["name_en"] = name_en
            it["rarity"] = rarity
            it["type"] = item_type
            it["is_standard"] = is_standard
            if icon_path:
                it["icon_path"] = icon_path
            existing_aliases = it.get("aliases") or []
            it["aliases"] = list(dict.fromkeys(existing_aliases + all_aliases))
            updated = True
            print(f"Updated existing item '{effective_ru}' in catalog.")
            break

    if not updated:
        new_item = {
            "name_ru": effective_ru,
            "name_en": name_en,
            "rarity": rarity,
            "type": item_type,
            "is_standard": is_standard,
            "icon_path": icon_path,
            "aliases": all_aliases,
        }
        target_game["items"].append(new_item)
        print(f"Added new item '{effective_ru}' to catalog.")

    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")

    android_assets_catalog = os.path.join(root_dir, "..", "GachaPoint", "app", "src", "main", "assets", "data", "game_catalog.json")
    if os.path.isdir(os.path.dirname(android_assets_catalog)):
        with open(android_assets_catalog, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("Mirrored to Android assets catalog.")

    if not skip_lint:
        print("\nRunning linter verification...")
        subprocess.run([sys.executable, "-m", "scripts.tools.lint_data", "--strict"], cwd=root_dir, check=True)
    return has_icon


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Add or update a character/weapon entity in GachaPoint")
    parser.add_argument("--game", type=int, required=True, choices=[0, 1, 2, 3], help="Game ID (0: Genshin, 1: HSR, 2: ZZZ, 3: HI3)")
    parser.add_argument("--name-ru", type=str, default="", help="Russian name (optional if resolvable via HoYoWiki)")
    parser.add_argument("--name-en", type=str, required=True, help="English name (e.g. 'Skirk')")
    parser.add_argument("--rarity", type=str, default=None, choices=["3★", "4★", "5★", "S", "A", "B"], help="Rarity (default 5★ for Genshin/HSR, S for ZZZ/HI3)")
    parser.add_argument("--type", type=str, default="CHARACTER", choices=["CHARACTER", "WEAPON", "BANGBOO", "ELF", "ASTRAL_OP"], help="Item type")
    parser.add_argument("--standard", action="store_true", help="Is standard banner item")
    parser.add_argument("--aliases", nargs="*", default=[], help="Additional search aliases")
    parser.add_argument("--file", type=str, default=None, help="Custom icon filename")
    parser.add_argument("--icon-url", type=str, default=None, help="Fallback icon URL")
    parser.add_argument("--skip-lint", action="store_true", help="Skip automatic lint_data invocation")

    args = parser.parse_args()
    rarity = args.rarity or ("5★" if args.game in (0, 1) else "S")

    add_catalog_entity(
        game_type=args.game,
        name_ru=args.name_ru or args.name_en,
        name_en=args.name_en,
        rarity=rarity,
        item_type=args.type,
        is_standard=args.standard,
        aliases=args.aliases,
        custom_file=args.file,
        icon_url=args.icon_url,
        skip_lint=args.skip_lint,
    )
