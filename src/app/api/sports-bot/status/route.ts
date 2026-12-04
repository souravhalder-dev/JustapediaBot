import { NextRequest, NextResponse } from "next/server";
import { requireAuthorizedUser } from "@/lib/api-guard";
import { getSportsPool } from "@/lib/sports-db";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const auth = await requireAuthorizedUser(req);
  if (!auth.authorized) {
    return auth.response;
  }

  try {
    const { searchParams } = new URL(req.url);
    const sport = searchParams.get("sport") || "all";
    const search = (searchParams.get("search") || "").trim();

    const pool = getSportsPool();

    const [
      settingsRes,
      discoveredRes,
      monitoredRes,
      updatedRes,
      pendingRes,
      reviewRes,
      failedRes,
      sportStatsRes,
      sourcesRes,
      jobsRes,
      editsRes,
      logsRes,
    ] = await Promise.all([
      pool.query("SELECT * FROM bot_settings WHERE id = 1"),
      pool.query("SELECT COUNT(*)::int AS c FROM players"),
      pool.query("SELECT COUNT(*)::int AS c FROM players WHERE monitored = TRUE"),
      pool.query("SELECT COUNT(*)::int AS c FROM edit_history WHERE status = 'published'"),
      pool.query("SELECT COUNT(*)::int AS c FROM sync_jobs WHERE status IN ('pending', 'running')"),
      pool.query("SELECT COUNT(*)::int AS c FROM sync_jobs WHERE status = 'needs_review'"),
      pool.query("SELECT COUNT(*)::int AS c FROM failed_jobs WHERE resolved = FALSE"),
      pool.query(`
        SELECT s.slug, s.name,
               COUNT(DISTINCT p.id)::int AS players_count,
               COUNT(DISTINCT eh.id) FILTER (WHERE eh.status = 'published')::int AS edits_count
        FROM sports s
        LEFT JOIN players p ON p.sport_slug = s.slug
        LEFT JOIN edit_history eh ON eh.sport_slug = s.slug
        GROUP BY s.slug, s.name, s.id
        ORDER BY s.id
      `),
      pool.query(
        "SELECT slug, name, priority, requires_api_key, is_configured, total_requests, failed_requests, last_request_at FROM data_sources ORDER BY priority, id"
      ),
      pool.query(
        "SELECT * FROM sync_jobs WHERE status IN ('pending', 'running', 'needs_review', 'failed') ORDER BY priority DESC, created_at DESC LIMIT 40"
      ),
      pool.query("SELECT * FROM edit_history ORDER BY created_at DESC LIMIT 40"),
      pool.query("SELECT * FROM bot_activity_logs ORDER BY created_at DESC LIMIT 60"),
    ]);

    const pWhere: string[] = [];
    const pParams: any[] = [];
    if (sport && sport !== "all") {
      pParams.push(sport);
      pWhere.push(`sport_slug = $${pParams.length}`);
    }
    if (search) {
      pParams.push(`%${search}%`);
      pWhere.push(`full_name ILIKE $${pParams.length}`);
    }
    const whereSql = pWhere.length > 0 ? `WHERE ${pWhere.join(" AND ")}` : "";
    const playersRes = await pool.query(
      `SELECT id, justapedia_title, full_name, sport_slug, current_team_name, match_status, match_confidence, is_active, last_sync_at, last_edit_at
       FROM players ${whereSql} ORDER BY updated_at DESC LIMIT 50`,
      pParams
    );

    const settingsRow = settingsRes.rows[0] || null;

    return NextResponse.json({
      success: true,
      settings: settingsRow,
      metrics: {
        total_players_discovered: discoveredRes.rows[0]?.c ?? 0,
        total_players_monitored: monitoredRes.rows[0]?.c ?? 0,
        total_articles_updated: updatedRes.rows[0]?.c ?? 0,
        pending_updates: pendingRes.rows[0]?.c ?? 0,
        needs_review: reviewRes.rows[0]?.c ?? 0,
        failed_updates: failedRes.rows[0]?.c ?? 0,
        active_workers: settingsRow?.active_workers ?? 0,
        last_successful_sync: settingsRow?.last_successful_sync_at ?? null,
        total_api_requests: Number(settingsRow?.total_api_requests ?? 0),
      },
      sport_stats: sportStatsRes.rows,
      data_sources: sourcesRes.rows,
      players: playersRes.rows,
      jobs: jobsRes.rows,
      edits: editsRes.rows,
      logs: logsRes.rows,
    });
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to load Sports Bot status" },
      { status: 500 }
    );
  }
}
