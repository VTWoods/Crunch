import React from "react";

interface CalorieRingProps {
  consumed: number;
  target: number;
  totalBurned: number;
  projectedDailyBurn: number;
  burnFromWatch: boolean;
  protein: number;
  proteinTarget: number;
  carbs: number;
  carbsTarget: number;
  fat: number;
  fatTarget: number;
}

export const CalorieRing: React.FC<CalorieRingProps> = ({
  consumed,
  target,
  totalBurned,
  projectedDailyBurn,
  burnFromWatch,
  protein,
  proteinTarget,
  carbs,
  carbsTarget,
  fat,
  fatTarget,
}) => {
  const safeTarget = Math.max(1, target);
  const ratio = Math.min(1.15, consumed / safeTarget);
  const clamped = Math.min(1, ratio);
  const remaining = target - consumed;
  const over = remaining < 0;

  // Net energy balance so far today: negative means burning more than eaten (deficit)
  const netBalance = consumed - totalBurned;
  const inDeficit = netBalance <= 0;
  const maxCompare = Math.max(totalBurned, consumed, 1);
  const eatenBarPct = Math.min(100, Math.round((consumed / maxCompare) * 100));
  const burnedBarPct = Math.min(100, Math.round((totalBurned / maxCompare) * 100));

  const size = 196;
  const strokeWidth = 16;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference * (1 - clamped);

  const ringColor = over ? "#fb7185" : ratio > 0.88 ? "#fbbf24" : "#34d399";

  const macros = [
    { label: "Protein", value: protein, max: proteinTarget, bar: "bg-emerald-400" },
    { label: "Carbs", value: carbs, max: carbsTarget, bar: "bg-sky-400" },
    { label: "Fat", value: fat, max: fatTarget, bar: "bg-amber-400" },
  ];

  return (
    <div className="glass-card rounded-3xl p-5 flex flex-col sm:flex-row items-center gap-6">
      <div className="relative flex-shrink-0" style={{ width: size, height: size }}>
        <svg width={size} height={size} className="-rotate-90">
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke="rgba(148, 163, 184, 0.14)"
            strokeWidth={strokeWidth}
          />
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={ringColor}
            strokeWidth={strokeWidth}
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={offset}
            className="transition-all duration-500 ease-out"
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center text-center px-3">
          <span className="text-xs uppercase tracking-wider text-slate-400 font-medium">
            {over ? "Over Budget" : "Remaining"}
          </span>
          <span
            className={`text-3xl font-bold tracking-tight mt-0.5 ${
              over ? "text-rose-400" : "text-white"
            }`}
          >
            {Math.abs(remaining).toLocaleString()}
          </span>
          <span className="text-xs text-slate-400 mt-0.5">kcal</span>
        </div>
      </div>

      <div className="flex-1 w-full space-y-4">
        <div className="grid grid-cols-3 gap-2.5 text-center">
          <div className="rounded-2xl bg-slate-900/70 border border-slate-800/80 px-3 py-2.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Target</div>
            <div className="text-base font-semibold text-white mt-0.5">
              {target.toLocaleString()}
            </div>
          </div>
          <div className="rounded-2xl bg-slate-900/70 border border-slate-800/80 px-3 py-2.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Eaten</div>
            <div className="text-base font-semibold text-emerald-300 mt-0.5">
              {consumed.toLocaleString()}
            </div>
          </div>
          <div className="rounded-2xl bg-slate-900/70 border border-slate-800/80 px-3 py-2.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">
              Burned {burnFromWatch ? "(Watch)" : "(Est)"}
            </div>
            <div className="text-base font-semibold text-amber-300 mt-0.5">
              {totalBurned.toLocaleString()}
            </div>
          </div>
        </div>

        {/* Burned vs Eaten Energy Balance */}
        <div className="rounded-2xl bg-slate-900/75 border border-slate-800/80 px-3.5 py-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-slate-300 font-medium">Burned vs. Eaten Today</span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                inDeficit
                  ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/25"
                  : "bg-rose-500/15 text-rose-300 border border-rose-500/25"
              }`}
            >
              {inDeficit
                ? `${Math.abs(netBalance).toLocaleString()} kcal deficit • On track`
                : `+${netBalance.toLocaleString()} kcal above burn so far`}
            </span>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center gap-2 text-[11px]">
              <span className="w-12 text-slate-400">Burned</span>
              <div className="flex-1 h-2 rounded-full bg-slate-800/90 overflow-hidden">
                <div
                  className="h-full rounded-full bg-amber-400 transition-all duration-500"
                  style={{ width: `${burnedBarPct}%` }}
                />
              </div>
              <span className="w-14 text-right font-semibold text-amber-300">
                {totalBurned.toLocaleString()}
              </span>
            </div>
            <div className="flex items-center gap-2 text-[11px]">
              <span className="w-12 text-slate-400">Eaten</span>
              <div className="flex-1 h-2 rounded-full bg-slate-800/90 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${
                    inDeficit ? "bg-emerald-400" : "bg-rose-400"
                  }`}
                  style={{ width: `${eatenBarPct}%` }}
                />
              </div>
              <span
                className={`w-14 text-right font-semibold ${
                  inDeficit ? "text-emerald-300" : "text-rose-300"
                }`}
              >
                {consumed.toLocaleString()}
              </span>
            </div>
          </div>

          <div className="text-[11px] text-slate-400">
            {inDeficit
              ? `You've burned ${Math.abs(netBalance).toLocaleString()} more kcal than you've eaten so far today (full-day est. ~${projectedDailyBurn.toLocaleString()} kcal).`
              : `You've eaten ${netBalance.toLocaleString()} kcal more than burned so far (full-day est. ~${projectedDailyBurn.toLocaleString()} kcal).`}
          </div>
        </div>

        <div className="space-y-2.5">
          {macros.map((m) => {
            const pct = Math.min(100, Math.round((m.value / Math.max(1, m.max)) * 100));
            return (
              <div key={m.label}>
                <div className="flex justify-between text-xs mb-1">
                  <span className="text-slate-300 font-medium">{m.label}</span>
                  <span className="text-slate-400">
                    <span className="text-slate-100 font-medium">{Math.round(m.value)}g</span> /{" "}
                    {m.max}g
                  </span>
                </div>
                <div className="h-2 rounded-full bg-slate-800/90 overflow-hidden">
                  <div
                    className={`h-full rounded-full ${m.bar} transition-all duration-500`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
