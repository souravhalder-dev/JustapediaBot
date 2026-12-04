"""FastAPI control & monitoring API for Justapedia Universal Sports Statistics Bot."""
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from sports_bot.config import get_settings
from sports_bot.db.database import get_conn, run_migrations
from sports_bot.worker.runner import log_activity, worker_instance


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_migrations()
    worker_instance.startup_recover()
    yield
    if worker_instance._is_loop_active:
        worker_instance._stop_event.set()


app = FastAPI(title="Justapedia Universal Sports Statistics Bot API", version="1.0.0", lifespan=lifespan)


def verify_internal_secret(x_internal_secret: Optional[str] = Header(default=None)) -> None:
    expected = get_settings().sports_bot_internal_secret
    if not x_internal_secret or x_internal_secret != expected:
        raise HTTPException(status_code=401, detail="Unauthorized internal API access")


class ControlRequest(BaseModel):
    action: str  # bot_on, bot_off, emergency_stop, full_scan, scan_new, sync_all, retry_failed, set_dry_run, approve_job, reject_job
    operator_username: str = "Admin"
    dry_run: Optional[bool] = None
    sport_slug: Optional[str] = None
    job_id: Optional[int] = None
    cookies: Optional[Dict[str, str]] = None


@app.get("/health")
def health():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT is_running, emergency_stop, active_workers, last_heartbeat_at FROM bot_settings WHERE id = 1")
            row = cur.fetchone()
    return {"ok": True, "bot": row}


@app.get("/status", dependencies=[Depends(verify_internal_secret)])
def get_status(sport: Optional[str] = None, search: Optional[str] = None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bot_settings WHERE id = 1")
            settings_row = cur.fetchone()

            cur.execute("SELECT COUNT(*) AS c FROM players")
            total_discovered = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM players WHERE monitored = TRUE")
            total_monitored = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM edit_history WHERE status = 'published'")
            total_updated = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM sync_jobs WHERE status IN ('pending', 'running')")
            pending_updates = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM sync_jobs WHERE status = 'needs_review'")
            review_count = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM failed_jobs WHERE resolved = FALSE")
            failed_updates = cur.fetchone()["c"]

            cur.execute(
                """
                SELECT s.slug, s.name,
                       COUNT(DISTINCT p.id) AS players_count,
                       COUNT(DISTINCT eh.id) FILTER (WHERE eh.status = 'published') AS edits_count
                FROM sports s
                LEFT JOIN players p ON p.sport_slug = s.slug
                LEFT JOIN edit_history eh ON eh.sport_slug = s.slug
                GROUP BY s.slug, s.name, s.id
                ORDER BY s.id
                """
            )
            sport_stats = cur.fetchall()

            cur.execute("SELECT slug, name, priority, requires_api_key, is_configured, total_requests, failed_requests, last_request_at FROM data_sources ORDER BY priority, id")
            sources = cur.fetchall()

            # Recent players
            p_where = []
            p_params = []
            if sport and sport != "all":
                p_where.append("sport_slug = %s")
                p_params.append(sport)
            if search:
                p_where.append("full_name ILIKE %s")
                p_params.append(f"%{search}%")
            where_sql = ("WHERE " + " AND ".join(p_where)) if p_where else ""
            cur.execute(
                f"SELECT id, justapedia_title, full_name, sport_slug, current_team_name, match_status, match_confidence, is_active, last_sync_at, last_edit_at FROM players {where_sql} ORDER BY updated_at DESC LIMIT 50",
                tuple(p_params),
            )
            players = cur.fetchall()

            cur.execute("SELECT * FROM sync_jobs WHERE status IN ('pending', 'running', 'needs_review', 'failed') ORDER BY priority DESC, created_at DESC LIMIT 40")
            jobs = cur.fetchall()

            cur.execute("SELECT * FROM edit_history ORDER BY created_at DESC LIMIT 40")
            edits = cur.fetchall()

            cur.execute("SELECT * FROM bot_activity_logs ORDER BY created_at DESC LIMIT 60")
            logs = cur.fetchall()

    return {
        "settings": settings_row,
        "metrics": {
            "total_players_discovered": total_discovered,
            "total_players_monitored": total_monitored,
            "total_articles_updated": total_updated,
            "pending_updates": pending_updates,
            "needs_review": review_count,
            "failed_updates": failed_updates,
            "active_workers": settings_row["active_workers"] if settings_row else 0,
            "last_successful_sync": settings_row["last_successful_sync_at"] if settings_row else None,
            "total_api_requests": settings_row["total_api_requests"] if settings_row else 0,
        },
        "sport_stats": sport_stats,
        "data_sources": sources,
        "players": players,
        "jobs": jobs,
        "edits": edits,
        "logs": logs,
    }


@app.post("/control", dependencies=[Depends(verify_internal_secret)])
def control_bot(req: ControlRequest):
    act = req.action.lower()
    if act == "bot_on":
        return worker_instance.start(req.operator_username, dry_run=req.dry_run, cookies=req.cookies)
    if act == "bot_off":
        return worker_instance.stop(req.operator_username, emergency=False)
    if act == "emergency_stop":
        return worker_instance.stop(req.operator_username, emergency=True)
    if act == "set_dry_run":
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE bot_settings SET dry_run = %s, updated_at = NOW() WHERE id = 1", (bool(req.dry_run),))
        log_activity("info", "control", f"Dry-run mode set to {bool(req.dry_run)} by @{req.operator_username}.")
        return {"success": True, "dry_run": bool(req.dry_run)}
    if act == "scan_new":
        count = worker_instance.scan_new_players(sport_filter=req.sport_slug, limit_per_sport=8)
        return {"success": True, "discovered": count}
    if act == "full_scan":
        count = worker_instance.scan_new_players(sport_filter=req.sport_slug, limit_per_sport=20)
        return {"success": True, "discovered": count}
    if act == "sync_all":
        queued = worker_instance.enqueue_all_monitored_players()
        return {"success": True, "queued": queued}
    if act == "retry_failed":
        retried = worker_instance.retry_failed_jobs()
        return {"success": True, "retried": retried}
    if act == "approve_job" and req.job_id:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE sync_jobs SET status = 'pending', error_message = NULL WHERE id = %s", (req.job_id,))
        log_activity("success", "review", f"Job #{req.job_id} approved by @{req.operator_username}.")
        return {"success": True}
    if act == "reject_job" and req.job_id:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE sync_jobs SET status = 'cancelled' WHERE id = %s", (req.job_id,))
        log_activity("warn", "review", f"Job #{req.job_id} rejected by @{req.operator_username}.")
        return {"success": True}
    raise HTTPException(status_code=400, detail=f"Unsupported action: {req.action}")
