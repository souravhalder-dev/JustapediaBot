"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useAuth } from "@/context/AuthContext";
import { AuthGate } from "@/components/AuthGate";
import {
  Trophy,
  Power,
  OctagonAlert,
  RefreshCw,
  Search,
  CheckCircle2,
  AlertTriangle,
  Clock,
  Activity,
  Database,
  History,
  Terminal,
  ListChecks,
  ArrowLeft,
  ExternalLink,
  Play,
  RotateCcw,
  ShieldCheck,
  Users,
  FileEdit,
  Cpu,
} from "lucide-react";

interface SportsBotStatusResponse {
  success: boolean;
  settings: {
    is_running: boolean;
    emergency_stop: boolean;
    dry_run: boolean;
    poll_interval_seconds: number;
    active_workers: number;
    last_successful_sync_at: string | null;
    last_discovery_at: string | null;
    last_heartbeat_at: string | null;
    operator_username: string | null;
    total_api_requests: number;
  } | null;
  metrics: {
    total_players_discovered: number;
    total_players_monitored: number;
    total_articles_updated: number;
    pending_updates: number;
    needs_review: number;
    failed_updates: number;
    active_workers: number;
    last_successful_sync: string | null;
    total_api_requests: number;
  };
  sport_stats: Array<{ slug: string; name: string; players_count: number; edits_count: number }>;
  data_sources: Array<{
    slug: string;
    name: string;
    priority: number;
    requires_api_key: boolean;
    is_configured: boolean;
    total_requests: number;
    failed_requests: number;
    last_request_at: string | null;
  }>;
  players: Array<{
    id: number;
    justapedia_title: string;
    full_name: string;
    sport_slug: string;
    current_team_name: string | null;
    match_status: string;
    match_confidence: number;
    is_active: boolean;
    last_sync_at: string | null;
    last_edit_at: string | null;
  }>;
  jobs: Array<{
    id: number;
    justapedia_title: string;
    sport_slug: string;
    job_type: string;
    status: string;
    proposed_diff: string | null;
    proposed_summary: string | null;
    source_provider: string | null;
    error_message: string | null;
    created_at: string;
  }>;
  edits: Array<{
    id: number;
    justapedia_title: string;
    sport_slug: string;
    diff_url: string | null;
    edit_summary: string;
    changed_fields: Record<string, any>;
    source_provider: string;
    dry_run: boolean;
    status: string;
    created_at: string;
  }>;
  logs: Array<{
    id: number;
    level: string;
    stage: string;
    sport_slug: string | null;
    player_title: string | null;
    message: string;
    created_at: string;
  }>;
}

export default function SportsStatsBotDashboard() {
  const { user, sessionToken } = useAuth();
  const [data, setData] = useState<SportsBotStatusResponse | null>(null);
  const [sportFilter, setSportFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [activeTab, setActiveTab] = useState<"players" | "review" | "edits" | "logs" | "sources">("players");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const fetchStatus = useCallback(async () => {
    if (!sessionToken || (!user?.is_bot && !user?.is_admin)) return;
    try {
      const qs = new URLSearchParams({ sport: sportFilter, search: searchQuery });
      const res = await fetch(`/api/sports-bot/status?${qs.toString()}`, {
        headers: { Authorization: `Bearer ${sessionToken}` },
        cache: "no-store",
      });
      if (res.ok) {
        const json = await res.json();
        setData(json);
      }
    } catch {
      // ignore transient poll errors
    }
  }, [sessionToken, user, sportFilter, searchQuery]);

  useEffect(() => {
    fetchStatus();
    const t = setInterval(fetchStatus, 3000);
    return () => clearInterval(t);
  }, [fetchStatus]);

  // High-speed continuous execution loop while BOT ON is active
  useEffect(() => {
    const running = Boolean(data?.settings?.is_running && !data?.settings?.emergency_stop);
    if (!running || !sessionToken) return;

    let cancelled = false;
    const runFastLoop = async () => {
      while (!cancelled) {
        let processed = 0;
        try {
          const res = await fetch("/api/sports-bot/execute-step", {
            method: "POST",
            headers: { Authorization: `Bearer ${sessionToken}` },
          });
          if (res.ok) {
            const j = await res.json();
            processed = j.processed || 0;
          }
          if (!cancelled) await fetchStatus();
        } catch {
          // ignore transient step errors
        }
        if (cancelled) break;
        await new Promise((r) => setTimeout(r, processed > 0 ? 150 : 1200));
      }
    };

    runFastLoop();
    return () => {
      cancelled = true;
    };
  }, [data?.settings?.is_running, data?.settings?.emergency_stop, sessionToken, fetchStatus]);

  const sendControl = async (action: string, extra: Record<string, any> = {}) => {
    if (!sessionToken) return;
    setBusyAction(action);
    setNotice(null);
    try {
      const res = await fetch("/api/sports-bot/control", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${sessionToken}`,
        },
        body: JSON.stringify({ action, ...extra }),
      });
      const json = await res.json();
      if (!res.ok) {
        setNotice(`Error: ${json.error || "Action failed"}`);
      } else {
        setNotice(
          json.backend_synced
            ? `Action '${action}' executed on backend.`
            : `Action '${action}' saved to PostgreSQL (start Python worker to process continuously).`
        );
      }
      await fetchStatus();
    } catch (e: any) {
      setNotice(`Error: ${e?.message || "Request failed"}`);
    } finally {
      setBusyAction(null);
    }
  };

  const isRunning = Boolean(data?.settings?.is_running && !data?.settings?.emergency_stop);
  const isDryRun = data?.settings?.dry_run ?? true;

  if (!user || (!user.is_bot && !user.is_admin)) {
    return <AuthGate />;
  }

  return (
      <div className="min-h-screen bg-slate-950 text-slate-100 pb-16">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 pt-6 space-y-6">
          {/* Header & Primary ON/OFF Controls */}
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 bg-slate-900/80 border border-slate-800 rounded-2xl p-6">
            <div>
              <Link
                href="/"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-emerald-400 mb-2"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> Back to Bot Hub
              </Link>
              <div className="flex items-center gap-3">
                <div className="p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
                  <Trophy className="w-6 h-6" />
                </div>
                <div>
                  <h1 className="text-2xl font-bold text-white">Universal Sports Statistics Bot</h1>
                  <p className="text-sm text-slate-400">
                    Justapedia Automated Multi-Sport Discovery, Verification &amp; Infobox Sync
                  </p>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              {/* Status Badge */}
              <span
                className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-bold border ${
                  data?.settings?.emergency_stop
                    ? "bg-red-500/15 border-red-500/40 text-red-400"
                    : isRunning
                    ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-400"
                    : "bg-slate-800 border-slate-700 text-slate-300"
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${
                    data?.settings?.emergency_stop
                      ? "bg-red-500"
                      : isRunning
                      ? "bg-emerald-400 animate-pulse"
                      : "bg-slate-500"
                  }`}
                />
                {data?.settings?.emergency_stop ? "EMERGENCY STOPPED" : isRunning ? "BOT ON (RUNNING)" : "BOT OFF"}
              </span>

              {/* Dry Run Toggle */}
              <button
                onClick={() => sendControl("set_dry_run", { dry_run: !isDryRun })}
                disabled={busyAction !== null}
                className={`px-3.5 py-2 rounded-xl text-xs font-semibold border transition ${
                  isDryRun
                    ? "bg-amber-500/15 border-amber-500/40 text-amber-300 hover:bg-amber-500/25"
                    : "bg-sky-500/15 border-sky-500/40 text-sky-300 hover:bg-sky-500/25"
                }`}
              >
                Mode: {isDryRun ? "DRY RUN (Safe)" : "LIVE PUBLISHING"}
              </button>

              {/* BOT ON / OFF */}
              {isRunning ? (
                <button
                  onClick={() => sendControl("bot_off")}
                  disabled={busyAction !== null}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold bg-amber-600 hover:bg-amber-500 text-white transition disabled:opacity-50"
                >
                  <Power className="w-4 h-4" /> BOT OFF
                </button>
              ) : (
                <button
                  onClick={() => sendControl("bot_on", { dry_run: isDryRun })}
                  disabled={busyAction !== null}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold bg-emerald-600 hover:bg-emerald-500 text-white transition disabled:opacity-50"
                >
                  <Power className="w-4 h-4" /> BOT ON
                </button>
              )}

              {/* Emergency STOP */}
              <button
                onClick={() => sendControl("emergency_stop")}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold bg-red-600 hover:bg-red-500 text-white transition disabled:opacity-50"
              >
                <OctagonAlert className="w-4 h-4" /> Emergency STOP
              </button>

              {user?.username && (
                <a
                  href={`https://justapedia.org/wiki/Special:Contributions/${encodeURIComponent(user.username)}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 text-emerald-400 transition"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> User Contributions
                </a>
              )}
            </div>
          </div>

          {isDryRun && (
            <div className="px-4 py-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong>Dry-Run Mode is active:</strong> Edits are simulated only and will not appear in your Justapedia{" "}
                <strong>User contributions</strong> until you switch to <strong>LIVE PUBLISHING</strong>.
              </span>
              <button
                onClick={() => sendControl("set_dry_run", { dry_run: false })}
                disabled={busyAction !== null}
                className="px-3 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white font-semibold"
              >
                Switch to LIVE PUBLISHING
              </button>
            </div>
          )}

          {notice && (
            <div className="px-4 py-3 rounded-xl bg-slate-900 border border-slate-700 text-sm text-slate-200 flex items-center justify-between">
              <span>{notice}</span>
              <button onClick={() => setNotice(null)} className="text-xs text-slate-400 hover:text-white">
                Dismiss
              </button>
            </div>
          )}

          {/* Metrics Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-3">
            {[
              { label: "Discovered", value: data?.metrics.total_players_discovered ?? 0, icon: Users, color: "text-sky-400" },
              { label: "Monitored", value: data?.metrics.total_players_monitored ?? 0, icon: ShieldCheck, color: "text-emerald-400" },
              { label: "Updated", value: data?.metrics.total_articles_updated ?? 0, icon: FileEdit, color: "text-indigo-400" },
              { label: "Pending", value: data?.metrics.pending_updates ?? 0, icon: Clock, color: "text-amber-400" },
              { label: "Needs Review", value: data?.metrics.needs_review ?? 0, icon: AlertTriangle, color: "text-orange-400" },
              { label: "Failed", value: data?.metrics.failed_updates ?? 0, icon: OctagonAlert, color: "text-red-400" },
              { label: "Workers", value: data?.metrics.active_workers ?? 0, icon: Cpu, color: "text-teal-400" },
              { label: "API Requests", value: data?.metrics.total_api_requests ?? 0, icon: Activity, color: "text-purple-400" },
            ].map((m) => (
              <div key={m.label} className="bg-slate-900/70 border border-slate-800 rounded-xl p-3.5">
                <div className="flex items-center justify-between text-xs text-slate-400 mb-1">
                  <span>{m.label}</span>
                  <m.icon className={`w-3.5 h-3.5 ${m.color}`} />
                </div>
                <div className="text-xl font-bold text-white">{m.value.toLocaleString()}</div>
              </div>
            ))}
          </div>

          {/* Action Bar & Last Sync */}
          <div className="flex flex-wrap items-center justify-between gap-3 bg-slate-900/60 border border-slate-800 rounded-xl p-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                onClick={() => sendControl("full_scan", { sport_slug: sportFilter === "all" ? null : sportFilter })}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100"
              >
                <Play className="w-3.5 h-3.5 text-emerald-400" /> Start Full Scan
              </button>
              <button
                onClick={() => sendControl("scan_new", { sport_slug: sportFilter === "all" ? null : sportFilter })}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100"
              >
                <RefreshCw className="w-3.5 h-3.5 text-sky-400" /> Scan New Players
              </button>
              <button
                onClick={() => sendControl("sync_all")}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100"
              >
                <Database className="w-3.5 h-3.5 text-indigo-400" /> Sync All Statistics
              </button>
              <button
                onClick={() => sendControl("retry_failed")}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100"
              >
                <RotateCcw className="w-3.5 h-3.5 text-amber-400" /> Retry Failed Jobs
              </button>
            </div>
            <div className="text-xs text-slate-400">
              Last Successful Sync:{" "}
              <span className="text-slate-200 font-medium">
                {data?.metrics.last_successful_sync
                  ? new Date(data.metrics.last_successful_sync).toLocaleString()
                  : "Never"}
              </span>
            </div>
          </div>

          {/* Sport-Wise Breakdown */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
            {(data?.sport_stats || []).map((sp) => (
              <button
                key={sp.slug}
                onClick={() => setSportFilter(sportFilter === sp.slug ? "all" : sp.slug)}
                className={`text-left p-3.5 rounded-xl border transition ${
                  sportFilter === sp.slug
                    ? "bg-emerald-500/15 border-emerald-500/50"
                    : "bg-slate-900/60 border-slate-800 hover:border-slate-700"
                }`}
              >
                <div className="text-xs font-semibold text-white truncate">{sp.name}</div>
                <div className="mt-1 flex items-center justify-between text-xs text-slate-400">
                  <span>{sp.players_count} players</span>
                  <span className="text-emerald-400">{sp.edits_count} edits</span>
                </div>
              </button>
            ))}
          </div>

          {/* Navigation Tabs + Search */}
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="flex flex-wrap gap-2">
              {[
                { id: "players", label: "Players", icon: Users },
                { id: "review", label: `Queue & Review (${data?.jobs.length ?? 0})`, icon: ListChecks },
                { id: "edits", label: `Edit History (${data?.edits.length ?? 0})`, icon: History },
                { id: "logs", label: "Activity & Error Logs", icon: Terminal },
                { id: "sources", label: "API Usage & Sources", icon: Activity },
              ].map((t) => (
                <button
                  key={t.id}
                  onClick={() => setActiveTab(t.id as any)}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-semibold border transition ${
                    activeTab === t.id
                      ? "bg-emerald-600 border-emerald-500 text-white"
                      : "bg-slate-900 border-slate-800 text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  <t.icon className="w-3.5 h-3.5" /> {t.label}
                </button>
              ))}
            </div>

            <div className="relative w-full sm:w-64">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search player name..."
                className="w-full pl-9 pr-3 py-2 text-xs bg-slate-900 border border-slate-800 rounded-xl text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          {/* Tab Panels */}
          <div className="bg-slate-900/70 border border-slate-800 rounded-2xl overflow-hidden">
            {activeTab === "players" && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="px-4 py-3">Player</th>
                      <th className="px-4 py-3">Sport</th>
                      <th className="px-4 py-3">Team</th>
                      <th className="px-4 py-3">Match Status</th>
                      <th className="px-4 py-3">Confidence</th>
                      <th className="px-4 py-3">Last Sync</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {(data?.players || []).length === 0 ? (
                      <tr>
                        <td colSpan={6} className="px-4 py-8 text-center text-slate-400">
                          No players discovered yet for this filter. Click &ldquo;Scan New Players&rdquo; or &ldquo;BOT ON&rdquo;.
                        </td>
                      </tr>
                    ) : (
                      (data?.players || []).map((p) => (
                        <tr key={p.id} className="hover:bg-slate-800/40">
                          <td className="px-4 py-3 font-medium text-white">
                            <a
                              href={`https://justapedia.org/wiki/${encodeURIComponent(p.justapedia_title.replace(/ /g, "_"))}`}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 hover:text-emerald-400"
                            >
                              {p.full_name} <ExternalLink className="w-3 h-3" />
                            </a>
                          </td>
                          <td className="px-4 py-3 capitalize text-slate-300">{p.sport_slug}</td>
                          <td className="px-4 py-3 text-slate-300">{p.current_team_name || "—"}</td>
                          <td className="px-4 py-3">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                                p.match_status === "matched"
                                  ? "bg-emerald-500/15 text-emerald-400"
                                  : p.match_status === "needs_review"
                                  ? "bg-amber-500/15 text-amber-300"
                                  : "bg-slate-800 text-slate-400"
                              }`}
                            >
                              {p.match_status}
                            </span>
                          </td>
                          <td className="px-4 py-3 text-slate-300">{Math.round((p.match_confidence || 0) * 100)}%</td>
                          <td className="px-4 py-3 text-slate-400">
                            {p.last_sync_at ? new Date(p.last_sync_at).toLocaleString() : "Pending"}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            )}

            {activeTab === "review" && (
              <div className="divide-y divide-slate-800">
                {(data?.jobs || []).length === 0 ? (
                  <div className="p-8 text-center text-xs text-slate-400">No pending or review jobs in queue.</div>
                ) : (
                  (data?.jobs || []).map((j) => (
                    <div key={j.id} className="p-4 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold text-white">#{j.id} {j.justapedia_title}</span>
                          <span className="px-2 py-0.5 rounded-full text-[11px] bg-slate-800 text-slate-300">{j.sport_slug}</span>
                          <span className="px-2 py-0.5 rounded-full text-[11px] bg-amber-500/15 text-amber-300">{j.status}</span>
                        </div>
                        {j.status === "needs_review" && (
                          <div className="flex items-center gap-2">
                            <button
                              onClick={() => sendControl("approve_job", { job_id: j.id })}
                              className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold"
                            >
                              Approve
                            </button>
                            <button
                              onClick={() => sendControl("reject_job", { job_id: j.id })}
                              className="px-2.5 py-1 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-semibold"
                            >
                              Reject
                            </button>
                          </div>
                        )}
                      </div>
                      {j.error_message && <p className="text-xs text-amber-300">{j.error_message}</p>}
                      {j.proposed_diff && (
                        <pre className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-[11px] text-slate-300 overflow-x-auto">
                          {j.proposed_diff}
                        </pre>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}

            {activeTab === "edits" && (
              <div className="divide-y divide-slate-800">
                {(data?.edits || []).length === 0 ? (
                  <div className="p-8 text-center text-xs text-slate-400">No edit history recorded yet.</div>
                ) : (
                  (data?.edits || []).map((ed) => (
                    <div key={ed.id} className="p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-white">{ed.justapedia_title}</span>
                          <span className="px-2 py-0.5 rounded-full text-[11px] bg-slate-800 text-slate-300">{ed.sport_slug}</span>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                              ed.dry_run ? "bg-amber-500/15 text-amber-300" : "bg-emerald-500/15 text-emerald-400"
                            }`}
                          >
                            {ed.dry_run ? "DRY RUN" : "PUBLISHED"}
                          </span>
                        </div>
                        <p className="text-slate-400 mt-1">{ed.edit_summary}</p>
                      </div>
                      <div className="flex items-center gap-3 text-slate-400">
                        <span>{new Date(ed.created_at).toLocaleString()}</span>
                        {ed.diff_url && (
                          <a href={ed.diff_url} target="_blank" rel="noreferrer" className="text-emerald-400 hover:underline inline-flex items-center gap-1">
                            Diff <ExternalLink className="w-3 h-3" />
                          </a>
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}

            {activeTab === "logs" && (
              <div className="p-4 space-y-2 max-h-[500px] overflow-y-auto font-mono text-xs">
                {(data?.logs || []).length === 0 ? (
                  <div className="text-center text-slate-400 py-6">No activity logs yet.</div>
                ) : (
                  (data?.logs || []).map((lg) => (
                    <div key={lg.id} className="flex items-start gap-2.5 border-b border-slate-800/50 pb-1.5">
                      <span className="text-slate-500 shrink-0">{new Date(lg.created_at).toLocaleTimeString()}</span>
                      <span
                        className={`uppercase font-bold shrink-0 ${
                          lg.level === "error"
                            ? "text-red-400"
                            : lg.level === "warn"
                            ? "text-amber-400"
                            : lg.level === "success"
                            ? "text-emerald-400"
                            : "text-sky-400"
                        }`}
                      >
                        [{lg.level}]
                      </span>
                      <span className="text-slate-400 shrink-0">[{lg.stage}]</span>
                      <span className="text-slate-200">{lg.message}</span>
                    </div>
                  ))
                )}
              </div>
            )}

            {activeTab === "sources" && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="px-4 py-3">Provider</th>
                      <th className="px-4 py-3">Priority</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">API Requests</th>
                      <th className="px-4 py-3">Failed</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {(data?.data_sources || []).map((src) => (
                      <tr key={src.slug}>
                        <td className="px-4 py-3 font-medium text-white">{src.name}</td>
                        <td className="px-4 py-3 text-slate-300">{src.priority}</td>
                        <td className="px-4 py-3">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                              src.is_configured
                                ? "bg-emerald-500/15 text-emerald-400"
                                : "bg-slate-800 text-slate-400"
                            }`}
                          >
                            {src.is_configured ? "Active" : "Optional API Key Needed"}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-slate-300">{Number(src.total_requests).toLocaleString()}</td>
                        <td className="px-4 py-3 text-slate-400">{Number(src.failed_requests).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </div>
  );
}
