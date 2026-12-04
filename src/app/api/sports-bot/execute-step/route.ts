import { NextRequest, NextResponse } from "next/server";
import { requireAuthorizedUser } from "@/lib/api-guard";
import { getSportsPool } from "@/lib/sports-db";
import { processSportsJobBatch } from "@/lib/sports-runner";

export const dynamic = "force-dynamic";

export async function POST(req: NextRequest) {
  const auth = await requireAuthorizedUser(req);
  if (!auth.authorized) {
    return auth.response;
  }

  try {
    const pool = getSportsPool();
    const res = await pool.query(
      "SELECT is_running, emergency_stop, last_heartbeat_at FROM bot_settings WHERE id = 1"
    );
    const row = res.rows[0];
    if (!row || !row.is_running || row.emergency_stop) {
      return NextResponse.json({ success: true, skipped: true, reason: "Bot is OFF or stopped" });
    }

    // Extract sessionToken from Authorization header or cookie so live edits work
    let sessionToken = req.cookies.get("justapedia_session")?.value || "";
    if (!sessionToken) {
      const ah = req.headers.get("Authorization") || req.headers.get("authorization") || "";
      if (ah.startsWith("Bearer ")) sessionToken = ah.slice(7).trim();
    }

    const result = await processSportsJobBatch(auth.session.sub, sessionToken, 10);
    return NextResponse.json({ success: true, ...result });
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: err?.message || "Step execution failed" },
      { status: 500 }
    );
  }
}
