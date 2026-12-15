import React, { useMemo, useState } from "react";
import { Check, Plus, Scale, TrendingDown, TrendingUp } from "lucide-react";
import { api, localIsoDate } from "../api";
import type { Profile, WeightEntry } from "../types";

interface WeightTrendCardProps {
  profile: Profile;
  entries: WeightEntry[];
  onWeightLogged: () => Promise<void>;
}

const KG_PER_LB = 0.45359237;

function toDisplay(kg: number, unit: "imperial" | "metric"): number {
  return unit === "imperial" ? Number((kg / KG_PER_LB).toFixed(1)) : Number(kg.toFixed(1));
}

function formatShortDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export const WeightTrendCard: React.FC<WeightTrendCardProps> = ({
  profile,
  entries,
  onWeightLogged,
}) => {
  const unit = profile.unit_system;
  const unitLabel = unit === "imperial" ? "lb" : "kg";

  const [showForm, setShowForm] = useState(false);
  const [weightVal, setWeightVal] = useState<string>(() =>
    String(toDisplay(profile.weight_kg, unit))
  );
  const [dateVal, setDateVal] = useState<string>(() => localIsoDate());
  const [noteVal, setNoteVal] = useState("");
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [activeIdx, setActiveIdx] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  React.useEffect(() => {
    setWeightVal(String(toDisplay(profile.weight_kg, unit)));
  }, [profile.weight_kg, unit]);

  const sorted = useMemo(
    () =>
      [...entries].sort((a, b) => a.recorded_date.localeCompare(b.recorded_date)),
    [entries]
  );

  const currentDisplay = toDisplay(
    sorted.length > 0 ? sorted[sorted.length - 1].weight_kg : profile.weight_kg,
    unit
  );
  const goalDisplay = toDisplay(profile.goal_weight_kg, unit);
  const deltaFromStart =
    sorted.length >= 2
      ? Number(
          (
            toDisplay(sorted[sorted.length - 1].weight_kg, unit) -
            toDisplay(sorted[0].weight_kg, unit)
          ).toFixed(1)
        )
      : null;
  const toGoal = Number((currentDisplay - goalDisplay).toFixed(1));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = parseFloat(weightVal);
    if (Number.isNaN(parsed) || parsed <= 0) {
      setError("Enter a valid weight.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const weightKg = unit === "imperial" ? parsed * KG_PER_LB : parsed;
      await api.addWeight({
        recorded_date: dateVal || localIsoDate(),
        weight_kg: Number(weightKg.toFixed(2)),
        note: noteVal.trim() || undefined,
      });
      setNoteVal("");
      setShowForm(false);
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 2500);
      await onWeightLogged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not log weight.");
    } finally {
      setSaving(false);
    }
  };

  // Build SVG chart geometry
  const width = 640;
  const height = 210;
  const padLeft = 48;
  const padRight = 18;
  const padTop = 20;
  const padBottom = 30;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const chartPoints = useMemo(() => {
    if (sorted.length === 0) return [];
    return sorted.map((e) => ({
      id: e.id,
      date: e.recorded_date,
      value: toDisplay(e.weight_kg, unit),
      note: e.note,
    }));
  }, [sorted, unit]);

  const { minY, maxY, coords, goalY, linePath, areaPath, yTicks } = useMemo(() => {
    const vals = chartPoints.map((p) => p.value);
    if (vals.length === 0) {
      vals.push(currentDisplay);
    }
    // Include goal weight in range if reasonably close so user sees progress toward goal
    const allForBounds = [...vals, goalDisplay];
    const rawMin = Math.min(...allForBounds);
    const rawMax = Math.max(...allForBounds);
    const span = Math.max(unit === "imperial" ? 4 : 2, rawMax - rawMin);
    const lo = Math.floor(rawMin - span * 0.15);
    const hi = Math.ceil(rawMax + span * 0.15);
    const range = Math.max(1, hi - lo);

    const yFor = (v: number) => padTop + ((hi - v) / range) * plotH;

    const pts = chartPoints.map((p, idx) => {
      const x =
        chartPoints.length === 1
          ? padLeft + plotW / 2
          : padLeft + (idx / (chartPoints.length - 1)) * plotW;
      return { ...p, x, y: yFor(p.value) };
    });

    const lPath =
      pts.length >= 2
        ? pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ")
        : "";

    const aPath =
      pts.length >= 2
        ? `${lPath} L ${pts[pts.length - 1].x.toFixed(1)} ${(padTop + plotH).toFixed(1)} L ${pts[0].x.toFixed(1)} ${(padTop + plotH).toFixed(1)} Z`
        : "";

    const mid = Number(((lo + hi) / 2).toFixed(1));
    return {
      minY: lo,
      maxY: hi,
      coords: pts,
      goalY: yFor(goalDisplay),
      linePath: lPath,
      areaPath: aPath,
      yTicks: [hi, mid, lo],
    };
  }, [chartPoints, currentDisplay, goalDisplay, plotH, plotW, unit]);

  const activePoint =
    activeIdx !== null && coords[activeIdx]
      ? coords[activeIdx]
      : coords.length > 0
      ? coords[coords.length - 1]
      : null;

  return (
    <section className="glass-card rounded-3xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <Scale className="w-4 h-4 text-sky-400" />
            Weight Progress
          </h2>
          <div className="flex flex-wrap items-center gap-2.5 text-xs text-slate-400 mt-0.5">
            <span>
              Current:{" "}
              <strong className="text-white">
                {currentDisplay} {unitLabel}
              </strong>
            </span>
            <span>•</span>
            <span>
              Goal:{" "}
              <strong className="text-emerald-300">
                {goalDisplay} {unitLabel}
              </strong>
            </span>
            {toGoal > 0 ? (
              <>
                <span>•</span>
                <span>
                  {toGoal} {unitLabel} to go
                </span>
              </>
            ) : (
              <>
                <span>•</span>
                <span className="text-emerald-300 font-semibold">Goal reached!</span>
              </>
            )}
            {deltaFromStart !== null && (
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                  deltaFromStart <= 0
                    ? "bg-emerald-500/15 text-emerald-300"
                    : "bg-amber-500/15 text-amber-300"
                }`}
              >
                {deltaFromStart <= 0 ? (
                  <TrendingDown className="w-3 h-3" />
                ) : (
                  <TrendingUp className="w-3 h-3" />
                )}
                {deltaFromStart > 0 ? `+${deltaFromStart}` : deltaFromStart} {unitLabel}
              </span>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {savedFlash && (
            <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-400">
              <Check className="w-3.5 h-3.5" /> Logged
            </span>
          )}
          <button
            type="button"
            onClick={() => setShowForm((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3.5 py-2 text-xs font-semibold text-white transition cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5 text-emerald-400" />
            {showForm ? "Cancel" : "Log Weight"}
          </button>
        </div>
      </div>

      {/* Inline quick weight logger */}
      {showForm && (
        <form
          onSubmit={handleSubmit}
          className="rounded-2xl bg-slate-950/75 border border-slate-800 p-3.5 grid grid-cols-1 sm:grid-cols-12 gap-2.5 items-end"
        >
          <label className="sm:col-span-3 block">
            <span className="text-[11px] text-slate-400">Weight ({unitLabel})</span>
            <input
              type="number"
              step="0.1"
              required
              value={weightVal}
              onChange={(e) => setWeightVal(e.target.value)}
              className="mt-1 w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm font-semibold text-white focus:border-emerald-500 focus:outline-none"
            />
          </label>
          <label className="sm:col-span-3 block">
            <span className="text-[11px] text-slate-400">Date</span>
            <input
              type="date"
              required
              value={dateVal}
              onChange={(e) => setDateVal(e.target.value)}
              className="mt-1 w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-xs text-white focus:border-emerald-500 focus:outline-none"
            />
          </label>
          <label className="sm:col-span-4 block">
            <span className="text-[11px] text-slate-400">Note (optional)</span>
            <input
              type="text"
              value={noteVal}
              onChange={(e) => setNoteVal(e.target.value)}
              placeholder="e.g. morning weigh-in"
              className="mt-1 w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
            />
          </label>
          <button
            type="submit"
            disabled={saving}
            className="sm:col-span-2 rounded-xl bg-emerald-500 hover:bg-emerald-400 px-3 py-2 text-xs font-semibold text-slate-950 transition cursor-pointer disabled:opacity-60"
          >
            {saving ? "Saving..." : "Save"}
          </button>
          {error && <p className="sm:col-span-12 text-xs text-rose-300">{error}</p>}
        </form>
      )}

      {/* Weight Trend SVG Chart */}
      {coords.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-700/80 bg-slate-900/40 p-6 text-center space-y-2.5">
          <p className="text-sm font-medium text-slate-200">
            Log your first weigh-in to start tracking your weight-loss curve
          </p>
          <p className="text-xs text-slate-400">
            Your starting weight is set to {currentDisplay} {unitLabel} with a goal of {goalDisplay}{" "}
            {unitLabel}.
          </p>
          {!showForm && (
            <button
              type="button"
              onClick={() => setShowForm(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 transition cursor-pointer"
            >
              <Scale className="w-3.5 h-3.5" />
              Log Today&apos;s Weight
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          {activePoint && (
            <div className="flex items-center justify-between text-xs px-1">
              <span className="text-slate-400">
                {formatShortDate(activePoint.date)}
                {activePoint.note ? ` — ${activePoint.note}` : ""}
              </span>
              <span className="font-semibold text-emerald-300">
                {activePoint.value} {unitLabel}
              </span>
            </div>
          )}

          <div className="w-full overflow-hidden rounded-2xl bg-slate-950/60 border border-slate-800/80 p-2">
            <svg
              viewBox={`0 0 ${width} ${height}`}
              className="w-full h-44 sm:h-52 select-none"
              role="img"
              aria-label="Weight loss progress chart"
            >
              <defs>
                <linearGradient id="weightAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#34d399" stopOpacity="0.32" />
                  <stop offset="100%" stopColor="#34d399" stopOpacity="0.02" />
                </linearGradient>
              </defs>

              {/* Horizontal grid lines + Y labels */}
              {yTicks.map((tick) => {
                const y = padTop + ((maxY - tick) / Math.max(1, maxY - minY)) * plotH;
                return (
                  <g key={tick}>
                    <line
                      x1={padLeft}
                      y1={y}
                      x2={width - padRight}
                      y2={y}
                      stroke="rgba(148, 163, 184, 0.12)"
                      strokeWidth="1"
                    />
                    <text
                      x={padLeft - 8}
                      y={y + 4}
                      textAnchor="end"
                      fill="#94a3b8"
                      fontSize="11"
                    >
                      {tick}
                    </text>
                  </g>
                );
              })}

              {/* Goal weight reference line */}
              <line
                x1={padLeft}
                y1={goalY}
                x2={width - padRight}
                y2={goalY}
                stroke="#38bdf8"
                strokeWidth="1.5"
                strokeDasharray="6 5"
                opacity="0.75"
              />
              <text
                x={width - padRight}
                y={Math.max(padTop + 10, goalY - 6)}
                textAnchor="end"
                fill="#7dd3fc"
                fontSize="11"
                fontWeight="600"
              >
                Goal {goalDisplay} {unitLabel}
              </text>

              {/* Area fill & trend line */}
              {areaPath && <path d={areaPath} fill="url(#weightAreaGrad)" />}
              {linePath && (
                <path
                  d={linePath}
                  fill="none"
                  stroke="#34d399"
                  strokeWidth="3"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              )}

              {/* Data points */}
              {coords.map((pt, idx) => {
                const isSelected = activePoint?.id === pt.id;
                return (
                  <g
                    key={pt.id}
                    className="cursor-pointer"
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={() => setActiveIdx(idx)}
                  >
                    <circle cx={pt.x} cy={pt.y} r="14" fill="transparent" />
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r={isSelected ? 6 : 4.5}
                      fill={isSelected ? "#34d399" : "#0f172a"}
                      stroke="#34d399"
                      strokeWidth="2.5"
                    />
                  </g>
                );
              })}

              {/* X-axis date labels (first, middle, last) */}
              {coords.length === 1 ? (
                <text
                  x={coords[0].x}
                  y={height - 8}
                  textAnchor="middle"
                  fill="#94a3b8"
                  fontSize="11"
                >
                  {formatShortDate(coords[0].date)}
                </text>
              ) : (
                [0, Math.floor((coords.length - 1) / 2), coords.length - 1]
                  .filter((v, i, arr) => arr.indexOf(v) === i)
                  .map((idx) => (
                    <text
                      key={coords[idx].id}
                      x={coords[idx].x}
                      y={height - 8}
                      textAnchor={
                        idx === 0
                          ? "start"
                          : idx === coords.length - 1
                          ? "end"
                          : "middle"
                      }
                      fill="#94a3b8"
                      fontSize="11"
                    >
                      {formatShortDate(coords[idx].date)}
                    </text>
                  ))
              )}
            </svg>
          </div>

          {coords.length === 1 && (
            <p className="text-[11px] text-slate-400 text-center">
              Log one more weigh-in on another day to draw your weight-loss trend line.
            </p>
          )}
        </div>
      )}
    </section>
  );
};
