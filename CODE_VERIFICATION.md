# Promo-code verification

## Policy

Only codes confirmed by an official HoYoverse/HoYoLAB source, a recognized `trusted_api` (Ennead), or a manual in-game check are published as `ACTIVE`, `STREAM`, or `NEW`. Community sources (Fandom MediaWiki, Reddit) are strictly **discovery-only**: all newly discovered community codes are quarantined in `quarantine_codes.json` (`QUARANTINE_CODES.md`) with `verification_status: unverified` and never receive `verified` automatically.

## Sync pipeline and Fail-Closed guarantees

- Promo-code synchronization runs independently via `.github/workflows/sync-codes.yml` every 3 hours (`python -m scripts.sync.sync_promocodes --scope codes`), isolated from banner updates.
- Scrapers (`fandom_parser.py`) retry DNS/network errors, HTTP `429`, and HTTP `5xx` with exponential backoff.
- On partial scraper failure (or `--no-scrape`), absence-based expiration is disabled with a `::warning::` annotation so active codes are never dropped accidentally.
- If all promo sources fail at once, the sync aborts with a non-zero exit code without overwriting `promocodes.json` or `quarantine_codes.json`.

## Automatic verification priority

Every `--scope codes` sync scans recent official texts:

1. **Official sources (primary):**
   - Genshin Impact in-game announcements (`getAnnList` / `getAnnContent`);
   - Honkai: Star Rail, Zenless Zone Zero, and Honkai Impact 3rd website news (`getContentList` / `getContent`);
   - Official HoYoLAB posts across all four games.
   A code is promoted automatically when its exact value appears in an official post and reward quantities are extracted cleanly.
2. **Trusted API (auxiliary):**
   - `https://api.ennead.cc/mihoyo/<game>/codes` confirms active codes and resolves fallback schedules without overriding official fields.
3. **Community discovery (quarantine only):**
   - Fandom/community candidates without official or `trusted_api` confirmation remain in `quarantine_codes.json` (`verified_at` is stripped) and notify Telegram for review.

## Manual in-game checks

`code_checks.json` stores the results of manual checks:

- `ok` — the code was redeemed successfully;
- `expired` — the game says the code has expired;
- `invalid` — the code is invalid or not recognized.

Apply checks locally:

```bash
python -m scripts.tools.apply_code_checks
python -m scripts.tools.apply_code_checks --list-pending
python -m scripts.tools.apply_code_checks --set 0 ABC123 ok
```

Or run the `Verify Promo Code` workflow (`verify-code.yml`), which updates `code_checks.json`, runs `--scope codes --no-scrape --no-verify`, validates via `lint_data --strict`, and pushes to `main` (which triggers `mirror-legacy.yml`). Applied codes receive `verification_status: verified` and `source_type: manual_in_game`.

## Permanent codes

All permanent codes are defined once in `permanent_codes.json` and shared by `sync_promocodes.py`, `lint_data.py`, and data-quality tests:

- Genshin Impact: `GENSHINGIFT`
- Honkai: Star Rail: `STARRAILGIFT`, `CREATIONNYMPH`, `FAREWELL`, `IFYOUAREREADINGTHIS`, `OMEGA`
- Zenless Zone Zero: `ZENLESSGIFT`
- Honkai Impact 3rd: `HONKAIGIFT`

## Quarantined candidates

See `quarantine_codes.json` and `QUARANTINE_CODES.md`. A quarantined candidate is published to `promocodes.json` only after an official source, `trusted_api`, or manual in-game check confirms it.
