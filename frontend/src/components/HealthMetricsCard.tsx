import React, { useState } from "react";
import { Flame, Footprints, Heart, RefreshCw, Watch } from "lucide-react";
import { api } from "../api";
import type { DailyHealthMetric, GoogleHealthStatus } from "../types";

interface HealthMetricsCardProps {
  status: GoogleHealthStatus;
  todayMetric: DailyHealthMetric | null;
  metrics7d: DailyHealthMetric[];
  stepGoal: number;
  onSynced: () => Promise<void>;
  onOpenSettings: () => void;
}

function parseUtcIso(iso: string): Date {
  const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
  return new Date(normalized);
}

function formatSyncTime(iso: string | null): string {
  if (!iso) return "Never synced";
  const d = parseUtcIso(iso);
  if (Number.isNaN(d.getTime())) return "Recently synced";
  return `Synced ${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
}

export const HealthMetricsCard: React.FC<HealthMetricsCardProps> = ({
  status,
  todayMetric,
  metrics7d,
  stepGoal,
  onSynced,
  onOpenSettings,
}) => {
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const steps = todayMetric?.steps ?? null;
  const stepPct = steps !== null ? Math.min(100, Math.round((steps / Math.max(1, stepGoal)) * 100)) : 0;

  const avgHr = todayMetric?.avg_heart_rate ?? null;
  const minHr = todayMetric?.min_heart_rate ?? null;
  const maxHr = todayMetric?.max_heart_rate ?? null;
  const rhr = todayMetric?.resting_heart_rate ?? null;
  const estTotalBurn = todayMetric?.estimated_total_calories ?? null;
  const estActiveBurn = todayMetric?.estimated_active_calories ?? null;
  const burnSource = todayMetric?.burn_estimate_source ?? "none";

  const hasAny7dSteps = metrics7d.some((m) => (m.steps ?? 0) > 0);
  const max7dSteps = Math.max(stepGoal, ...metrics7d.map((m) => m.steps ?? 0), 1);

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    try {
      await api.syncGoogleHealth(7);
      await onSynced();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sync Google Health.");
    } finally {
      setSyncing(false);
    }
  };

  return (
    <section className="glass-card rounded-3xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <Watch className="w-4 h-4 text-cyan-400" />
            Watch Activity
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            {status.connected
              ? `${formatSyncTime(status.last_synced_at)} • Auto-syncs hourly`
              : "Connect Google Health to pull steps & heart rate from your watch"}
          </p>
        </div>

        {status.connected ? (
          <button
            type="button"
            disabled={syncing}
            onClick={handleSync}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3.5 py-2 text-xs font-semibold text-white transition cursor-pointer disabled:opacity-60"
          >
            <RefreshCw className={`w-3.5 h-3.5 text-cyan-400 ${syncing ? "animate-spin" : ""}`} />
            {syncing ? "Syncing..." : "Sync Watch"}
          </button>
        ) : (
          <button
            type="button"
            onClick={onOpenSettings}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3.5 py-2 text-xs font-semibold text-cyan-300 transition cursor-pointer"
          >
            Connect Google Health →
          </button>
        )}
      </div>

      {(error || status.last_sync_error) && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          {error || status.last_sync_error}
        </div>
      )}

      {/* Steps + Heart Rate + Watch Burn */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        {/* Steps Tile */}
        <div className="rounded-2xl bg-slate-900/75 border border-slate-800/90 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400 flex items-center gap-1.5">
              <Footprints className="w-3.5 h-3.5 text-emerald-400" />
              Today&apos;s Steps
            </span>
            <span className="text-[11px] text-slate-400">
              Goal {stepGoal.toLocaleString()}
            </span>
          </div>
          <div className="flex items-baseline justify-between">
            <span className="text-2xl font-bold text-white">
              {steps !== null ? steps.toLocaleString() : "—"}
            </span>
            {steps !== null && (
              <span className="text-xs font-semibold text-emerald-300">{stepPct}%</span>
            )}
          </div>
          <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-cyan-400 transition-all duration-500"
              style={{ width: `${stepPct}%` }}
            />
          </div>
        </div>

        {/* Heart Rate Tile */}
        <div className="rounded-2xl bg-slate-900/75 border border-slate-800/90 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400 flex items-center gap-1.5">
              <Heart className="w-3.5 h-3.5 text-rose-400" />
              Heart Rate
            </span>
            {rhr !== null && (
              <span className="rounded-full bg-rose-500/15 border border-rose-500/25 px-2 py-0.5 text-[11px] font-semibold text-rose-300">
                Resting {rhr}
              </span>
            )}
          </div>
          <div className="flex items-baseline gap-2">
            <span className="text-2xl font-bold text-white">
              {avgHr !== null ? avgHr : rhr !== null ? rhr : "—"}
            </span>
            <span className="text-xs text-slate-400">
              {avgHr !== null ? "avg bpm" : rhr !== null ? "resting bpm" : "bpm"}
            </span>
          </div>
          <div className="text-xs text-slate-400">
            {minHr !== null && maxHr !== null
              ? `Range today: ${minHr} – ${maxHr} bpm`
              : status.connected
              ? "No heart rate samples synced yet"
              : "Syncs avg, min–max & resting HR"}
          </div>
        </div>

        {/* Calories Burned Today Tile */}
        <div className="rounded-2xl bg-slate-900/75 border border-slate-800/90 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400 flex items-center gap-1.5">
              <Flame className="w-3.5 h-3.5 text-amber-400" />
              Burned Today
            </span>
            {estActiveBurn !== null && estActiveBurn > 0 && (
              <span className="rounded-full bg-amber-500/15 border border-amber-500/25 px-2 py-0.5 text-[11px] font-semibold text-amber-300">
                +{estActiveBurn.toLocaleString()} active
              </span>
            )}
          </div>
          <div className="flex items-baseline gap-2">
            <span className="text-2xl font-bold text-white">
              {estTotalBurn !== null ? estTotalBurn.toLocaleString() : "—"}
            </span>
            <span className="text-xs text-slate-400">kcal total</span>
          </div>
          <div className="text-xs text-slate-400">
            {burnSource === "watch_total"
              ? "Direct from Google Health watch burn"
              : burnSource === "steps_and_hr"
              ? "Estimated from steps, HR & BMR"
              : burnSource === "basal_only"
              ? "Elapsed resting BMR burn so far"
              : "Sync watch to estimate daily burn"}
          </div>
        </div>
      </div>

      {/* 7-Day Steps Mini Strip (shown when connected or data exists) */}
      {hasAny7dSteps && (
        <div className="space-y-2 pt-1">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>7-Day Steps</span>
            <span>Dashed line = {stepGoal.toLocaleString()} goal</span>
          </div>
          <div className="grid grid-cols-7 gap-2 items-end h-20">
            {metrics7d.map((m) => {
              const s = m.steps ?? 0;
              const hPct = Math.max(6, Math.round((s / max7dSteps) * 100));
              const goalPct = Math.round((stepGoal / max7dSteps) * 100);
              const met = s >= stepGoal;
              const shortDay = new Date(`${m.metric_date}T12:00:00`).toLocaleDateString(undefined, {
                weekday: "short",
              });
              return (
                <div key={m.metric_date} className="flex flex-col items-center gap-1 h-full">
                  <div className="relative w-full max-w-[34px] flex-1 bg-slate-900/80 rounded-lg overflow-hidden flex items-end border border-slate-800/70">
                    <div
                      className="absolute inset-x-0 border-t border-dashed border-slate-500/50"
                      style={{ bottom: `${goalPct}%` }}
                    />
                    <div
                      className={`w-full rounded-t-md transition-all ${
                        s === 0
                          ? "bg-slate-800"
                          : met
                          ? "bg-emerald-400/85"
                          : "bg-cyan-400/80"
                      }`}
                      style={{ height: `${hPct}%` }}
                      title={`${m.metric_date}: ${s.toLocaleString()} steps`}
                    />
                  </div>
                  <span className="text-[10px] text-slate-400">{shortDay}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
};
