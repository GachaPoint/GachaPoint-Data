import json
import os
from typing import Any, Dict, Optional, Set, Tuple

DEFAULT_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resolve_permanent_codes_path(base_dir: Optional[str] = None) -> str:
    if base_dir:
        candidate = os.path.join(base_dir, "permanent_codes.json")
        if os.path.exists(candidate):
            return candidate
    return os.path.join(DEFAULT_ROOT_DIR, "permanent_codes.json")


def load_permanent_codes(
    base_dir: Optional[str] = None,
) -> Tuple[Dict[Tuple[int, str], Dict[str, Any]], Set[Tuple[int, str]]]:
    path = resolve_permanent_codes_path(base_dir)
    with open(path, "r", encoding="utf-8-sig") as handle:
        payload = json.load(handle)

    permanent_map: Dict[Tuple[int, str], Dict[str, Any]] = {}
    mandatory_keys: Set[Tuple[int, str]] = set()
    for entry in payload.get("codes", []):
        game_type = int(entry.get("game_type", 0))
        code = str(entry.get("code") or "").strip().upper()
        if not code:
            continue
        key = (game_type, code)
        permanent_map[key] = {
            "rewards_description_ru": str(entry.get("rewards_description_ru") or ""),
            "rewards_description_en": str(entry.get("rewards_description_en") or ""),
            "reward_types": list(entry.get("reward_types") or []),
        }
        if entry.get("mandatory"):
            mandatory_keys.add(key)
    return permanent_map, mandatory_keys


def get_permanent_allowlist(base_dir: Optional[str] = None) -> Set[Tuple[int, str]]:
    permanent_map, _ = load_permanent_codes(base_dir)
    return set(permanent_map.keys())
