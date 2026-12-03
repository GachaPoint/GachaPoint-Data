import json
import os
import re
import shutil
import statistics
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

HOYOWIKI_LIST_URL = "https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/get_entry_page_list"
HOYOWIKI_ENTRY_URL = "https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/entry_page"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GachaPointDataHub/3.0"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HOYOWIKI_CONFIG = {
    0: {"app": "genshin", "CHARACTER": 2, "WEAPON": 4},
    1: {"app": "hsr", "CHARACTER": 104, "WEAPON": 107},
    2: {"app": "zzz", "CHARACTER": 8, "WEAPON": 11},
}

FANDOM_HOSTS = {
    0: "genshin-impact",
    1: "honkai-star-rail",
    2: "zenless-zone-zero",
    3: "honkaiimpact3",
}

ZZZ_FANDOM_NAME_ALIASES = {
    "Anby (Soldier 0)": "Soldier 0 - Anby",
}


def slugify(text: str) -> str:
    s = (text or "").strip().lower()
    s = s.replace(":", " ").replace("-", " ").replace("'", "").replace('"', "")
    return "_".join(s.split())


def normalize_name(text: str) -> str:
    s = (text or "").lower().replace("ё", "е")
    s = re.sub(r"[«»\"'’()`.,:;!?★•·\-–—]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def urlopen_with_retry(
    request: urllib.request.Request,
    timeout: int = 20,
    max_attempts: int = 3,
    base_delay: float = 1.0,
) -> bytes:
    last_error: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            last_error = err
            if err.code == 403 and request.get_method() == "GET":
                curl_bin = shutil.which("curl")
                if curl_bin:
                    cmd = [
                        curl_bin,
                        "-fsSL",
                        "--max-time",
                        str(timeout),
                        "-H",
                        "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                    ]
                    referer = request.get_header("Referer")
                    if referer:
                        cmd.extend(["-H", f"Referer: {referer}"])
                    cmd.append(request.full_url)
                    proc = subprocess.run(cmd, capture_output=True)
                    if proc.returncode == 0 and proc.stdout:
                        return proc.stdout
            if err.code != 429 and err.code < 500:
                raise
        except Exception as err:
            last_error = err
        if attempt < max_attempts - 1:
            time.sleep(base_delay * (2 ** attempt))
    raise last_error or RuntimeError("HTTP request failed after retries")


def fetch_json_with_retry(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = 20,
) -> Dict[str, Any]:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(
        url,
        data=data,
        headers=req_headers,
        method="POST" if data is not None else "GET",
    )
    raw = urlopen_with_retry(req, timeout=timeout)
    return json.loads(raw.decode("utf-8"))


def _hoyowiki_headers(app: str, lang: str, is_json: bool = False) -> Dict[str, str]:
    headers = {
        "x-rpc-language": lang,
        "x-rpc-wiki_app": app,
        "Referer": "https://wiki.hoyolab.com/",
        "Origin": "https://wiki.hoyolab.com",
    }
    if is_json:
        headers["Content-Type"] = "application/json"
    return headers


def fetch_hoyowiki_menu(app: str, menu_id: int, lang: str = "en-us") -> Dict[str, Dict[str, Any]]:
    items: Dict[str, Dict[str, Any]] = {}
    page = 1
    while True:
        payload = json.dumps({"menu_id": menu_id, "page_num": page, "page_size": 50}).encode("utf-8")
        res = fetch_json_with_retry(
            HOYOWIKI_LIST_URL,
            headers=_hoyowiki_headers(app, lang, is_json=True),
            data=payload,
        )
        data = res.get("data") or {}
        lst = data.get("list") or []
        if not lst:
            break
        for it in lst:
            pid = str(it.get("entry_page_id") or "")
            if pid:
                items[pid] = it
        total = int(data.get("total") or 0)
        if page * 50 >= total:
            break
        page += 1
    return items


def fetch_hoyowiki_entry_name(app: str, entry_page_id: str, lang: str = "ru-ru") -> str:
    url = f"{HOYOWIKI_ENTRY_URL}?entry_page_id={urllib.parse.quote(str(entry_page_id))}"
    res = fetch_json_with_retry(url, headers=_hoyowiki_headers(app, lang))
    page = (res.get("data") or {}).get("page") or {}
    return str(page.get("name") or "").strip()


def _extract_hoyowiki_rarity(entry: Dict[str, Any], game_type: int) -> Optional[str]:
    fv = entry.get("filter_values") or {}
    for k, v in fv.items():
        if "rarity" in k.lower():
            for val in (v.get("values") or []):
                s = str(val).strip()
                if game_type in (0, 1):
                    if "5" in s:
                        return "5★"
                    if "4" in s:
                        return "4★"
                elif game_type == 2:
                    if s.upper() == "S":
                        return "S"
                    if s.upper() == "A":
                        return "A"
    return None


def fetch_hoyowiki_catalog_entries(
    game_type: int,
    item_type: str = "WEAPON",
    resolve_missing_ru: bool = True,
) -> List[Dict[str, Any]]:
    cfg = HOYOWIKI_CONFIG.get(game_type)
    if not cfg or item_type not in cfg:
        return []
    app = cfg["app"]
    menu_id = cfg[item_type]
    en_map = fetch_hoyowiki_menu(app, menu_id, "en-us")
    ru_map = fetch_hoyowiki_menu(app, menu_id, "ru-ru")
    results: List[Dict[str, Any]] = []
    for pid, en_it in en_map.items():
        en_name = str(en_it.get("name") or "").strip()
        if not en_name:
            continue
        rarity = _extract_hoyowiki_rarity(en_it, game_type)
        ru_name = str((ru_map.get(pid) or {}).get("name") or "").strip()
        if (not ru_name or ru_name == en_name) and resolve_missing_ru:
            try:
                direct_ru = fetch_hoyowiki_entry_name(app, pid, "ru-ru")
                if direct_ru:
                    ru_name = direct_ru
            except Exception:
                pass
        if not ru_name:
            ru_name = en_name
        results.append({
            "entry_page_id": pid,
            "name_en": en_name,
            "name_ru": ru_name,
            "rarity": rarity,
            "icon_url": str(en_it.get("icon_url") or "").strip(),
        })
    return results


def fandom_image_candidates(game_type: int, item_type: str, name_en: str) -> List[str]:
    clean = (name_en or "").strip()
    if not clean:
        return []
    if game_type == 0:
        if item_type == "CHARACTER":
            return [f"File:{clean} Icon.png", f"File:Character {clean} Icon.png"]
        if item_type == "WEAPON":
            return [f"File:Weapon {clean}.png", f"File:Weapon {clean} 2nd.png"]
    elif game_type == 1:
        if item_type == "CHARACTER":
            return [f"File:Character {clean} Icon.png", f"File:{clean} Icon.png"]
        if item_type == "WEAPON":
            return [f"File:Light Cone {clean}.png", f"File:{clean}.png"]
    elif game_type == 2:
        if item_type == "CHARACTER":
            mapped = ZZZ_FANDOM_NAME_ALIASES.get(clean, clean)
            return [
                f"File:Agent {mapped} Icon.png",
                f"File:{mapped} Icon.png",
            ]
        if item_type == "BANGBOO":
            return [f"File:Bangboo {clean} Icon.png", f"File:{clean} Icon.png"]
        if item_type == "WEAPON":
            return [f"File:W-Engine {clean} Icon.png", f"File:W-Engine {clean}.png", f"File:{clean} Icon.png"]
    elif game_type == 3:
        if item_type == "CHARACTER":
            return [f"File:{clean} (Icon).png", f"File:{clean} (Bust).png", f"File:{clean}.png"]
        if item_type in ("BANGBOO", "ELF", "ASTRAL_OP"):
            return [f"File:{clean} (Icon).png", f"File:{clean}.png"]
        if item_type == "WEAPON":
            variants = list(dict.fromkeys([clean, clean.replace(":", " -"), clean.replace(":", "")]))
            candidates: List[str] = []
            for base in variants:
                for suffix in ("(6) (Icon)", "(5) (Icon)", "(4) (Icon)", "(3) (Icon)", "(Icon)", "(6)", "(5)", "(4)"):
                    candidates.append(f"File:{base} {suffix}.png")
                candidates.append(f"File:{base}.png")
            return candidates
    return [f"File:{clean}.png"]


def fetch_fandom_image_url(wiki: str, candidate_titles: List[str]) -> Tuple[Optional[str], Optional[str]]:
    if not candidate_titles:
        return None, None
    api_url = f"https://{wiki}.fandom.com/api.php"
    by_norm_title: Dict[str, Tuple[str, str]] = {}
    for idx in range(0, len(candidate_titles), 40):
        chunk = candidate_titles[idx:idx + 40]
        query = urllib.parse.urlencode({
            "action": "query",
            "prop": "imageinfo",
            "iiprop": "url",
            "titles": "|".join(chunk),
            "format": "json",
        })
        res = fetch_json_with_retry(f"{api_url}?{query}")
        pages = (res.get("query") or {}).get("pages") or {}
        for page in pages.values():
            title = page.get("title")
            ii = page.get("imageinfo")
            if title and ii and "url" in ii[0]:
                by_norm_title[title.lower()] = (title, ii[0]["url"])
        for cand in chunk:
            hit = by_norm_title.get(cand.lower())
            if hit:
                return hit
    return None, None


def fetch_fandom_langlinks(host: str, category: str) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    gcmcontinue = None
    while True:
        params: Dict[str, str] = {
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
        res = fetch_json_with_retry(f"https://{host}/api.php?{urllib.parse.urlencode(params)}")
        pages = (res.get("query") or {}).get("pages") or {}
        for p in pages.values():
            title = str(p.get("title") or "").strip()
            ll = p.get("langlinks") or []
            if title and ll:
                ru_title = str(ll[0].get("*") or "").strip()
                if ru_title and ru_title != title and re.search(r"[А-Яа-яЁё]", ru_title):
                    mapping[title.lower()] = ru_title
        cont = (res.get("continue") or {}).get("gcmcontinue")
        if not cont:
            break
        gcmcontinue = cont
    return mapping


def fetch_fandom_langlinks_for_titles(host: str, titles: List[str]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    clean_titles = [t for t in titles if t]
    for idx in range(0, len(clean_titles), 40):
        chunk = clean_titles[idx:idx + 40]
        params = urllib.parse.urlencode({
            "action": "query",
            "titles": "|".join(chunk),
            "prop": "langlinks",
            "lllang": "ru",
            "lllimit": "max",
            "redirects": "1",
            "format": "json",
        })
        res = fetch_json_with_retry(f"https://{host}/api.php?{params}")
        query = res.get("query") or {}
        norms = {n["to"]: n["from"] for n in query.get("normalized", []) if "to" in n and "from" in n}
        redirs = {r["to"]: r["from"] for r in query.get("redirects", []) if "to" in r and "from" in r}
        for page in (query.get("pages") or {}).values():
            title = str(page.get("title") or "")
            orig = redirs.get(title, norms.get(title, title))
            ll = page.get("langlinks") or []
            if orig and ll:
                ru_title = str(ll[0].get("*") or "").strip()
                if ru_title and ru_title != orig and re.search(r"[А-Яа-яЁё]", ru_title):
                    mapping[orig.lower()] = ru_title
    return mapping


def resolve_entity_metadata(
    game_type: int,
    item_type: str,
    name_en: str,
    fallback_icon_url: Optional[str] = None,
) -> Dict[str, Optional[str]]:
    resolved_ru: Optional[str] = None
    icon_url: Optional[str] = None
    source: Optional[str] = None
    target_norm = normalize_name(name_en)

    if game_type in HOYOWIKI_CONFIG and item_type in HOYOWIKI_CONFIG[game_type]:
        try:
            cfg = HOYOWIKI_CONFIG[game_type]
            app = cfg["app"]
            en_map = fetch_hoyowiki_menu(app, cfg[item_type], "en-us")
            ru_map = fetch_hoyowiki_menu(app, cfg[item_type], "ru-ru")
            for pid, entry in en_map.items():
                if normalize_name(str(entry.get("name") or "")) == target_norm:
                    if not (game_type == 2 and item_type == "CHARACTER"):
                        icon_url = str(entry.get("icon_url") or "").strip() or None
                    ru_entry = ru_map.get(pid) or {}
                    ru_cand = str(ru_entry.get("name") or "").strip()
                    if not ru_cand or ru_cand == name_en:
                        try:
                            ru_cand = fetch_hoyowiki_entry_name(app, pid, "ru-ru")
                        except Exception:
                            pass
                    if ru_cand and ru_cand != name_en:
                        resolved_ru = ru_cand
                    if icon_url or resolved_ru:
                        source = "hoyowiki"
                    break
        except Exception as err:
            print(f"[Warning] HoYoWiki lookup failed for '{name_en}' (game {game_type}): {err}")

    wiki_host = FANDOM_HOSTS.get(game_type)
    if wiki_host and (not icon_url or not resolved_ru):
        try:
            if not icon_url:
                candidates = fandom_image_candidates(game_type, item_type, name_en)
                _, fandom_url = fetch_fandom_image_url(wiki_host, candidates)
                if fandom_url:
                    icon_url = fandom_url
                    source = source or "fandom"
            if not resolved_ru:
                lang_map = fetch_fandom_langlinks_for_titles(f"{wiki_host}.fandom.com", [name_en])
                ru_cand = lang_map.get(name_en.lower())
                if ru_cand:
                    resolved_ru = ru_cand
                    source = source or "fandom"
        except Exception as err:
            print(f"[Warning] Fandom fallback failed for '{name_en}' (game {game_type}): {err}")

    if not icon_url and fallback_icon_url:
        icon_url = fallback_icon_url
        source = source or "custom"

    return {"name_ru": resolved_ru, "icon_url": icon_url, "source": source}


def is_skewed_zzz_card(image_or_path: Any) -> bool:
    try:
        from PIL import Image
    except ImportError as err:
        raise RuntimeError(
            "Pillow is required for is_skewed_zzz_card(). Install it with: pip install Pillow"
        ) from err

    if isinstance(image_or_path, Image.Image):
        rgba = image_or_path.convert("RGBA")
    else:
        with Image.open(image_or_path) as opened:
            rgba = opened.convert("RGBA")

    alpha = rgba.getchannel("A")
    w, h = alpha.size
    if w < 16 or h < 16:
        return False

    px = alpha.load()
    spans: List[Tuple[int, int, int]] = []
    for y in range(int(h * 0.2), int(h * 0.88)):
        xs = [x for x in range(w) if px[x, y] > 16]
        if xs:
            spans.append((xs[0], xs[-1], xs[-1] - xs[0] + 1))

    if len(spans) < int(h * 0.4):
        return False

    lefts = [s[0] for s in spans]
    rights = [s[1] for s in spans]
    widths = [s[2] for s in spans]

    dl = lefts[-1] - lefts[0]
    dr = rights[-1] - rights[0]
    width_std = statistics.pstdev(widths)
    avg_width = sum(widths) / len(widths)

    return (
        abs(dl) >= 12
        and abs(dr) >= 12
        and (dl * dr > 0)
        and abs(dl - dr) <= 10
        and width_std <= 6.0
        and avg_width >= w * 0.4
    )


def is_splash_or_faded_portrait(image_or_path: Any) -> bool:
    try:
        from PIL import Image
    except ImportError as err:
        raise RuntimeError(
            "Pillow is required for is_splash_or_faded_portrait(). Install it with: pip install Pillow"
        ) from err

    if isinstance(image_or_path, Image.Image):
        rgba = image_or_path.convert("RGBA")
    else:
        with Image.open(image_or_path) as opened:
            rgba = opened.convert("RGBA")

    alpha = rgba.getchannel("A")
    w, h = alpha.size
    if w < 16 or h < 16:
        return False

    bbox = alpha.getbbox()
    if not bbox:
        return True

    px = alpha.load()
    total = w * h
    opaque = 0
    semi = 0
    bottom_semi = 0
    bottom_y = int(h * 0.75)
    bottom_total = (h - bottom_y) * w
    side_semi = 0
    side_total = 0
    left_band = int(w * 0.12)
    right_band = w - left_band

    for y in range(h):
        for x in range(w):
            a = px[x, y]
            in_side = x < left_band or x >= right_band
            if in_side:
                side_total += 1
            if a >= 240:
                opaque += 1
            elif 10 <= a <= 245:
                semi += 1
                if y >= bottom_y:
                    bottom_semi += 1
                if in_side:
                    side_semi += 1

    opaque_ratio = opaque / total
    semi_ratio = semi / total
    bottom_semi_ratio = (bottom_semi / bottom_total) if bottom_total else 0.0
    side_semi_ratio = (side_semi / side_total) if side_total else 0.0
    top_margin = bbox[1] / h
    side_margin = (bbox[0] + (w - bbox[2])) / w

    return (
        opaque_ratio < 0.40
        or semi_ratio > 0.14
        or bottom_semi_ratio > 0.18
        or side_semi_ratio > 0.18
        or top_margin > 0.18
        or side_margin > 0.35
    )


def validate_avatar_png(path: str, target_size: Tuple[int, int] = (256, 256)) -> None:
    try:
        from PIL import Image
    except ImportError as err:
        raise RuntimeError(
            "Pillow is required for validate_avatar_png(). Install it with: pip install Pillow"
        ) from err
    with Image.open(path) as opened:
        if opened.format != "PNG":
            raise ValueError(f"Override {path} must be PNG, got {opened.format}")
        if opened.size != target_size:
            raise ValueError(
                f"Override {path} must be {target_size[0]}x{target_size[1]}, got {opened.size[0]}x{opened.size[1]}"
            )
        if opened.mode != "RGBA":
            raise ValueError(f"Override {path} must be RGBA, got {opened.mode}")


def resolve_override_path(dest_path: str, base_dir: Optional[str] = None) -> Optional[str]:
    root = os.path.abspath(base_dir or REPO_ROOT)
    abs_dest = os.path.abspath(dest_path)
    try:
        rel_path = os.path.relpath(abs_dest, root)
    except ValueError:
        return None
    if rel_path == ".." or rel_path.startswith(".." + os.sep) or os.path.isabs(rel_path):
        return None
    override_path = os.path.join(root, "overrides", rel_path)
    if os.path.isfile(override_path):
        return override_path
    return None


def apply_avatar_override(
    dest_path: str,
    target_size: Tuple[int, int] = (256, 256),
    base_dir: Optional[str] = None,
) -> Optional[int]:
    override_path = resolve_override_path(dest_path, base_dir=base_dir)
    if not override_path:
        return None
    validate_avatar_png(override_path, target_size=target_size)
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    temp_file = dest_path + ".override.tmp"
    shutil.copyfile(override_path, temp_file)
    os.replace(temp_file, dest_path)
    return os.path.getsize(dest_path)


def save_assets_report(
    entries: List[Dict[str, Any]],
    report_path: Optional[str] = None,
) -> str:
    target = os.path.abspath(report_path or os.path.join(REPO_ROOT, "tmp", "assets_report.json"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp_path = target + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp_path, target)
    return target


def format_avatar_image(
    im: Any,
    target_size: Tuple[int, int] = (256, 256),
    item_type: Optional[str] = None,
    reject_skewed: bool = False,
    source_url: str = "",
) -> Any:
    from PIL import Image, ImageOps

    rgba = im.convert("RGBA")
    if item_type == "CHARACTER":
        bbox = rgba.getchannel("A").getbbox()
        if not bbox:
            raise ValueError(f"Rejected empty transparent image from {source_url}")
        rgba = rgba.crop(bbox)
        w, h = rgba.size
        if min(w, h) < 128:
            raise ValueError(f"Rejected low-resolution CHARACTER image {w}x{h} (< 128px) from {source_url}")
        ratio = max(h / w, w / h)
        if ratio > 1.55:
            raise ValueError(
                f"Rejected non-portrait CHARACTER aspect ratio {w}x{h} (ratio {ratio:.2f} > 1.55) from {source_url}"
            )
        formatted = ImageOps.fit(
            rgba,
            target_size,
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.2),
        )
        if reject_skewed and is_skewed_zzz_card(formatted):
            raise ValueError(f"Rejected skewed ZZZ card image from {source_url}")
        if is_splash_or_faded_portrait(formatted):
            raise ValueError(f"Rejected splash or faded portrait image from {source_url}")
        return formatted

    w, h = rgba.size
    if max(w, h) < 128 or min(w, h) < 96:
        raise ValueError(
            f"Rejected low-resolution image {w}x{h} (expected max>=128, min>=96) from {source_url}"
        )
    contained = ImageOps.contain(rgba, target_size, method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", target_size, (0, 0, 0, 0))
    paste_x = (target_size[0] - contained.width) // 2
    paste_y = (target_size[1] - contained.height) // 2
    canvas.paste(contained, (paste_x, paste_y), contained)
    return canvas


def download_and_format_avatar(
    url: str,
    dest_path: str,
    target_size: Tuple[int, int] = (256, 256),
    referer: Optional[str] = None,
    reject_skewed: bool = False,
    item_type: Optional[str] = None,
    base_dir: Optional[str] = None,
    report: Optional[List[Dict[str, Any]]] = None,
) -> int:
    override_size = apply_avatar_override(dest_path, target_size=target_size, base_dir=base_dir)
    if override_size is not None:
        if report is not None:
            report.append({
                "target_path": dest_path,
                "source_url": "override",
                "orig_width": target_size[0],
                "orig_height": target_size[1],
                "status": "ok",
                "reason": "override",
            })
        return override_size
    try:
        from PIL import Image
    except ImportError as err:
        raise RuntimeError(
            "Pillow is required for download_and_format_avatar(). Install it with: pip install Pillow"
        ) from err
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    temp_file = dest_path + ".tmp"
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    orig_w: Optional[int] = None
    orig_h: Optional[int] = None
    try:
        request = urllib.request.Request(url, headers=headers)
        data = urlopen_with_retry(request, timeout=30)
        with open(temp_file, "wb") as file:
            file.write(data)
        with Image.open(temp_file) as opened:
            orig_w, orig_h = opened.size
            formatted = format_avatar_image(
                opened,
                target_size=target_size,
                item_type=item_type,
                reject_skewed=reject_skewed,
                source_url=url,
            )
            formatted.save(dest_path, format="PNG", optimize=True)
        if report is not None:
            report.append({
                "target_path": dest_path,
                "source_url": url,
                "orig_width": orig_w,
                "orig_height": orig_h,
                "status": "ok",
                "reason": "",
            })
    except Exception as err:
        if report is not None:
            report.append({
                "target_path": dest_path,
                "source_url": url,
                "orig_width": orig_w,
                "orig_height": orig_h,
                "status": "rejected",
                "reason": str(err),
            })
        raise
    finally:
        if os.path.exists(temp_file):
            os.remove(temp_file)
    return os.path.getsize(dest_path)
