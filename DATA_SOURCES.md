# GachaPoint Data Hub — sources, pipelines, and verification policy

## Publication and Fail-Closed policy

- Published datasets contain verified records confirmed by an official HoYoverse source, recognized trusted API, or verified manual in-game check.
- Data sources are structured into four tiers (in priority order):
  - `official`: direct in-game announcements (`getAnnList` / `getAnnContent`), official website news feeds (`getContentList` / `getContent`), HoYoLAB posts, HoYoWiki API (`sg-wiki-api-static.hoyolab.com`), and official social channels. Primary source of truth for banners, official codes, localized names, and icons.
  - `trusted_api`: auxiliary community API providers (`https://api.ennead.cc`) used to supplement schedules (including ZZZ `w_engines`) and active codes without overwriting already verified official fields.
  - `manual_in_game`: confirmed through manual in-game checks recorded in `code_checks.json` via `scripts/tools/apply_code_checks.py` or the `Verify Promo Code` workflow.
  - `community`: Fandom MediaWiki API and community trackers. Strictly **discovery-only** for promo codes (candidates go to `quarantine_codes.json` with `verification_status: unverified` and never become `verified` automatically) and **fallback-only** for catalog icons/localizations (including HI3, which is absent from HoYoWiki).
- Permanent promo codes are centralized in `permanent_codes.json` (status `PERMANENT`), exempt from expiration and protected from being overwritten by community entries.
- `CURRENT` and `ANNOUNCED` banners require `verification_status: verified`, calendar-consistent dates, valid `source_url`/`source_id`/`verified_at`, and catalog resolution in `game_catalog.json`.
- **Fail-Closed resilience:**
  - Scrapers and catalog clients use retries with exponential backoff on network/DNS errors, HTTP `429`, and HTTP `5xx`.
  - On partial source failure (or in `--no-scrape` mode), the pipeline emits a `::warning::` annotation, disables absence-based code expiration so surviving codes stay intact, and continues with healthy sources.
  - On total failure of all promo sources or critical banner parser failure, sync aborts with a non-zero exit code without overwriting existing JSON files.
  - Before writing any dataset, `validate_dataset_before_save()` checks minimum counts, schema integrity, and mandatory permanent codes, and mirrors updates to local Android app assets only when that directory exists locally.

## CI/CD Pipelines (`.github/workflows/`)

- `sync-codes.yml`: runs every 3 hours (`cron: '23 */3 * * *'`) and via `workflow_dispatch`. Executes `python -m scripts.sync.sync_promocodes --scope codes`, unit tests, and `lint_data --strict`, then commits and pushes promo dataset updates directly to `main` (with Telegram alert on failure).
- `sync-banners.yml`: runs daily (`cron: '17 6 * * *'`) and via `workflow_dispatch`. Executes `python -m scripts.sync.sync_promocodes --scope banners`, `apply_standard_pools --check`, `lint_data --strict`, and unit tests. Creates/updates a Pull Request into `main` on branch `sync/banners-schedule` with label `banners-sync` instead of pushing directly.
- `verify-code.yml`: manual `workflow_dispatch` workflow applying `code_checks.json` updates, normalizing promo data (`--scope codes --no-scrape --no-verify`), validating with `lint_data --strict`, and pushing to `main`.
- `mirror-legacy.yml`: triggered on `push` to `main`, `workflow_dispatch`, and successful `workflow_run` completions of `Sync Promo Codes` / `Verify Promo Code`. Mirrors `main` to `MenshovAnton/GachaPoint-Data` for legacy v0.3.2 clients.

## Official sources

### Genshin Impact

- In-game announcements (Event Wish & Event posts):
  - `https://sg-hk4e-api.hoyoverse.com/common/hk4e_global/announcement/api/getAnnList`
  - `https://sg-hk4e-api.hoyoverse.com/common/hk4e_global/announcement/api/getAnnContent`
- Website news & HoYoWiki API:
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/a1b1f9d3315447cc/getContent`
  - `https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/get_entry_page_list` (`x-rpc-wiki_app: genshin`)
- Human-readable site: `https://genshin.hoyoverse.com/en/news`

### Honkai: Star Rail

- Website news API (app id `113fe6d3b4514cdd`, channel `250`):
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/113fe6d3b4514cdd/getContentList`
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/113fe6d3b4514cdd/getContent`
- Official HoYoLAB & HoYoWiki API:
  - `https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList?gids=6&type=1&page_size=50&client_type=4`
  - `https://bbs-api-os.hoyolab.com/community/post/wapi/getPostFull?post_id=<id>`
  - `https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/get_entry_page_list` (`x-rpc-wiki_app: hsr`)
- In-game announcements:
  - `https://sg-hkrpg-api.hoyoverse.com/common/hkrpg_global/announcement/api/getAnnList`
- Human-readable site: `https://hsr.hoyoverse.com/en-us/news`

### Zenless Zone Zero

- Website news API (app id `3e9196a4b9274bd7`, channel `288`):
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/3e9196a4b9274bd7/getContentList`
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/3e9196a4b9274bd7/getContent`
- HoYoWiki API:
  - `https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/get_entry_page_list` (`x-rpc-wiki_app: zzz`)
  - `https://sg-wiki-api-static.hoyolab.com/hoyowiki/wapi/entry_page` (`x-rpc-wiki_app: zzz`)
- Human-readable site: `https://zenless.hoyoverse.com/en-us/news`

### Honkai Impact 3rd

- Website news API (app id `5fcd2aa439ca4aea`, channel `514`):
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/5fcd2aa439ca4aea/getContentList`
  - `https://sg-public-api-static.hoyoverse.com/content_v2_user/app/5fcd2aa439ca4aea/getContent`
- Fallback icon/langlink source (HI3 is not listed in HoYoWiki): `https://honkaiimpact3.fandom.com/api.php`
- Human-readable site: `https://honkaiimpact3.hoyoverse.com/global/en/news`

## Record metadata

| Field | Meaning |
| :--- | :--- |
| `source_url` | Official HoYoverse, HoYoLAB, official social post, or trusted API URL |
| `source_id` | Announcement/news ID used for audit |
| `source_type` | `official`, `trusted_api`, `manual_in_game` or `community` |
| `last_checked_at` | Last automatic verification attempt |
| `last_notified_at` | Last Telegram review notification for quarantined codes |
| `verification_status` | `verified`, `legacy`, or `unverified` |
| `verified_at` | UTC timestamp of the verification run |
| `expiry_confidence` | `official`, `estimated`, or `unknown` |

## Catalog automation and standard pools

- Entity ingestion (`scripts/tools/add_entity.py`) and bulk weapon sync (`scripts/tools/sync_weapons_catalog.py`) query HoYoWiki API (`sg-wiki-api-static.hoyolab.com`) first for official RU/EN names and icons, falling back to Fandom MediaWiki API with retries for missing items and Honkai Impact 3rd assets.
- **Avatar & icon standard (`avatars/{0,1,2,3}/`):**
  - All saved icons must be **256×256 PNG RGBA** (`download_and_format_avatar`).
  - **Character portraits (`type == "CHARACTER"`):** must strictly be close-up face/bust portraits without full-body splash art or gradient edge fade (`is_splash_or_faded_portrait`). Using HoYoWiki `header_img_url` for character portraits is forbidden.
  - **ZZZ agents (`game_type == 2`, `type == "CHARACTER"`):** skewed parallelogram card icons from HoYoWiki list `icon_url` are forbidden (`is_skewed_zzz_card` alpha-geometry check). Use Fandom square/bust portraits (`File:Agent <Name> Portrait.png`, `File:<Name> Portrait.png`, `File:Agent <Name> Icon.png`) with retry.
- Expected standard pools are stored in `standard_pools.json`:
  - Genshin: Wanderlust Invocation
  - HSR: Stellar Warp
  - ZZZ: Star-Studded Cast and An Outstanding Partner
  - HI3: Dorm Supply
- `python -m scripts.tools.apply_standard_pools --check` ensures `game_catalog.json` never drifts from `standard_pools.json`.

## Manual verification

1. Open the official source URL.
2. Confirm the version, phase, dates, featured entities, and reward quantities.
3. Set `verification_status: verified` and `verified_at`.
4. Run `python -m scripts.tools.lint_data --strict`, `python -m scripts.tools.apply_standard_pools --check`, and `python -m unittest discover -s tests`.
5. Do not publish a banner or code if no official, trusted API, or in-game source confirms it.
