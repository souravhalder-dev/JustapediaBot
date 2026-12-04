# Justapedia Universal Sports Statistics Bot — Production Deployment Guide

## Architecture Overview

1. **PostgreSQL Database (NeonDB)** — Persistent storage for 13 tables (`players`, `sports`, `teams`, `competitions`, `seasons`, `player_external_ids`, `player_statistics`, `data_sources`, `sync_jobs`, `edit_history`, `failed_jobs`, `bot_settings`, `bot_activity_logs`).
2. **Python FastAPI + Continuous Worker (`sports_bot/`)** — Handles MediaWiki discovery, multi-signal player matching (Wikidata QID + DOB + team + nationality), external sports API collection (MLB Stats API, NHL API, ESPN Public API, optional API-Football / CricAPI), validation, surgical `mwparserfromhell` infobox updates, and persistent ON/OFF worker loop.
3. **Next.js Admin Dashboard (`/bots/sports-stats-bot`)** — Protected by Justapedia Bot/Admin JWT authentication (`middleware.ts` + `requireAuthorizedUser`), providing BOT ON / BOT OFF / Emergency STOP controls, Dry-Run mode, Manual Approval queue, Edit History, Activity/Error logs, and sport-wise filtering.

## Environment Variables

Configure these securely in `.env.local` (never commit secrets):

- `DATABASE_URL` — PostgreSQL connection string (`postgresql://...?sslmode=require`)
- `JUSTAPEDIA_API_URL` — `https://justapedia.org/api.php`
- `JUSTAPEDIA_BOT_USERNAME` / `JUSTAPEDIA_BOT_PASSWORD` — (Optional) BotPassword credentials for headless continuous editing when no operator session cookie is passed
- `SPORTS_BOT_BACKEND_URL` — URL of the Python FastAPI service (default `http://127.0.0.1:8001`)
- `SPORTS_BOT_INTERNAL_SECRET` — Shared secret header (`X-Internal-Secret`) between Next.js and FastAPI
- `API_FOOTBALL_KEY` / `CRICAPI_KEY` / `THESPORTSDB_KEY` — (Optional) External API keys

## Running Locally

1. **Run PostgreSQL migrations**:
   ```bash
   python -c "from sports_bot.db.database import run_migrations; print(run_migrations())"
   ```
2. **Start the Python FastAPI + Continuous Worker**:
   ```bash
   uvicorn sports_bot.api.main:app --host 127.0.0.1 --port 8001
   ```
3. **Start Next.js**:
   ```bash
   npm run build && npm run start
   ```

## Docker Deployment (Recommended for 24/7 Continuous Worker)

```bash
docker compose up -d --build
```

The FastAPI service automatically runs migrations on startup and resumes continuous monitoring if `bot_settings.is_running = TRUE` and `emergency_stop = FALSE`.

## Safe Rollout Workflow

1. Open `/bots/sports-stats-bot` as an authorized Bot or Administrator user.
2. Ensure mode is **DRY RUN (Safe)** before enabling live edits.
3. Click **Scan New Players** or **BOT ON** to discover Justapedia sports articles and compute proposed diffs in `edit_history` (`dry_run = TRUE`).
4. Review diffs and any uncertain matches in **Queue & Review**.
5. Toggle mode to **LIVE PUBLISHING** only after verifying dry-run diffs.
