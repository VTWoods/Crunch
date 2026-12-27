import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Battery,
  ExternalLink,
  Flame,
  Footprints,
  Heart,
  RefreshCw,
  Watch,
} from "lucide-react";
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

const FITBIT_RETURN_KEY = "crunch_fitbit_return_sync_at";
const FITBIT_RETURN_MAX_AGE_MS = 10 * 60 * 1000;
const FITBIT_RETURN_MIN_AWAY_MS = 1500;
const WATCH_STALE_MINUTES = 25;

function parseUtcIso(iso: string): Date {
  const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
  return new Date(normalized);
}

function formatClockOrRelative(iso: string | null): string | null {
  if (!iso) return null;
  const d = parseUtcIso(iso);
  if (Number.isNaN(d.getTime())) return null;
  const diffMin = Math.round((Date.now() - d.getTime()) / 60_000);
  if (diffMin >= 0 && diffMin < 2) return "just now";
  const isToday = d.toDateString() === new Date().toDateString();
  if (isToday) {
    return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }
  return d.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function getFitbitLaunchTarget(): { url: string; externalTab: boolean } {
  const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
  if (/Android/i.test(ua)) {
    return {
      url:
        "intent://#Intent;" +
        "package=com.fitbit.FitbitMobile;" +
        "action=android.intent.action.MAIN;" +
        "category=android.intent.category.LAUNCHER;" +
        "S.browser_fallback_url=https%3A%2F%2Fplay.google.com%2Fstore%2Fapps%2Fdetails%3Fid%3Dcom.fitbit.FitbitMobile;" +
        "end",
      externalTab: false,
    };
  }
  if (/iPhone|iPad|iPod/i.test(ua)) {
    return { url: "fitbit://", externalTab: false };
  }
  return { url: "https://www.fitbit.com", externalTab: true };
}

function readPendingFitbitLaunch(): number | null {
  try {
    const raw = window.sessionStorage.getItem(FITBIT_RETURN_KEY);
    if (!raw) return null;
    const ts = Number(raw);
    if (!Number.isFinite(ts)) return null;
    if (Date.now() - ts > FITBIT_RETURN_MAX_AGE_MS) {
      window.sessionStorage.removeItem(FITBIT_RETURN_KEY);
      return null;
    }
    return ts;
  } catch {
    return null;
  }
}

function clearPendingFitbitLaunch(): void {
  try {
    window.sessionStorage.removeItem(FITBIT_RETURN_KEY);
  } catch {
    // ignore storage errors
  }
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
  const [reconnecting, setReconnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [returnBanner, setReturnBanner] = useState<string | null>(null);
  const [awaitingFitbit, setAwaitingFitbit] = useState<boolean>(
    () => readPendingFitbitLaunch() !== null
  );

  const syncingRef = useRef(false);
  const prevWatchSyncRef = useRef<string | null>(status.watch_last_synced_at);
  const followUpTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (followUpTimerRef.current !== null) {
        window.clearTimeout(followUpTimerRef.current);
      }
    };
  }, []);

  const runSync = useCallback(
    async (opts?: { fromFitbitReturn?: boolean }) => {
      if (syncingRef.current) return;
      syncingRef.current = true;
      setSyncing(true);
      setError(null);
      if (followUpTimerRef.current !== null) {
        window.clearTimeout(followUpTimerRef.current);
        followUpTimerRef.current = null;
      }

      const priorWatchSync = prevWatchSyncRef.current;
      try {
        const res = await api.syncGoogleHealth(7);
        await onSynced();
        if (opts?.fromFitbitReturn) {
          const watchUpdated =
            res.watch_last_synced_at && res.watch_last_synced_at !== priorWatchSync;
          if (watchUpdated) {
            setReturnBanner("Pulled fresh watch sync from Google Health.");
          } else {
            setReturnBanner("Refreshed after Fitbit — checking once more in a moment...");
            followUpTimerRef.current = window.setTimeout(async () => {
              if (syncingRef.current) return;
              try {
                syncingRef.current = true;
                setSyncing(true);
                await api.syncGoogleHealth(7);
                await onSynced();
                setReturnBanner("Updated from Google Health.");
              } catch {
                // keep prior state quietly
              } finally {
                syncingRef.current = false;
                setSyncing(false);
              }
            }, 6000);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not sync Google Health.");
        void onSynced().catch(() => {});
      } finally {
        syncingRef.current = false;
        setSyncing(false);
      }
    },
    [onSynced]
  );

  const handleReconnect = async () => {
    setReconnecting(true);
    setError(null);
    try {
      const { auth_url } = await api.getGoogleHealthAuthUrl();
      window.location.href = auth_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start Google Health sign-in.");
      setReconnecting(false);
    }
  };

  // Auto-sync when returning to Crunch after launching Fitbit (including across PWA reloads)
  useEffect(() => {
    if (!status.connected || status.needs_reauth) return;

    const maybeTriggerReturnSync = () => {
      if (document.visibilityState !== "visible") return;
      const launchedAt = readPendingFitbitLaunch();
      if (launchedAt === null) return;
      if (Date.now() - launchedAt < FITBIT_RETURN_MIN_AWAY_MS) return;

      clearPendingFitbitLaunch();
      setAwaitingFitbit(false);
      void runSync({ fromFitbitReturn: true });
    };

    // Also handle the case where the OS reloaded the PWA tab on return
    maybeTriggerReturnSync();

    document.addEventListener("visibilitychange", maybeTriggerReturnSync);
    window.addEventListener("focus", maybeTriggerReturnSync);
    return () => {
      document.removeEventListener("visibilitychange", maybeTriggerReturnSync);
      window.removeEventListener("focus", maybeTriggerReturnSync);
    };
  }, [status.connected, runSync]);

  const handleOpenFitbit = () => {
    prevWatchSyncRef.current = status.watch_last_synced_at;
    setError(null);
    setReturnBanner(null);
    try {
      window.sessionStorage.setItem(FITBIT_RETURN_KEY, String(Date.now()));
    } catch {
      // ignore storage errors
    }
    setAwaitingFitbit(true);

    const target = getFitbitLaunchTarget();
    if (target.externalTab) {
      window.open(target.url, "_blank", "noopener,noreferrer");
    } else {
      window.location.href = target.url;
    }
  };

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

  const watchSyncLabel = formatClockOrRelative(status.watch_last_synced_at);
  const fetchedLabel = formatClockOrRelative(status.last_synced_at);

  const watchSyncDate = status.watch_last_synced_at ? parseUtcIso(status.watch_last_synced_at) : null;
  const appFetchDate = status.last_synced_at ? parseUtcIso(status.last_synced_at) : null;
  const watchAgeMin =
    watchSyncDate && !Number.isNaN(watchSyncDate.getTime())
      ? Math.round((Date.now() - watchSyncDate.getTime()) / 60_000)
      : null;
  const watchLagBehindFetchMin =
    watchSyncDate &&
    appFetchDate &&
    !Number.isNaN(watchSyncDate.getTime()) &&
    !Number.isNaN(appFetchDate.getTime())
      ? Math.round((appFetchDate.getTime() - watchSyncDate.getTime()) / 60_000)
      : null;
  const watchLooksStale =
    status.connected &&
    !status.needs_reauth &&
    ((watchAgeMin !== null && watchAgeMin >= WATCH_STALE_MINUTES) ||
      (watchLagBehindFetchMin !== null && watchLagBehindFetchMin >= 15));

  return (
    <section className="glass-card rounded-3xl p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Watch className="w-4 h-4 text-cyan-400" />
              Watch Activity
            </h2>
            {status.connected && status.needs_reauth && (
              <span className="rounded-full bg-amber-500/20 border border-amber-500/35 px-2.5 py-0.5 text-[11px] font-semibold text-amber-300">
                Reconnect required
              </span>
            )}
            {status.connected && status.watch_device_name && (
              <span className="rounded-full bg-slate-800/90 border border-slate-700/80 px-2 py-0.5 text-[11px] text-slate-300 inline-flex items-center gap-1">
                {status.watch_device_name}
                {status.watch_battery_level !== null && (
                  <span className="inline-flex items-center gap-0.5 text-slate-400">
                    • <Battery className="w-3 h-3 text-emerald-400" />
                    {status.watch_battery_level}%
                  </span>
                )}
              </span>
            )}
          </div>

          {status.connected ? (
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-400">
              {watchSyncLabel ? (
                <span>
                  Watch synced <span className="text-slate-200 font-medium">{watchSyncLabel}</span>
                </span>
              ) : !status.has_device_scope ? (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="text-cyan-300/90 hover:text-cyan-200 underline underline-offset-2 cursor-pointer"
                >
                  Reconnect to show watch sync time
                </button>
              ) : null}
              {(watchSyncLabel || !status.has_device_scope) && <span>•</span>}
              <span>
                App fetched{" "}
                <span className="text-slate-300">{fetchedLabel ?? "never"}</span>
              </span>
              <span>• Auto-syncs hourly</span>
            </div>
          ) : (
            <p className="text-xs text-slate-400">
              Connect Google Health to pull steps &amp; heart rate from your watch
            </p>
          )}
        </div>

        {status.connected && status.needs_reauth ? (
          <button
            type="button"
            disabled={reconnecting || !status.configured}
            onClick={() => void handleReconnect()}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-gradient-to-r from-amber-400 to-orange-400 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:brightness-110 transition cursor-pointer disabled:opacity-60"
          >
            <Watch className="w-3.5 h-3.5" />
            {reconnecting ? "Redirecting..." : "Reconnect Google Health"}
          </button>
        ) : status.connected ? (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleOpenFitbit}
              className="inline-flex items-center gap-1.5 rounded-2xl bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-500/30 px-3 py-2 text-xs font-semibold text-cyan-200 transition cursor-pointer"
              title="Open the Fitbit app to sync your watch, then return here to auto-refresh"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              Open Fitbit
            </button>
            <button
              type="button"
              disabled={syncing}
              onClick={() => void runSync()}
              className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3.5 py-2 text-xs font-semibold text-white transition cursor-pointer disabled:opacity-60"
            >
              <RefreshCw className={`w-3.5 h-3.5 text-cyan-400 ${syncing ? "animate-spin" : ""}`} />
              {syncing ? "Fetching..." : "Refresh"}
            </button>
          </div>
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

      {awaitingFitbit && (
        <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-3 py-2 text-xs text-cyan-200 flex items-center justify-between gap-2">
          <span>
            Sync your watch in Fitbit, then switch back here — Crunch will automatically refresh.
          </span>
          <button
            type="button"
            onClick={() => {
              clearPendingFitbitLaunch();
              setAwaitingFitbit(false);
            }}
            className="text-cyan-300 hover:text-white font-semibold flex-shrink-0 cursor-pointer"
          >
            Cancel
          </button>
        </div>
      )}

      {returnBanner && !awaitingFitbit && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200 flex items-center justify-between gap-2">
          <span>{returnBanner}</span>
          <button
            type="button"
            onClick={() => setReturnBanner(null)}
            className="text-emerald-300 hover:text-white font-semibold flex-shrink-0 cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {watchLooksStale && !awaitingFitbit && !returnBanner && (
        <div className="rounded-xl border border-slate-700/80 bg-slate-900/80 px-3 py-2 text-xs text-slate-300 flex flex-wrap items-center justify-between gap-2">
          <span>
            Your watch last uploaded to Google {watchSyncLabel}. Tap <strong>Open Fitbit</strong>{" "}
            to push fresh steps from your watch.
          </span>
        </div>
      )}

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
