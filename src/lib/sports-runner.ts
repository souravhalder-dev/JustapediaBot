import { executeBridgeRequest } from "./justapedia-bridge";
import { executeJustapediaEdit } from "./save-engine";
import { getSportsPool } from "./sports-db";

const JUSTAPEDIA_API = "https://justapedia.org/api.php";

const INFOBOX_TO_SPORT: Record<string, string> = {
  "infobox football biography": "football",
  "infobox soccer biography": "football",
  "infobox cricketer": "cricket",
  "infobox basketball biography": "basketball",
  "infobox baseball biography": "baseball",
  "infobox mlb player": "baseball",
  "infobox nfl biography": "american-football",
  "infobox nfl player": "american-football",
  "infobox college football player": "american-football",
  "infobox tennis biography": "tennis",
  "infobox rugby biography": "rugby",
  "infobox rugby league biography": "rugby",
  "infobox ice hockey player": "ice-hockey",
  "infobox volleyball biography": "volleyball",
  "infobox volleyball player": "volleyball",
};

async function mwGet(params: Record<string, string>): Promise<any> {
  const sp = new URLSearchParams({ ...params, format: "json" });
  try {
    const res = await fetch(`${JUSTAPEDIA_API}?${sp.toString()}`, {
      headers: {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        Accept: "application/json",
      },
      cache: "no-store",
    });
    if (res.ok) {
      const json = await res.json();
      if (json?.query) return json;
    }
  } catch {
    // fallback to bridge
  }
  const br = await executeBridgeRequest<any>({ method: "GET", params: { ...params, format: "json" } });
  return br.data;
}

function cleanWikiVal(raw: string): string {
  return raw
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<ref[^>]*>[\s\S]*?<\/ref>/gi, "")
    .replace(/<ref[^/]*\/>/gi, "")
    .replace(/\[\[(?:[^|\]]+\|)?([^\]]+)\]\]/g, "$1")
    .replace(/\{\{[^}]+\}\}/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function extractBirthDate(raw: string): string | null {
  const m = raw.match(/\{\{\s*birth[ _]date(?: and age)?\s*\|(?:df=y(?:es)?\||mf=y(?:es)?\|)?(\d{4})\|(\d{1,2})\|(\d{1,2})/i);
  if (m) {
    return `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}`;
  }
  const iso = raw.match(/\b(\d{4}-\d{2}-\d{2})\b/);
  return iso ? iso[1] : null;
}

function extractInfoboxBlock(wikitext: string): { templateName: string; sportSlug: string; rawBlock: string; startIdx: number; endIdx: number } | null {
  const lower = wikitext.toLowerCase();
  const idx = lower.indexOf("{{infobox");
  if (idx === -1) return null;

  let depth = 0;
  let endIdx = -1;
  for (let i = idx; i < wikitext.length - 1; i++) {
    if (wikitext[i] === "{" && wikitext[i + 1] === "{") {
      depth++;
      i++;
    } else if (wikitext[i] === "}" && wikitext[i + 1] === "}") {
      depth--;
      i++;
      if (depth === 0) {
        endIdx = i + 1;
        break;
      }
    }
  }
  if (endIdx === -1) return null;

  const rawBlock = wikitext.slice(idx, endIdx);
  const nameMatch = rawBlock.match(/^\{\{\s*([^|\n}]+)/);
  if (!nameMatch) return null;
  const tplName = nameMatch[1].replace(/<!--[\s\S]*?-->/g, "").trim();
  const normName = tplName.toLowerCase().replace(/_/g, " ");
  const sportSlug = INFOBOX_TO_SPORT[normName];
  if (!sportSlug) return null;

  return { templateName: tplName, sportSlug, rawBlock, startIdx: idx, endIdx };
}

function parseInfoboxParams(rawBlock: string): Record<string, string> {
  const params: Record<string, string> = {};
  const inner = rawBlock.slice(2, -2);
  let depth = 0;
  let cur = "";
  const parts: string[] = [];
  for (let i = 0; i < inner.length; i++) {
    const ch = inner[i];
    const next = inner[i + 1] || "";
    if ((ch === "{" && next === "{") || (ch === "[" && next === "[")) {
      depth++;
      cur += ch + next;
      i++;
      continue;
    }
    if ((ch === "}" && next === "}") || (ch === "]" && next === "]")) {
      depth = Math.max(0, depth - 1);
      cur += ch + next;
      i++;
      continue;
    }
    if (ch === "|" && depth === 0) {
      parts.push(cur);
      cur = "";
    } else {
      cur += ch;
    }
  }
  if (cur.trim()) parts.push(cur);

  for (const part of parts.slice(1)) {
    const eq = part.indexOf("=");
    if (eq > 0) {
      const k = part.slice(0, eq).trim().toLowerCase();
      const v = part.slice(eq + 1).trim();
      params[k] = v;
    }
  }
  return params;
}

async function logActivity(level: string, stage: string, message: string, sportSlug?: string, playerTitle?: string) {
  try {
    const pool = getSportsPool();
    await pool.query(
      "INSERT INTO bot_activity_logs (level, stage, sport_slug, player_title, message) VALUES ($1, $2, $3, $4, $5)",
      [level, stage, sportSlug || null, playerTitle || null, message]
    );
  } catch {
    // ignore
  }
}

/**
 * Discover eligible sports player articles on Justapedia and enqueue sync jobs in PostgreSQL.
 */
export async function runSportsDiscovery(sportFilter?: string | null, limitPerSport: number = 10): Promise<number> {
  const pool = getSportsPool();
  const [sportsRes, cfgRes] = await Promise.all([
    sportFilter && sportFilter !== "all"
      ? pool.query("SELECT * FROM sports WHERE enabled = TRUE AND slug = $1", [sportFilter])
      : pool.query("SELECT * FROM sports WHERE enabled = TRUE ORDER BY id"),
    pool.query("SELECT config FROM bot_settings WHERE id = 1"),
  ]);

  const savedConfig = (cfgRes.rows[0]?.config || {}) as Record<string, any>;
  const tokens: Record<string, string> = { ...(savedConfig.discovery_tokens || {}) };
  let totalDiscovered = 0;

  // Run sport discovery in parallel for high throughput
  await Promise.allSettled(
    sportsRes.rows.map(async (sp) => {
      const templates: string[] = Array.isArray(sp.infobox_templates) ? sp.infobox_templates : [];
      const seen = new Set<string>();
      const titles: string[] = [];

      for (const tpl of templates.slice(0, 1)) {
        try {
          const eiParams: Record<string, string> = {
            action: "query",
            list: "embeddedin",
            eititle: tpl.startsWith("Template:") ? tpl : `Template:${tpl}`,
            einamespace: "0",
            eilimit: String(limitPerSport),
          };
          if (tokens[sp.slug]) {
            eiParams.eicontinue = tokens[sp.slug];
          }
          const data = await mwGet(eiParams);
          const nextTok = data?.continue?.eicontinue;
          if (nextTok) tokens[sp.slug] = nextTok;
          else delete tokens[sp.slug];

          for (const item of data?.query?.embeddedin || []) {
            if (item?.title && !seen.has(item.title)) {
              seen.add(item.title);
              titles.push(item.title);
            }
          }
        } catch (err: any) {
          await logActivity("warn", "discovery", `Template query failed for ${tpl}: ${err?.message}`, sp.slug);
        }
      }

      if (titles.length === 0) return;

      const pageData = await mwGet({
        action: "query",
        prop: "revisions|pageprops",
        titles: titles.slice(0, limitPerSport).join("|"),
        rvslots: "*",
        rvprop: "content|ids|timestamp",
        ppprop: "wikibase_item",
      });

      const pages = Object.values(pageData?.query?.pages || {}) as any[];
      for (const p of pages) {
        if (!p || p.pageid <= 0 || p.missing !== undefined) continue;
        const wikitext: string = p.revisions?.[0]?.slots?.main?.["*"] || p.revisions?.[0]?.["*"] || "";
        const box = extractInfoboxBlock(wikitext);
        if (!box) continue;

        const rawParams = parseInfoboxParams(box.rawBlock);
        const fullName = cleanWikiVal(rawParams["name"] || rawParams["fullname"] || rawParams["full_name"] || "") || p.title.replace(/\s*\([^)]*\)$/, "");
        const normName = fullName.replace(/\s*\([^)]*\)\s*$/, "").replace(/\s+/g, " ").trim().toLowerCase();
        const birthDate = extractBirthDate(rawParams["birth_date"] || "");
        const nationality = cleanWikiVal(rawParams["nationality"] || rawParams["country"] || rawParams["birth_place"] || "").slice(0, 128) || null;
        const currentTeam = cleanWikiVal(rawParams["currentclub"] || rawParams["current_team"] || rawParams["team"] || rawParams["club"] || "").slice(0, 255) || null;
        const statusVal = cleanWikiVal(rawParams["status"] || "").toLowerCase();
        const isActive = statusVal !== "retired" && statusVal !== "inactive" && !rawParams["death_date"];
        const revid = p.revisions?.[0]?.revid || null;
        const qid = p.pageprops?.wikibase_item || null;

        const upRes = await pool.query(
          `INSERT INTO players (
            justapedia_page_id, justapedia_title, normalized_name, full_name,
            sport_id, sport_slug, infobox_template, wikidata_qid, nationality,
            birth_date, current_team_name, is_active, last_revid
          ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
          ON CONFLICT (justapedia_title) DO UPDATE SET
            last_revid = EXCLUDED.last_revid,
            current_team_name = COALESCE(EXCLUDED.current_team_name, players.current_team_name),
            updated_at = NOW()
          RETURNING id`,
          [p.pageid, p.title, normName, fullName, sp.id, sp.slug, box.templateName, qid, nationality, birthDate, currentTeam, isActive, revid]
        );
        const playerId = upRes.rows[0].id;
        totalDiscovered++;

        const existingJob = await pool.query(
          "SELECT id FROM sync_jobs WHERE player_id = $1 AND status IN ('pending', 'running') LIMIT 1",
          [playerId]
        );
        if (existingJob.rows.length === 0) {
          await pool.query(
            "INSERT INTO sync_jobs (player_id, justapedia_title, sport_slug, job_type, status, priority) VALUES ($1,$2,$3,'sync_stats','pending',$4)",
            [playerId, p.title, sp.slug, isActive ? 8 : 3]
          );
        }
      }
    })
  );

  await pool.query(
    "UPDATE bot_settings SET total_api_requests = total_api_requests + $1, last_discovery_at = NOW(), config = jsonb_set(COALESCE(config, '{}'::jsonb), '{discovery_tokens}', $2::jsonb) WHERE id = 1",
    [sportsRes.rows.length * 2, JSON.stringify(tokens)]
  );

  await logActivity("info", "discovery", `Discovered/refreshed ${totalDiscovered} player articles on Justapedia.`);
  return totalDiscovered;
}

/**
 * Enqueue all monitored players that don't already have a pending/running job.
 */
export async function enqueueAllSportsPlayers(): Promise<number> {
  const pool = getSportsPool();
  const players = await pool.query("SELECT id, justapedia_title, sport_slug, is_active FROM players WHERE monitored = TRUE");
  let queued = 0;
  for (const row of players.rows) {
    const ex = await pool.query(
      "SELECT id FROM sync_jobs WHERE player_id = $1 AND status IN ('pending', 'running') LIMIT 1",
      [row.id]
    );
    if (ex.rows.length === 0) {
      await pool.query(
        "INSERT INTO sync_jobs (player_id, justapedia_title, sport_slug, job_type, status, priority) VALUES ($1,$2,$3,'sync_stats','pending',$4)",
        [row.id, row.justapedia_title, row.sport_slug, row.is_active ? 8 : 4]
      );
      queued++;
    }
  }
  await logActivity("info", "queue", `Enqueued ${queued} monitored players for statistics sync.`);
  return queued;
}

/**
 * Fetch career stats from MLB Stats API / NHL API / Wikidata for supported sports.
 */
async function fetchExternalStatsForPlayer(player: any): Promise<{
  sourceProvider: string;
  sourceSlug: string;
  sourceUrl: string;
  competition: string;
  stats: Record<string, any>;
} | null> {
  const pool = getSportsPool();

  if (player.sport_slug === "baseball") {
    const searchRes = await fetch(`https://statsapi.mlb.com/api/v1/people/search?names=${encodeURIComponent(player.full_name)}`, { cache: "no-store" });
    if (searchRes.ok) {
      const sj = await searchRes.json();
      const cand = (sj.people || []).find((p: any) => !player.birth_date || p.birthDate === String(player.birth_date).slice(0, 10)) || (sj.people || [])[0];
      if (cand?.id) {
        const stRes = await fetch(`https://statsapi.mlb.com/api/v1/people/${cand.id}?hydrate=stats(group=[hitting,pitching],type=[career])`, { cache: "no-store" });
        await pool.query("UPDATE data_sources SET total_requests = total_requests + 2, last_request_at = NOW() WHERE slug = 'mlb_stats'");
        if (stRes.ok) {
          const stj = await stRes.json();
          const person = (stj.people || [])[0];
          const combined: Record<string, any> = {};
          for (const blk of person?.stats || []) {
            const grp = (blk.group?.displayName || "").toLowerCase();
            const split = (blk.splits || [])[0]?.stat;
            if (!split) continue;
            if (grp === "hitting") {
              if (split.gamesPlayed != null) combined.games = split.gamesPlayed;
              if (split.hits != null) combined.hits = split.hits;
              if (split.homeRuns != null) combined.home_runs = split.homeRuns;
              if (split.rbi != null) combined.rbis = split.rbi;
              if (split.avg != null) combined.batting_average = split.avg;
            } else if (grp === "pitching") {
              if (split.wins != null) combined.wins = split.wins;
              if (split.losses != null) combined.losses = split.losses;
              if (split.era != null) combined.era = split.era;
              if (split.strikeOuts != null) combined.strikeouts = split.strikeOuts;
            }
          }
          if (Object.keys(combined).length > 0) {
            return {
              sourceProvider: "MLB Official Stats API",
              sourceSlug: "mlb_stats",
              sourceUrl: `https://www.mlb.com/player/${cand.id}`,
              competition: "MLB",
              stats: combined,
            };
          }
        }
      }
    }
  }

  if (player.sport_slug === "ice-hockey") {
    const searchRes = await fetch(`https://search.d3.nhle.com/api/v1/search/player?culture=en-us&limit=5&q=${encodeURIComponent(player.full_name)}`, { cache: "no-store" });
    if (searchRes.ok) {
      const sj = await searchRes.json();
      const cand = Array.isArray(sj) ? sj[0] : null;
      if (cand?.playerId) {
        const landRes = await fetch(`https://api-web.nhle.com/v1/player/${cand.playerId}/landing`, { cache: "no-store" });
        await pool.query("UPDATE data_sources SET total_requests = total_requests + 2, last_request_at = NOW() WHERE slug = 'nhl_api'");
        if (landRes.ok) {
          const lj = await landRes.json();
          const c = lj?.careerTotals?.regularSeason;
          if (c) {
            return {
              sourceProvider: "NHL Official API",
              sourceSlug: "nhl_api",
              sourceUrl: `https://www.nhl.com/player/${cand.playerId}`,
              competition: "NHL",
              stats: {
                games_played: c.gamesPlayed,
                goals: c.goals,
                assists: c.assists,
                points: c.points,
                plus_minus: c.plusMinus,
                penalty_minutes: c.pim,
              },
            };
          }
        }
      }
    }
  }

  return null;
}

function patchStatValuesInBlock(
  rawBlock: string,
  sportSlug: string,
  competition: string,
  stats: Record<string, any>
): { updatedBlock: string; changedFields: Record<string, { old: string; new: string }> } {
  const changedFields: Record<string, { old: string; new: string }> = {};
  if (sportSlug !== "baseball") {
    return { updatedBlock: rawBlock, changedFields };
  }

  const params = parseInfoboxParams(rawBlock);
  let updated = rawBlock;

  const formatVal = (v: any): string => {
    if (typeof v === "number" && Number.isInteger(v) && v >= 1000) {
      return v.toLocaleString("en-US");
    }
    return String(v);
  };

  const labelToVal = (lblRaw: string): string | null => {
    const lbl = cleanWikiVal(lblRaw).toLowerCase();
    if (lbl.includes("win") && lbl.includes("loss") && stats.wins != null && stats.losses != null) {
      return `${stats.wins}–${stats.losses}`;
    }
    if (lbl.includes("earned run average") || lbl === "era") return stats.era != null ? String(stats.era) : null;
    if (lbl.includes("strikeout")) return stats.strikeouts != null ? formatVal(stats.strikeouts) : null;
    if (lbl.includes("batting average")) return stats.batting_average != null ? String(stats.batting_average) : null;
    if (lbl.includes("home run")) return stats.home_runs != null ? formatVal(stats.home_runs) : null;
    if (lbl.includes("runs batted in") || lbl === "rbi") return stats.rbis != null ? formatVal(stats.rbis) : null;
    if (lbl === "hits") return stats.hits != null ? formatVal(stats.hits) : null;
    return null;
  };

  for (const prefix of ["stat", "stat2"]) {
    const leagueVal = cleanWikiVal(params[`${prefix}league`] || "").toLowerCase();
    if (leagueVal && !leagueVal.includes(competition.toLowerCase())) {
      continue; // Never mix NPB/other leagues with MLB
    }
    for (let i = 1; i <= 6; i++) {
      const lblKey = `${prefix}${i}label`;
      const valKey = `${prefix}${i}value`;
      if (!params[lblKey] || !params[valKey]) continue;
      const newVal = labelToVal(params[lblKey]);
      if (!newVal) continue;
      const oldClean = cleanWikiVal(params[valKey]);
      // Compare numerically (ignore comma formatting differences like 1,276 vs 1276)
      const oldNorm = oldClean.replace(/,/g, "").trim();
      const newNorm = newVal.replace(/,/g, "").trim();
      if (oldNorm !== newNorm) {
        const rx = new RegExp(`(\\|\\s*${valKey}\\s*=\\s*)([^|\\n}]+)`, "i");
        if (rx.test(updated)) {
          updated = updated.replace(rx, `$1${newVal}`);
          changedFields[valKey] = { old: oldClean, new: newVal };
        }
      }
    }
  }

  return { updatedBlock: updated, changedFields };
}

/**
 * Process a batch of pending sync_jobs directly inside Next.js / Vercel serverless.
 */
const WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php";
const WIKIDATA_API = "https://www.wikidata.org/w/api.php";
const BOT_UA = "JustapediaSportsBot/1.0 (https://justapedia.org; contact@justapedia.org)";

const APPROVED_STAT_PARAM_RE = /^(?:caps\d+|goals\d+|apps\d+|points\d+|nationalcaps\d+|nationalgoals\d+|repcaps\d+|reppoints\d+|totalcaps|totalgoals|pcupdate|ntupdate|currentclub|clubnumber|matches\d+|runs\d+|wickets\d+|bat avg\d+|bowl avg\d+|100s\/50s\d+|top score\d+|best bowling\d+|catches\/stumpings\d+|lasttestdate|lastodidate|lastt20idate|stat\d+value|stat2\d+value|statvalue\d+|statyear|stat2year|statseason|statweek|singlestitles|doublestitles|currentsinglesranking|currentdoublesranking|careerrecord|updated|team|current_team)$/i;

async function fetchWikipediaBatch(titles: string[]): Promise<Record<string, { title: string; wikitext: string; url: string }>> {
  const out: Record<string, { title: string; wikitext: string; url: string }> = {};
  if (titles.length === 0) return out;
  try {
    const sp = new URLSearchParams({
      action: "query",
      prop: "revisions",
      titles: titles.join("|"),
      redirects: "1",
      rvslots: "*",
      rvprop: "content",
      format: "json",
    });
    const res = await fetch(`${WIKIPEDIA_API}?${sp.toString()}`, {
      headers: { "User-Agent": BOT_UA, Accept: "application/json" },
      cache: "no-store",
    });
    if (!res.ok) return out;
    const data = await res.json();
    const redirects: Record<string, string> = {};
    for (const r of data?.query?.redirects || []) {
      redirects[r.from] = r.to;
    }
    const normalized: Record<string, string> = {};
    for (const n of data?.query?.normalized || []) {
      normalized[n.from] = n.to;
    }
    const byFinalTitle: Record<string, { title: string; wikitext: string; url: string }> = {};
    for (const p of Object.values(data?.query?.pages || {}) as any[]) {
      if (!p || p.missing !== undefined) continue;
      const wt = p.revisions?.[0]?.slots?.main?.["*"] || p.revisions?.[0]?.["*"] || "";
      if (wt) {
        byFinalTitle[p.title] = {
          title: p.title,
          wikitext: wt,
          url: `https://en.wikipedia.org/wiki/${encodeURIComponent(p.title.replace(/ /g, "_"))}`,
        };
      }
    }
    for (const orig of titles) {
      const n = normalized[orig] || orig;
      const finalT = redirects[n] || n;
      if (byFinalTitle[finalT]) {
        out[orig] = byFinalTitle[finalT];
      }
    }
  } catch {
    // ignore transient Wikipedia errors
  }
  return out;
}

async function resolveWikipediaTitleViaWikidata(qid?: string | null, fullName?: string): Promise<string | null> {
  try {
    if (qid) {
      const sp = new URLSearchParams({
        action: "wbgetentities",
        ids: qid,
        props: "sitelinks",
        sitefilter: "enwiki",
        format: "json",
      });
      const res = await fetch(`${WIKIDATA_API}?${sp.toString()}`, {
        headers: { "User-Agent": BOT_UA, Accept: "application/json" },
        cache: "no-store",
      });
      if (res.ok) {
        const j = await res.json();
        const title = j?.entities?.[qid]?.sitelinks?.enwiki?.title;
        if (title) return title;
      }
    }
    if (fullName) {
      const sp = new URLSearchParams({
        action: "wbsearchentities",
        search: fullName,
        language: "en",
        format: "json",
        limit: "3",
      });
      const res = await fetch(`${WIKIDATA_API}?${sp.toString()}`, {
        headers: { "User-Agent": BOT_UA, Accept: "application/json" },
        cache: "no-store",
      });
      if (res.ok) {
        const j = await res.json();
        for (const hit of j?.search || []) {
          const desc = (hit.description || "").toLowerCase();
          if (/(football|soccer|cricket|basketball|baseball|tennis|hockey|rugby|volleyball|athlete|player)/.test(desc)) {
            return await resolveWikipediaTitleViaWikidata(hit.id);
          }
        }
      }
    }
  } catch {
    // ignore
  }
  return null;
}

function syncStatsFromWikipediaInfobox(
  jpRawBlock: string,
  wikiWikitext: string
): { updatedBlock: string; changedFields: Record<string, { old: string; new: string }> } {
  const changedFields: Record<string, { old: string; new: string }> = {};
  const wikiBox = extractInfoboxBlock(wikiWikitext);
  if (!wikiBox) return { updatedBlock: jpRawBlock, changedFields };

  const jpParams = parseInfoboxParams(jpRawBlock);
  const wikiParams = parseInfoboxParams(wikiBox.rawBlock);
  let updated = jpRawBlock;

  for (const [key, wikiRawVal] of Object.entries(wikiParams)) {
    if (!APPROVED_STAT_PARAM_RE.test(key)) continue;
    if (!(key in jpParams)) continue; // Only update fields already present on Justapedia

    const wikiClean = cleanWikiVal(wikiRawVal);
    const jpClean = cleanWikiVal(jpParams[key]);
    if (!wikiClean) continue; // Never overwrite with empty/null

    const oldNorm = jpClean.replace(/,/g, "").trim();
    const newNorm = wikiClean.replace(/,/g, "").trim();
    if (oldNorm === newNorm) continue;

    // Strip HTML comments and refs from Wikipedia value if simple, or keep clean plain/wiki value without trailing newline
    const safeNewVal = wikiRawVal.replace(/<!--[\s\S]*?-->/g, "").replace(/<ref[^>]*>[\s\S]*?<\/ref>/gi, "").replace(/<ref[^/]*\/>/gi, "").trim();
    if (!safeNewVal || safeNewVal.includes("\n")) continue;

    const escKey = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const rx = new RegExp(`(\\|\\s*${escKey}\\s*=\\s*)([^|\\n}]+)`, "i");
    if (rx.test(updated)) {
      updated = updated.replace(rx, `$1${safeNewVal}`);
      changedFields[key] = { old: jpClean, new: wikiClean };
    }
  }

  return { updatedBlock: updated, changedFields };
}

export async function processSportsJobBatch(
  operatorUsername: string,
  sessionToken?: string,
  batchSize: number = 10
): Promise<{ processed: number; edited: number }> {
  const pool = getSportsPool();
  const cfgRes = await pool.query("SELECT is_running, emergency_stop, dry_run FROM bot_settings WHERE id = 1");
  const cfg = cfgRes.rows[0];
  if (!cfg || !cfg.is_running || cfg.emergency_stop) {
    return { processed: 0, edited: 0 };
  }

  // Recover any stale running jobs older than 60s and update heartbeat
  await Promise.all([
    pool.query("UPDATE bot_settings SET last_heartbeat_at = NOW() WHERE id = 1"),
    pool.query("UPDATE sync_jobs SET status = 'pending', started_at = NULL WHERE status = 'running' AND started_at < NOW() - INTERVAL '60 seconds'"),
  ]);

  const claimRes = await pool.query(
    `UPDATE sync_jobs SET status = 'running', started_at = NOW()
     WHERE id IN (
       SELECT id FROM sync_jobs WHERE status = 'pending'
       ORDER BY priority DESC, scheduled_at ASC
       LIMIT $1
       FOR UPDATE SKIP LOCKED
     )
     RETURNING *`,
    [batchSize]
  );

  const jobs = claimRes.rows;
  if (jobs.length === 0) {
    await runSportsDiscovery(null, 10);
    return { processed: 0, edited: 0 };
  }

  await pool.query("UPDATE bot_settings SET active_workers = $1 WHERE id = 1", [jobs.length]);
  let edited = 0;

  try {
    // Load all player rows for this batch
    const playerIds = jobs.map((j) => j.player_id).filter(Boolean);
    const playersRes = await pool.query("SELECT * FROM players WHERE id = ANY($1::int[])", [playerIds]);
    const playerById = new Map<number, any>(playersRes.rows.map((p) => [p.id, p]));

    const batchTitles = Array.from(new Set(jobs.map((j) => j.justapedia_title)));

    // Fetch Wikipedia + Justapedia pages in 2 parallel batch API calls!
    const [wikiMap, jpBatchData] = await Promise.all([
      fetchWikipediaBatch(batchTitles),
      mwGet({
        action: "query",
        prop: "revisions",
        titles: batchTitles.join("|"),
        rvslots: "*",
        rvprop: "content|ids|timestamp",
      }),
    ]);

    const jpPageByTitle = new Map<string, any>();
    for (const p of Object.values(jpBatchData?.query?.pages || {}) as any[]) {
      if (p?.title) jpPageByTitle.set(p.title, p);
    }

    await pool.query("UPDATE bot_settings SET total_api_requests = total_api_requests + 2 WHERE id = 1");

    await Promise.allSettled(
      jobs.map(async (job) => {
        try {
          const player = playerById.get(job.player_id);
          if (!player) {
            await pool.query("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = $1", [job.id]);
            return;
          }

          const jpPage = jpPageByTitle.get(player.justapedia_title);
          const wikitext: string = jpPage?.revisions?.[0]?.slots?.main?.["*"] || jpPage?.revisions?.[0]?.["*"] || "";
          const revid = jpPage?.revisions?.[0]?.revid || null;
          const basetimestamp = jpPage?.revisions?.[0]?.timestamp || undefined;
          const box = extractInfoboxBlock(wikitext);

          if (!box) {
            await pool.query("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = $1", [job.id]);
            return;
          }

          let updatedBlock = box.rawBlock;
          let changedFields: Record<string, { old: string; new: string }> = {};
          let sourceProvider = "Wikipedia";
          let sourceUrl = `https://en.wikipedia.org/wiki/${encodeURIComponent(player.justapedia_title.replace(/ /g, "_"))}`;

          // 1. Primary: Match corresponding Wikipedia article (with Wikidata fallback if needed)
          let wikiEntry = wikiMap[player.justapedia_title];
          if (!wikiEntry) {
            const resolvedTitle = await resolveWikipediaTitleViaWikidata(player.wikidata_qid, player.full_name);
            if (resolvedTitle) {
              const singleMap = await fetchWikipediaBatch([resolvedTitle]);
              wikiEntry = singleMap[resolvedTitle];
            }
          }

          if (wikiEntry) {
            sourceUrl = wikiEntry.url;
            const synced = syncStatsFromWikipediaInfobox(box.rawBlock, wikiEntry.wikitext);
            updatedBlock = synced.updatedBlock;
            changedFields = synced.changedFields;
          } else {
            // 2. Fallback: External MLB / NHL APIs if Wikipedia article wasn't found
            const ext = await fetchExternalStatsForPlayer(player);
            if (ext) {
              sourceProvider = ext.sourceProvider;
              sourceUrl = ext.sourceUrl;
              const patched = patchStatValuesInBlock(box.rawBlock, player.sport_slug, ext.competition, ext.stats);
              updatedBlock = patched.updatedBlock;
              changedFields = patched.changedFields;
            }
          }

          await pool.query(
            "UPDATE players SET match_status = $1, match_confidence = $2, last_sync_at = NOW() WHERE id = $3",
            [wikiEntry ? "matched" : player.match_status, wikiEntry ? 0.95 : player.match_confidence, player.id]
          );

          if (Object.keys(changedFields).length === 0) {
            await pool.query("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = $1", [job.id]);
            await pool.query("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1");
            return;
          }

          const newWikitext = wikitext.slice(0, box.startIdx) + updatedBlock + wikitext.slice(box.endIdx);
          const summary = "Sports statistics bot update";

          if (cfg.dry_run || !sessionToken) {
            await pool.query(
              `INSERT INTO edit_history (
                player_id, justapedia_title, justapedia_page_id, sport_slug,
                old_revid, edit_summary, changed_fields, source_provider, source_url,
                dry_run, status, operator_username
              ) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9,TRUE,'dry_run',$10)`,
              [player.id, player.justapedia_title, player.justapedia_page_id, player.sport_slug, revid, summary, JSON.stringify(changedFields), sourceProvider, sourceUrl, operatorUsername]
            );
            await pool.query("UPDATE sync_jobs SET status = 'completed', proposed_summary = $1, source_provider = $2, source_url = $3, completed_at = NOW() WHERE id = $4", [summary, sourceProvider, sourceUrl, job.id]);
            await pool.query("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1");
            await logActivity("info", "dry_run", `[DRY RUN] Verified Wikipedia sync for '${player.justapedia_title}' (${Object.keys(changedFields).join(", ")}).`, player.sport_slug, player.justapedia_title);
          } else {
            // Live edit attributed strictly to the currently logged-in user's Justapedia session!
            const saveRes = await executeJustapediaEdit(sessionToken, {
              title: player.justapedia_title,
              wikitext: newWikitext,
              summary,
              basetimestamp,
              is_minor: true,
              is_bot: false,
            });
            await pool.query(
              `INSERT INTO edit_history (
                player_id, justapedia_title, justapedia_page_id, sport_slug,
                old_revid, new_revid, diff_url, edit_summary, changed_fields, source_provider, source_url,
                dry_run, status, operator_username
              ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11,FALSE,'published',$12)`,
              [player.id, player.justapedia_title, player.justapedia_page_id, player.sport_slug, revid, saveRes.revid || null, saveRes.diff_url || null, summary, JSON.stringify(changedFields), sourceProvider, sourceUrl, operatorUsername]
            );
            await pool.query("UPDATE players SET last_edit_at = NOW(), last_revid = $1 WHERE id = $2", [saveRes.revid || revid, player.id]);
            await pool.query("UPDATE sync_jobs SET status = 'completed', completed_at = NOW() WHERE id = $1", [job.id]);
            await pool.query("UPDATE bot_settings SET last_successful_sync_at = NOW() WHERE id = 1");
            edited++;
            await logActivity("success", "edit", `Published update on '${player.justapedia_title}' as @${operatorUsername} (rev ${saveRes.revid}).`, player.sport_slug, player.justapedia_title);
          }
        } catch (jobErr: any) {
          await pool.query("UPDATE sync_jobs SET status = 'failed', attempts = attempts + 1, error_message = $1 WHERE id = $2", [jobErr?.message || "Job failed", job.id]);
          await pool.query(
            "INSERT INTO failed_jobs (sync_job_id, player_id, justapedia_title, sport_slug, stage, error_type, error_message) VALUES ($1,$2,$3,$4,'sync_stats','Error',$5)",
            [job.id, job.player_id, job.justapedia_title, job.sport_slug, jobErr?.message || "Job failed"]
          );
        }
      })
    );
  } finally {
    await pool.query("UPDATE bot_settings SET active_workers = 0 WHERE id = 1");
  }

  return { processed: jobs.length, edited };
}
