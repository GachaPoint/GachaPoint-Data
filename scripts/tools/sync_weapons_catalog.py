import json
import os
import re
import urllib.parse
import urllib.request

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CATALOG_PATH = os.path.join(ROOT_DIR, "game_catalog.json")


def fetch_json(url, headers=None, data=None):
    h = {"User-Agent": "Mozilla/5.0 GachaPointDataHub/2.0"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_hoyowiki_weapons(app, menu_id, game_type):
    def fetch_lang(lang):
        items = {}
        page = 1
        while True:
            payload = json.dumps({"menu_id": menu_id, "page_num": page, "page_size": 50}).encode("utf-8")
            res = fetch_json(
                "https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/get_entry_page_list",
                headers={
                    "Content-Type": "application/json",
                    "x-rpc-language": lang,
                    "x-rpc-wiki_app": app,
                    "Referer": "https://wiki.hoyolab.com/",
                    "Origin": "https://wiki.hoyolab.com",
                },
                data=payload,
            )
            lst = (res.get("data") or {}).get("list") or []
            if not lst:
                break
            for it in lst:
                pid = str(it.get("entry_page_id", ""))
                if pid:
                    items[pid] = it
            total = int((res.get("data") or {}).get("total") or 0)
            if page * 50 >= total:
                break
            page += 1
        return items

    en_map = fetch_lang("en-us")
    ru_map = fetch_lang("ru-ru")
    results = []
    for pid, en_it in en_map.items():
        fv = en_it.get("filter_values") or {}
        rarity = None
        for k, v in fv.items():
            if "rarity" in k.lower():
                for val in (v.get("values") or []):
                    s = str(val).strip()
                    if game_type in (0, 1):
                        if "5" in s:
                            rarity = "5★"
                        elif "4" in s:
                            rarity = "4★"
                    elif game_type == 2:
                        if s.upper() == "S":
                            rarity = "S"
                        elif s.upper() == "A":
                            rarity = "A"
        if not rarity:
            continue
        en_name = (en_it.get("name") or "").strip()
        ru_name = ((ru_map.get(pid) or {}).get("name") or en_name).strip()
        if en_name:
            results.append({"name_en": en_name, "name_ru": ru_name, "rarity": rarity})
    return results


def fetch_fandom_langlinks(host, category):
    mapping = {}
    gcmcontinue = None
    while True:
        params = {
            "action": "query",
            "generator": "categorymembers",
            "gcmtitle": category,
            "gcmnamespace": "0",
            "gcmlimit": "50",
            "prop": "langlinks",
            "lllang": "ru",
            "lllimit": "max",
            "format": "json",
        }
        if gcmcontinue:
            params["gcmcontinue"] = gcmcontinue
        res = fetch_json(f"https://{host}/api.php?{urllib.parse.urlencode(params)}")
        pages = (res.get("query") or {}).get("pages") or {}
        for p in pages.values():
            title = (p.get("title") or "").strip()
            ll = p.get("langlinks") or []
            if title and ll:
                ru_title = (ll[0].get("*") or "").strip()
                if ru_title:
                    mapping[title.lower()] = ru_title
        cont = (res.get("continue") or {}).get("gcmcontinue")
        if not cont:
            break
        gcmcontinue = cont
    return mapping


def norm(s):
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[«»\"'’()`.,:;!?★•·\-–—]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def sync_catalog():
    with open(CATALOG_PATH, "r", encoding="utf-8-sig") as f:
        catalog = json.load(f)

    zzz_fandom_ru = fetch_fandom_langlinks("zenless-zone-zero.fandom.com", "Category:W-Engines")
    hi3_fandom_ru = fetch_fandom_langlinks("honkaiimpact3.fandom.com", "Category:Weapons")

    sources = {
        0: fetch_hoyowiki_weapons("genshin", 4, 0),
        1: fetch_hoyowiki_weapons("hsr", 107, 1),
        2: fetch_hoyowiki_weapons("zzz", 11, 2),
    }

    added_count = 0
    updated_ru_count = 0

    for g in catalog.get("games", []):
        gt = int(g.get("game_type", 0))
        items = g.setdefault("items", [])

        if gt in sources:
            by_norm_en = {norm(it.get("name_en", "")): it for it in items}
            used_ru = {it.get("name_ru", "").strip().lower() for it in items if it.get("name_ru")}

            for src in sources[gt]:
                en_name = src["name_en"]
                ru_name = src["name_ru"]
                if gt == 2 and ru_name == en_name:
                    ru_name = zzz_fandom_ru.get(en_name.lower(), ru_name)

                existing = by_norm_en.get(norm(en_name))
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

                if ru_name.lower() in used_ru:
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
                by_norm_en[norm(en_name)] = new_item
                used_ru.add(ru_name.lower())
                added_count += 1

        if gt == 3:
            used_ru = {it.get("name_ru", "").strip().lower() for it in items if it.get("name_ru")}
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

    with open(CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"Weapons catalog sync complete: added={added_count}, updated_ru={updated_ru_count}")


if __name__ == "__main__":
    sync_catalog()
