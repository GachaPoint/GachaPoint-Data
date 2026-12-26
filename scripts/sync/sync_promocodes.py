#!/usr/bin/env python3
"""
GachaPoint Data Hub — Autonomous Validation, Moderation & Sync Script

Provides automated data maintenance:
1. Automated web scraping from Fandom MediaWiki API for Genshin, HSR, and ZZZ.
2. Auto-import new promo codes from pending_codes.json or CLI.
3. Strict categorization: PERMANENT, STREAM, ACTIVE, EXPIRED.
4. Banner schedule moderation with calendar-based status updates.
5. Fault tolerance with atomic file writes and Telegram alert notifications.
"""

import json
import os
import re
import sys
import argparse
import traceback
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Tuple, Optional

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from scripts.lib.permanent_codes import load_permanent_codes

# Safe imports for alerts and parsers
try:
    from scripts.lib.notify import (
        notify_code_review,
        notify_failure,
        notify_new_banners,
        notify_new_codes,
        notify_pending_banners,
        notify_suspicious_announcement,
    )
except ImportError:
    def notify_failure(summary, details=None):
        print(f"[Alert] Failure: {summary} - {details}")
    def notify_new_codes(new_codes):
        print(f"[Alert] New codes found: {len(new_codes)}")
    def notify_new_banners(new_banners):
        print(f"[Alert] New banners found: {len(new_banners)}")
    def notify_pending_banners(items):
        print(f"[Alert] Banners needing review: {len(items)}")
    def notify_suspicious_announcement(game_name, title, reason, post_url=None):
        pass
    def notify_code_review(items):
        print(f"[Alert] Codes needing review: {len(items)}")

try:
    from scripts.parsers import fandom_parser
    from scripts.parsers.fandom_parser import parse_all_games
except ImportError:
    fandom_parser = None
    def parse_all_games():
        return []

try:
    from scripts.parsers import ennead_parser
    from scripts.parsers.ennead_parser import parse_ennead_codes, parse_ennead_banners
except ImportError:
    ennead_parser = None
    def parse_ennead_codes():
        return []
    def parse_ennead_banners(catalog_lookup, catalog_path=None):
        return []

try:
    from scripts.parsers.official_banners_parser import (
        parse_all_official_data,
        load_catalog_lookup,
        resolve_item,
    )
except ImportError:
    def parse_all_official_data(catalog_path):
        return {"banners": [], "patches": {}, "errors": {}}
    def load_catalog_lookup(catalog_path):
        return {}
    def resolve_item(name, game_lookup, expected_type=None):
        return None

try:
    from scripts.tools.add_entity import add_catalog_entity
except ImportError:
    def add_catalog_entity(*args, **kwargs):
        return False

try:
    from scripts.parsers.official_codes_parser import verify_candidates
except ImportError:
    def verify_candidates(candidates, sources=None):
        return []

CODE_REGEX = re.compile(r"^[A-Za-z0-9_-]{3,30}$")

BARE_REWARD_DESCRIPTIONS = {
    "камни истока", "звёздный нефрит", "звездный нефрит", "полихромы", "кристаллы",
    "primogems", "stellar jade", "polychromes", "crystals", "mora", "credits",
    "dennies", "coins"
}


def is_placeholder_reward(text: str) -> bool:
    clean = (text or "").strip().lower()
    return not clean or "внутриигровые" in clean or clean in BARE_REWARD_DESCRIPTIONS

PERMANENT_CODES, MANDATORY_PERMANENT_CODES = load_permanent_codes(ROOT_DIR)


def validate_code(code: str) -> bool:
    if not code:
        return False
    return bool(CODE_REGEX.match(code.strip()))


def parse_iso_datetime(dt_str: str):
    if not dt_str:
        return None
    try:
        clean_str = dt_str.replace("Z", "+00:00")
        return datetime.fromisoformat(clean_str)
    except Exception:
        try:
            return datetime.strptime(dt_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except Exception:
            return None


def parse_date(date_str: str):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def is_date_jitter(old_date_str: Optional[str], new_date_str: Optional[str]) -> bool:
    if not old_date_str or not new_date_str:
        return False
    d1 = parse_date(old_date_str)
    d2 = parse_date(new_date_str)
    if not d1 or not d2:
        return False
    return abs((d1 - d2).days) <= 1


def load_json(filepath: str, default: dict) -> dict:
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8-sig") as f:
            try:
                return json.load(f)
            except Exception as e:
                print(f"Error loading {filepath}: {e}")
    return default


def validate_dataset_before_save(filepath: str, data: dict):
    """Enforces strict safety checks to prevent data loss or corruption."""
    if not isinstance(data, dict):
        raise ValueError(f"Validation failed for {filepath}: data root is not a dictionary")

    if "banners_schedule" in filepath or "weapon_banners" in filepath:
        games = data.get("games", [])
        if not games:
            raise ValueError(f"Safety abort: {filepath} has no games")
        banner_count = sum(len(game.get("banners", [])) for game in games)
        if banner_count == 0:
            raise ValueError(f"Safety abort: {filepath} has no banners")
        for game in games:
            gt = game.get("game_type")
            for banner in game.get("banners", []):
                b_id = banner.get("id", "<unknown>")
                fives_ru = banner.get("featured_five_stars_ru") or []
                fives_en = banner.get("featured_five_stars_en") or []
                fours_ru = banner.get("featured_four_stars_ru") or []
                fours_en = banner.get("featured_four_stars_en") or []
                if len(fives_ru) != len(fives_en):
                    raise ValueError(
                        f"Safety abort: {filepath} game {gt} banner '{b_id}' "
                        f"has mismatched 5-star RU/EN lengths ({len(fives_ru)} vs {len(fives_en)})"
                    )
                if len(fours_ru) != len(fours_en):
                    raise ValueError(
                        f"Safety abort: {filepath} game {gt} banner '{b_id}' "
                        f"has mismatched 4-star RU/EN lengths ({len(fours_ru)} vs {len(fours_en)})"
                    )
        if os.path.exists(filepath):
            existing = load_json(filepath, {})
            existing_by_gt = {
                game.get("game_type"): len(game.get("banners", []))
                for game in existing.get("games", [])
            }
            new_by_gt = {
                game.get("game_type"): len(game.get("banners", []))
                for game in games
            }
            for gt, existing_gt_count in existing_by_gt.items():
                if existing_gt_count <= 0:
                    continue
                new_gt_count = new_by_gt.get(gt, 0)
                if new_gt_count * 5 < existing_gt_count * 4:
                    raise ValueError(
                        f"Safety abort: {filepath} game {gt} banner count dropped by >20% "
                        f"from {existing_gt_count} to {new_gt_count}"
                    )
            existing_count = sum(existing_by_gt.values())
            if existing_count and banner_count < existing_count // 2:
                raise ValueError(
                    f"Safety abort: {filepath} banner count dropped "
                    f"from {existing_count} to {banner_count}"
                )

    if "promocodes" in filepath or "codes" in data:
        codes = data.get("codes", [])
        if not codes or len(codes) < 4:
            raise ValueError(f"Safety abort: {filepath} code count ({len(codes)}) below minimum safe threshold")

        existing_perms = {(c.get("game_type"), c.get("code")) for c in codes if c.get("status") == "PERMANENT"}
        _, mandatory_perms = load_permanent_codes(os.path.dirname(os.path.abspath(filepath)))
        missing_perms = mandatory_perms - existing_perms
        if missing_perms:
            raise ValueError(f"Safety abort: {filepath} is missing mandatory permanent codes: {missing_perms}")


def without_timestamp(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if key != "updated_at"}


def save_json(filepath: str, data: dict) -> bool:
    """Saves JSON atomically via temp file with validation."""
    validate_dataset_before_save(filepath, data)

    if os.path.exists(filepath):
        try:
            existing = load_json(filepath, {})
            if without_timestamp(existing) == without_timestamp(data):
                print(f"No changes for {filepath}")
                return False
        except Exception:
            pass

    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp_path = filepath + ".tmp"

    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")

        # Verify temp file is non-empty and parses cleanly
        with open(tmp_path, "r", encoding="utf-8") as f:
            json.load(f)

        os.replace(tmp_path, filepath)
        print(f"Atomically saved {filepath} (updated_at: {data['updated_at']})")

        # Mirror to Android app assets directory if accessible
        filename = os.path.basename(filepath)
        assets_target = os.path.join(ROOT_DIR, "..", "GachaPoint", "app", "src", "main", "assets", "data", filename)
        if os.path.isdir(os.path.dirname(assets_target)):
            with open(assets_target, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
            print(f"Mirrored {filename} to Android app assets.")
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        raise e

    return True


def import_pending_codes(data: dict, pending_file: str = "pending_codes.json") -> Tuple[int, List[Dict[str, Any]]]:
    """Auto-imports new promo codes from buffer file pending_codes.json."""
    if not os.path.exists(pending_file):
        return 0, []

    pending = load_json(pending_file, {})
    new_items = pending.get("codes", []) if isinstance(pending, dict) else pending
    if not isinstance(new_items, list) or not new_items:
        return 0, []

    existing_codes = {(c.get("game_type", 0), c.get("code", "").strip().upper()) for c in data.get("codes", [])}
    added_list = []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for item in new_items:
        if isinstance(item, str):
            code_str = item.strip().upper()
            if not validate_code(code_str):
                continue
            item = {"code": code_str, "game_type": 0}

        code_str = item.get("code", "").strip().upper()
        game_type = int(item.get("game_type", 0))
        if not validate_code(code_str) or (game_type, code_str) in existing_codes:
            continue

        item["code"] = code_str
        item["game_type"] = game_type
        if "id" not in item:
            item["id"] = f"code_{game_type}_{code_str.lower()}"
        if "created_at" not in item:
            item["created_at"] = now_iso
        if "is_active" not in item:
            item["is_active"] = True

        data.setdefault("codes", []).append(item)
        existing_codes.add((game_type, code_str))
        added_list.append(item)

    try:
        os.remove(pending_file)
        print(f"Imported {len(added_list)} new codes from {pending_file} and cleared pending queue.")
    except Exception as e:
        print(f"Warning: could not remove {pending_file}: {e}")

    return len(added_list), added_list


def import_scraped_codes(data: dict, scraped_codes: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Merges verified codes and quarantines unverified candidates."""
    if not scraped_codes:
        return [], []

    existing_map = {(c.get("game_type", 0), c.get("code", "").strip().upper()): c for c in data.get("codes", [])}
    newly_added = []
    pending = []

    for item in scraped_codes:
        g_type = item.get("game_type", 0)
        code_str = item.get("code", "").strip().upper()
        if not validate_code(code_str):
            continue

        raw_source_type = item.get("source_type")
        source_type = (raw_source_type or "community").strip()
        if raw_source_type == "community":
            item["verification_status"] = "unverified"
            item.pop("verified_at", None)
        elif raw_source_type is None and item.get("verification_status") != "verified":
            item["source_type"] = "community"
            item["verification_status"] = "unverified"
            item.pop("verified_at", None)
        else:
            item.setdefault("verification_status", "unverified")

        key = (g_type, code_str)
        if key in existing_map:
            existing_item = existing_map[key]
            if (
                key in PERMANENT_CODES
                or existing_item.get("status") == "PERMANENT"
                or existing_item.get("source_type") == "manual_in_game"
                or raw_source_type == "community"
            ):
                if (
                    key not in PERMANENT_CODES
                    and existing_item.get("status") != "PERMANENT"
                    and item.get("source_url")
                    and not existing_item.get("source_url")
                ):
                    existing_item["source_url"] = item["source_url"]
                continue
            if item.get("verification_status") == "verified":
                for field in (
                    "status", "is_active", "expires_at", "is_stream",
                    "rewards_description_ru", "rewards_description_en", "reward_types",
                    "source_url", "source_type", "verified_at", "expiry_confidence",
                ):
                    if item.get(field) is not None:
                        if field == "expiry_confidence" and item.get(field) == "unknown" and (existing_item.get("expires_at") or item.get("expires_at")):
                            continue
                        existing_item[field] = item[field]
                if not existing_item.get("created_at") and item.get("created_at"):
                    existing_item["created_at"] = item["created_at"]
                existing_item["verification_status"] = "verified"
            elif item.get("source_url") and not existing_item.get("source_url"):
                existing_item["source_url"] = item["source_url"]
            continue

        if key in PERMANENT_CODES:
            perm_meta = PERMANENT_CODES.get(key, {})
            perm_item = dict(item)
            perm_item["status"] = "PERMANENT"
            perm_item["is_stream"] = False
            perm_item["is_active"] = True
            perm_item["expires_at"] = None
            if not perm_item.get("rewards_description_ru") and "rewards_description_ru" in perm_meta:
                perm_item["rewards_description_ru"] = perm_meta["rewards_description_ru"]
            if not perm_item.get("rewards_description_en") and "rewards_description_en" in perm_meta:
                perm_item["rewards_description_en"] = perm_meta["rewards_description_en"]
            if not perm_item.get("reward_types") and "reward_types" in perm_meta:
                perm_item["reward_types"] = list(perm_meta["reward_types"])
            if source_type == "community":
                perm_item.pop("source_type", None)
                perm_item.pop("verified_at", None)
                if "fandom.com" in (perm_item.get("source_url") or ""):
                    perm_item.pop("source_url", None)
                perm_item["verification_status"] = "legacy"
                perm_item["expiry_confidence"] = "official"
            data.setdefault("codes", []).append(perm_item)
            existing_map[key] = perm_item
            newly_added.append(perm_item)
            continue

        if item.get("status") == "EXPIRED":
            continue

        desc_ru = item.get("rewards_description_ru") or ""
        desc_en = item.get("rewards_description_en") or ""
        has_number = any(ch.isdigit() for ch in desc_ru) or any(ch.isdigit() for ch in desc_en)

        if is_placeholder_reward(desc_ru) or is_placeholder_reward(desc_en) or not has_number:
            game_names = {0: "Genshin Impact", 1: "Honkai: Star Rail", 2: "Zenless Zone Zero", 3: "Honkai Impact 3rd"}
            g_name = game_names.get(g_type, f"Game {g_type}")
            print(f"[Warning] Scraped code {code_str} for {g_name} has no verified reward quantities: '{desc_ru}'")
            item["rewards_description_ru"] = "Внутриигровые награды"
            item["rewards_description_en"] = "In-game rewards"
            item["verification_status"] = "unverified"
            item.pop("verified_at", None)

        is_trusted_source = source_type in ("official", "trusted_api", "manual_in_game")
        if not is_trusted_source or item.get("verification_status") != "verified":
            item["source_type"] = source_type
            item["verification_status"] = "unverified"
            item.pop("verified_at", None)
            item["quarantine_reason"] = "unverified_source"
            pending.append(item)
            continue

        data.setdefault("codes", []).append(item)
        existing_map[key] = item
        newly_added.append(item)

    if newly_added:
        print(f"Merged {len(newly_added)} verified promo codes from web scraper.")
    if pending:
        print(f"Quarantined {len(pending)} unverified promo code candidates.")
    return newly_added, pending


def merge_quarantine(
    existing: List[Dict[str, Any]],
    incoming: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    merged = {}
    for item in list(existing or []):
        key = (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
        if key[1] and key not in PERMANENT_CODES:
            clean = dict(item)
            clean["verification_status"] = "unverified"
            clean.pop("verified_at", None)
            merged[key] = clean
    for item in list(incoming or []):
        key = (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
        if not key[1] or key in PERMANENT_CODES:
            continue
        prev = merged.get(key)
        updated = dict(item)
        updated["verification_status"] = "unverified"
        updated.pop("verified_at", None)
        if prev:
            if prev.get("last_notified_at") and not updated.get("last_notified_at"):
                updated["last_notified_at"] = prev["last_notified_at"]
            if prev.get("created_at") and not updated.get("created_at"):
                updated["created_at"] = prev["created_at"]
            elif prev.get("created_at") and prev.get("last_checked_at"):
                updated["created_at"] = prev["created_at"]
        merged[key] = updated
    return list(merged.values())


def prune_quarantined_codes(
    quarantined: List[Dict[str, Any]],
    promo_data: dict,
    expired_keys: set,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    published_keys = {
        (int(code.get("game_type", 0)), (code.get("code") or "").strip().upper())
        for code in promo_data.get("codes", [])
    }
    kept = []
    for item in quarantined or []:
        key = (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
        if not key[1] or key in published_keys or key in expired_keys:
            continue
        if (item.get("status") or "").upper() == "EXPIRED":
            continue
        expires_at = parse_iso_datetime(item.get("expires_at"))
        if expires_at is not None and now > expires_at:
            continue
        created_at = parse_iso_datetime(item.get("created_at"))
        if item.get("is_stream"):
            if created_at is not None and (now - created_at) > timedelta(hours=28):
                continue
        elif created_at is not None and (now - created_at).days >= 45:
            continue
        kept.append(item)
    return kept


def should_notify_review(item: Dict[str, Any], now: datetime) -> bool:
    last_notified = parse_iso_datetime(item.get("last_notified_at"))
    if last_notified is not None and (now - last_notified) < timedelta(days=7):
        return False
    if item.get("source_url"):
        return True
    description = (
        (item.get("rewards_description_ru") or "")
        + " "
        + (item.get("rewards_description_en") or "")
    )
    if any(ch.isdigit() for ch in description):
        return True
    return str(item.get("id", "")).startswith(("manual_", "verified_"))


def apply_official_verification(
    data: dict,
    quarantine_items: List[Dict[str, Any]],
    results: List[Dict[str, Any]],
    now_iso: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    published = {
        (int(code.get("game_type", 0)), (code.get("code") or "").strip().upper()): code
        for code in data.get("codes", [])
    }
    quarantine = {
        (int(code.get("game_type", 0)), (code.get("code") or "").strip().upper()): code
        for code in quarantine_items
    }

    verified_new: List[Dict[str, Any]] = []
    review: List[Dict[str, Any]] = []
    now = parse_iso_datetime(now_iso) or datetime.now(timezone.utc)

    for result in results or []:
        game_type = int(result.get("game_type", 0))
        code = (result.get("code") or "").strip().upper()
        if not code:
            continue
        key = (game_type, code)
        status = result.get("status")

        if status == "verified":
            existing_pub = published.get(key)
            was_active_verified = bool(
                existing_pub
                and existing_pub.get("verification_status") == "verified"
                and existing_pub.get("status") != "EXPIRED"
            )
            item = existing_pub or quarantine.pop(key, None)
            if item is None:
                item = {
                    "id": f"official_{game_type}_{code.lower()}",
                    "game_type": game_type,
                    "code": code,
                    "created_at": now_iso,
                    "is_stream": False,
                }
            if item.get("source_type") != "manual_in_game":
                item["rewards_description_ru"] = result.get("rewards_description_ru")
                item["rewards_description_en"] = result.get("rewards_description_en")
                item["reward_types"] = result.get("reward_types") or []
                item["source_type"] = "official"
                item["source_url"] = result.get("source_url")
                item["source_id"] = result.get("source_id") or ""
            item["verification_status"] = "verified"
            item["verified_at"] = now_iso
            item["expiry_confidence"] = result.get("expiry_confidence") or "unknown"
            expires_at_str = result.get("expires_at")
            item["expires_at"] = expires_at_str or None
            expires_at_dt = parse_iso_datetime(expires_at_str)
            is_already_expired = expires_at_dt is not None and now > expires_at_dt
            item["status"] = "EXPIRED" if is_already_expired else "ACTIVE"
            item["is_active"] = not is_already_expired
            item.pop("quarantine_reason", None)
            item.pop("last_checked_at", None)
            item.pop("last_notified_at", None)
            published[key] = item
            if not is_already_expired and not was_active_verified:
                verified_new.append(item)
                print(f"[OfficialCodes] Verified {code} ({game_type}) via {result.get('source_url')}")
            continue

        existing_pub = published.get(key)
        if key in PERMANENT_CODES or (existing_pub and existing_pub.get("status") == "PERMANENT"):
            continue
        if existing_pub and existing_pub.get("verification_status") == "verified":
            continue

        item = quarantine.get(key) or existing_pub
        if item is None:
            item = {
                "id": f"official_{game_type}_{code.lower()}",
                "game_type": game_type,
                "code": code,
                "created_at": now_iso,
                "is_stream": False,
            }
        item["verification_status"] = "unverified"
        item.pop("verified_at", None)
        item["quarantine_reason"] = (
            "official_source_ambiguous"
            if status == "ambiguous"
            else "official_source_not_found"
        )
        item["last_checked_at"] = now_iso
        if result.get("source_url"):
            item["source_url"] = result["source_url"]
        if result.get("source_id"):
            item["source_id"] = result["source_id"]
        quarantine[key] = item
        if should_notify_review(item, now):
            item["last_notified_at"] = now_iso
            review.append(item)

    data["codes"] = list(published.values())
    return list(quarantine.values()), verified_new, review


def _load_ok_code_check_keys(base_dir: str = ROOT_DIR) -> set:
    checks_path = os.path.join(base_dir, "code_checks.json")
    if not os.path.exists(checks_path):
        return set()
    try:
        checks_data = load_json(checks_path, {"results": []})
    except Exception:
        return set()
    return {
        (int(entry.get("game_type", 0)), str(entry.get("code", "")).strip().upper())
        for entry in checks_data.get("results", [])
        if (entry.get("result") or "").strip().lower() == "ok" and entry.get("code")
    }


def moderate_promocodes(
    data: dict,
    active_scraped_keys: Optional[set] = None,
    ok_check_keys: Optional[set] = None,
) -> dict:
    now = datetime.now(timezone.utc)
    raw_codes = data.get("codes", [])
    print(f"Processing {len(raw_codes)} promocodes...")

    if ok_check_keys is None:
        ok_check_keys = _load_ok_code_check_keys(ROOT_DIR)

    deduped = {}

    for item in raw_codes:
        raw_code = item.get("code", "").strip().upper()
        if not validate_code(raw_code):
            continue

        game_type = int(item.get("game_type", 0))
        key = (game_type, raw_code)

        item["code"] = raw_code
        item["game_type"] = game_type

        if key in PERMANENT_CODES:
            perm_meta = PERMANENT_CODES.get(key, {})
            item["status"] = "PERMANENT"
            item["is_stream"] = False
            item["is_active"] = True
            item["expires_at"] = None
            if item.get("source_type") == "community":
                item.pop("source_type", None)
                item.pop("verified_at", None)
                if "fandom.com" in (item.get("source_url") or ""):
                    item.pop("source_url", None)
                item["verification_status"] = "legacy"
                item["expiry_confidence"] = "official"
            elif not item.get("verification_status"):
                item["verification_status"] = "legacy"
                if not item.get("expiry_confidence"):
                    item["expiry_confidence"] = "official"
            if not item.get("rewards_description_ru") and "rewards_description_ru" in perm_meta:
                item["rewards_description_ru"] = perm_meta["rewards_description_ru"]
            if not item.get("rewards_description_en") and "rewards_description_en" in perm_meta:
                item["rewards_description_en"] = perm_meta["rewards_description_en"]
            deduped[key] = item
            continue

        is_stream_candidate = bool(
            item.get("is_stream", False)
            or item.get("status") == "STREAM"
            or "stream" in str(item.get("id", "")).lower()
        )

        expires_at_dt = parse_iso_datetime(item.get("expires_at"))
        created_at_dt = parse_iso_datetime(item.get("created_at"))

        is_expired = False
        is_live_stream = False

        if is_stream_candidate:
            if expires_at_dt is not None and now > expires_at_dt:
                is_expired = True
            elif created_at_dt is not None:
                age = now - created_at_dt
                if age <= timedelta(hours=16):
                    is_live_stream = True
                elif expires_at_dt is not None and expires_at_dt > now:
                    is_live_stream = False
                else:
                    is_expired = True
            elif expires_at_dt is None:
                is_expired = True
        else:
            if expires_at_dt is not None:
                if now > expires_at_dt:
                    is_expired = True
            else:
                item["expiry_confidence"] = "unknown"
                if created_at_dt is not None and (now - created_at_dt).days >= 45:
                    if active_scraped_keys is not None and key not in active_scraped_keys:
                        is_expired = True

        item["is_stream"] = is_live_stream
        if is_expired:
            item["is_active"] = False
            item["status"] = "EXPIRED"
        else:
            item["is_active"] = True
            if is_live_stream:
                item["status"] = "STREAM"
            elif item.get("status") == "NEW":
                if created_at_dt is not None and (now - created_at_dt) > timedelta(days=7):
                    item["status"] = "ACTIVE"
            elif not item.get("status") or item.get("status") in ("EXPIRED", "STREAM"):
                item["status"] = "ACTIVE"

        if item.get("expires_at"):
            if item.get("expiry_confidence") not in ("official", "estimated"):
                item["expiry_confidence"] = "estimated"
        else:
            item["expiry_confidence"] = "unknown"

        if item.get("is_active", True) and item.get("status") != "EXPIRED":
            if key in ok_check_keys:
                if item.get("source_type") not in ("official", "trusted_api"):
                    item["source_type"] = "manual_in_game"
            elif item.get("source_type") == "community":
                item["verification_status"] = "unverified"
                item.pop("verified_at", None)

        deduped[key] = item

    active_codes = []
    expired_codes = []

    for item in deduped.values():
        if item.get("is_active", True) and item.get("status") != "EXPIRED":
            active_codes.append(item)
        else:
            expired_codes.append(item)

    def active_sort_key(x):
        # Category priority:
        # 0: Live Stream (urgent countdown) -> sorted by expires_at ASC
        # 1: New codes (created <= 7 days ago) -> sorted by created_at DESC (newest first)
        # 2: General active codes -> sorted by created_at DESC (newest first)
        # 3: Permanent codes -> sorted by code at end
        is_stream = bool(x.get("is_stream") or x.get("status") == "STREAM")
        is_perm = (x.get("status") == "PERMANENT")
        c_dt = parse_iso_datetime(x.get("created_at"))
        c_ts = c_dt.timestamp() if c_dt else 0.0

        if is_stream:
            cat = 0
            e_dt = parse_iso_datetime(x.get("expires_at"))
            sub_sort = e_dt.timestamp() if e_dt else (c_ts + 86400)
        elif is_perm:
            cat = 3
            sub_sort = x.get("code", "")
        elif c_dt and (now - c_dt).days <= 7:
            cat = 1
            sub_sort = -c_ts
        else:
            cat = 2
            sub_sort = -c_ts

        return (x.get("game_type", 0), cat, sub_sort)

    active_codes.sort(key=active_sort_key)

    def expired_sort_key(x):
        dt = parse_iso_datetime(x.get("expires_at")) or parse_iso_datetime(x.get("created_at"))
        return dt.timestamp() if dt else 0.0

    expired_codes.sort(key=expired_sort_key, reverse=True)

    pruned_expired = []
    counts_by_game = {}
    for item in expired_codes:
        if item.get("verification_status") == "verified":
            pruned_expired.append(item)
            continue
        g = item.get("game_type", 0)
        c = counts_by_game.get(g, 0)
        if c < 20:
            pruned_expired.append(item)
            counts_by_game[g] = c + 1

    final_list = active_codes + pruned_expired
    return {
        "schema_version": data.get("schema_version", 1),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "codes": final_list
    }


def _merge_featured_pairs(
    match: Dict[str, Any],
    incoming: Dict[str, Any],
    ru_key: str,
    en_key: str,
) -> bool:
    existing_ru = list(match.get(ru_key) or [])
    existing_en = list(match.get(en_key) or [])
    incoming_ru = list(incoming.get(ru_key) or [])
    incoming_en = list(incoming.get(en_key) or [])

    if len(existing_ru) != len(existing_en) and incoming_ru and len(incoming_ru) == len(incoming_en):
        pairs_list: List[Tuple[str, str]] = []
    else:
        pairs_list = [
            (str(r or "").strip() or str(e or "").strip(), str(e or "").strip() or str(r or "").strip())
            for r, e in zip(existing_ru, existing_en)
            if (r or e)
        ]

    for raw_ru, raw_en in zip(incoming_ru, incoming_en):
        ru = str(raw_ru or "").strip()
        en = str(raw_en or "").strip()
        if not ru and not en:
            continue
        ru = ru or en
        en = en or ru

        matched_idx = None
        for idx, (cur_ru, cur_en) in enumerate(pairs_list):
            if cur_en == en or cur_ru == ru:
                matched_idx = idx
                break

        if matched_idx is not None:
            cur_ru, cur_en = pairs_list[matched_idx]
            new_ru = cur_ru if (cur_ru != cur_en and ru == en) else ru
            new_en = cur_en if (cur_en != cur_ru and en == ru) else en
            pairs_list[matched_idx] = (new_ru, new_en)
        else:
            pairs_list.append((ru, en))

    updated_ru = [r for r, _ in pairs_list]
    updated_en = [e for _, e in pairs_list]
    if updated_ru != existing_ru or updated_en != existing_en:
        match[ru_key] = updated_ru
        match[en_key] = updated_en
        return True
    return False


def reconcile_phase_dates(
    data: dict,
    full_patch_keys: Optional[set] = None,
) -> List[Dict[str, Any]]:
    adjusted: List[Dict[str, Any]] = []
    full_patch_keys = full_patch_keys or set()
    special_types = {"CHRONICLED", "LIGHTRACE", "COLLAB", "EXPANSION", "EXPA_SELECT"}

    for g in data.get("games", []):
        gt = int(g.get("game_type", 0))
        banners = g.get("banners", [])
        phase2_starts: Dict[Tuple[str, str], str] = {}
        for b in banners:
            btype = (b.get("type") or "CHARACTER").upper()
            if btype in special_types:
                continue
            version = str(b.get("version") or "").strip()
            phase = int(b.get("phase") or 0)
            start_date = b.get("start_date") or ""
            if version and phase == 2 and parse_date(start_date):
                existing_s2 = phase2_starts.get((version, btype))
                if not existing_s2 or start_date < existing_s2:
                    phase2_starts[(version, btype)] = start_date

        for b in banners:
            btype = (b.get("type") or "CHARACTER").upper()
            if btype in special_types:
                continue
            version = str(b.get("version") or "").strip()
            phase = int(b.get("phase") or 0)
            if phase != 1 or not version:
                continue
            if (gt, version, phase, btype) in full_patch_keys:
                continue
            p2_start = phase2_starts.get((version, btype))
            end_date = b.get("end_date") or ""
            start_date = b.get("start_date") or ""
            if p2_start and parse_date(end_date) and end_date > p2_start:
                if not start_date or start_date <= p2_start:
                    b["end_date"] = p2_start
                    adjusted.append({**b, "game_type": gt})
    return adjusted


def load_manual_banners(base_dir: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    manual_path = os.path.join(base_dir, "manual_banners.json")
    if not os.path.exists(manual_path):
        return [], []
    raw = load_json(manual_path, {})
    if not isinstance(raw, dict):
        return [], []

    entries: List[Dict[str, Any]] = []
    if isinstance(raw.get("games"), list):
        for game in raw["games"]:
            gt = game.get("game_type")
            for b in game.get("banners", []) or []:
                if isinstance(b, dict):
                    item = dict(b)
                    if "game_type" not in item and gt is not None:
                        item["game_type"] = gt
                    entries.append(item)
    if isinstance(raw.get("banners"), list):
        for b in raw["banners"]:
            if isinstance(b, dict):
                entries.append(dict(b))
    for key, target_name in (("banners_schedule", "banners_schedule"), ("weapon_banners", "weapon_banners")):
        if isinstance(raw.get(key), list):
            for b in raw[key]:
                if isinstance(b, dict):
                    item = dict(b)
                    item.setdefault("target", target_name)
                    entries.append(item)

    schedule_entries: List[Dict[str, Any]] = []
    weapon_entries: List[Dict[str, Any]] = []
    for entry in entries:
        target = (entry.pop("target", None) or "").strip().lower()
        btype = (entry.get("type") or "").strip().upper()
        if target == "weapon_banners" or (not target and btype == "WEAPON"):
            weapon_entries.append(entry)
        else:
            schedule_entries.append(entry)
    return schedule_entries, weapon_entries


def merge_manual_banners(dataset: dict, manual_entries: List[Dict[str, Any]]) -> int:
    if not manual_entries:
        return 0
    games = dataset.setdefault("games", [])
    by_gt = {int(g.get("game_type", 0)): g for g in games}
    applied = 0
    for raw_entry in manual_entries:
        entry = dict(raw_entry)
        gt = int(entry.pop("game_type", 0))
        game_obj = by_gt.get(gt)
        if game_obj is None:
            game_obj = {"game_type": gt, "banners": []}
            games.append(game_obj)
            by_gt[gt] = game_obj
        banners = game_obj.setdefault("banners", [])
        b_id = entry.get("id")
        matched = next((b for b in banners if b_id and b.get("id") == b_id), None)
        if matched is not None:
            matched.update(entry)
        else:
            banners.append(entry)
        applied += 1
    return applied


def import_scraped_banners(data: dict, scraped_banners: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not scraped_banners:
        return [], []

    games = data.setdefault("games", [])
    game_dict = {}
    for g in games:
        game_dict[g.get("game_type", 0)] = g

    special_types = {"CHRONICLED", "LIGHTRACE", "COLLAB", "EXPANSION", "EXPA_SELECT"}
    full_patch_keys = {
        (
            int(b.get("game_type", 0)),
            str(b.get("version") or "").strip(),
            int(b.get("phase") or 0),
            (b.get("type") or "CHARACTER").upper(),
        )
        for b in scraped_banners
        if b.get("_full_patch_duration")
    }
    known_phase2_starts: Dict[Tuple[int, str, str], str] = {}
    for g in games:
        gt_existing = int(g.get("game_type", 0))
        for ex in g.get("banners", []):
            btype = (ex.get("type") or "CHARACTER").upper()
            version = str(ex.get("version") or "").strip()
            s_date = ex.get("start_date") or ""
            if btype not in special_types and version and int(ex.get("phase") or 0) == 2 and parse_date(s_date):
                key = (gt_existing, version, btype)
                if key not in known_phase2_starts or s_date < known_phase2_starts[key]:
                    known_phase2_starts[key] = s_date
    for sb in scraped_banners:
        gt_sb = int(sb.get("game_type", 0))
        btype = (sb.get("type") or "CHARACTER").upper()
        version = str(sb.get("version") or "").strip()
        s_date = sb.get("start_date") or ""
        if btype not in special_types and version and int(sb.get("phase") or 0) == 2 and parse_date(s_date):
            key = (gt_sb, version, btype)
            if key not in known_phase2_starts or s_date < known_phase2_starts[key]:
                known_phase2_starts[key] = s_date

    newly_added = []
    updated = []

    for b in scraped_banners:
        gt = b.get("game_type", 0)
        payload = {k: v for k, v in b.items() if k not in ("game_type", "_full_patch_duration", "_source_priority")}
        if gt not in game_dict:
            new_g = {"game_type": gt, "banners": []}
            games.append(new_g)
            game_dict[gt] = new_g

        existing_banners = game_dict[gt].setdefault("banners", [])
        match = None
        for ex in existing_banners:
            if (ex.get("version") == payload.get("version")
                    and int(ex.get("phase", 0)) == int(payload.get("phase", 0))
                    and (ex.get("type") or "CHARACTER").upper() == (payload.get("type") or "CHARACTER").upper()):
                match = ex
                break

        if match is None:
            for ex in existing_banners:
                if (ex.get("version") == payload.get("version")
                        and (ex.get("type") or "CHARACTER").upper() == (payload.get("type") or "CHARACTER").upper()):
                    ex_phase = int(ex.get("phase", 0))
                    new_phase = int(payload.get("phase", 0))
                    if ex_phase < new_phase:
                        ex_end = ex.get("end_date")
                        new_start = payload.get("start_date")
                        if ex_end and new_start and is_date_jitter(ex_end, new_start) and ex_end != new_start:
                            ex["end_date"] = new_start
                    elif ex_phase > new_phase:
                        new_end = payload.get("end_date")
                        ex_start = ex.get("start_date")
                        if new_end and ex_start and is_date_jitter(new_end, ex_start) and new_end != ex_start:
                            payload["end_date"] = ex_start
            existing_banners.append(payload)
            newly_added.append(b)
            continue

        changed = False
        pairs = [
            ("featured_five_stars_ru", "featured_five_stars_en"),
            ("featured_four_stars_ru", "featured_four_stars_en"),
        ]
        is_match_official = match.get("source_type") == "official"
        is_new_official = b.get("source_type") == "official"
        incoming_priority = b.get("_source_priority")
        if is_match_official and match.get("verification_status") == "verified" and incoming_priority == 1:
            continue
        can_overwrite = is_new_official or not is_match_official

        if b.get("verification_status") == "verified":
            if can_overwrite:
                for key in (
                    "start_date", "end_date", "source_url", "source_id",
                    "source_type", "verification_status",
                ):
                    value = b.get(key)
                    if (
                        key == "end_date"
                        and value
                        and int(match.get("phase") or 0) == 1
                        and (match.get("type") or "CHARACTER").upper() not in special_types
                    ):
                        m_ver = str(match.get("version") or "").strip()
                        m_btype = (match.get("type") or "CHARACTER").upper()
                        if (int(gt), m_ver, 1, m_btype) not in full_patch_keys:
                            p2_start = known_phase2_starts.get((int(gt), m_ver, m_btype))
                            if p2_start and value > p2_start:
                                value = p2_start
                    if value is not None and match.get(key) != value:
                        if key in ("start_date", "end_date") and match.get(key) and is_date_jitter(match.get(key), value):
                            continue
                        if key == "start_date" and value:
                            has_overlap = False
                            for other in existing_banners:
                                if (other is not match
                                        and other.get("version") == match.get("version")
                                        and (other.get("type") or "CHARACTER").upper() == (match.get("type") or "CHARACTER").upper()):
                                    other_phase = int(other.get("phase", 0))
                                    this_phase = int(match.get("phase", 0))
                                    if other_phase < this_phase:
                                        other_start = other.get("start_date")
                                        if other_start and value <= other_start:
                                            has_overlap = True
                                            break
                            if has_overlap:
                                continue
                        match[key] = value
                        changed = True
                if changed and b.get("verified_at"):
                    match["verified_at"] = b["verified_at"]
                for ru_key, en_key in pairs:
                    if _merge_featured_pairs(match, b, ru_key, en_key):
                        changed = True
        else:
            if can_overwrite:
                for ru_key, en_key in pairs:
                    if _merge_featured_pairs(match, b, ru_key, en_key):
                        changed = True

            if b.get("source_url") and not match.get("source_url"):
                match["source_url"] = b["source_url"]
                changed = True

        if changed:
            updated.append({**match, "game_type": gt})

    adjusted = reconcile_phase_dates(data, full_patch_keys)
    if adjusted:
        existing_updated_ids = {(int(u.get("game_type", 0)), u.get("id")) for u in updated}
        for adj in adjusted:
            if (int(adj.get("game_type", 0)), adj.get("id")) not in existing_updated_ids:
                updated.append(adj)

    for g in games:
        g["banners"] = sorted(
            g.get("banners", []),
            key=lambda x: (
                x.get("start_date", ""),
                0 if (x.get("type") or "CHARACTER").upper() == "CHARACTER" else 1,
                x.get("phase", 1),
                x.get("id", "")
            )
        )

    if newly_added:
        print(f"Added {len(newly_added)} new banners.")
    if updated:
        print(f"Merged {len(updated)} official banner updates.")
    return newly_added, updated


def moderate_banners(data: dict) -> dict:
    today = datetime.now(timezone.utc).date()
    games = data.get("games", [])
    total_banners = 0
    updated_statuses = 0

    for game in games:
        banners = game.get("banners", [])
        for banner in banners:
            total_banners += 1
            start = parse_date(banner.get("start_date"))
            end = parse_date(banner.get("end_date"))
            if not start or not end:
                continue

            old_status = banner.get("status", "")
            if start <= today <= end:
                new_status = "CURRENT"
            elif today > end:
                new_status = "EXPIRED"
            else:
                new_status = "ANNOUNCED"

            if old_status != new_status:
                banner["status"] = new_status
                updated_statuses += 1

    print(f"Banners schedule: checked {total_banners} banners, updated {updated_statuses} statuses.")
    return data


def quarantine_unverified_codes(data: dict) -> List[Dict[str, Any]]:
    kept = []
    pending = []
    for code in data.get("codes", []):
        key = (int(code.get("game_type", 0)), (code.get("code") or "").strip().upper())
        status = (code.get("status") or "").upper()
        if status == "PERMANENT" or key in PERMANENT_CODES:
            kept.append(code)
            continue
        verified = code.get("verification_status") == "verified"
        if status in ("ACTIVE", "STREAM", "NEW") and not verified:
            entry = {k: v for k, v in code.items() if k != "verified_at"}
            entry["verification_status"] = "unverified"
            entry["quarantine_reason"] = "official_source_required"
            pending.append(entry)
            continue
        kept.append(code)
    data["codes"] = kept
    return pending


def merge_official_patches(data: dict, patches: Dict[int, Dict[str, Dict[str, str]]]) -> bool:
    games = data.setdefault("games", [])
    game_dict = {g.get("game_type", 0): g for g in games}
    changed = False
    for game_type, version_map in (patches or {}).items():
        game = game_dict.get(int(game_type))
        if not game:
            continue
        existing = {patch.get("version"): patch for patch in game.setdefault("patches", [])}
        for version, dates in version_map.items():
            patch = existing.get(version)
            if patch is None:
                patch = {
                    "version": version,
                    "title": dates.get("title", ""),
                    "start_date": dates.get("start_date", ""),
                    "end_date": dates.get("end_date", ""),
                }
                game["patches"].append(patch)
                changed = True
            else:
                if dates.get("title") and not patch.get("title"):
                    patch["title"] = dates["title"]
                    changed = True
                for key in ("start_date", "end_date"):
                    value = dates.get(key)
                    if value and patch.get(key) != value:
                        if patch.get(key) and is_date_jitter(patch.get(key), value):
                            continue
                        patch[key] = value
                        changed = True
        game["patches"].sort(key=lambda item: item.get("start_date", ""), reverse=True)
    return changed


def is_valid_catalog_icon(icon_path: str, base_dir: str) -> bool:
    clean = (icon_path or "").strip()
    if not clean:
        return False
    local_path = os.path.join(base_dir, clean.replace("/", os.sep))
    if not os.path.isfile(local_path) or os.path.getsize(local_path) <= 0:
        return False
    try:
        from PIL import Image
        with Image.open(local_path) as img:
            return img.format == "PNG" and img.size == (256, 256) and img.mode == "RGBA"
    except ImportError:
        return True
    except Exception:
        return False


def _banner_entity_type(
    game_type: int,
    default_type: str,
    en_name: str,
    ru_name: str,
) -> str:
    if (
        game_type == 3
        and default_type != "WEAPON"
        and ("(astralop)" in (en_name or "").lower() or (ru_name or "").strip().lower().startswith("оператор:"))
    ):
        return "ASTRAL_OP"
    return default_type


def _refresh_banner_localized_names(
    banner: Dict[str, Any],
    game_lookup: Dict[str, Dict[str, Any]],
    expected_type: str,
) -> None:
    gt = int(banner.get("game_type", 0))
    for ru_key, en_key in (
        ("featured_five_stars_ru", "featured_five_stars_en"),
        ("featured_four_stars_ru", "featured_four_stars_en"),
    ):
        ru_list = list(banner.get(ru_key) or [])
        en_list = list(banner.get(en_key) or [])
        new_ru: List[str] = []
        new_en: List[str] = []
        for idx, en_name in enumerate(en_list):
            ru_name = ru_list[idx] if idx < len(ru_list) else en_name
            entity_type = _banner_entity_type(gt, expected_type, en_name, ru_name)
            item = (
                resolve_item(en_name, game_lookup, expected_type=entity_type)
                or resolve_item(ru_name, game_lookup, expected_type=entity_type)
            )
            if item:
                new_ru.append((item.get("name_ru") or item.get("name_en") or ru_name).strip())
                new_en.append((item.get("name_en") or en_name).strip())
            else:
                new_ru.append(ru_name)
                new_en.append(en_name)
        banner[ru_key] = new_ru
        banner[en_key] = new_en


def resolve_and_quarantine_banners(
    banners: List[Dict[str, Any]],
    base_dir: str,
    catalog_file: str,
    catalog_lookup: Optional[Dict[int, Dict[str, Dict[str, Any]]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, Dict[str, Dict[str, Any]]]]:
    if catalog_lookup is None:
        catalog_lookup = load_catalog_lookup(catalog_file) if os.path.exists(catalog_file) else {0: {}, 1: {}, 2: {}, 3: {}}
    if not banners or not any(catalog_lookup.values()):
        return list(banners), [], catalog_lookup

    resolved_banners: List[Dict[str, Any]] = []
    quarantined_banners: List[Dict[str, Any]] = []
    catalog_exists = os.path.exists(catalog_file)

    for banner in banners:
        gt = int(banner.get("game_type", 0))
        btype = (banner.get("type") or "CHARACTER").upper()
        expected_type = "WEAPON" if btype == "WEAPON" else "CHARACTER"
        is_official = (banner.get("source_type") or "official") == "official"

        five_rarity = "5★" if gt in (0, 1) else "S"
        four_rarity = "4★" if gt in (0, 1) else "A"
        checks: List[Tuple[str, str, str]] = []
        for ru_list, en_list, rarity in (
            (banner.get("featured_five_stars_ru") or [], banner.get("featured_five_stars_en") or [], five_rarity),
            (banner.get("featured_four_stars_ru") or [], banner.get("featured_four_stars_en") or [], four_rarity),
        ):
            for idx in range(max(len(ru_list), len(en_list))):
                ru_val = (ru_list[idx] if idx < len(ru_list) else "").strip()
                en_val = (en_list[idx] if idx < len(en_list) else ru_val).strip()
                if en_val or ru_val:
                    checks.append((ru_val or en_val, en_val or ru_val, rarity))

        missing_entity: Optional[str] = None
        for ru_val, en_val, rarity in checks:
            entity_type = _banner_entity_type(gt, expected_type, en_val, ru_val)
            game_lookup = catalog_lookup.get(gt, {})
            item = (
                resolve_item(en_val, game_lookup, expected_type=entity_type)
                or resolve_item(ru_val, game_lookup, expected_type=entity_type)
            )
            if item is not None and is_valid_catalog_icon(item.get("icon_path", ""), base_dir):
                continue

            if is_official and catalog_exists:
                try:
                    add_catalog_entity(
                        game_type=gt,
                        name_ru=ru_val,
                        name_en=en_val,
                        rarity=rarity,
                        item_type=entity_type,
                        is_standard=False,
                        skip_lint=True,
                        base_dir=base_dir,
                        only_if_icon=False,
                    )
                    catalog_lookup = load_catalog_lookup(catalog_file)
                    game_lookup = catalog_lookup.get(gt, {})
                    item = (
                        resolve_item(en_val, game_lookup, expected_type=entity_type)
                        or resolve_item(ru_val, game_lookup, expected_type=entity_type)
                    )
                except Exception as err:
                    print(f"[CatalogAutoAdd] Failed for {en_val} (game {gt}): {err}")

            if item is None:
                missing_entity = en_val or ru_val
                break

        if missing_entity:
            quarantined_banners.append({
                **banner,
                "game_type": gt,
                "quarantine_reason": f"missing_catalog_entity:{missing_entity}",
            })
        else:
            _refresh_banner_localized_names(banner, catalog_lookup.get(gt, {}), expected_type)
            resolved_banners.append(banner)

    return resolved_banners, quarantined_banners, catalog_lookup


def quarantine_unverified_banners(data: dict) -> List[Dict[str, Any]]:
    pending = []
    for game in data.get("games", []):
        kept = []
        for banner in game.get("banners", []):
            status = (banner.get("status") or "").upper()
            verified = banner.get("verification_status") == "verified"
            if status in ("CURRENT", "ANNOUNCED") and not verified:
                pending.append({
                    **banner,
                    "game_type": game.get("game_type", 0),
                    "quarantine_reason": "official_source_required",
                })
                continue
            if status == "EXPIRED" and not banner.get("verification_status"):
                banner["verification_status"] = "legacy"
            kept.append(banner)
        game["banners"] = kept
    return pending


def save_pending_banners(
    base_dir: str,
    pending: List[Dict[str, Any]],
    published_keys: Optional[set] = None,
):
    path = os.path.join(base_dir, "pending_banners.json")
    merged = {}
    if os.path.exists(path):
        existing = load_json(path, {"banners": []})
        for item in existing.get("banners", []):
            merged[(item.get("game_type", 0), item.get("id", ""))] = item
    for item in pending:
        merged[(item.get("game_type", 0), item.get("id", ""))] = item
    for key in published_keys or set():
        merged.pop(key, None)
    payload = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "banners": list(merged.values()),
    }
    if os.path.exists(path):
        existing = load_json(path, {})
        if without_timestamp(existing) == without_timestamp(payload):
            print(f"No changes for {path}")
            return
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(tmp_path, path)
    print(f"Quarantined {len(pending)} unverified banners to {path}")


def save_quarantined_codes(
    base_dir: str,
    pending: List[Dict[str, Any]],
    published_keys: Optional[set] = None,
):
    path = os.path.join(base_dir, "quarantine_codes.json")
    merged = {}
    for item in pending:
        key = (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
        if key[1] and key not in PERMANENT_CODES:
            clean = dict(item)
            clean["verification_status"] = "unverified"
            clean.pop("verified_at", None)
            merged[key] = clean
    for key in published_keys or set():
        merged.pop(key, None)
    payload = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "codes": list(merged.values()),
    }
    if os.path.exists(path):
        existing = load_json(path, {})
        if without_timestamp(existing) == without_timestamp(payload):
            print(f"No changes for {path}")
            return
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(tmp_path, path)
    print(f"Saved {len(merged)} quarantined code candidates to {path}")


def emit_gha_warning(message: str):
    print(f"::warning::{message}")


def emit_gha_error(message: str):
    print(f"::error::{message}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="GachaPoint Data Hub Sync")
    parser.add_argument("--add-code", nargs=4, metavar=("GAME_TYPE", "CODE", "REWARDS", "STATUS"),
                        help="Add new promo code: --add-code 0 PJ2KEBRAYSRM '60 Primogems' ACTIVE")
    parser.add_argument("--stream", action="store_true", help="Flag code as livestream reward")
    parser.add_argument("--no-scrape", action="store_true", help="Skip web scraping step")
    parser.add_argument("--no-verify", action="store_true", help="Skip official promo-code verification")
    parser.add_argument(
        "--scope",
        choices=("all", "codes", "banners"),
        default="all",
        help="Limit sync execution to codes, banners, or all",
    )
    args = parser.parse_args()
    if args.add_code and args.scope == "banners":
        parser.error("--add-code cannot be used with --scope banners")

    run_codes = args.scope in ("all", "codes")
    run_banners = args.scope in ("all", "banners")

    base_dir = ROOT_DIR
    promocodes_file = os.path.join(base_dir, "promocodes.json")
    banners_file = os.path.join(base_dir, "banners_schedule.json")
    pending_file = os.path.join(base_dir, "pending_codes.json")

    try:
        all_new_codes = []
        newly_quarantined_codes = []
        new_pending_banners: List[Dict[str, Any]] = []
        newly_added_banners: List[Dict[str, Any]] = []

        if run_codes:
            promo_data = load_json(promocodes_file, {"schema_version": 1, "codes": []})
            quarantined_codes = []
            expired_scraped_keys = set()

            active_scraped_keys: Optional[set] = None
            promo_scrape_incomplete = args.no_scrape

            if not args.no_scrape:
                print("Running automated web scraping for Genshin, HSR, ZZZ and HI3...")
                scraped = []
                fandom_failed = False
                fandom_errors: Dict[int, str] = {}
                ennead_failed = False
                ennead_errors: Dict[int, str] = {}

                if fandom_parser is not None and hasattr(fandom_parser, "LAST_SCRAPE_ERRORS"):
                    fandom_parser.LAST_SCRAPE_ERRORS.clear()
                try:
                    fandom_codes = parse_all_games()
                    scraped.extend(fandom_codes)
                    if fandom_parser is not None and hasattr(fandom_parser, "LAST_SCRAPE_ERRORS"):
                        fandom_errors = dict(fandom_parser.LAST_SCRAPE_ERRORS)
                    if len(fandom_errors) >= 4:
                        fandom_failed = True
                except Exception as e:
                    fandom_failed = True
                    fandom_errors = {-1: str(e)}

                if ennead_parser is not None and hasattr(ennead_parser, "LAST_CODE_ERRORS"):
                    ennead_parser.LAST_CODE_ERRORS.clear()
                try:
                    ennead_codes = parse_ennead_codes()
                    scraped.extend(ennead_codes)
                    if ennead_parser is not None and hasattr(ennead_parser, "LAST_CODE_ERRORS"):
                        ennead_errors = dict(ennead_parser.LAST_CODE_ERRORS)
                    if len(ennead_errors) >= 4:
                        ennead_failed = True
                except Exception as ee:
                    ennead_failed = True
                    ennead_errors = {-1: str(ee)}

                if fandom_failed and ennead_failed:
                    emit_gha_error(
                        f"All promo code scrapers failed (fandom={fandom_errors}, ennead={ennead_errors}). "
                        "Aborting without overwriting promocodes.json."
                    )
                    sys.exit(1)

                if fandom_failed or ennead_failed or fandom_errors or ennead_errors:
                    promo_scrape_incomplete = True
                    emit_gha_warning(
                        f"Partial promo code scrape failure (fandom={fandom_errors}, ennead={ennead_errors}). "
                        "Absence-based expiration disabled; continuing with surviving sources."
                    )

                expired_scraped_keys = {
                    (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
                    for item in scraped
                    if item.get("status") == "EXPIRED"
                }
                if not promo_scrape_incomplete:
                    active_scraped_keys = {
                        (int(item.get("game_type", 0)), (item.get("code") or "").strip().upper())
                        for item in scraped
                        if item.get("status") != "EXPIRED"
                    }
                new_scraped, quarantined_codes = import_scraped_codes(promo_data, scraped)
                all_new_codes.extend(new_scraped)

            _, pending_added = import_pending_codes(promo_data, pending_file)
            all_new_codes.extend(pending_added)

            if args.add_code:
                g_type = int(args.add_code[0])
                raw_code = args.add_code[1].strip().upper()
                rewards = args.add_code[2]
                status = args.add_code[3].upper()
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

                new_entry = {
                    "id": f"manual_{g_type}_{raw_code.lower()}",
                    "game_type": g_type,
                    "code": raw_code,
                    "rewards_description_ru": rewards,
                    "rewards_description_en": rewards,
                    "reward_types": ["PRIMOGEM"] if g_type == 0 else ["JADE"] if g_type == 1 else ["POLYCHROME"] if g_type == 2 else ["CRYSTAL"],
                    "status": "STREAM" if args.stream else status,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=16)).strftime("%Y-%m-%dT%H:%M:%SZ") if args.stream else None,
                    "created_at": now_iso,
                    "is_stream": args.stream,
                    "is_active": True
                }
                promo_data.setdefault("codes", []).append(new_entry)
                all_new_codes.append(new_entry)
                print(f"Manually added code {raw_code} for game {g_type}")

            existing_quarantine = load_json(
                os.path.join(base_dir, "quarantine_codes.json"),
                {"schema_version": 1, "codes": []},
            ).get("codes", [])
            existing_quarantine_keys = {
                (int(c.get("game_type", 0)), (c.get("code") or "").strip().upper())
                for c in existing_quarantine
            }
            quarantined_codes = merge_quarantine(existing_quarantine, quarantined_codes)

            if not args.no_verify:
                candidates = [
                    code for code in promo_data.get("codes", [])
                    if (code.get("status") or "").upper() in ("ACTIVE", "STREAM", "NEW")
                    and code.get("verification_status") != "verified"
                ]
                candidates.extend(quarantined_codes)
                try:
                    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    results = verify_candidates(candidates)
                    quarantined_codes, verified_by_official, review_items = apply_official_verification(
                        promo_data, quarantined_codes, results, now_iso
                    )
                    all_new_codes.extend(verified_by_official)
                except Exception as e:
                    promo_scrape_incomplete = True
                    active_scraped_keys = None
                    emit_gha_warning(f"Official code verification encountered an error: {e}")

            promo_data = moderate_promocodes(promo_data, active_scraped_keys)
            quarantined_codes.extend(quarantine_unverified_codes(promo_data))
            quarantined_codes = merge_quarantine([], quarantined_codes)
            quarantined_codes = prune_quarantined_codes(
                quarantined_codes, promo_data, expired_scraped_keys
            )
            published_promo_keys = {
                (int(c.get("game_type", 0)), (c.get("code") or "").strip().upper())
                for c in promo_data.get("codes", [])
            }

            newly_quarantined_codes = [
                c for c in quarantined_codes
                if (int(c.get("game_type", 0)), (c.get("code") or "").strip().upper()) not in existing_quarantine_keys
            ]

        has_banners = run_banners and os.path.exists(banners_file)
        if has_banners:
            banner_data = load_json(banners_file, {"schema_version": 1, "games": []})
            weapon_banners_file = os.path.join(base_dir, "weapon_banners.json")
            weapon_banner_data = load_json(
                weapon_banners_file,
                {"schema_version": 1, "games": [{"game_type": i, "banners": []} for i in range(4)]},
            )
            existing_pending = load_json(
                os.path.join(base_dir, "pending_banners.json"),
                {"schema_version": 1, "banners": []},
            ).get("banners", [])
            existing_pending_keys = {
                (int(b.get("game_type", 0)), b.get("id", ""))
                for b in existing_pending
            }
            weapon_banners_list = []

            quarantined_missing_banners: List[Dict[str, Any]] = []
            if not args.no_scrape:
                catalog_file = os.path.join(base_dir, "game_catalog.json")
                print("Running automated official data scraping...")
                official_data: Dict[str, Any] = {"banners": [], "weapon_banners": [], "patches": {}, "errors": {}}
                official_failed_all = False
                official_errors: Dict[Any, Any] = {}
                try:
                    official_data = parse_all_official_data(catalog_file)
                    official_errors = official_data.get("errors") or {}
                    if len(official_errors) >= 4:
                        official_failed_all = True
                except Exception as e:
                    official_failed_all = True
                    official_errors = {"all": str(e)}

                banners_list = list(official_data.get("banners", []))
                weapon_banners_list = list(official_data.get("weapon_banners", []))

                ennead_banners_failed = False
                ennead_banner_errors: Dict[Any, Any] = {}
                if ennead_parser is not None and hasattr(ennead_parser, "LAST_BANNER_ERRORS"):
                    ennead_parser.LAST_BANNER_ERRORS.clear()
                try:
                    catalog_lookup = load_catalog_lookup(catalog_file)
                    ennead_banners = parse_ennead_banners(catalog_lookup, catalog_path=catalog_file)
                    banners_list.extend(
                        b for b in ennead_banners
                        if (b.get("type") or "").upper() != "WEAPON"
                    )
                    weapon_banners_list.extend(
                        b for b in ennead_banners
                        if (b.get("type") or "").upper() == "WEAPON"
                    )
                    if ennead_parser is not None and hasattr(ennead_parser, "LAST_BANNER_ERRORS"):
                        ennead_banner_errors = dict(ennead_parser.LAST_BANNER_ERRORS)
                    if len(ennead_banner_errors) >= 3:
                        ennead_banners_failed = True
                except Exception as eb:
                    ennead_banners_failed = True
                    ennead_banner_errors = {"all": str(eb)}

                if official_failed_all:
                    emit_gha_error(
                        f"Critical banner parser failure (official={official_errors}, ennead={ennead_banner_errors}). "
                        "Aborting without overwriting datasets."
                    )
                    sys.exit(1)

                if official_errors or ennead_banners_failed or ennead_banner_errors:
                    emit_gha_warning(
                        f"Partial banner parser failure (official={official_errors}, ennead={ennead_banner_errors}). "
                        "Continuing with surviving sources."
                    )

                catalog_lookup = load_catalog_lookup(catalog_file) if os.path.exists(catalog_file) else {0: {}, 1: {}, 2: {}, 3: {}}
                banners_list, q_char_missing, catalog_lookup = resolve_and_quarantine_banners(
                    banners_list, base_dir, catalog_file, catalog_lookup
                )
                weapon_banners_list, q_weapon_missing, catalog_lookup = resolve_and_quarantine_banners(
                    weapon_banners_list, base_dir, catalog_file, catalog_lookup
                )
                quarantined_missing_banners.extend(q_char_missing)
                quarantined_missing_banners.extend(q_weapon_missing)

                newly_added_banners, _ = import_scraped_banners(
                    banner_data, banners_list
                )
                merge_official_patches(banner_data, official_data.get("patches", {}))

            if weapon_banners_list:
                import_scraped_banners(weapon_banner_data, weapon_banners_list)
            manual_schedule_banners, manual_weapon_banners = load_manual_banners(base_dir)
            if manual_schedule_banners:
                merge_manual_banners(banner_data, manual_schedule_banners)
            if manual_weapon_banners:
                merge_manual_banners(weapon_banner_data, manual_weapon_banners)
            reconcile_phase_dates(weapon_banner_data)
            reconcile_phase_dates(banner_data)
            weapon_banner_data = moderate_banners(weapon_banner_data)
            banner_data = moderate_banners(banner_data)
            pending_banners = quarantine_unverified_banners(banner_data)
            pending_banners.extend(quarantine_unverified_banners(weapon_banner_data))
            pending_banners.extend(quarantined_missing_banners)
            published_banner_keys = {
                (game.get("game_type", 0), banner.get("id", ""))
                for dataset in (banner_data, weapon_banner_data)
                for game in dataset.get("games", [])
                for banner in game.get("banners", [])
                if banner.get("verification_status") == "verified"
            }
            new_pending_banners = [
                b for b in pending_banners
                if (int(b.get("game_type", 0)), b.get("id", "")) not in existing_pending_keys
            ]

        if run_codes:
            save_json(promocodes_file, promo_data)
            save_quarantined_codes(base_dir, quarantined_codes, published_promo_keys)
        if has_banners:
            save_json(weapon_banners_file, weapon_banner_data)
            save_pending_banners(base_dir, pending_banners, published_banner_keys)
            save_json(banners_file, banner_data)

        if newly_quarantined_codes:
            notify_code_review(newly_quarantined_codes)
        if new_pending_banners:
            notify_pending_banners(new_pending_banners)
        if newly_added_banners:
            today = datetime.now(timezone.utc).date()
            future_new_banners = [
                b for b in newly_added_banners
                if parse_date(b.get("end_date")) is None or parse_date(b.get("end_date")) >= today
            ]
            if future_new_banners:
                notify_new_banners(future_new_banners)
        if all_new_codes:
            notify_new_codes(all_new_codes)

        print("Sync completed successfully.")

    except SystemExit:
        raise
    except Exception as e:
        tb = traceback.format_exc()
        emit_gha_error(f"Critical sync failure: {e}")
        print(f"[CRITICAL ERROR] Sync failed: {e}\n{tb}", file=sys.stderr)
        if not os.environ.get("GITHUB_RUN_ID"):
            notify_failure("Data Hub Sync Failed", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
