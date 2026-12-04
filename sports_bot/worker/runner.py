"""Continuous PostgreSQL-backed worker with persistent ON/OFF state, adaptive polling, and restart recovery."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sports_bot.config import get_settings
from sports_bot.connectors.configurable_connectors import ConnectorRegistry
from sports_bot.db.database import get_conn
from sports_bot.editing.engine import apply_stats_update_to_wikitext
from sports_bot.matching.matcher import match_player_to_sources
from sports_bot.mediawiki.client import JustapediaClient
from sports_bot.mediawiki.discovery import discover_players_batch, parse_player_infobox
from sports_bot.validation.validator import validate_stats_records


def log_activity(
    level: str,
    stage: str,
    message: str,
    sport_slug: Optional[str] = None,
    player_title: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO bot_activity_logs (level, stage, sport_slug, player_title, message, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (level, stage, sport_slug, player_title, message, json.dumps(metadata) if metadata else None),
                )
    except Exception:
        pass


class SportsBotWorker:
    def __init__(self):
        self.settings = get_settings()
        self.registry = ConnectorRegistry()
        self.mw_client = JustapediaClient()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._discovery_tokens: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._is_loop_active = False

    def startup_recover(self) -> None:
        """Reset stale running jobs on startup and resume if bot_settings.is_running is TRUE."""
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE sync_jobs SET status = 'pending', started_at = NULL WHERE status = 'running'")
                cur.execute("UPDATE bot_settings SET active_workers = 0, updated_at = NOW() WHERE id = 1")
                cur.execute("SELECT is_running, emergency_stop, operator_username FROM bot_settings WHERE id = 1")
                row = cur.fetchone()
        if row and row["is_running"] and not row["emergency_stop"]:
            log_activity("info", "startup", "Restart recovery: Resuming continuous Sports Statistics Bot worker.")
            self._ensure_loop_running()

    def _ensure_loop_running(self) -> None:
        with self._lock:
            if self._is_loop_active and self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._is_loop_active = True
            self._thread = threading.Thread(target=self._worker_loop, daemon=True, name="sports-bot-worker")
            self._thread.start()

    def start(self, operator_username: str, dry_run: Optional[bool] = None, cookies: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        if cookies:
            self.mw_client = JustapediaClient(cookies=cookies)
        with get_conn() as conn:
            with conn.cursor() as cur:
                if dry_run is not None:
                    cur.execute(
                        """
                        UPDATE bot_settings
                        SET is_running = TRUE, emergency_stop = FALSE, dry_run = %s,
                            operator_username = %s, updated_at = NOW()
                        WHERE id = 1
                        """,
                        (dry_run, operator_username),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE bot_settings
                        SET is_running = TRUE, emergency_stop = FALSE,
                            operator_username = %s, updated_at = NOW()
                        WHERE id = 1
                        """,
                        (operator_username,),
                    )
        log_activity("success", "control", f"BOT ON activated by @{operator_username}.")
        self._ensure_loop_running()
        return {"success": True, "is_running": True}

    def stop(self, operator_username: str, emergency: bool = False) -> Dict[str, Any]:
        self._stop_event.set()
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE bot_settings
                    SET is_running = FALSE, emergency_stop = %s, active_workers = 0,
                        operator_username = %s, updated_at = NOW()
                    WHERE id = 1
                    """,
                    (emergency, operator_username),
                )
        msg = (
            f"EMERGENCY STOP triggered by @{operator_username}. All processing halted."
            if emergency
            else f"BOT OFF triggered by @{operator_username}. Queued state preserved."
        )
        log_activity("warn", "control", msg)
        return {"success": True, "is_running": False, "emergency_stop": emergency}

    def _should_continue(self) -> bool:
        if self._stop_event.is_set():
            return False
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT is_running, emergency_stop FROM bot_settings WHERE id = 1")
                row = cur.fetchone()
                return bool(row and row["is_running"] and not row["emergency_stop"])

    def _increment_api_requests(self, source_slug: Optional[str] = None, count: int = 1) -> None:
        try:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE bot_settings SET total_api_requests = total_api_requests + %s WHERE id = 1", (count,))
                    if source_slug:
                        cur.execute(
                            "UPDATE data_sources SET total_requests = total_requests + %s, last_request_at = NOW() WHERE slug = %s",
                            (count, source_slug),
                        )
        except Exception:
            pass

    def scan_new_players(self, sport_filter: Optional[str] = None, limit_per_sport: int = 10) -> int:
        """Discover eligible sports player articles on Justapedia and enqueue sync jobs."""
        with get_conn() as conn:
            with conn.cursor() as cur:
                if sport_filter:
                    cur.execute("SELECT * FROM sports WHERE enabled = TRUE AND slug = %s", (sport_filter,))
                else:
                    cur.execute("SELECT * FROM sports WHERE enabled = TRUE ORDER BY id")
                sports_rows = cur.fetchall()

        total_discovered = 0
        for sp in sports_rows:
            if self._stop_event.is_set():
                break
            slug = sp["slug"]
            templates = sp["infobox_templates"] or []
            categories = sp["discovery_categories"] or []
            try:
                players, self._discovery_tokens = discover_players_batch(
                    self.mw_client,
                    slug,
                    templates,
                    categories,
                    limit_per_source=limit_per_sport,
                    tokens=self._discovery_tokens,
                )
                self._increment_api_requests(count=len(players) + 1)
            except Exception as exc:
                log_activity("error", "discovery", f"Discovery failed for {slug}: {exc}", sport_slug=slug)
                continue

            with get_conn() as conn:
                with conn.cursor() as cur:
                    for p in players:
                        cur.execute(
                            """
                            INSERT INTO players (
                                justapedia_page_id, justapedia_title, normalized_name, full_name,
                                sport_id, sport_slug, infobox_template, wikidata_qid, nationality,
                                birth_date, current_team_name, career_teams, is_active, last_revid
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                            )
                            ON CONFLICT (justapedia_title) DO UPDATE SET
                                last_revid = EXCLUDED.last_revid,
                                current_team_name = COALESCE(EXCLUDED.current_team_name, players.current_team_name),
                                updated_at = NOW()
                            RETURNING id
                            """,
                            (
                                p.get("justapedia_page_id"),
                                p["justapedia_title"],
                                p["normalized_name"],
                                p["full_name"],
                                sp["id"],
                                slug,
                                p.get("infobox_template"),
                                p.get("wikidata_qid"),
                                p.get("nationality"),
                                p.get("birth_date"),
                                p.get("current_team_name"),
                                json.dumps(p.get("career_teams") or []),
                                p.get("is_active", True),
                                p.get("last_revid"),
                            ),
                        )
                        player_id = cur.fetchone()["id"]
                        total_discovered += 1

                        # Duplicate job prevention: only enqueue if no pending/running job exists
                        cur.execute(
                            "SELECT id FROM sync_jobs WHERE player_id = %s AND status IN ('pending', 'running') LIMIT 1",
                            (player_id,),
                        )
                        if not cur.fetchone():
                            prio = 8 if p.get("is_active", True) else 3
                            cur.execute(
                                """
                                INSERT INTO sync_jobs (player_id, justapedia_title, sport_slug, job_type, status, priority)
                                VALUES (%s, %s, %s, 'sync_stats', 'pending', %s)
                                """,
                                (player_id, p["justapedia_title"], slug, prio),
                            )
                    cur.execute("UPDATE bot_settings SET last_discovery_at = NOW() WHERE id = 1")

        log_activity("info", "discovery", f"Scanned Justapedia and discovered/refreshed {total_discovered} player articles.")
        return total_discovered

    def enqueue_all_monitored_players(self) -> int:
        queued = 0
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, justapedia_title, sport_slug, is_active FROM players WHERE monitored = TRUE")
                for row in cur.fetchall():
                    cur.execute(
                        "SELECT id FROM sync_jobs WHERE player_id = %s AND status IN ('pending', 'running') LIMIT 1",
                        (row["id"],),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            """
                            INSERT INTO sync_jobs (player_id, justapedia_title, sport_slug, job_type, status, priority)
                            VALUES (%s, %s, %s, 'sync_stats', 'pending', %s)
                            """,
                            (row["id"], row["justapedia_title"], row["sport_slug"], 8 if row["is_active"] else 4),
                        )
                        queued += 1
        log_activity("info", "queue", f"Enqueued {queued} monitored players for statistics sync.")
        return queued

    def retry_failed_jobs(self) -> int:
        retried = 0
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE sync_jobs SET status = 'pending', error_message = NULL, scheduled_at = NOW()
                    WHERE status = 'failed' AND attempts < max_attempts + 2
                    RETURNING id
                    """
                )
                retried = len(cur.fetchall())
                cur.execute("UPDATE failed_jobs SET resolved = TRUE, resolved_at = NOW() WHERE resolved = FALSE")
        log_activity("info", "queue", f"Re-queued {retried} failed jobs for retry.")
        return retried

    def process_single_job(self, job: Dict[str, Any]) -> None:
        job_id = job["id"]
        player_id = job["player_id"]
        title = job["justapedia_title"]
        sport_slug = job["sport_slug"]

        try:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM players WHERE id = %s", (player_id,))
                    player = cur.fetchone()
                    cur.execute("SELECT dry_run, operator_username FROM bot_settings WHERE id = 1")
                    cfg = cur.fetchone()

            if not player:
                raise RuntimeError("Player record not found")

            # 1. Fetch live page from Justapedia
            page = self.mw_client.get_page(title)
            self._increment_api_requests(count=1)
            if not page.get("exists"):
                raise RuntimeError(f"Justapedia page '{title}' does not exist")

            parsed = parse_player_infobox(page["title"], page["wikitext"])
            existing_stats = parsed.get("existing_stats", {}) if parsed else {}

            # 2. Match player if not yet matched
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM player_external_ids WHERE player_id = %s", (player_id,))
                    ext_ids = cur.fetchall()

            if not ext_ids:
                match_res = match_player_to_sources(dict(player), self.registry)
                self._increment_api_requests("wikidata", 1)
                if match_res["status"] == "needs_review":
                    with get_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                "UPDATE players SET match_status = 'needs_review', match_confidence = %s, wikidata_qid = COALESCE(%s, wikidata_qid) WHERE id = %s",
                                (match_res["confidence"], match_res.get("wikidata_qid"), player_id),
                            )
                            cur.execute(
                                """
                                UPDATE sync_jobs
                                SET status = 'needs_review', match_candidates = %s::jsonb,
                                    error_message = 'Uncertain player match: requires manual review'
                                WHERE id = %s
                                """,
                                (json.dumps(match_res["review_candidates"]), job_id),
                            )
                    log_activity("warn", "matching", f"Uncertain match for '{title}' sent to review queue.", sport_slug, title)
                    return

                if match_res["status"] == "unmatched" or not match_res["matches"]:
                    with get_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute("UPDATE players SET match_status = 'unmatched', last_sync_at = NOW() WHERE id = %s", (player_id,))
                            cur.execute("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = %s", (job_id,))
                    return

                # Save verified external IDs
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        for m in match_res["matches"]:
                            cur.execute(
                                """
                                INSERT INTO player_external_ids (player_id, source_slug, external_id, source_url, confidence, verified)
                                VALUES (%s, %s, %s, %s, %s, TRUE)
                                ON CONFLICT (player_id, source_slug) DO UPDATE SET
                                    external_id = EXCLUDED.external_id,
                                    confidence = EXCLUDED.confidence
                                """,
                                (player_id, m["source_slug"], m["external_id"], m.get("source_url"), m["confidence"]),
                            )
                        cur.execute(
                            "UPDATE players SET match_status = 'matched', match_confidence = %s, wikidata_qid = COALESCE(%s, wikidata_qid) WHERE id = %s",
                            (match_res["confidence"], match_res.get("wikidata_qid"), player_id),
                        )
                        cur.execute("SELECT * FROM player_external_ids WHERE player_id = %s", (player_id,))
                        ext_ids = cur.fetchall()

            # 3. Collect stats from matched external connectors
            all_records = []
            for ext in ext_ids:
                conn_obj = self.registry.get_connector_by_slug(ext["source_slug"])
                if not conn_obj:
                    continue
                try:
                    recs = conn_obj.fetch_player_stats(ext["external_id"], sport_slug)
                    self._increment_api_requests(ext["source_slug"], 1)
                    all_records.extend(recs)
                except Exception as exc:
                    log_activity("warn", "collect", f"Connector {ext['source_slug']} error for '{title}': {exc}", sport_slug, title)

            # 4. Validate stats
            is_valid, valid_recs, issues, needs_review = validate_stats_records(all_records, existing_stats)
            if not is_valid:
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE players SET last_sync_at = NOW() WHERE id = %s", (player_id,))
                        cur.execute("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = %s", (job_id,))
                return

            # Persist statistics to PostgreSQL
            with get_conn() as conn:
                with conn.cursor() as cur:
                    for rec in valid_recs:
                        cur.execute(
                            """
                            SELECT current_stats FROM player_statistics
                            WHERE player_id = %s AND scope = %s AND season_label = %s AND competition_name = %s AND team_name = %s
                            """,
                            (player_id, rec.scope, rec.season_label, rec.competition_name, rec.team_name),
                        )
                        prev_row = cur.fetchone()
                        prev_stats = prev_row["current_stats"] if prev_row else {}
                        cur.execute(
                            """
                            INSERT INTO player_statistics (
                                player_id, sport_slug, scope, season_label, competition_name, team_name,
                                previous_stats, current_stats, source_provider, source_url, retrieved_at, updated_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, NOW(), NOW())
                            ON CONFLICT (player_id, scope, season_label, competition_name, team_name) DO UPDATE SET
                                previous_stats = player_statistics.current_stats,
                                current_stats = EXCLUDED.current_stats,
                                source_provider = EXCLUDED.source_provider,
                                source_url = EXCLUDED.source_url,
                                retrieved_at = NOW(),
                                updated_at = NOW()
                            """,
                            (
                                player_id, sport_slug, rec.scope, rec.season_label, rec.competition_name, rec.team_name,
                                json.dumps(prev_stats), json.dumps(rec.stats), rec.source_provider, rec.source_url,
                            ),
                        )

            # 5. Generate surgical wikitext edit
            edit_plan = apply_stats_update_to_wikitext(page["title"], page["wikitext"], sport_slug, valid_recs)
            if not edit_plan["changed"]:
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE players SET last_sync_at = NOW() WHERE id = %s", (player_id,))
                        cur.execute("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = %s", (job_id,))
                        cur.execute("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1")
                return

            # If flagged for human review due to anomaly
            if needs_review:
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE sync_jobs
                            SET status = 'needs_review', proposed_diff = %s, proposed_summary = %s,
                                proposed_stats = %s::jsonb, source_provider = %s, source_url = %s,
                                error_message = %s
                            WHERE id = %s
                            """,
                            (
                                edit_plan["diff"], edit_plan["edit_summary"],
                                json.dumps(edit_plan["changed_fields"]), edit_plan["source_provider"],
                                edit_plan["source_url"], "; ".join(issues), job_id,
                            ),
                        )
                log_activity("warn", "validation", f"Conflict/anomaly flagged for human review on '{title}'.", sport_slug, title)
                return

            dry_run = bool(cfg["dry_run"]) if cfg else True
            operator = cfg["operator_username"] if cfg else None

            if dry_run:
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO edit_history (
                                player_id, justapedia_title, justapedia_page_id, sport_slug,
                                old_revid, edit_summary, changed_fields, source_provider, source_url,
                                dry_run, status, operator_username
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, TRUE, 'dry_run', %s)
                            """,
                            (
                                player_id, page["title"], page["pageid"], sport_slug,
                                page["revid"], edit_plan["edit_summary"], json.dumps(edit_plan["changed_fields"]),
                                edit_plan["source_provider"], edit_plan["source_url"], operator,
                            ),
                        )
                        cur.execute(
                            """
                            UPDATE sync_jobs
                            SET status = 'completed', proposed_diff = %s, proposed_summary = %s,
                                source_provider = %s, source_url = %s, completed_at = NOW()
                            WHERE id = %s
                            """,
                            (edit_plan["diff"], edit_plan["edit_summary"], edit_plan["source_provider"], edit_plan["source_url"], job_id),
                        )
                        cur.execute("UPDATE players SET last_sync_at = NOW() WHERE id = %s", (player_id,))
                        cur.execute("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1")
                log_activity("info", "dry_run", f"[DRY RUN] Computed stats update for '{title}' ({len(edit_plan['changed_fields'])} fields).", sport_slug, title)
            else:
                # Live MediaWiki edit
                edit_res = self.mw_client.edit_page(
                    title=page["title"],
                    text=edit_plan["new_wikitext"],
                    summary=edit_plan["edit_summary"],
                    basetimestamp=page.get("timestamp"),
                )
                new_revid = edit_res.get("newrevid")
                diff_url = f"https://justapedia.org/index.php?title={page['title'].replace(' ', '_')}&diff={new_revid}&oldid={page['revid']}" if new_revid else None
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO edit_history (
                                player_id, justapedia_title, justapedia_page_id, sport_slug,
                                old_revid, new_revid, diff_url, edit_summary, changed_fields,
                                source_provider, source_url, dry_run, status, operator_username
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, FALSE, 'published', %s)
                            """,
                            (
                                player_id, page["title"], page["pageid"], sport_slug,
                                page["revid"], new_revid, diff_url, edit_plan["edit_summary"],
                                json.dumps(edit_plan["changed_fields"]), edit_plan["source_provider"],
                                edit_plan["source_url"], operator,
                            ),
                        )
                        cur.execute("UPDATE players SET last_sync_at = NOW(), last_edit_at = NOW(), last_revid = %s WHERE id = %s", (new_revid or page["revid"], player_id))
                        cur.execute("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = %s", (job_id,))
                        cur.execute("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1")
                log_activity("success", "edit", f"Published stats update on '{title}' (rev {new_revid}).", sport_slug, title)
                time.sleep(self.settings.sports_bot_edit_delay_seconds)

        except Exception as exc:
            err_msg = str(exc)
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE sync_jobs SET status = 'failed', attempts = attempts + 1, error_message = %s WHERE id = %s",
                        (err_msg, job_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO failed_jobs (sync_job_id, player_id, justapedia_title, sport_slug, stage, error_type, error_message)
                        VALUES (%s, %s, %s, %s, 'sync_stats', %s, %s)
                        """,
                        (job_id, player_id, title, sport_slug, type(exc).__name__, err_msg),
                    )
            log_activity("error", "worker", f"Failed processing '{title}': {err_msg}", sport_slug, title)

    def _worker_loop(self) -> None:
        last_discovery_ts = 0.0
        try:
            while self._should_continue():
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE bot_settings SET last_heartbeat_at = NOW() WHERE id = 1")
                        cur.execute("SELECT poll_interval_seconds, discovery_interval_seconds, max_concurrent_workers FROM bot_settings WHERE id = 1")
                        cfg = cur.fetchone() or {"poll_interval_seconds": 15, "discovery_interval_seconds": 300, "max_concurrent_workers": 4}

                # Periodic player discovery
                now_mono = time.monotonic()
                if now_mono - last_discovery_ts >= cfg["discovery_interval_seconds"]:
                    if self._should_continue():
                        self.scan_new_players(limit_per_sport=5)
                        last_discovery_ts = time.monotonic()

                # Claim pending batch
                batch: List[Dict[str, Any]] = []
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE sync_jobs SET status = 'running', started_at = NOW()
                            WHERE id IN (
                                SELECT id FROM sync_jobs
                                WHERE status = 'pending'
                                ORDER BY priority DESC, scheduled_at ASC
                                LIMIT %s
                                FOR UPDATE SKIP LOCKED
                            )
                            RETURNING *
                            """,
                            (cfg["max_concurrent_workers"],),
                        )
                        batch = cur.fetchall()

                if batch and self._should_continue():
                    with get_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute("UPDATE bot_settings SET active_workers = %s WHERE id = 1", (len(batch),))
                    with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                        futures = [pool.submit(self.process_single_job, job) for job in batch]
                        for fut in as_completed(futures):
                            fut.result()
                    with get_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute("UPDATE bot_settings SET active_workers = 0 WHERE id = 1")
                else:
                    # Adaptive polling sleep (interruptible)
                    sleep_sec = max(5, cfg["poll_interval_seconds"])
                    for _ in range(sleep_sec * 2):
                        if not self._should_continue():
                            break
                        time.sleep(0.5)
        finally:
            self._is_loop_active = False
            try:
                with get_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE bot_settings SET active_workers = 0 WHERE id = 1")
            except Exception:
                pass


worker_instance = SportsBotWorker()
