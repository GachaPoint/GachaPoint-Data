#!/usr/bin/env python3
import html as html_lib
import json
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CATALOG_PATH = os.path.join(ROOT_DIR, "game_catalog.json")
BANNERS_PATH = os.path.join(ROOT_DIR, "banners_schedule.json")
WEAPON_BANNERS_PATH = os.path.join(ROOT_DIR, "weapon_banners.json")

from scripts.parsers.official_banners_parser import (
    HI3_APP,
    HI3_CHANNEL,
    HI3_SITE,
    extract_hi3_weapons,
    fetch_content_detail,
    fetch_content_list,
    load_catalog_lookup,
    make_banner,
    parse_date,
    parse_month_day,
    strip_html,
)
from scripts.sync.sync_promocodes import import_scraped_banners, moderate_banners


def fetch_fandom(host, page, prop="wikitext"):
    q = urllib.parse.urlencode({"action": "parse", "page": page, "prop": prop, "format": "json"})
    req = urllib.request.Request(
        f"https://{host}/api.php?{q}",
        headers={"User-Agent": "Mozilla/5.0 GachaPointDataHub/2.0"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    return (d.get("parse") or {}).get(prop, {}).get("*", "")


def extract_subpage_titles(host, list_page, prefix):
    html = fetch_fandom(host, list_page, "text")
    links = re.findall(rf'href="/wiki/({re.escape(prefix)}/[^"#?]+)"', html)
    seen = []
    for lnk in links:
        title = urllib.parse.unquote(lnk).replace("_", " ")
        if title not in seen:
            seen.append(title)
    return seen


def load_char_phases():
    phases = {0: [], 1: [], 2: [], 3: []}
    if not os.path.exists(BANNERS_PATH):
        return phases
    with open(BANNERS_PATH, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    for g in data.get("games", []):
        gt = int(g.get("game_type", 0))
        for b in g.get("banners", []):
            phases.setdefault(gt, []).append({
                "version": str(b.get("version", "")),
                "phase": int(b.get("phase", 1)),
                "start_date": str(b.get("start_date", "")),
                "end_date": str(b.get("end_date", "")),
            })
    return phases


def match_version_phase(gt, start_date, end_date, fallback_version, char_phases):
    best = None
    best_diff = 9999
    try:
        s_dt = datetime.strptime(start_date, "%Y-%m-%d").date()
        e_dt = datetime.strptime(end_date, "%Y-%m-%d").date()
    except Exception:
        return fallback_version or "1.0", 1

    for cp in char_phases.get(gt, []):
        try:
            cs = datetime.strptime(cp["start_date"], "%Y-%m-%d").date()
            ce = datetime.strptime(cp["end_date"], "%Y-%m-%d").date()
            diff = abs((s_dt - cs).days) + abs((e_dt - ce).days)
            if diff < best_diff and (abs((s_dt - cs).days) <= 3 or (s_dt >= cs and s_dt <= ce)):
                best_diff = diff
                best = cp
        except Exception:
            continue

    if best and best_diff <= 14:
        return best["version"], best["phase"]
    if fallback_version:
        same_v = [cp for cp in char_phases.get(gt, []) if cp["version"] == fallback_version]
        for cp in same_v:
            if cp["start_date"] <= start_date <= cp["end_date"]:
                return fallback_version, cp["phase"]
        return fallback_version, 1
    return "1.0", 1


def parse_pool_field(wt, field_name):
    m = re.search(rf"\|\s*{re.escape(field_name)}\s*=\s*([^\n|}}]+)", wt)
    if not m:
        return []
    raw = m.group(1).strip()
    parts = [re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", p).strip() for p in raw.split(";")]
    return [p for p in parts if p]


def parse_genshin_subpage(title, catalog_lookup, char_phases):
    wt = fetch_fandom("genshin-impact.fandom.com", title, "wikitext")
    if not wt:
        return None
    m_s = re.search(r"\|\s*time_start\s*=\s*(\d{4}-\d{2}-\d{2})", wt)
    m_e = re.search(r"\|\s*time_end\s*=\s*(\d{4}-\d{2}-\d{2})", wt)
    if not m_s or not m_e:
        return None
    start_date, end_date = m_s.group(1), m_e.group(1)
    m_v = re.search(r"\[\[Version\s+(\d+\.\d+)", wt, re.IGNORECASE)
    ver_hint = m_v.group(1) if m_v else None
    version, phase = match_version_phase(0, start_date, end_date, ver_hint, char_phases)
    five = parse_pool_field(wt, "weapon_5_F")
    four = parse_pool_field(wt, "weapon_4_F")
    if not five:
        return None
    url = f"https://genshin-impact.fandom.com/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
    return make_banner(
        0, version, phase, start_date, end_date, five, four,
        url, title, catalog_lookup, catalog_path=CATALOG_PATH,
        source_type="community", verification_status="legacy", banner_type="WEAPON",
    )


def parse_hsr_subpage(title, catalog_lookup, char_phases):
    wt = fetch_fandom("honkai-star-rail.fandom.com", title, "wikitext")
    if not wt:
        return None
    m_s = re.search(r"\|\s*time_start\s*=\s*(\d{4}-\d{2}-\d{2})", wt)
    m_e = re.search(r"\|\s*time_end\s*=\s*(\d{4}-\d{2}-\d{2})", wt)
    if not m_s or not m_e:
        return None
    start_date, end_date = m_s.group(1), m_e.group(1)
    m_v = re.search(r"\[\[Version\s+(\d+\.\d+)", wt, re.IGNORECASE)
    ver_hint = m_v.group(1) if m_v else None
    version, phase = match_version_phase(1, start_date, end_date, ver_hint, char_phases)
    five = parse_pool_field(wt, "lightcone_5_F")
    four = parse_pool_field(wt, "lightcone_4_F")
    if not five:
        return None
    url = f"https://honkai-star-rail.fandom.com/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
    return make_banner(
        1, version, phase, start_date, end_date, five, four,
        url, title, catalog_lookup, catalog_path=CATALOG_PATH,
        source_type="community", verification_status="legacy", banner_type="WEAPON",
    )


def parse_zzz_history(catalog_lookup, char_phases):
    html = fetch_fandom("zenless-zone-zero.fandom.com", "W-Engine_Channel/History", "text")
    rows = re.findall(r"<tr[^>]*>.*?</tr>", html, re.S)
    results = []
    for row in rows:
        m_dates = re.search(r'data-sort-value="(\d{4}-\d{2}-\d{2})[^"]*?(\d{4}-\d{2}-\d{2})', row)
        if not m_dates:
            continue
        end_date, start_date = m_dates.group(1), m_dates.group(2)
        m_ver = re.search(r'title="Version/(\d+\.\d+)"', row)
        ver_hint = m_ver.group(1) if m_ver else None
        version, phase = match_version_phase(2, start_date, end_date, ver_hint, char_phases)

        five = []
        four = []
        for card in re.findall(r'<div class="card-container card-rank-(S|A)[^"]*".*?</div>\s*</div>\s*</div>', row, re.S):
            pass
        for rank, block in re.findall(r'card-rank-(S|A)([^<]*(?:<(?!/tr>)[^<]*)*?)(?=card-rank-|</td>)', row, re.S):
            m_title = re.search(r'<div class="card-link"><a[^>]*title="([^"]+)"', block)
            if not m_title:
                continue
            name = html_lib.unescape(urllib.parse.unquote(m_title.group(1))).strip()
            if rank == "S" and name not in five:
                five.append(name)
            elif rank == "A" and name not in four:
                four.append(name)

        if not five:
            continue
        b = make_banner(
            2, version, phase, start_date, end_date, five, four,
            "https://zenless-zone-zero.fandom.com/wiki/W-Engine_Channel/History",
            f"zzz_fandom_{start_date}", catalog_lookup, catalog_path=CATALOG_PATH,
            source_type="community", verification_status="legacy", banner_type="WEAPON",
        )
        if b:
            results.append(b)
    return results


def parse_hi3_history(catalog_lookup):
    items = fetch_content_list(HI3_APP, HI3_CHANNEL, "en-us")
    results = []
    for item in items:
        title = item.get("sTitle", "") or ""
        m = re.search(r"v(\d+\.\d+)\s+.*Update Announcement", title, re.IGNORECASE)
        if not m:
            continue
        version = m.group(1)
        content_id = str(item.get("iInfoId", ""))
        detail = fetch_content_detail(HI3_APP, content_id, "en-us")
        content = strip_html(detail.get("sContent", "") or "")
        if not content:
            continue
        year = datetime.now(timezone.utc).year
        start_year = parse_date(str(detail.get("dtStartTime", "") or item.get("dtStartTime", "")))
        if start_year:
            year = int(start_year[:4])
        period = re.search(r"\(([A-Z]{3})\s+(\d{1,2})\s*~\s*([A-Z]{3})\s+(\d{1,2})\)", content)
        start_date = parse_month_day(period.group(1), period.group(2), year) if period else None
        end_date = parse_month_day(period.group(3), period.group(4), year) if period else None
        if start_date and end_date and end_date < start_date:
            end_date = parse_month_day(period.group(3), period.group(4), year + 1)
        if not start_date or not end_date:
            continue
        weapons = extract_hi3_weapons(content, catalog_lookup.get(3, {}))
        if not weapons:
            continue
        wb = make_banner(
            3, version, 1, start_date, end_date,
            weapons, [],
            HI3_SITE.format(id=content_id), content_id, catalog_lookup,
            catalog_path=CATALOG_PATH,
            source_type="official", verification_status="verified", banner_type="WEAPON",
        )
        if wb:
            results.append(wb)
    return results


def main():
    catalog_lookup = load_catalog_lookup(CATALOG_PATH)
    char_phases = load_char_phases()

    gs_titles = extract_subpage_titles("genshin-impact.fandom.com", "Epitome_Invocation", "Epitome_Invocation")
    hsr_titles = (
        extract_subpage_titles("honkai-star-rail.fandom.com", "Brilliant_Fixation", "Brilliant_Fixation")
        + extract_subpage_titles("honkai-star-rail.fandom.com", "Bygone_Reminiscence", "Bygone_Reminiscence")
    )
    print(f"Found Fandom subpages: Genshin={len(gs_titles)}, HSR={len(hsr_titles)}")

    scraped = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futures = [ex.submit(parse_genshin_subpage, t, catalog_lookup, char_phases) for t in gs_titles]
        futures.extend(ex.submit(parse_hsr_subpage, t, catalog_lookup, char_phases) for t in hsr_titles)
        for fut in as_completed(futures):
            try:
                b = fut.result()
                if b:
                    scraped.append(b)
            except Exception as e:
                print(f"[Warn] Subpage failed: {e}")

    zzz_banners = parse_zzz_history(catalog_lookup, char_phases)
    hi3_banners = parse_hi3_history(catalog_lookup)
    print(f"Parsed historical weapon banners: Genshin+HSR={len(scraped)}, ZZZ={len(zzz_banners)}, HI3={len(hi3_banners)}")
    scraped.extend(zzz_banners)
    scraped.extend(hi3_banners)

    with open(WEAPON_BANNERS_PATH, "r", encoding="utf-8-sig") as f:
        wb_data = json.load(f)

    # Preserve existing official banners over community backfill
    existing_official = {}
    for g in wb_data.get("games", []):
        gt = int(g.get("game_type", 0))
        for b in g.get("banners", []):
            if b.get("source_type") == "official" and b.get("verification_status") == "verified":
                existing_official[(gt, str(b.get("version")), int(b.get("phase", 1)))] = dict(b)

    filtered_scraped = [
        b for b in scraped
        if (int(b.get("game_type", 0)), str(b.get("version")), int(b.get("phase", 1))) not in existing_official
    ]

    import_scraped_banners(wb_data, filtered_scraped)
    wb_data = moderate_banners(wb_data)

    for g in wb_data.get("games", []):
        g["banners"].sort(key=lambda x: (x.get("start_date", ""), int(x.get("phase", 1))))

    with open(WEAPON_BANNERS_PATH, "w", encoding="utf-8") as f:
        json.dump(wb_data, f, ensure_ascii=False, indent=2)
        f.write("\n")

    for g in wb_data.get("games", []):
        print(f"Game {g['game_type']}: {len(g['banners'])} total weapon banners")


if __name__ == "__main__":
    main()
