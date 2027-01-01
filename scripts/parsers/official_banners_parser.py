#!/usr/bin/env python3
"""
Official banner parser for HoYoverse games.

Sources:
- Genshin Impact: official in-game announcement API (Event Wish posts).
- Zenless Zone Zero: official website news API (Limited-Time Channels).
- Honkai Impact 3rd: official website news API (version update announcements).
- Honkai: Star Rail: official website news API (version update details).

Only data confirmed by these official sources is emitted. News that cannot be
resolved against the catalog is returned as a pending item instead of being
published.
"""

import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple


GAME_NAMES = {
    0: "Genshin Impact",
    1: "Honkai: Star Rail",
    2: "Zenless Zone Zero",
    3: "Honkai Impact 3rd",
}

HOYOLAB_WIKI = {
    0: "genshin-impact",
    1: "honkai-star-rail",
    2: "zenless-zone-zero",
    3: "honkaiimpact3",
}

GENSHIN_ANN_URL = (
    "https://sg-hk4e-api.hoyoverse.com/common/hk4e_global/announcement/api/getAnnContent"
    "?game=hk4e&game_biz=hk4e_global&lang=en&bundle_id=hk4e_global"
    "&platform=pc&region=os_usa&level=60&uid=100000000"
)
GENSHIN_ANN_LIST_URL = (
    "https://sg-hk4e-api.hoyoverse.com/common/hk4e_global/announcement/api/getAnnList"
    "?game=hk4e&game_biz=hk4e_global&lang=en&bundle_id=hk4e_global"
    "&platform=pc&region=os_usa&level=60&uid=100000000"
)

HSR_ANN_CONTENT_URL = (
    "https://sg-hkrpg-api.hoyoverse.com/common/hkrpg_global/announcement/api/getAnnContent"
    "?game=hkrpg&game_biz=hkrpg_global&lang=en&bundle_id=hkrpg_global"
    "&platform=pc&region=prod_official_usa&level=60&uid=100000000"
)

CONTENT_API = "https://sg-public-api-static.hoyoverse.com/content_v2_user/app/{app}/getContentList"
CONTENT_DETAIL_API = "https://sg-public-api-static.hoyoverse.com/content_v2_user/app/{app}/getContent"

GENSHIN_APP = "a1b1f9d3315447cc"
GENSHIN_CHANNEL = "395"
GENSHIN_HOYOLAB_LIST = (
    "https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList"
    "?gids=2&type=1&page_size=50&client_type=4"
)

ZZZ_APP = "3e9196a4b9274bd7"
ZZZ_CHANNEL = "288"
ZZZ_SITE = "https://zenless.hoyoverse.com/en-us/news/detail/{id}"

HSR_APP = "113fe6d3b4514cdd"
HSR_CHANNEL = "250"
HSR_SITE = "https://hsr.hoyoverse.com/en-us/news/detail/{id}"
HSR_HOYOLAB_LIST = (
    "https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList"
    "?gids=6&type=1&page_size=50&client_type=4"
)
HSR_HOYOLAB_POST = "https://bbs-api-os.hoyolab.com/community/post/wapi/getPostFull"
HSR_ARTICLE = "https://www.hoyolab.com/article/{id}"

HI3_APP = "5fcd2aa439ca4aea"
HI3_CHANNEL = "514"
HI3_SITE = "https://honkaiimpact3.hoyoverse.com/global/en/news/detail/{id}"
HI3_HOYOLAB_INFO_LIST = (
    "https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList"
    "?gids=1&type=3&page_size=30&client_type=4"
)
HI3_HOYOLAB_POST = "https://bbs-api-os.hoyolab.com/community/post/wapi/getPostFull"
HI3_ARTICLE = "https://www.hoyolab.com/article/{id}"

GENSHIN_SITE = "https://genshin.hoyoverse.com/en/news"
GENSHIN_DETAIL = "https://genshin.hoyoverse.com/en/news/detail/{id}"

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
RU_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

TAG_RE = re.compile(r"<[^>]+>")
DATE_RE = re.compile(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})")
VERSION_RE = re.compile(r"(?:Version|версии)\s*(\d+\.\d+)", re.IGNORECASE)
FULL_PATCH_BANNER_RE = re.compile(
    r"(?:entire|whole|throughout|all\s+of|full\s+duration\s+of)\s+(?:the\s+)?(?:Version|patch)\s*\d+\.\d+"
    r"|lasts?\s+(?:for\s+)?(?:the\s+)?(?:entire|whole|full)\s+(?:Version|patch)"
    r"|(?:весь\s+патч|всю\s+версию|на\s+протяжении\s+всей\s+версии)",
    re.IGNORECASE,
)
GS_CHAR_RE = re.compile(
    r'"([^"]+)"\s+([A-Z][A-Za-z0-9\'. •-]+?)\s+\((Anemo|Geo|Electro|Dendro|Hydro|Pyro|Cryo)\)'
)
GS_WEAPON_RE = re.compile(
    r"([A-Z][A-Za-z0-9'’:\- ]+?)\s*\((Sword|Claymore|Polearm|Bow|Catalyst)\)"
)
ZZZ_AGENT_RE = re.compile(r"limited S-Rank Agent\s+([A-Z][A-Za-z' -]+?)\s+\(", re.IGNORECASE)
ZZZ_WENGINE_RE = re.compile(r"limited S-Rank W-Engine\s+([A-Z][A-Za-z0-9'’:\- ]+?)\s*\(", re.IGNORECASE)
ZZZ_FOUR_WENGINE_BLOCK_RE = re.compile(
    r"(?:default\s+)?A-Rank W-Engines?\s+(.+?)(?=\s+(?:have|will)\s+(?:be\s+significantly\s+boosted|significantly\s+boosted|a\s+significantly\s+boosted|receive|be\s+boosted)|\.)",
    re.IGNORECASE,
)
HSR_LC_RE = re.compile(
    r'"([^"]+?\((?:Destruction|The Hunt|Hunt|Erudition|Harmony|Nihility|Preservation|Abundance|Remembrance|Elation)\)[,.]?)"',
    re.IGNORECASE,
)
ZZZ_FOUR_BLOCK_RE = re.compile(
    r"(?:default\s+)?A-Rank Agents?\s+(.+?)(?=\s+(?:have|will)\s+(?:be\s+significantly\s+boosted|significantly\s+boosted|a\s+significantly\s+boosted|receive|be\s+boosted)|\.)",
    re.IGNORECASE,
)
ZZZ_FOUR_ITEM_RE = re.compile(
    r"\s*(?:^|[&,]|(?:\band\b))\s*([A-Z][A-Za-z0-9'. -]+?)\s*\([^)]+\)",
    re.IGNORECASE,
)
HI3_SUIT_RE = re.compile(
    r"New (?:IMG-type )?S-rank Battlesuit\s+([A-Z][A-Za-z' -]{2,40}?)"
    r"(?=\s+(?:is|who|debuts|and|coming)\b|[.,(])",
    re.IGNORECASE,
)
HSR_FIVE_RE = re.compile(r"5-Star\s+([A-Z][A-Za-z' -]+?)\s+\(")
HSR_FIVE_EN_WARP_RE = re.compile(
    r'Character Event Warp,\s+the drop rates of the limited 5-star character\s+(.+?)\s*\([^)]+:[^)]+\)',
    re.IGNORECASE,
)
HSR_FIVE_EN_LIST_RE = re.compile(
    r"limited 5-star characters?\s+(.+?)(?=\s+and the limited 5-star Light Cone|\s+will (?:be boosted|return))",
    re.IGNORECASE,
)
HSR_FOUR_EN_BLOCK_RE = re.compile(
    r"4-star characters:?\s+(.+?)(?=,?\s+as well as|\s+will be boosted|\s+and 4-star Light Cones|\.)",
    re.IGNORECASE,
)
HSR_NAME_EN_RE = re.compile(r"([^,()]+?)\s*\([^)]+:[^)]+\)")
HSR_FIVE_RU_RE = re.compile(r"эксклюзивного персонажа\s+5★\s+([^(]+?)\s*\(", re.IGNORECASE)
HSR_FIVE_RU_LIST_RE = re.compile(
    r"эксклюзивных персонажей\s+5★\s+(.+?)(?=,\s+а также|\s+и\s+эксклюзив|\.)",
    re.IGNORECASE,
)
HSR_FOUR_RU_BLOCK_RE = re.compile(
    r"персонажей\s+4★:?\s*(.+?)(?=,?\s+а также|\s+и\s+Световых конусов|\s+Световых конусов|\.)",
    re.IGNORECASE,
)
HSR_NAME_RU_RE = re.compile(r"([А-ЯЁA-Z][^,()]+?)\s*\(")
HSR_DATE_RANGE_RE = re.compile(
    r"(?:с выхода версии\s+\d+\.\d+\s+)?"
    r"(\d{4}/\d{1,2}/\d{1,2})(?:\s+\d{1,2}:\d{2})?\s*(?:до|[-–—]|to)\s*"
    r"(\d{4}/\d{1,2}/\d{1,2})(?:\s+\d{1,2}:\d{2})?",
    re.IGNORECASE,
)
HSR_RU_DATE_RANGE_RE = re.compile(
    r"(\d{1,2}\s+[а-яё]+\s+\d{4})(?:\s+\d{1,2}:\d{2})?\s*(?:до|[-–—])\s*"
    r"(\d{1,2}\s+[а-яё]+\s+\d{4})(?:\s+\d{1,2}:\d{2})?",
    re.IGNORECASE,
)


SHARED_HTTP_CACHE: Dict[Tuple[str, str], Any] = {}


def fetch_json(url: str, lang: Optional[str] = None, timeout: int = 10, use_cache: bool = True) -> Any:
    cache_key = (url, lang or "")
    if use_cache and cache_key in SHARED_HTTP_CACHE:
        return SHARED_HTTP_CACHE[cache_key]

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GachaPointOfficialParser/4.0",
        "Accept": "application/json",
    }
    if lang:
        headers["x-rpc-language"] = lang
    last_error: Optional[Exception] = None
    for attempt in range(2):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
                if use_cache:
                    SHARED_HTTP_CACHE[cache_key] = data
                return data
        except Exception as error:
            last_error = error
            if attempt < 1:
                time.sleep(1)
    raise last_error or RuntimeError(f"Failed to fetch {url}")


def strip_html(value: str) -> str:
    unescaped = html.unescape(value or "")
    text = TAG_RE.sub(" ", unescaped)
    return re.sub(r"\s+", " ", text).strip()


def extract_hoyolab_text(post: Dict[str, Any]) -> str:
    raw = (post.get("content") or "").strip()
    if raw.lower() not in ("", "en-us", "ru-ru", "en", "ru"):
        cleaned = strip_html(raw)
        if len(cleaned) >= 40:
            return cleaned
    structured = post.get("structured_content")
    if structured:
        try:
            ops = json.loads(structured) if isinstance(structured, str) else structured
            if isinstance(ops, list):
                parts = [op["insert"] for op in ops if isinstance(op, dict) and isinstance(op.get("insert"), str)]
                joined = strip_html(" ".join(parts))
                if joined:
                    return joined
        except Exception:
            pass
    return strip_html(raw)


def normalize_name(value: str) -> str:
    text = (value or "").lower().replace("ё", "е")
    text = re.sub(r"[«»\"'’()`.,:;!?★•·\-–—]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def load_catalog_lookup(catalog_path: str) -> Dict[int, Dict[str, Dict[str, Any]]]:
    lookup = {0: {}, 1: {}, 2: {}, 3: {}}
    if not os.path.exists(catalog_path):
        return lookup
    with open(catalog_path, "r", encoding="utf-8-sig") as file:
        data = json.load(file)
    for game in data.get("games", []):
        game_type = int(game.get("game_type", 0))
        for item in game.get("items", []):
            keys = [item.get("name_ru", ""), item.get("name_en", "")]
            keys.extend(item.get("aliases", []))
            for key in keys:
                if key:
                    lookup[game_type][normalize_name(key)] = item
    return lookup


def resolve_item(
    name: str,
    game_lookup: Dict[str, Dict[str, Any]],
    expected_type: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    key = normalize_name(name)
    if not key:
        return None
    if key in game_lookup:
        exact = game_lookup[key]
        exact_type = exact.get("type")
        if expected_type is None or not exact_type or exact_type == expected_type:
            return exact
    candidates = []
    for alias, item in game_lookup.items():
        item_type = item.get("type")
        if expected_type is not None and item_type and item_type != expected_type:
            continue
        if len(key) >= 3 and (key in alias or alias in key):
            if item not in candidates:
                candidates.append(item)
    return candidates[0] if len(candidates) == 1 else None


def auto_register_catalog_character(
    name: str,
    game_type: int,
    is_five: bool,
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
    item_type: str = "CHARACTER",
    name_ru: Optional[str] = None,
) -> Dict[str, Any]:
    rarity = ("5★" if is_five else "4★") if game_type in (0, 1) else ("S" if is_five else "A")
    clean_name = name.strip()
    clean_ru = (name_ru or "").strip() or clean_name
    aliases = [clean_name]
    if clean_ru != clean_name:
        aliases.append(clean_ru)
    new_item = {
        "name_ru": clean_ru,
        "name_en": clean_name,
        "rarity": rarity,
        "type": item_type,
        "is_standard": False,
        "icon_path": "",
        "aliases": aliases,
    }
    game_lookup = catalog_lookup.setdefault(game_type, {})
    game_lookup[normalize_name(clean_name)] = new_item
    if clean_ru != clean_name:
        game_lookup[normalize_name(clean_ru)] = new_item

    if catalog_path and os.path.exists(catalog_path):
        try:
            with open(catalog_path, "r", encoding="utf-8-sig") as file:
                cat_data = json.load(file)
            for g in cat_data.get("games", []):
                if int(g.get("game_type", 0)) == game_type:
                    items = g.setdefault("items", [])
                    existing_item = next(
                        (it for it in items if (it.get("name_en") or "").strip().lower() == clean_name.lower()),
                        None,
                    )
                    changed = False
                    if existing_item is None:
                        items.append(new_item)
                        changed = True
                    elif clean_ru != clean_name and (existing_item.get("name_ru") or "").strip() in ("", clean_name):
                        existing_item["name_ru"] = clean_ru
                        ex_aliases = existing_item.setdefault("aliases", [])
                        if clean_ru not in ex_aliases:
                            ex_aliases.append(clean_ru)
                        changed = True
                    if changed:
                        cat_data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                        tmp_path = catalog_path + ".tmp"
                        with open(tmp_path, "w", encoding="utf-8") as out:
                            json.dump(cat_data, out, ensure_ascii=False, indent=2)
                            out.write("\n")
                        os.replace(tmp_path, catalog_path)
                        print(f"[OfficialParser] Auto-registered character '{clean_name}' ({clean_ru}) into catalog for {GAME_NAMES.get(game_type, game_type)}")
                    break
        except Exception as error:
            print(f"[OfficialParser] Failed to auto-register character '{clean_name}': {error}")

    return new_item


def _is_four_star_item(item: Optional[Dict[str, Any]]) -> bool:
    if not item:
        return False
    rarity = str(item.get("rarity") or "").strip().upper()
    return rarity.startswith("4") or rarity == "A"


def _resolve_featured_pairs(
    names: List[str],
    game_lookup: Dict[str, Dict[str, Any]],
    reg_item_type: str,
    game_type: int,
    version: str,
    phase: int,
    require_four_star: bool = False,
    exclude_ru: Optional[List[str]] = None,
    exclude_en: Optional[List[str]] = None,
    ru_overrides: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], List[str]]:
    ru_list: List[str] = []
    en_list: List[str] = []
    ex_ru = {normalize_name(x) for x in (exclude_ru or [])}
    ex_en = {normalize_name(x) for x in (exclude_en or [])}
    for name in names:
        expected_item_type = (
            "ASTRAL_OP"
            if game_type == 3 and reg_item_type != "WEAPON" and "(astralop)" in name.lower()
            else reg_item_type
        )
        item = resolve_item(name, game_lookup, expected_type=expected_item_type)
        if require_four_star:
            if not _is_four_star_item(item):
                continue
        if not item:
            print(
                f"[Warning] Unresolved catalog {reg_item_type} '{name}' "
                f"for {GAME_NAMES.get(game_type, game_type)} {version} phase {phase}; "
                "keeping recognized name without modifying game_catalog.json."
            )
            en = name.strip()
            ru = (ru_overrides or {}).get(normalize_name(en), "").strip() or en
        else:
            ru = (item.get("name_ru") or item.get("name_en") or name).strip()
            en = (item.get("name_en") or name).strip()
        if not ru and not en:
            continue
        ru = ru or en
        en = en or ru
        if normalize_name(ru) in ex_ru or normalize_name(en) in ex_en:
            continue
        if ru not in ru_list and en not in en_list:
            ru_list.append(ru)
            en_list.append(en)
    return ru_list, en_list


def make_banner(
    game_type: int,
    version: str,
    phase: int,
    start_date: str,
    end_date: str,
    five_names: List[str],
    four_names: List[str],
    source_url: str,
    source_id: str,
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
    source_type: str = "official",
    verification_status: str = "verified",
    banner_type: str = "CHARACTER",
    banner_id: Optional[str] = None,
    source_priority: Optional[int] = None,
    ru_overrides: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    game_lookup = catalog_lookup.get(game_type, {})
    reg_item_type = "WEAPON" if banner_type.upper() == "WEAPON" else "CHARACTER"
    five_ru, five_en = _resolve_featured_pairs(
        five_names, game_lookup, reg_item_type, game_type, version, phase,
        ru_overrides=ru_overrides,
    )
    four_ru, four_en = _resolve_featured_pairs(
        four_names,
        game_lookup,
        reg_item_type,
        game_type,
        version,
        phase,
        require_four_star=True,
        exclude_ru=five_ru,
        exclude_en=five_en,
        ru_overrides=ru_overrides,
    )

    if not five_ru:
        return None

    prefix = {0: "genshin", 1: "hsr", 2: "zzz", 3: "hi3"}[game_type]
    if not banner_id:
        if banner_type.upper() == "CHRONICLED":
            banner_id = f"{prefix}_{version.replace('.', '_')}_chronicled"
        elif banner_type.upper() == "WEAPON":
            banner_id = f"{prefix}_weapon_{version.replace('.', '_')}_{phase}"
        else:
            banner_id = f"{prefix}_{version.replace('.', '_')}_{phase}"
    if not source_id:
        source_id = banner_id

    banner_obj = {
        "id": banner_id,
        "type": banner_type.upper(),
        "game_type": game_type,
        "version": version,
        "phase": phase,
        "start_date": start_date,
        "end_date": end_date,
        "status": "ANNOUNCED",
        "featured_five_stars_ru": five_ru,
        "featured_five_stars_en": five_en,
        "featured_four_stars_ru": four_ru,
        "featured_four_stars_en": four_en,
        "source_url": source_url,
        "source_id": source_id,
        "source_type": source_type,
        "verification_status": verification_status,
        "verified_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if source_priority is not None:
        banner_obj["_source_priority"] = source_priority
    return banner_obj


def parse_date(value: str) -> Optional[str]:
    match = DATE_RE.search(value or "")
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def parse_month_day(month: str, day: str, year: int) -> Optional[str]:
    try:
        return datetime(year, MONTHS[month.upper()], int(day)).strftime("%Y-%m-%d")
    except (KeyError, ValueError):
        return None


def parse_ru_date(value: str) -> Optional[str]:
    match = re.search(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", (value or "").lower())
    if not match:
        return None
    day, month_name, year = match.groups()
    month = RU_MONTHS.get(month_name)
    if not month:
        return None
    try:
        return datetime(int(year), month, int(day)).strftime("%Y-%m-%d")
    except ValueError:
        return None


def parse_genshin_dates(content: str, patch_start: str) -> Tuple[Optional[str], Optional[str]]:
    dates = DATE_RE.findall(content or "")
    if not dates:
        return None, None
    if re.search(r"After the Version\s+\d+\.\d+\s+update", content[:1200], re.IGNORECASE) or len(dates) == 1:
        end_date = parse_date("/".join(dates[-1]))
        if not patch_start or not end_date or end_date <= patch_start:
            return None, None
        return patch_start, end_date
    start_date = parse_date("/".join(dates[0]))
    end_date = parse_date("/".join(dates[1]))
    if not start_date or not end_date or end_date <= start_date:
        return None, None
    return start_date, end_date


def _fetch_genshin_hoyolab_posts(lang: str) -> List[Dict[str, Any]]:
    payload = fetch_json(GENSHIN_HOYOLAB_LIST, lang=lang)
    return payload.get("data", {}).get("list", []) or []


def _add_days(date_str: str, days: int) -> str:
    return (datetime.strptime(date_str, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")


def _extract_genshin_patch_dates(
    title: str,
    content: str,
    fallback_start: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    text = content or ""
    title_lower = title.lower()
    if "special program" in title_lower or "trailer" in title_lower:
        launch_match = re.search(
            r"(?:Version\s+\d+\.\d+[^.\n]{0,80}(?:available|released|launches?|begins?|starts?|update)\s+(?:on|after)?\s*)"
            r"(\d{4}[/-]\d{1,2}[/-]\d{1,2})",
            text,
            re.IGNORECASE,
        )
        if launch_match:
            start_d = parse_date(launch_match.group(1))
            if start_d:
                return {"start_date": start_d, "end_date": _add_days(start_d, 42)}
        month_launch = re.search(
            r"(?:Version\s+\d+\.\d+[^.\n]{0,80}(?:available|released|launches?|begins?|starts?|update)\s+(?:on|after)?\s*)"
            r"([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
            text,
            re.IGNORECASE,
        )
        if month_launch:
            start_d = parse_date(month_launch.group(1))
            if start_d:
                return {"start_date": start_d, "end_date": _add_days(start_d, 42)}
        return None
    dates = [parse_date("/".join(d)) for d in DATE_RE.findall(text)]
    dates = [d for d in dates if d]
    if "update details" in title_lower or "update maintenance" in title_lower:
        if len(dates) >= 2:
            d0 = datetime.strptime(dates[0], "%Y-%m-%d")
            d1 = datetime.strptime(dates[1], "%Y-%m-%d")
            if 20 <= (d1 - d0).days <= 55:
                return {"start_date": dates[0], "end_date": dates[1]}
        if fallback_start:
            end = dates[-1] if dates and dates[-1] > fallback_start else _add_days(fallback_start, 42)
            return {"start_date": fallback_start, "end_date": end}
    launch_match = re.search(
        r"(?:Version\s+\d+\.\d+[^.\n]{0,80}(?:available|released|launches?|begins?|starts?|update)\s+(?:on|after)?\s*)"
        r"(\d{4}[/-]\d{1,2}[/-]\d{1,2})",
        text,
        re.IGNORECASE,
    )
    if launch_match:
        start_d = parse_date(launch_match.group(1))
        if start_d:
            return {"start_date": start_d, "end_date": _add_days(start_d, 42)}
    month_launch = re.search(
        r"(?:Version\s+\d+\.\d+[^.\n]{0,80}(?:available|released|launches?|begins?|starts?|update)\s+(?:on|after)?\s*)"
        r"([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
        text,
        re.IGNORECASE,
    )
    if month_launch:
        start_d = parse_date(month_launch.group(1))
        if start_d:
            return {"start_date": start_d, "end_date": _add_days(start_d, 42)}
    if len(dates) >= 2:
        d0 = datetime.strptime(dates[0], "%Y-%m-%d")
        d1 = datetime.strptime(dates[1], "%Y-%m-%d")
        if 28 <= (d1 - d0).days <= 55:
            return {"start_date": dates[0], "end_date": dates[1]}
    return None


def _extract_genshin_ru_name_from_showcase(ru_title: str) -> Optional[str]:
    match = re.search(r"«[^»]+»\s+([А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9'. -]+)", ru_title or "")
    if match:
        return match.group(1).strip()
    return None


def _extract_genshin_showcase_candidate(
    text: str,
    info_id: str,
    source_url: str,
    post_date: Optional[str],
    patches: Dict[str, Dict[str, str]],
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    ver_date_match = re.search(
        r"after\s+(?:the\s+)?Version\s+(\d+\.\d+)\s+update\s+on\s+([A-Za-z]+)\s+(\d{1,2})(?:,?\s+(\d{4}))?",
        text or "",
        re.IGNORECASE,
    )
    version: Optional[str] = None
    start_date: Optional[str] = None
    if ver_date_match:
        version = ver_date_match.group(1)
        month_name, day_str, explicit_year = ver_date_match.group(2), ver_date_match.group(3), ver_date_match.group(4)
        year = int(explicit_year) if explicit_year else int((post_date or datetime.now(timezone.utc).strftime("%Y-%m-%d"))[:4])
        start_date = parse_month_day(month_name[:3], day_str, year)
        if start_date and not explicit_year and post_date and start_date < post_date:
            start_date = parse_month_day(month_name[:3], day_str, year + 1)
    else:
        v_match = VERSION_RE.search(text or "")
        if v_match:
            version = v_match.group(1)
            if version in patches:
                start_date = patches[version].get("start_date")

    if not version or not start_date:
        return None
    if version not in patches:
        patches[version] = {"start_date": start_date, "end_date": _add_days(start_date, 42)}

    names = GS_CHAR_RE.findall(text or "")
    five_names: List[str] = []
    for entry in names:
        n_val = entry[1].strip()
        cat_item = resolve_item(n_val, catalog_lookup.get(0, {}), expected_type="CHARACTER")
        if _is_four_star_item(cat_item):
            continue
        if n_val and n_val not in five_names:
            five_names.append(n_val)
            break
    if not five_names:
        return None

    return {
        "version": version,
        "phase_hint": 1,
        "start_date": start_date,
        "end_date": _add_days(start_date, 21),
        "five_names": five_names,
        "four_names": [],
        "source_id": info_id,
        "source_url": source_url,
        "is_chronicle": False,
        "is_weapon": False,
        "priority": 0,
    }


def _split_genshin_wish_blocks(content: str) -> List[Tuple[str, str]]:
    pattern = re.compile(
        r"(?:Character Event Wish(?:-2)?|Epitome Invocation|Chronicled Wish)\s*[\"':]",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(content or ""))
    if len(matches) <= 1:
        return [("", content or "")]
    blocks: List[Tuple[str, str]] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        blocks.append((m.group(0), content[start:end]))
    return blocks


def _extract_genshin_candidates_from_post(
    title: str,
    content: str,
    source_id: str,
    source_url: str,
    patches: Dict[str, Dict[str, str]],
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    priority: int,
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if "events overview" in title.lower():
        return results
    version_match = VERSION_RE.search(content) or VERSION_RE.search(title)
    version = version_match.group(1) if version_match else None
    is_weapon_title = "Epitome Invocation" in title
    is_chronicle_title = "Chronicled Wish" in title

    phase_sections = list(
        re.finditer(
            r"(?:^|\n|\s)(?:Phase\s+(I{1,2}|1|2)|(?:First|Second)\s+Half)\b([\s\S]*?)"
            r"(?=(?:\n|\s)(?:Phase\s+(?:I{1,2}|1|2)|(?:First|Second)\s+Half)\b|$)",
            content or "",
            re.IGNORECASE,
        )
    )
    if not is_weapon_title and not is_chronicle_title and "Event Wish" not in title and len(phase_sections) >= 2 and version:
        patch_info = patches.get(version)
        patch_start = patch_info["start_date"] if patch_info else ""
        for sec in phase_sections:
            marker = sec.group(0).strip().upper()
            p_num = 2 if ("II" in marker or "2" in marker or "SECOND" in marker) else 1
            sec_text = sec.group(2)
            s_date, e_date = parse_genshin_dates(sec_text, patch_start if p_num == 1 else "")
            if (not s_date or not e_date) and patch_start:
                s_date = patch_start if p_num == 1 else _add_days(patch_start, 21)
                e_date = _add_days(s_date, 21)
            if not s_date or not e_date:
                continue
            names = GS_CHAR_RE.findall(sec_text)
            five_names: List[str] = []
            four_names: List[str] = []
            if names:
                for idx_n, entry in enumerate(names):
                    n_val = entry[1].strip()
                    cat_item = resolve_item(n_val, catalog_lookup.get(0, {}), expected_type="CHARACTER")
                    if _is_four_star_item(cat_item):
                        if n_val not in four_names and n_val not in five_names:
                            four_names.append(n_val)
                    elif cat_item is not None or idx_n == 0:
                        if n_val not in five_names:
                            five_names.append(n_val)
            else:
                for m in re.finditer(r"5[★-]\s*(?:Star\s+)?(?:Character\s+)?([A-Z][A-Za-z0-9'. -]+?)(?:\s*\(|,|\n|$)", sec_text, re.IGNORECASE):
                    n_val = m.group(1).strip()
                    if n_val and n_val not in five_names:
                        five_names.append(n_val)
            if five_names:
                results.append({
                    "version": version,
                    "phase_hint": p_num,
                    "start_date": s_date,
                    "end_date": e_date,
                    "five_names": five_names,
                    "four_names": four_names,
                    "source_id": source_id,
                    "source_url": source_url,
                    "is_chronicle": False,
                    "is_weapon": False,
                    "priority": priority,
                })
        return results

    wish_blocks = _split_genshin_wish_blocks(content) if (priority == 1 and "Event Wish" in title) else [("", content)]
    for block_header, block_text in wish_blocks:
        is_weapon = is_weapon_title or ("epitome invocation" in block_header.lower())
        is_chronicle = is_chronicle_title or ("chronicled wish" in block_header.lower())
        block_ver_match = VERSION_RE.search(block_text) or version_match
        block_ver = block_ver_match.group(1) if block_ver_match else version
        patch = patches.get(block_ver) if block_ver else None
        patch_start = patch["start_date"] if patch else ""
        start_date, end_date = parse_genshin_dates(block_text, patch_start)
        if not start_date or not end_date:
            continue

        if not block_ver:
            for v, p_info in patches.items():
                p_s = p_info.get("start_date", "")
                p_e = p_info.get("end_date", "")
                if p_s and p_e and p_s <= start_date <= p_e and p_s <= end_date <= p_e:
                    block_ver = v
                    break
        if not block_ver:
            continue

        if is_weapon:
            weapon_block = block_text.split("● During this event wish")[0]
            five_weapons: List[str] = []
            four_weapons: List[str] = []
            for w_name, _w_kind in GS_WEAPON_RE.findall(weapon_block):
                clean_w = w_name.strip()
                if not clean_w:
                    continue
                cat_w = resolve_item(clean_w, catalog_lookup.get(0, {}), expected_type="WEAPON")
                rarity_w = (cat_w or {}).get("rarity", "")
                if "4" in str(rarity_w):
                    if clean_w not in four_weapons:
                        four_weapons.append(clean_w)
                elif "5" in str(rarity_w):
                    if clean_w not in five_weapons:
                        five_weapons.append(clean_w)
                elif len(five_weapons) < 2:
                    if clean_w not in five_weapons:
                        five_weapons.append(clean_w)
            if five_weapons:
                results.append({
                    "version": block_ver,
                    "start_date": start_date,
                    "end_date": end_date,
                    "five_names": five_weapons,
                    "four_names": four_weapons,
                    "source_id": source_id,
                    "source_url": source_url,
                    "is_chronicle": False,
                    "is_weapon": True,
                    "priority": priority,
                })
            continue

        names = GS_CHAR_RE.findall(block_text)
        if not names:
            continue
        five_names = []
        four_names = []
        if is_chronicle:
            for entry in names:
                name = entry[1]
                cat_item = resolve_item(name, catalog_lookup.get(0, {}), expected_type="CHARACTER")
                if not _is_four_star_item(cat_item) and name not in five_names:
                    five_names.append(name)
        else:
            five_names = [names[0][1]]
            for entry in names[1:]:
                name = entry[1]
                cat_item = resolve_item(name, catalog_lookup.get(0, {}), expected_type="CHARACTER")
                if _is_four_star_item(cat_item) and name not in five_names and name not in four_names:
                    four_names.append(name)

        if five_names:
            results.append({
                "version": block_ver,
                "start_date": start_date,
                "end_date": end_date,
                "five_names": five_names,
                "four_names": four_names,
                "source_id": source_id,
                "source_url": source_url,
                "is_chronicle": is_chronicle,
                "is_weapon": False,
                "priority": priority,
            })
    return results


def parse_genshin_data(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    patches: Dict[str, Dict[str, str]] = {}
    existing_phases: Dict[Tuple[str, int], Dict[str, str]] = {}
    if catalog_path and os.path.exists(catalog_path):
        base_dir = os.path.dirname(catalog_path)
        banners_path = os.path.join(base_dir, "banners_schedule.json")
        if os.path.exists(banners_path):
            try:
                with open(banners_path, "r", encoding="utf-8-sig") as bf:
                    bs_data = json.load(bf)
                for g in bs_data.get("games", []):
                    if int(g.get("game_type", 0)) == 0:
                        for p in g.get("patches", []):
                            pv = str(p.get("version", ""))
                            ps = str(p.get("start_date", ""))
                            pe = str(p.get("end_date", ""))
                            if pv and ps and pe:
                                patches[pv] = {"start_date": ps, "end_date": pe}
                        for eb in g.get("banners", []):
                            ev = str(eb.get("version", ""))
                            es = str(eb.get("start_date", ""))
                            ee = str(eb.get("end_date", ""))
                            ep = int(eb.get("phase", 0))
                            if ev and es and ep and (eb.get("type") or "CHARACTER").upper() == "CHARACTER":
                                existing_phases[(ev, ep)] = {"start_date": es, "end_date": ee}
            except Exception:
                pass

    source_errors: List[Exception] = []
    news_posts: List[Tuple[str, str, str, str]] = []
    showcase_candidates: List[Dict[str, Any]] = []
    ru_overrides: Dict[str, str] = {}

    try:
        content_items = fetch_content_list(GENSHIN_APP, GENSHIN_CHANNEL, "en-us", max_pages=2)
        for entry in content_items:
            title = entry.get("sTitle", "") or ""
            title_lower = title.lower()
            if not any(
                kw in title_lower
                for kw in (
                    "event wish",
                    "epitome invocation",
                    "chronicled wish",
                    "update details",
                    "special program",
                    "version preview",
                    "character skill showcase",
                )
            ):
                continue
            info_id = str(entry.get("iInfoId", ""))
            if not info_id:
                continue
            detail = fetch_content_detail(GENSHIN_APP, info_id, "en-us")
            text = strip_html(detail.get("sContent", "") or "")
            if not text:
                continue
            fallback_start = parse_date(str(detail.get("dtStartTime", "") or entry.get("dtStartTime", "")))
            if "character skill showcase" in title_lower:
                sc_cand = _extract_genshin_showcase_candidate(
                    text, info_id, GENSHIN_DETAIL.format(id=info_id), fallback_start, patches, catalog_lookup
                )
                if sc_cand:
                    showcase_candidates.append(sc_cand)
                    try:
                        ru_detail = fetch_content_detail(GENSHIN_APP, info_id, "ru-ru")
                        ru_name = _extract_genshin_ru_name_from_showcase(ru_detail.get("sTitle", "") or "")
                        if ru_name and sc_cand["five_names"]:
                            ru_overrides[normalize_name(sc_cand["five_names"][0])] = ru_name
                    except Exception:
                        pass
                continue
            v_match = VERSION_RE.search(text) or VERSION_RE.search(title)
            if v_match and v_match.group(1) not in patches:
                extracted_patch = _extract_genshin_patch_dates(title, text, fallback_start=fallback_start)
                if extracted_patch:
                    patches[v_match.group(1)] = extracted_patch
            news_posts.append((title, text, info_id, GENSHIN_DETAIL.format(id=info_id)))
    except Exception as err:
        source_errors.append(err)

    try:
        hoyolab_items = _fetch_genshin_hoyolab_posts("en-us")
        for entry in hoyolab_items:
            post = entry.get("post", {}) or {}
            subject = post.get("subject", "") or ""
            subj_lower = subject.lower()
            if not any(
                kw in subj_lower
                for kw in ("event wish", "epitome invocation", "chronicled wish", "update details", "special program", "version preview")
            ):
                continue
            post_id = str(post.get("post_id", ""))
            if not post_id:
                continue
            detail = fetch_json(
                f"{HSR_HOYOLAB_POST}?{urllib.parse.urlencode({'post_id': post_id})}",
                lang="en-us",
            )
            post_obj = detail.get("data", {}).get("post", {}).get("post", {}) or {}
            text = extract_hoyolab_text(post_obj)
            if not text:
                continue
            v_match = VERSION_RE.search(text) or VERSION_RE.search(subject)
            if v_match and v_match.group(1) not in patches:
                extracted_patch = _extract_genshin_patch_dates(subject, text)
                if extracted_patch:
                    patches[v_match.group(1)] = extracted_patch
            news_posts.append((subject, text, post_id, HSR_ARTICLE.format(id=post_id)))
    except Exception as err:
        source_errors.append(err)

    announcements: List[Dict[str, Any]] = []
    metadata: Dict[int, Dict[str, Any]] = {}
    try:
        payload = fetch_json(GENSHIN_ANN_URL, lang="en-us")
        announcements = payload.get("data", {}).get("list", [])
        list_payload = fetch_json(GENSHIN_ANN_LIST_URL, lang="en-us")
        for group in list_payload.get("data", {}).get("list", []):
            for item in group.get("list", []):
                metadata[int(item.get("ann_id", 0))] = item
    except Exception as err:
        source_errors.append(err)

    if len(source_errors) >= 3:
        raise source_errors[-1]

    for item in metadata.values():
        title = item.get("title", "") or ""
        match = re.search(r"Version\s+(\d+\.\d+)\s+Update Details", title, re.IGNORECASE)
        if not match:
            continue
        version = match.group(1)
        start = parse_date(str(item.get("start_time", "")))
        end = parse_date(str(item.get("end_time", "")))
        if start and end:
            patches[version] = {"start_date": start, "end_date": end}

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    candidates: List[Dict[str, Any]] = []
    for sc_cand in showcase_candidates:
        if sc_cand.get("end_date") and sc_cand["end_date"] >= today_str:
            candidates.append(sc_cand)
    for title, text, src_id, src_url in news_posts:
        for cand in _extract_genshin_candidates_from_post(
            title, text, src_id, src_url, patches, catalog_lookup, priority=1
        ):
            if cand.get("end_date") and cand["end_date"] >= today_str:
                candidates.append(cand)

    for item in announcements:
        title = item.get("title", "") or ""
        if "Event Wish" not in title:
            continue
        src_id = str(item.get("ann_id", ""))
        src_url = GENSHIN_DETAIL.format(id=src_id) if src_id else GENSHIN_SITE
        content = strip_html(item.get("content", "") or "")
        candidates.extend(
            _extract_genshin_candidates_from_post(
                title, content, src_id, src_url, patches, catalog_lookup, priority=2
            )
        )

    banners: List[Dict[str, Any]] = []
    regular_candidates = [c for c in candidates if not c.get("is_chronicle") and not c.get("is_weapon")]
    chronicle_candidates = [c for c in candidates if c.get("is_chronicle")]
    weapon_candidates = [c for c in candidates if c.get("is_weapon")]

    weapon_by_slot: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for cand in sorted(weapon_candidates, key=lambda x: (x["priority"], x["version"], x["start_date"])):
        ver = cand["version"]
        w_phase = cand.get("phase_hint") or 1
        if not cand.get("phase_hint"):
            for (ev, ep), ex_info in existing_phases.items():
                if ev == ver and (ex_info["start_date"] == cand["start_date"] or ex_info["end_date"] == cand["end_date"]):
                    w_phase = ep
                    break
            else:
                if (ver, 1) in existing_phases and cand["start_date"] >= _add_days(existing_phases[(ver, 1)]["end_date"], -1):
                    w_phase = 2
        slot = (ver, w_phase)
        existing_c = weapon_by_slot.get(slot)
        if existing_c is None or cand["priority"] >= existing_c["priority"]:
            weapon_by_slot[slot] = cand

    for (ver, w_phase), cand in sorted(weapon_by_slot.items()):
        source_id = cand["source_id"]
        source_url = cand.get("source_url") or (GENSHIN_DETAIL.format(id=source_id) if source_id else GENSHIN_SITE)
        wb = make_banner(
            0, ver, w_phase, cand["start_date"], cand["end_date"],
            cand["five_names"], cand["four_names"],
            source_url, source_id, catalog_lookup,
            catalog_path=catalog_path,
            banner_type="WEAPON",
            source_priority=cand["priority"],
        )
        if wb:
            banners.append(wb)

    chronicle_by_ver: Dict[str, Dict[str, Any]] = {}
    for cand in sorted(chronicle_candidates, key=lambda x: (x["priority"], x["version"], x["start_date"])):
        ver = cand["version"]
        existing_c = chronicle_by_ver.get(ver)
        if existing_c is None or cand["priority"] >= existing_c["priority"]:
            chronicle_by_ver[ver] = cand

    for ver, cand in sorted(chronicle_by_ver.items()):
        source_id = cand["source_id"]
        source_url = cand.get("source_url") or (GENSHIN_DETAIL.format(id=source_id) if source_id else GENSHIN_SITE)
        c_phase = 1
        if (ver, 1) in existing_phases:
            ex_e = existing_phases[(ver, 1)]["end_date"]
            if cand["start_date"] >= _add_days(ex_e, -1):
                c_phase = 2
        b = make_banner(
            0, cand["version"], c_phase, cand["start_date"], cand["end_date"],
            cand["five_names"], cand["four_names"],
            source_url, source_id, catalog_lookup,
            catalog_path=catalog_path,
            banner_type="CHRONICLED",
            banner_id=f"genshin_{cand['version'].replace('.', '_')}_chronicled",
            source_priority=cand["priority"],
        )
        if b:
            banners.append(b)

    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for candidate in sorted(regular_candidates, key=lambda x: (x["priority"], x["version"], x["start_date"])):
        ver = candidate["version"]
        s_date = candidate["start_date"]
        e_date = candidate["end_date"]

        if (ver, 1) in existing_phases:
            ex_s = existing_phases[(ver, 1)]["start_date"]
            ex_e = existing_phases[(ver, 1)]["end_date"]
            if e_date == ex_e or abs((datetime.strptime(s_date, "%Y-%m-%d") - datetime.strptime(ex_s, "%Y-%m-%d")).days) <= 1:
                s_date = ex_s

        matched_key = None
        for (gv, gs), gdata in grouped.items():
            if gv == ver and (gs == s_date or abs((datetime.strptime(s_date, "%Y-%m-%d") - datetime.strptime(gs, "%Y-%m-%d")).days) <= 1):
                matched_key = (gv, gs)
                break

        if matched_key is None:
            key = (ver, s_date)
            grouped[key] = {
                "version": ver,
                "start_date": s_date,
                "end_date": e_date,
                "phase_hint": candidate.get("phase_hint"),
                "five_names": list(candidate["five_names"]),
                "four_names": list(candidate["four_names"]),
                "source_ids": [candidate["source_id"]],
                "source_url": candidate.get("source_url", ""),
                "priority": candidate["priority"],
            }
        else:
            target = grouped[matched_key]
            if candidate["priority"] > target["priority"]:
                target["start_date"] = s_date
                target["end_date"] = e_date
                target["five_names"] = list(candidate["five_names"])
                target["four_names"] = list(candidate["four_names"])
                target["source_ids"] = [candidate["source_id"]]
                target["source_url"] = candidate.get("source_url", "")
                target["priority"] = candidate["priority"]
            else:
                for name in candidate["five_names"]:
                    if name not in target["five_names"]:
                        target["five_names"].append(name)
                for name in candidate["four_names"]:
                    if name not in target["four_names"]:
                        target["four_names"].append(name)
                if candidate["source_id"] not in target["source_ids"]:
                    target["source_ids"].append(candidate["source_id"])

    for (version, _), data in sorted(grouped.items(), key=lambda kv: (kv[1]["version"], kv[1]["start_date"])):
        start_date = data["start_date"]
        matched_phase = data.get("phase_hint")
        if not matched_phase:
            for (ev, ep), ex_info in existing_phases.items():
                if ev == version:
                    if ex_info["start_date"] == start_date or ex_info["end_date"] == data["end_date"]:
                        matched_phase = ep
                        break
        if matched_phase:
            phase = matched_phase
        else:
            prev_phases = [
                ep for (ev, ep), ex_info in existing_phases.items()
                if ev == version and _add_days(ex_info["end_date"], -1) <= start_date
            ]
            phase = (max(prev_phases) + 1) if prev_phases else 1

        existing_phases[(version, phase)] = {"start_date": start_date, "end_date": data["end_date"]}
        source_ids = data["source_ids"]
        source_url = data.get("source_url") or (GENSHIN_DETAIL.format(id=source_ids[0]) if source_ids else GENSHIN_SITE)
        banner = make_banner(
            0, version, phase, start_date, data["end_date"],
            data["five_names"], data["four_names"],
            source_url, ",".join(source_ids), catalog_lookup,
            catalog_path=catalog_path,
            source_priority=data["priority"],
            ru_overrides=ru_overrides,
        )
        if banner:
            banners.append(banner)

    return banners, patches


def fetch_content_list(
    app: str,
    channel: str,
    lang: str,
    max_pages: int = 1,
    page_size: int = 50,
) -> List[Dict[str, Any]]:
    url = CONTENT_API.format(app=app)
    items: List[Dict[str, Any]] = []
    seen_ids = set()
    for page in range(1, max_pages + 1):
        query = urllib.parse.urlencode({
            "iPage": page,
            "iPageSize": page_size,
            "sLangKey": lang,
            "isPreview": 0,
            "iChanId": channel,
        })
        payload = fetch_json(f"{url}?{query}")
        page_items = payload.get("data", {}).get("list", [])
        if not page_items:
            break
        for entry in page_items:
            info_id = str(entry.get("iInfoId", ""))
            if info_id and info_id in seen_ids:
                continue
            if info_id:
                seen_ids.add(info_id)
            items.append(entry)
        if len(page_items) < page_size:
            break
    return items


def fetch_content_detail(app: str, content_id: str, lang: str) -> Dict[str, Any]:
    url = CONTENT_DETAIL_API.format(app=app)
    query = urllib.parse.urlencode({
        "iPage": 1,
        "iPageSize": 10,
        "sLangKey": lang,
        "isPreview": 0,
        "iInfoId": content_id,
    })
    payload = fetch_json(f"{url}?{query}")
    return payload.get("data", {}) or {}


def extract_zzz_four_agents(
    content: str,
    exclude_names: Optional[List[str]] = None,
    game_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[str]:
    excluded = {normalize_name(name) for name in (exclude_names or [])}
    four_agents: List[str] = []
    for block in ZZZ_FOUR_BLOCK_RE.findall(content or ""):
        for match in ZZZ_FOUR_ITEM_RE.findall(block):
            clean = match.strip()
            if not clean or normalize_name(clean) in excluded or clean in four_agents:
                continue
            if game_lookup is not None and resolve_item(clean, game_lookup, expected_type="CHARACTER") is None:
                print(f"[Warning] ZZZ A-Rank Agent '{clean}' not found in catalog; keeping recognized name.")
            four_agents.append(clean)
    return four_agents


def _extract_zzz_patch_title(title: str) -> str:
    match = re.search(r'Version\s+\d+\.\d+\s+[“"]([^"”]+)[”"]', title or "", re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _load_zzz_manual_collab_items(catalog_path: Optional[str]) -> Tuple[Dict[str, set], Dict[str, set]]:
    collab_agents: Dict[str, set] = {}
    collab_weapons: Dict[str, set] = {}
    if not catalog_path or not os.path.exists(catalog_path):
        return collab_agents, collab_weapons
    manual_path = os.path.join(os.path.dirname(catalog_path), "manual_banners.json")
    if not os.path.exists(manual_path):
        return collab_agents, collab_weapons
    try:
        with open(manual_path, "r", encoding="utf-8-sig") as mf:
            m_data = json.load(mf)
        for mb in m_data.get("banners_schedule", []):
            if int(mb.get("game_type", 0)) == 2 and (mb.get("type") or "").upper() == "COLLAB":
                ver = str(mb.get("version") or "").strip()
                if ver:
                    target = collab_agents.setdefault(ver, set())
                    for name in mb.get("featured_five_stars_en") or []:
                        if name:
                            target.add(normalize_name(name))
        for mb in m_data.get("weapon_banners", []):
            b_id = str(mb.get("id") or "")
            if int(mb.get("game_type", 0)) == 2 and (
                (mb.get("type") or "").upper() == "COLLAB" or b_id.endswith("_collab")
            ):
                ver = str(mb.get("version") or "").strip()
                if ver:
                    target = collab_weapons.setdefault(ver, set())
                    for name in mb.get("featured_five_stars_en") or []:
                        if name:
                            target.add(normalize_name(name))
    except Exception:
        pass
    return collab_agents, collab_weapons


def _parse_zzz_channel_windows(
    content: str,
    phase: int,
    collab_agent_names: set,
    collab_weapon_names: set,
) -> Optional[List[Tuple[int, str, str, str]]]:
    pattern = re.compile(
        r'["\u201c][^"\u201d]+["\u201d]\s+Signal\s+Search\s+Details\s+'
        r'([\s\S]*?)'
        r'(?=(?:["\u201c][^"\u201d]+["\u201d]\s+Signal\s+Search\s+Details)|※|Audition\s+Stage\s+Details|$)',
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(content or ""))
    if len(matches) < 2:
        return None
    grouped: Dict[Tuple[str, str], List[str]] = {}
    for m in matches:
        block = m.group(1)
        period = re.search(
            r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}.*?[–-]\s*"
            r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}",
            block,
        )
        if not period:
            continue
        s_dt = parse_date(period.group(1))
        e_dt = parse_date(period.group(2))
        if not s_dt or not e_dt:
            continue
        agent_names = [normalize_name(n) for n in ZZZ_AGENT_RE.findall(block)]
        wengine_names = [normalize_name(n) for n in ZZZ_WENGINE_RE.findall(block)]
        if agent_names and all(n in collab_agent_names for n in agent_names):
            continue
        if wengine_names and all(n in collab_weapon_names for n in wengine_names):
            continue
        grouped.setdefault((s_dt, e_dt), []).append(block)
    if not grouped:
        return []
    return [(phase, s_dt, e_dt, "\n".join(blocks)) for (s_dt, e_dt), blocks in grouped.items()]


def _parse_zzz_phase_windows(content: str, default_start: Optional[str]) -> List[Tuple[int, str, str, str]]:
    phase_sections = list(
        re.finditer(
            r"(?:^|\s)(?:Phase\s*(I{1,2}|1|2))\b([\s\S]*?)(?=(?:\sPhase\s*(?:I{1,2}|1|2)\b)|$)",
            content or "",
            re.IGNORECASE,
        )
    )
    windows: List[Tuple[int, str, str, str]] = []
    if len(phase_sections) >= 2:
        for sec in phase_sections:
            p_raw = sec.group(1).upper()
            p_num = 2 if p_raw in ("II", "2") else 1
            sec_text = sec.group(2)
            period = re.search(
                r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}.*?[–-]\s*"
                r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}",
                sec_text,
            )
            if period:
                s_dt = parse_date(period.group(1))
                e_dt = parse_date(period.group(2))
                if s_dt and e_dt:
                    windows.append((p_num, s_dt, e_dt, sec_text))
                    continue
            after = re.search(
                r"After the Version\s+\d+\.\d+\s+Update\s*[–-]\s*"
                r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}",
                sec_text,
            )
            if after and default_start:
                e_dt = parse_date(after.group(1))
                if e_dt:
                    windows.append((p_num, default_start, e_dt, sec_text))
    return windows


def parse_zzz_data(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    items = fetch_content_list(ZZZ_APP, ZZZ_CHANNEL, "en-us", max_pages=3)
    items.sort(key=lambda entry: str(entry.get("dtStartTime", "")), reverse=True)
    patch_starts: Dict[str, str] = {}
    patch_ends: Dict[str, str] = {}
    patch_titles: Dict[str, str] = {}
    patches: Dict[str, Dict[str, str]] = {}

    if catalog_path and os.path.exists(catalog_path):
        base_dir = os.path.dirname(catalog_path)
        banners_path = os.path.join(base_dir, "banners_schedule.json")
        if os.path.exists(banners_path):
            try:
                with open(banners_path, "r", encoding="utf-8-sig") as bf:
                    bs_data = json.load(bf)
                for g in bs_data.get("games", []):
                    if int(g.get("game_type", 0)) == 2:
                        for p in g.get("patches", []):
                            pv = str(p.get("version", ""))
                            ps = str(p.get("start_date", ""))
                            pe = str(p.get("end_date", ""))
                            pt = str(p.get("title", ""))
                            if pv and ps and pe:
                                patches[pv] = {"start_date": ps, "end_date": pe, "title": pt}
                                patch_starts[pv] = ps
                                patch_ends[pv] = pe
                                if pt:
                                    patch_titles[pv] = pt
            except Exception:
                pass

    for item in items:
        title = item.get("sTitle", "") or ""
        match = re.search(r"Version\s+(\d+\.\d+).*Update Announcement", title, re.IGNORECASE)
        if match:
            ver = match.group(1)
            start = parse_date(str(item.get("dtStartTime", "")))
            if start:
                patch_starts[ver] = start
            extracted_title = _extract_zzz_patch_title(title)
            if extracted_title:
                patch_titles[ver] = extracted_title
                if ver in patches and not patches[ver].get("title"):
                    patches[ver]["title"] = extracted_title
            upd_id = str(item.get("iInfoId", ""))
            if upd_id and (ver not in patch_ends or not patches.get(ver, {}).get("end_date")):
                upd_detail = fetch_content_detail(ZZZ_APP, upd_id, "en-us")
                upd_text = strip_html(upd_detail.get("sContent", "") or "")
                end_match = re.search(
                    r"Version\s+\d+\.\d+\s+will run for\s+\d+\s+days,\s+ending on\s+(\d{4}/\d{1,2}/\d{1,2})",
                    upd_text,
                    re.IGNORECASE,
                )
                if end_match:
                    parsed_end = parse_date(end_match.group(1))
                    if parsed_end:
                        patch_ends[ver] = parsed_end
            continue
        pre_match = re.search(r"Version\s+(\d+\.\d+).*Pre-Download", title, re.IGNORECASE)
        if pre_match:
            ver = pre_match.group(1)
            extracted_title = _extract_zzz_patch_title(title)
            if extracted_title and ver not in patch_titles:
                patch_titles[ver] = extracted_title
            if ver not in patch_starts:
                pre_id = str(item.get("iInfoId", ""))
                if pre_id:
                    pre_detail = fetch_content_detail(ZZZ_APP, pre_id, "en-us")
                    pre_text = strip_html(pre_detail.get("sContent", "") or "")
                    pre_period = re.search(
                        r"Pre-Download\s+Period\]?\s*\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}[^–-]*[–-]\s*(\d{4}/\d{1,2}/\d{1,2})",
                        pre_text,
                        re.IGNORECASE,
                    )
                    if pre_period:
                        launch_date = parse_date(pre_period.group(1))
                        if launch_date:
                            patch_starts[ver] = launch_date

    banners: List[Dict[str, Any]] = []
    collab_agents_by_ver, collab_weapons_by_ver = _load_zzz_manual_collab_items(catalog_path)
    for item in items:
        title = item.get("sTitle", "") or ""
        title_lower = title.lower()
        if not ("channel" in title_lower or "signal search" in title_lower):
            continue
        if any(skip in title_lower for skip in ("probability", "statistical tool", "overview", "update")):
            continue

        match = re.search(r"V(?:ersion)?\s*(\d+\.\d+)", title, re.IGNORECASE)
        version = match.group(1) if match else None
        content_id = str(item.get("iInfoId", ""))
        detail = fetch_content_detail(ZZZ_APP, content_id, "en-us")
        content = strip_html(detail.get("sContent", "") or "")
        if not content:
            continue

        if not version:
            vm = VERSION_RE.search(content)
            version = vm.group(1) if vm else None

        default_start = patch_starts.get(version) if version else None
        if not default_start:
            default_start = parse_date(str(item.get("dtStartTime", "")))

        phase_windows = _parse_zzz_phase_windows(content, default_start)
        if not phase_windows:
            phase = 2 if any(k in (title + " " + content).lower() for k in ("phase ii", "phase 2", "second phase")) else 1
            phase_match = re.search(r"Phase\s*(I{1,2}|1|2)", title, re.IGNORECASE)
            if phase_match:
                phase = 2 if phase_match.group(1).upper() in ("II", "2") else 1

            channel_windows = _parse_zzz_channel_windows(
                content,
                phase,
                collab_agents_by_ver.get(version or "", set()),
                collab_weapons_by_ver.get(version or "", set()),
            )
            if channel_windows is not None:
                phase_windows = channel_windows
            else:
                after_update = re.search(
                    r"After the Version\s+\d+\.\d+\s+Update\s*[–-]\s*"
                    r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}",
                    content,
                )
                if after_update:
                    start_date = default_start
                    end_date = parse_date(after_update.group(1))
                else:
                    period = re.search(
                        r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}.*?[–-]\s*"
                        r"(\d{4}/\d{1,2}/\d{1,2})\s+\d{1,2}:\d{2}",
                        content,
                    )
                    start_date = parse_date(period.group(1)) if period else None
                    end_date = parse_date(period.group(2)) if period else None
                if not start_date or not end_date:
                    continue
                phase_windows = [(phase, start_date, end_date, content)]

        for phase, start_date, end_date, section_content in phase_windows:
            if not version:
                for v, p_info in patches.items():
                    ps = p_info.get("start_date", "")
                    pe = p_info.get("end_date", "")
                    if ps and pe and ps <= start_date <= pe and ps <= end_date <= pe:
                        version = v
                        break
            if not version:
                continue

            ver_collab_agents = collab_agents_by_ver.get(version, set())
            ver_collab_weapons = collab_weapons_by_ver.get(version, set())

            agents = []
            for name in ZZZ_AGENT_RE.findall(section_content):
                if normalize_name(name) in ver_collab_agents:
                    continue
                item_match = resolve_item(name, catalog_lookup.get(2, {}), expected_type="CHARACTER")
                if item_match and item_match.get("type") != "CHARACTER":
                    continue
                if name not in agents:
                    agents.append(name)
            if not agents:
                for _it_name, cat_it in catalog_lookup.get(2, {}).items():
                    if cat_it.get("rarity") == "S" and cat_it.get("type") == "CHARACTER":
                        c_en = cat_it.get("name_en", "")
                        if c_en and c_en in section_content and c_en not in agents:
                            agents.append(c_en)
            if agents:
                four_agents = extract_zzz_four_agents(section_content, agents, catalog_lookup.get(2, {}))
                banner = make_banner(
                    2, version, phase, start_date, end_date,
                    agents, four_agents,
                    ZZZ_SITE.format(id=content_id), content_id, catalog_lookup,
                    catalog_path=catalog_path,
                )
                if banner:
                    if FULL_PATCH_BANNER_RE.search(section_content or ""):
                        banner["_full_patch_duration"] = True
                    banners.append(banner)
                    p_title = patch_titles.get(version, "")
                    existing_patch = patches.get(version)
                    if not existing_patch:
                        patches[version] = {
                            "start_date": start_date,
                            "end_date": patch_ends.get(version) or end_date,
                            "title": p_title,
                        }
                    else:
                        if phase == 1:
                            existing_patch["start_date"] = start_date
                        else:
                            existing_patch["start_date"] = min(existing_patch["start_date"], start_date)
                        existing_patch["end_date"] = max(
                            existing_patch["end_date"],
                            patch_ends.get(version) or end_date,
                        )
                        if p_title and not existing_patch.get("title"):
                            existing_patch["title"] = p_title

            five_wengines: List[str] = []
            for w_name in ZZZ_WENGINE_RE.findall(section_content):
                clean_w = w_name.strip()
                if normalize_name(clean_w) in ver_collab_weapons:
                    continue
                if clean_w and clean_w not in five_wengines:
                    five_wengines.append(clean_w)
            four_wengines: List[str] = []
            for block in ZZZ_FOUR_WENGINE_BLOCK_RE.findall(section_content):
                for m in ZZZ_FOUR_ITEM_RE.findall(block):
                    clean_fw = m.strip()
                    if clean_fw and clean_fw not in five_wengines and clean_fw not in four_wengines:
                        if resolve_item(clean_fw, catalog_lookup.get(2, {}), expected_type="WEAPON") is None:
                            print(f"[Warning] ZZZ A-Rank W-Engine '{clean_fw}' not found in catalog; keeping recognized name.")
                        four_wengines.append(clean_fw)
            if five_wengines:
                w_banner = make_banner(
                    2, version, phase, start_date, end_date,
                    five_wengines, four_wengines,
                    ZZZ_SITE.format(id=content_id), content_id, catalog_lookup,
                    catalog_path=catalog_path,
                    banner_type="WEAPON",
                )
                if w_banner:
                    if FULL_PATCH_BANNER_RE.search(section_content or ""):
                        w_banner["_full_patch_duration"] = True
                    banners.append(w_banner)

    return banners, patches


HI3_WEAPON_PREFIX_RE = re.compile(
    r"^(?:drive\s+core|trick\s+staff|chained\s+blades|rocket\s+hammer|"
    r"rapid-shot\s+crossbow|crossbow|cross|javelin|pistols|blade|katana|"
    r"cannon|greatsword|scythe|lance|fists|bow|chakram|pri-arm|weapon)\s+",
    re.IGNORECASE,
)
HI3_RECOMMENDED_WEAPON_RE = re.compile(
    r"Recommended\s+for\s+[^:]+:\s*([A-Za-z0-9'’:.\- ]+?)(?=\s+and\s+|\s+stigma\b|[.,;])",
    re.IGNORECASE,
)
HI3_FEATURED_WEAPON_RE = re.compile(
    r"(?:UP|featured|recommended)\s+weapons?\s*[:：]?\s*([A-Z][A-Za-z0-9'’:.\- ]+?)"
    r"(?=\s+and\s+|\s+with\s+|\s+(?:have|will|are|is)\b|[.,;])",
    re.IGNORECASE,
)
HI3_DIVINE_KEY_RE = re.compile(
    r'Divine\s+Key\s+[“"«]([^”"»]+)[”"»]',
    re.IGNORECASE,
)
HI3_MAINT_DATE_RE = re.compile(
    r"maintenance\s+from\s+[^.;]{0,60}?\b([A-Z]{3})\s+(\d{1,2})(?:,?\s*(\d{4}))?",
    re.IGNORECASE,
)
HI3_MAINT_TITLE_RE = re.compile(
    r"v\d+\.\d+\s+[“\"«]?([^\"”»!]+?)[”\"»]?\s+(?:after\s+the\s+maintenance|is\s+coming\s+soon)",
    re.IGNORECASE,
)


def _version_tuple(version: str) -> Tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(version).split("."))
    except ValueError:
        return (0,)


def _extract_hi3_patch_title(title: str) -> str:
    match = re.search(
        r"v\d+\.\d+\s+(.+?)\s+Update Announcement",
        title or "",
        re.IGNORECASE,
    )
    if not match:
        return ""
    return match.group(1).strip().strip('"\'“”«»')


def fetch_hi3_hoyolab_posts(lang: str = "en-us") -> List[Dict[str, Any]]:
    payload = fetch_json(HI3_HOYOLAB_INFO_LIST, lang=lang)
    return (payload.get("data", {}) or {}).get("list", []) or []


def fetch_hi3_hoyolab_post(post_id: str, lang: str = "en-us") -> Dict[str, Any]:
    url = f"{HI3_HOYOLAB_POST}?post_id={post_id}"
    payload = fetch_json(url, lang=lang)
    return ((payload.get("data", {}) or {}).get("post", {}) or {}).get("post", {}) or {}


def extract_hi3_weapons_by_rarity(
    content: str,
    hi3_lookup: Dict[str, Dict[str, Any]],
) -> Tuple[List[str], List[str]]:
    match = re.search(r"\bequipment supply\b(?!\s+card\b)", content, re.IGNORECASE)
    if not match:
        return [], []
    idx = match.start()
    start = max(0, idx - 160)
    raw_snippet = content[start:idx + 600]
    offset = idx - start + 30
    tail_split = re.split(r"\s+(?:★|\d+\.\s+[A-Z])", raw_snippet[offset:], maxsplit=1)
    snippet = raw_snippet[:offset] + tail_split[0]

    s_weapons: List[str] = []
    a_weapons: List[str] = []
    seen_norm = set()

    def _add_weapon(name: str):
        clean = HI3_WEAPON_PREFIX_RE.sub("", (name or "").strip()).strip(" .,:;")
        norm_key = normalize_name(clean)
        if len(clean) < 4 or norm_key in seen_norm:
            return
        seen_norm.add(norm_key)
        cat_it = resolve_item(clean, hi3_lookup, expected_type="WEAPON")
        if cat_it is None:
            print(f"[Warning] HI3 weapon '{clean}' not found in catalog; keeping recognized name.")
            s_weapons.append(clean)
            return
        canonical = (cat_it.get("name_en") or clean).strip()
        if str(cat_it.get("rarity") or "").upper() == "A":
            if canonical not in a_weapons:
                a_weapons.append(canonical)
        else:
            if canonical not in s_weapons:
                s_weapons.append(canonical)

    catalog_matches: List[str] = []
    for _k, cat_it in hi3_lookup.items():
        if cat_it.get("type") != "WEAPON":
            continue
        en = (cat_it.get("name_en") or "").strip()
        if len(en) >= 4 and re.search(rf"(?<![A-Za-z0-9]){re.escape(en)}(?![A-Za-z0-9])", snippet, re.IGNORECASE):
            if en not in catalog_matches:
                catalog_matches.append(en)
    for match_name in sorted(catalog_matches, key=len, reverse=True):
        _add_weapon(match_name)

    for pattern in (HI3_RECOMMENDED_WEAPON_RE, HI3_FEATURED_WEAPON_RE, HI3_DIVINE_KEY_RE):
        for raw_match in pattern.findall(snippet):
            _add_weapon(raw_match)

    if not s_weapons and a_weapons:
        s_weapons = [a_weapons[0]]
        a_weapons = a_weapons[1:]

    return s_weapons, a_weapons


def extract_hi3_weapons(content: str, hi3_lookup: Dict[str, Dict[str, Any]]) -> List[str]:
    s_weapons, a_weapons = extract_hi3_weapons_by_rarity(content, hi3_lookup)
    return s_weapons + a_weapons


def parse_hi3_data(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    items = fetch_content_list(HI3_APP, HI3_CHANNEL, "en-us")
    banners: List[Dict[str, Any]] = []
    patches: Dict[str, Dict[str, str]] = {}

    for item in items:
        title = item.get("sTitle", "") or ""
        match = re.search(r"v(\d+\.\d+)\s+.*Update Announcement", title, re.IGNORECASE)
        if not match:
            continue
        version = match.group(1)
        content_id = str(item.get("iInfoId", ""))
        detail = fetch_content_detail(HI3_APP, content_id, "en-us")
        raw_content = detail.get("sContent", "") or ""
        content = strip_html(raw_content)
        if not content:
            continue

        year = datetime.now(timezone.utc).year
        start_time = str(detail.get("dtStartTime", "") or item.get("dtStartTime", ""))
        start_year = parse_date(start_time)
        if start_year:
            year = int(start_year[:4])

        period = re.search(
            r"\(([A-Z]{3})\s+(\d{1,2})(?:,\s*(\d{4}))?\s*~\s*([A-Z]{3})\s+(\d{1,2})(?:,\s*(\d{4}))?\)",
            content,
            re.IGNORECASE,
        )
        if period:
            start_year_val = int(period.group(3)) if period.group(3) else year
            end_year_val = int(period.group(6)) if period.group(6) else start_year_val
            start_date = parse_month_day(period.group(1), period.group(2), start_year_val)
            end_date = parse_month_day(period.group(4), period.group(5), end_year_val)
            if start_date and end_date and not period.group(6) and end_date < start_date:
                end_date = parse_month_day(period.group(4), period.group(5), end_year_val + 1)
        else:
            start_date = None
            end_date = None
        if not start_date or not end_date:
            continue

        patch_title = _extract_hi3_patch_title(title)
        patches[version] = {
            "start_date": start_date,
            "end_date": end_date,
            "title": patch_title,
        }

        suits = []
        for name in re.findall(
            r"New (?:IMG-type )?S-rank Battlesuit\s+([^<]+)",
            raw_content,
            re.IGNORECASE,
        ):
            clean_name = strip_html(name).strip()
            if clean_name and clean_name not in suits:
                suits.append(clean_name)
        if not suits:
            for name in HI3_SUIT_RE.findall(content):
                words = name.split()
                half = len(words) // 2
                if half and words[:half] == words[half:]:
                    name = " ".join(words[:half])
                if name not in suits:
                    suits.append(name)
        if not suits:
            astral_raw = re.findall(
                r"New\s+AstralOp\s*[:：]\s*([^<]+)",
                raw_content,
                re.IGNORECASE,
            )
            if not astral_raw:
                astral_raw = re.findall(
                    r"New\s+AstralOp\s+([A-Z][A-Za-z' -]{1,40}?)(?=\s+(?:is|who|debuts|and|coming)\b|[.,(])",
                    content,
                    re.IGNORECASE,
                )
            for name in astral_raw:
                clean_name = re.sub(r"\s*\(AstralOp\)\s*$", "", strip_html(name).strip(), flags=re.IGNORECASE).strip()
                words = clean_name.split()
                half = len(words) // 2
                if half and words[:half] == words[half:]:
                    clean_name = " ".join(words[:half])
                if clean_name:
                    labeled = f"{clean_name} (AstralOp)"
                    if labeled not in suits:
                        suits.append(labeled)

        if suits:
            banner = make_banner(
                3, version, 1, start_date, end_date,
                suits, [],
                HI3_SITE.format(id=content_id), content_id, catalog_lookup,
                catalog_path=catalog_path,
            )
            if banner:
                banners.append(banner)

        hi3_five_weapons, hi3_four_weapons = extract_hi3_weapons_by_rarity(
            content, catalog_lookup.get(3, {})
        )
        if hi3_five_weapons:
            wb = make_banner(
                3, version, 1, start_date, end_date,
                hi3_five_weapons, hi3_four_weapons,
                HI3_SITE.format(id=content_id), content_id, catalog_lookup,
                catalog_path=catalog_path,
                banner_type="WEAPON",
            )
            if wb:
                banners.append(wb)
        break

    latest_ver = max((_version_tuple(v) for v in patches), default=(0,))
    try:
        for entry in fetch_hi3_hoyolab_posts("en-us"):
            post_meta = entry.get("post") or {}
            subject = post_meta.get("subject") or ""
            maint_match = re.search(
                r"v(\d+\.\d+)\s+Maintenance Announcement",
                subject,
                re.IGNORECASE,
            )
            if not maint_match:
                continue
            version = maint_match.group(1)
            if _version_tuple(version) <= latest_ver or version in patches:
                continue
            post_id = str(post_meta.get("post_id") or "")
            if not post_id:
                continue
            post = fetch_hi3_hoyolab_post(post_id, "en-us")
            text = extract_hoyolab_text(post)
            if not text:
                continue
            created_ts = post.get("created_at") or post_meta.get("created_at")
            post_dt = (
                datetime.fromtimestamp(int(created_ts), tz=timezone.utc)
                if created_ts
                else datetime.now(timezone.utc)
            )
            date_match = HI3_MAINT_DATE_RE.search(text)
            if not date_match:
                continue
            year = int(date_match.group(3)) if date_match.group(3) else post_dt.year
            start_date = parse_month_day(date_match.group(1), date_match.group(2), year)
            if start_date and not date_match.group(3) and start_date < post_dt.strftime("%Y-%m-%d"):
                start_date = parse_month_day(date_match.group(1), date_match.group(2), year + 1)
            if not start_date:
                continue
            title_match = HI3_MAINT_TITLE_RE.search(text)
            patch_title = title_match.group(1).strip().strip('"\'“”«»') if title_match else ""
            patches[version] = {
                "start_date": start_date,
                "end_date": "",
                "title": patch_title,
            }
            break
    except Exception as error:
        print(f"[OfficialParser] HI3 HoYoLAB pre-release lookup failed: {error}")

    return banners, patches


def extract_hsr_date_ranges(content: str) -> List[Tuple[str, str]]:
    ranges: List[Tuple[str, str]] = []
    for raw_start, raw_end in HSR_DATE_RANGE_RE.findall(content or ""):
        start_date = parse_date(raw_start)
        end_date = parse_date(raw_end)
        if start_date and end_date:
            ranges.append((start_date, end_date))
    for raw_start, raw_end in HSR_RU_DATE_RANGE_RE.findall(content or ""):
        start_date = parse_ru_date(raw_start)
        end_date = parse_ru_date(raw_end)
        if start_date and end_date:
            ranges.append((start_date, end_date))
    return ranges


def select_hsr_phase_dates(ranges: List[Tuple[str, str]], phase: int) -> Tuple[Optional[str], Optional[str]]:
    if not ranges:
        return None, None
    if len(ranges) == 1:
        return ranges[0]
    if phase == 2:
        latest_start = max(r[0] for r in ranges)
        return min((r for r in ranges if r[0] == latest_start), key=lambda r: r[1])
    earliest_start = min(r[0] for r in ranges)
    return min((r for r in ranges if r[0] == earliest_start), key=lambda r: r[1])


def _clean_hsr_name(name: str) -> str:
    return re.sub(r"^(?:and|и)\s+", "", (name or "").strip(), flags=re.IGNORECASE).strip()


def parse_hsr_banner_content(
    content: str,
    phase: int,
) -> Tuple[Optional[str], Optional[str], List[str], List[str]]:
    ranges = extract_hsr_date_ranges(content)
    start_date, end_date = select_hsr_phase_dates(ranges, phase)
    if not start_date or not end_date:
        return None, None, [], []

    five_names: List[str] = []
    four_names: List[str] = []

    for match in HSR_FIVE_EN_WARP_RE.findall(content):
        clean_name = _clean_hsr_name(match)
        if clean_name and clean_name not in five_names:
            five_names.append(clean_name)

    if not five_names:
        for block in HSR_FIVE_EN_LIST_RE.findall(content):
            for match in HSR_NAME_EN_RE.findall(block):
                clean_name = _clean_hsr_name(match)
                if clean_name and clean_name not in five_names:
                    five_names.append(clean_name)

    for block in HSR_FOUR_EN_BLOCK_RE.findall(content):
        for match in HSR_NAME_EN_RE.findall(block):
            clean_name = _clean_hsr_name(match)
            if clean_name and clean_name not in five_names and clean_name not in four_names:
                four_names.append(clean_name)
        if four_names:
            break

    if not five_names:
        for match in HSR_FIVE_RU_RE.findall(content):
            clean_name = _clean_hsr_name(match)
            if clean_name and clean_name not in five_names:
                five_names.append(clean_name)
        for block in HSR_FIVE_RU_LIST_RE.findall(content):
            for match in HSR_NAME_RU_RE.findall(block):
                clean_name = _clean_hsr_name(match)
                if clean_name and clean_name not in five_names:
                    five_names.append(clean_name)

    if not four_names:
        block = HSR_FOUR_RU_BLOCK_RE.search(content)
        if block:
            for match in HSR_NAME_RU_RE.findall(block.group(1)):
                clean_name = _clean_hsr_name(match)
                if clean_name and clean_name not in five_names and clean_name not in four_names:
                    four_names.append(clean_name)

    return start_date, end_date, five_names, four_names


def _fetch_hsr_hoyolab_posts(lang: str) -> List[Dict[str, Any]]:
    news = fetch_json(HSR_HOYOLAB_LIST, lang=lang)
    return news.get("data", {}).get("list", [])


def _parse_hsr_ingame_announcements(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    banners: List[Dict[str, Any]] = []
    patches: Dict[str, Dict[str, str]] = {}
    try:
        payload = fetch_json(HSR_ANN_CONTENT_URL, lang="en")
        ann_list = payload.get("data", {}).get("list", [])
        for item in ann_list:
            title = item.get("title", "") or ""
            content = strip_html(item.get("content", "") or "")
            if not ("Event Warp" in title or "Warp" in title or "Character Event" in title):
                continue
            ver_match = VERSION_RE.search(title) or VERSION_RE.search(content)
            if not ver_match:
                continue
            version = ver_match.group(1)
            phase = 2 if re.search(r"Phase\s*(?:II|2)\b|вторая\s+фаза", title, re.IGNORECASE) else 1
            ann_id = str(item.get("ann_id", ""))
            start_date, end_date, five_names, four_names = parse_hsr_banner_content(content, phase)
            if start_date and end_date and five_names:
                banner = make_banner(
                    1, version, phase, start_date, end_date,
                    five_names, four_names,
                    HSR_SITE.format(id=ann_id), ann_id, catalog_lookup,
                    catalog_path=catalog_path,
                )
                if banner:
                    if FULL_PATCH_BANNER_RE.search(content or ""):
                        banner["_full_patch_duration"] = True
                    banners.append(banner)
    except Exception as error:
        print(f"[OfficialParser] HSR in-game announcement fetch failed: {error}")
    return banners, patches


def parse_hsr_data(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    banners: List[Dict[str, Any]] = []
    patches: Dict[str, Dict[str, str]] = {}

    items = fetch_content_list(HSR_APP, HSR_CHANNEL, "en-us")
    for item in items:
        title = item.get("sTitle", "") or ""
        match = re.search(r"Version\s+(\d+\.\d+).*Update Details", title, re.IGNORECASE)
        if not match:
            continue
        version = match.group(1)
        content_id = str(item.get("iInfoId", ""))
        detail = fetch_content_detail(HSR_APP, content_id, "en-us")
        content = strip_html(detail.get("sContent", "") or "")
        if not content:
            continue
        start_date = parse_date(str(detail.get("dtStartTime", "") or item.get("dtStartTime", "")))
        end_match = re.search(
            r"Version\s+\d+\.\d+\s+will run from after the Version\s+\d+\.\d+\s+update until\s+"
            r"(\d{4}/\d{1,2}/\d{1,2})",
            content,
        )
        end_date = parse_date(end_match.group(1)) if end_match else None
        if start_date and end_date:
            patches[version] = {"start_date": start_date, "end_date": end_date}
            break

    ingame_banners, ingame_patches = _parse_hsr_ingame_announcements(catalog_lookup, catalog_path)
    banners.extend(ingame_banners)
    patches.update(ingame_patches)

    posts_by_id: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for lang in ("en-us", "ru-ru"):
        try:
            for entry in _fetch_hsr_hoyolab_posts(lang):
                post = entry.get("post", {}) or {}
                post_id = str(post.get("post_id", ""))
                if post_id and post_id not in posts_by_id:
                    posts_by_id[post_id] = (lang, post)
        except Exception as error:
            print(f"[OfficialParser] HSR HoYoLAB list ({lang}) failed: {error}")

    if not posts_by_id:
        return banners, patches

    today = datetime.now(timezone.utc).date()
    seen_phases = {(b.get("version"), b.get("phase")) for b in banners}

    for post_id, (lang, post) in posts_by_id.items():
        subject = post.get("subject", "") or ""
        match = re.search(
            r"(?:Version\s+(\d+\.\d+)\s+Event Warp:\s+Phase\s+(II|I|2|1)\b|"
            r"Прыжок события версии\s+(\d+\.\d+):\s*(первая|вторая|1-я|2-я|1|2)\s+фаза|"
            r"фаза\s*(II|I|2|1)\s*прыжка события версии\s*(\d+\.\d+))",
            subject,
            re.IGNORECASE,
        )
        if not match:
            continue
        version = match.group(1) or match.group(3) or match.group(6)
        phase_text = match.group(2) or match.group(4) or match.group(5) or "I"
        phase = 2 if phase_text.upper() in ("II", "ВТОРАЯ", "2", "2-Я") else 1

        if (version, phase) in seen_phases:
            continue

        banner = None
        for attempt_lang in (lang, "ru-ru" if lang == "en-us" else "en-us"):
            try:
                detail = fetch_json(
                    f"{HSR_HOYOLAB_POST}?{urllib.parse.urlencode({'post_id': post_id})}",
                    lang=attempt_lang,
                )
                post_obj = detail.get("data", {}).get("post", {}).get("post", {}) or {}
                content = extract_hoyolab_text(post_obj)
            except Exception as error:
                print(f"[OfficialParser] HSR post {post_id} ({attempt_lang}) failed: {error}")
                continue
            if not content:
                continue

            start_date, end_date, five_names, four_names = parse_hsr_banner_content(content, phase)
            if not start_date or not end_date:
                continue
            if datetime.strptime(end_date, "%Y-%m-%d").date() < today - timedelta(days=45):
                break

            banner = make_banner(
                1, version, phase, start_date, end_date,
                five_names, four_names,
                HSR_ARTICLE.format(id=post_id), post_id, catalog_lookup,
                catalog_path=catalog_path,
            )
            if banner:
                seen_phases.add((version, phase))
                five_lcs: List[str] = []
                four_lcs: List[str] = []
                for raw_lc in HSR_LC_RE.findall(content):
                    clean_lc = re.sub(r"\s*\([^)]+\)[,.]?$", "", raw_lc).strip().strip(".,")
                    if not clean_lc:
                        continue
                    cat_lc = resolve_item(clean_lc, catalog_lookup.get(1, {}))
                    rarity_lc = (cat_lc or {}).get("rarity", "")
                    if "4" in str(rarity_lc):
                        if clean_lc not in four_lcs:
                            four_lcs.append(clean_lc)
                    elif "5" in str(rarity_lc):
                        if clean_lc not in five_lcs:
                            five_lcs.append(clean_lc)
                    else:
                        idx = content.find(raw_lc)
                        ctx = content[max(0, idx - 120):idx].lower() if idx != -1 else ""
                        if "4-star" in ctx:
                            if clean_lc not in four_lcs:
                                four_lcs.append(clean_lc)
                        elif clean_lc not in five_lcs:
                            five_lcs.append(clean_lc)
                if five_lcs:
                    wb = make_banner(
                        1, version, phase, start_date, end_date,
                        five_lcs, four_lcs,
                        HSR_ARTICLE.format(id=post_id), post_id, catalog_lookup,
                        catalog_path=catalog_path,
                        banner_type="WEAPON",
                    )
                    if wb:
                        banners.append(wb)
                break

        if banner:
            banners.append(banner)

    return banners, patches


def parse_all_official_data(catalog_path: str) -> Dict[str, Any]:
    catalog_lookup = load_catalog_lookup(catalog_path)
    banners: List[Dict[str, Any]] = []
    patches: Dict[int, Dict[str, Dict[str, str]]] = {0: {}, 1: {}, 2: {}, 3: {}}
    errors: Dict[int, str] = {}

    parsers = [(0, parse_genshin_data), (2, parse_zzz_data), (3, parse_hi3_data), (1, parse_hsr_data)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        future_to_game = {
            executor.submit(parser, catalog_lookup, catalog_path): game_type
            for game_type, parser in parsers
        }
        for future in as_completed(future_to_game):
            game_type = future_to_game[future]
            try:
                game_banners, game_patches = future.result()
                banners.extend(game_banners)
                patches[game_type].update(game_patches)
            except Exception as error:
                errors[game_type] = str(error)
                print(f"[OfficialParser] {GAME_NAMES[game_type]} failed: {error}")

    character_banners = [b for b in banners if (b.get("type") or "").upper() != "WEAPON"]
    weapon_banners = [b for b in banners if (b.get("type") or "").upper() == "WEAPON"]
    return {
        "banners": character_banners,
        "weapon_banners": weapon_banners,
        "patches": patches,
        "errors": errors,
    }


def parse_all_official_banners(catalog_path: str) -> List[Dict[str, Any]]:
    return parse_all_official_data(catalog_path)["banners"]


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    catalog_file = os.path.join(base_dir, "game_catalog.json")
    result = parse_all_official_data(catalog_file)
    print(json.dumps(result, ensure_ascii=False, indent=2))
