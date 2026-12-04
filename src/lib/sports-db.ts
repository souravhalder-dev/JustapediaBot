import { Pool } from "pg";

const globalForPg = globalThis as unknown as { __sportsPgPool?: Pool };

export function getSportsPool(): Pool {
  if (!globalForPg.__sportsPgPool) {
    const connectionString = process.env.DATABASE_URL;
    if (!connectionString) {
      throw new Error("DATABASE_URL is not configured.");
    }
    globalForPg.__sportsPgPool = new Pool({
      connectionString,
      ssl: { rejectUnauthorized: false },
      max: 5,
    });
  }
  return globalForPg.__sportsPgPool;
}

export async function forwardToSportsBackend(
  path: string,
  method: "GET" | "POST" = "GET",
  body?: unknown
): Promise<{ ok: boolean; status: number; data?: any; error?: string }> {
  const baseUrl = process.env.SPORTS_BOT_BACKEND_URL || "http://127.0.0.1:8001";
  const secret = process.env.SPORTS_BOT_INTERNAL_SECRET || "jp_sports_bot_internal_2026";
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    const res = await fetch(`${baseUrl}${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-Internal-Secret": secret,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
      cache: "no-store",
    });
    clearTimeout(timer);
    const data = await res.json().catch(() => null);
    return { ok: res.ok, status: res.status, data };
  } catch (err: any) {
    return { ok: false, status: 503, error: err?.message || "Sports Bot Python backend unreachable" };
  }
}
