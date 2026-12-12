#!/usr/bin/env python3
import json
import os
import re
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from scripts.parsers.fandom_parser import fix_mojibake, parse_rewards_from_text
from scripts.parsers.official_banners_parser import (
    make_banner,
    resolve_item,
)

BASE_URL = "https://api.ennead.cc/mihoyo"
SLUGS = {0: "genshin", 1: "starrail", 2: "zenless", 3: "honkai"}
VALID_VERSION_RE = re.compile(r"^\d+\.\d+$")
LAST_CODE_ERRORS: Dict[int, str] = {}
LAST_BANNER_ERRORS: Dict[int, str] = {}
JUNK_REWARD_STRINGS = {
    "free items",
    "in-game rewards",
    "in game rewards",
    "rewards",
    "various rewards",
    "items",
}


def fetch_json_safe(url: str, timeout: int = 10) -> Optional[dict]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GachaPointDataHub/2.0",
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            if attempt == 1:
                return None
    return None


def normalize_ennead_rewards(raw_rewards: Any, game_type: int) -> Tuple[str, str, List[str], bool]:
    parts = raw_rewards if isinstance(raw_rewards, list) else [raw_rewards]
    cleaned = []
    for part in parts:
        text = fix_mojibake(str(part or "")).strip()
        if text:
            cleaned.append(text)

    non_junk = [part for part in cleaned if part.lower() not in JUNK_REWARD_STRINGS]
    if not non_junk:
        return "Внутриигровые награды", "In-game rewards", [], True

    combined_text = "; ".join(non_junk)
    desc_ru, desc_en, reward_types = parse_rewards_from_text(combined_text, game_type)
    if not desc_ru:
        desc_ru = combined_text
    if not desc_en:
        desc_en = combined_text
    return desc_ru, desc_en, reward_types, False


def parse_ennead_codes() -> List[Dict[str, Any]]:
    LAST_CODE_ERRORS.clear()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = []

    for game_type, slug in SLUGS.items():
        url = f"{BASE_URL}/{slug}/codes"
        data = fetch_json_safe(url, timeout=10)
        if not data or not isinstance(data, dict):
            LAST_CODE_ERRORS[game_type] = f"Failed to fetch {url}"
            continue

        active_codes = data.get("active", [])
        if not isinstance(active_codes, list):
            continue

        for item in active_codes:
            code = (item.get("code") or "").strip().upper()
            if not code or len(code) < 3 or code in ("YUANSHEN",):
                continue

            raw_rewards = item.get("rewards") or []
            desc_ru, desc_en, reward_types, is_placeholder = normalize_ennead_rewards(raw_rewards, game_type)
            is_stream = "stream" in code.lower() or "stream" in desc_en.lower()
            has_verified_rewards = (
                not is_placeholder
                and (any(ch.isdigit() for ch in desc_ru) or any(ch.isdigit() for ch in desc_en))
            )

            results.append({
                "id": f"ennead_{game_type}_{code.lower()}",
                "game_type": game_type,
                "code": code,
                "rewards_description_ru": desc_ru,
                "rewards_description_en": desc_en,
                "reward_types": reward_types,
                "status": "STREAM" if is_stream else "ACTIVE",
                "expires_at": None,
                "expiry_confidence": "unknown",
                "created_at": now_iso,
                "source_url": url,
                "source_type": "trusted_api",
                "verification_status": "verified" if has_verified_rewards else "unverified",
                "verified_at": now_iso if has_verified_rewards else None,
                "is_stream": is_stream,
                "is_active": True,
            })

    return results


def _timestamp_to_date(ts: Any) -> Optional[str]:
    if not ts:
        return None
    try:
        val = int(ts)
        return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None


def parse_ennead_banners(
    catalog_lookup: Dict[int, Dict[str, Dict[str, Any]]],
    catalog_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    LAST_BANNER_ERRORS.clear()
    banners = []

    existing_phases: Dict[Tuple[int, str, int, str], Tuple[str, str]] = {}
    existing_collabs: Dict[Tuple[int, str], List[Tuple[str, set, int]]] = {}
    if catalog_path and os.path.exists(catalog_path):
        base_dir = os.path.dirname(catalog_path)
        for schedule_name, default_btype in (
            ("banners_schedule.json", "CHARACTER"),
            ("weapon_banners.json", "WEAPON"),
        ):
            schedule_path = os.path.join(base_dir, schedule_name)
            if not os.path.exists(schedule_path):
                continue
            try:
                with open(schedule_path, "r", encoding="utf-8-sig") as bf:
                    bs_data = json.load(bf)
                for g in bs_data.get("games", []):
                    gt = int(g.get("game_type", 0))
                    for eb in g.get("banners", []):
                        ev = str(eb.get("version", ""))
                        ep = int(eb.get("phase", 0))
                        es = str(eb.get("start_date", ""))
                        ee = str(eb.get("end_date", ""))
                        btype = (eb.get("type") or default_btype).upper()
                        if ev and ep and es and ee and btype in ("CHARACTER", "WEAPON"):
                            existing_phases[(gt, ev, ep, btype)] = (es, ee)
                        elif ev and btype == "COLLAB":
                            f5 = {x.strip().lower() for x in (eb.get("featured_five_stars_en") or []) if x}
                            existing_collabs.setdefault((gt, ev), []).append((str(eb.get("id") or ""), f5, ep or 1))
            except Exception:
                pass
        manual_path = os.path.join(base_dir, "manual_banners.json")
        if os.path.exists(manual_path):
            try:
                with open(manual_path, "r", encoding="utf-8-sig") as mf:
                    m_data = json.load(mf)
                for mb in m_data.get("banners_schedule", []):
                    if (mb.get("type") or "").upper() == "COLLAB":
                        gt = int(mb.get("game_type", 0))
                        ev = str(mb.get("version", ""))
                        f5 = {x.strip().lower() for x in (mb.get("featured_five_stars_en") or []) if x}
                        existing_collabs.setdefault((gt, ev), []).append((str(mb.get("id") or ""), f5, int(mb.get("phase") or 1)))
            except Exception:
                pass

    for game_type in (0, 1, 2):
        slug = SLUGS.get(game_type)
        if not slug:
            continue
        url = f"{BASE_URL}/{slug}/calendar"
        data = fetch_json_safe(url, timeout=10)
        if not data or not isinstance(data, dict):
            LAST_BANNER_ERRORS[game_type] = f"Failed to fetch {url}"
            continue

        raw_banners = data.get("banners", [])
        if not isinstance(raw_banners, list):
            continue

        for b in raw_banners:
            version = str(b.get("version") or "").strip()
            if not VALID_VERSION_RE.match(version):
                continue

            start_date = _timestamp_to_date(b.get("start_time"))
            end_date = _timestamp_to_date(b.get("end_time"))
            if not start_date or not end_date:
                continue

            raw_btype = str(b.get("banner_type") or b.get("type") or "").upper()
            w_engines = b.get("w_engines") or []
            characters = b.get("characters") or b.get("agents") or []
            is_weapon = raw_btype in ("GACHA_TYPE_WEAPON_UP", "WEAPON") or (
                not characters and bool(w_engines)
            )
            entries = w_engines if is_weapon else characters
            if not entries:
                continue

            expected_item_type = "WEAPON" if is_weapon else "CHARACTER"
            five_names = []
            four_names = []
            for c in entries:
                name = (c.get("full_name") or c.get("name") or "").strip()
                if not name:
                    continue
                resolved = resolve_item(
                    name,
                    catalog_lookup.get(game_type, {}),
                    expected_type=expected_item_type,
                )
                if resolved and resolved.get("type") and resolved.get("type") != expected_item_type:
                    continue
                rarity = str(c.get("rarity") or "").upper()
                if rarity in ("5", "5★", "S"):
                    if name not in five_names:
                        five_names.append(name)
                elif rarity in ("4", "4★", "A"):
                    if name not in four_names:
                        four_names.append(name)

            if not five_names:
                continue

            b_name = (b.get("name") or b.get("title") or "").lower()
            is_chronicled = (not is_weapon) and (game_type == 0) and (
                "chronicled" in b_name
                or "хроник" in b_name
                or raw_btype == "CHRONICLED"
                or "chronicled" in str(b.get("id", "")).lower()
                or len(five_names) >= 5
            )
            matched_collab = None
            if not is_weapon:
                five_lower = {n.strip().lower() for n in five_names}
                for cid, cf5, cphase in existing_collabs.get((game_type, version), []):
                    if cf5 and (five_lower & cf5):
                        matched_collab = (cid, cphase)
                        break

            banner_type = (
                "WEAPON"
                if is_weapon
                else ("COLLAB" if matched_collab else ("CHRONICLED" if is_chronicled else "CHARACTER"))
            )
            phase_bucket = "WEAPON" if is_weapon else "CHARACTER"

            phase = 1
            if matched_collab:
                phase = matched_collab[1]
            elif b.get("phase"):
                try:
                    phase = int(b.get("phase"))
                except Exception:
                    phase = 1
            else:
                matched_phase = None
                for (egt, ev, ep, ebtype), (es, ee) in existing_phases.items():
                    if egt == game_type and ev == version and ebtype == phase_bucket:
                        if es == start_date:
                            matched_phase = ep
                            break
                if matched_phase is not None:
                    phase = matched_phase
                else:
                    prev = [
                        ep for (egt, ev, ep, ebtype), (es, ee) in existing_phases.items()
                        if egt == game_type and ev == version and ebtype == phase_bucket and es < start_date
                    ]
                    phase = (max(prev) + 1) if prev else 1

            existing_phases[(game_type, version, phase, phase_bucket)] = (start_date, end_date)

            if game_type == 0 and is_chronicled:
                banner_id = f"genshin_{version.replace('.', '_')}_chronicled"
            elif matched_collab and matched_collab[0]:
                banner_id = matched_collab[0]
            elif is_weapon:
                banner_id = str(b.get("id") or f"ennead_{slug}_weapon_{version}_{phase}")
            else:
                banner_id = str(b.get("id") or f"ennead_{slug}_{version}_{phase}")

            banner_obj = make_banner(
                game_type,
                version,
                phase,
                start_date,
                end_date,
                five_names,
                four_names,
                url,
                banner_id,
                catalog_lookup,
                catalog_path=catalog_path,
                banner_type=banner_type,
                banner_id=(matched_collab[0] if matched_collab and matched_collab[0] else None),
                source_type="trusted_api",
                verification_status="verified",
            )
            if banner_obj:
                banners.append(banner_obj)

    return banners
