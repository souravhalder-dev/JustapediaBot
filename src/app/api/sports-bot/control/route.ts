import { NextRequest, NextResponse } from "next/server";
import { requireAuthorizedUser } from "@/lib/api-guard";
import { forwardToSportsBackend, getSportsPool } from "@/lib/sports-db";
import { enqueueAllSportsPlayers, processSportsJobBatch, runSportsDiscovery } from "@/lib/sports-runner";

export const dynamic = "force-dynamic";

const ALLOWED_ACTIONS = new Set([
  "bot_on",
  "bot_off",
  "emergency_stop",
  "set_dry_run",
  "full_scan",
  "scan_new",
  "sync_all",
  "retry_failed",
  "approve_job",
  "reject_job",
]);

export async function POST(req: NextRequest) {
  const auth = await requireAuthorizedUser(req);
  if (!auth.authorized) {
    return auth.response;
  }

  try {
    const body = await req.json();
    const action = String(body?.action || "").toLowerCase();
    if (!ALLOWED_ACTIONS.has(action)) {
      return NextResponse.json({ success: false, error: "Invalid control action" }, { status: 400 });
    }

    const operator = auth.session.sub;
    const pool = getSportsPool();

    // Always persist state changes in PostgreSQL first so ON/OFF/STOP/DryRun survive even if worker restarts
    if (action === "bot_on") {
      await pool.query(
        "UPDATE bot_settings SET is_running = TRUE, emergency_stop = FALSE, operator_username = $1, updated_at = NOW() WHERE id = 1",
        [operator]
      );
    } else if (action === "bot_off") {
      await pool.query(
        "UPDATE bot_settings SET is_running = FALSE, emergency_stop = FALSE, active_workers = 0, operator_username = $1, updated_at = NOW() WHERE id = 1",
        [operator]
      );
    } else if (action === "emergency_stop") {
      await pool.query(
        "UPDATE bot_settings SET is_running = FALSE, emergency_stop = TRUE, active_workers = 0, operator_username = $1, updated_at = NOW() WHERE id = 1",
        [operator]
      );
    } else if (action === "set_dry_run") {
      await pool.query(
        "UPDATE bot_settings SET dry_run = $1, operator_username = $2, updated_at = NOW() WHERE id = 1",
        [Boolean(body?.dry_run), operator]
      );
    } else if (action === "approve_job" && body?.job_id) {
      await pool.query("UPDATE sync_jobs SET status = 'pending', error_message = NULL WHERE id = $1", [
        Number(body.job_id),
      ]);
    } else if (action === "reject_job" && body?.job_id) {
      await pool.query("UPDATE sync_jobs SET status = 'cancelled' WHERE id = $1", [Number(body.job_id)]);
    } else if (action === "retry_failed") {
      await pool.query("UPDATE sync_jobs SET status = 'pending', error_message = NULL WHERE status = 'failed'");
      await pool.query("UPDATE failed_jobs SET resolved = TRUE, resolved_at = NOW() WHERE resolved = FALSE");
    }

    // Forward to Python FastAPI worker backend if running
    const backendRes = await forwardToSportsBackend("/control", "POST", {
      action,
      operator_username: operator,
      dry_run: body?.dry_run,
      sport_slug: body?.sport_slug,
      job_id: body?.job_id,
      cookies: action === "bot_on" ? auth.session.cookies : undefined,
    });

    if (!backendRes.ok) {
      let sessionToken = req.cookies.get("justapedia_session")?.value || "";
      if (!sessionToken) {
        const ah = req.headers.get("Authorization") || req.headers.get("authorization") || "";
        if (ah.startsWith("Bearer ")) sessionToken = ah.slice(7).trim();
      }

      if (action === "scan_new") {
        const discovered = await runSportsDiscovery(body?.sport_slug || null, 4);
        return NextResponse.json({ success: true, action, backend_synced: false, discovered });
      }
      if (action === "full_scan") {
        const discovered = await runSportsDiscovery(body?.sport_slug || null, 8);
        return NextResponse.json({ success: true, action, backend_synced: false, discovered });
      }
      if (action === "sync_all") {
        const queued = await enqueueAllSportsPlayers();
        return NextResponse.json({ success: true, action, backend_synced: false, queued });
      }
      if (action === "bot_on") {
        await pool.query(
          "INSERT INTO bot_activity_logs (level, stage, message) VALUES ('success', 'control', $1)",
          [`BOT ON activated by @${operator} (Serverless runner active).`]
        );
        const batch = await processSportsJobBatch(operator, sessionToken, 2);
        return NextResponse.json({ success: true, action, backend_synced: false, batch });
      }
      if (action === "bot_off" || action === "emergency_stop") {
        await pool.query(
          "INSERT INTO bot_activity_logs (level, stage, message) VALUES ('warn', 'control', $1)",
          [`${action === "emergency_stop" ? "EMERGENCY STOP" : "BOT OFF"} triggered by @${operator}.`]
        );
      }
    }

    return NextResponse.json({
      success: true,
      action,
      backend_synced: backendRes.ok,
      backend: backendRes.data || null,
    });
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to execute control action" },
      { status: 500 }
    );
  }
}
