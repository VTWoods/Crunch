import React, { useEffect, useState } from "react";
import {
  Camera,
  CheckCircle2,
  Circle,
  Clock,
  Flame,
  Pizza,
  Play,
  RotateCcw,
  Timer,
  Utensils,
  Calendar,
} from "lucide-react";
import { api } from "../api";
import type { DashboardData, ScheduledWorkout, WeightEntry } from "../types";
import { CalorieRing } from "./CalorieRing";
import { FoodBreakdownSection } from "./FoodBreakdownSection";
import { HealthMetricsCard } from "./HealthMetricsCard";
import { WeightTrendCard } from "./WeightTrendCard";

interface DashboardViewProps {
  data: DashboardData;
  weightEntries: WeightEntry[];
  onToggleWorkout: (workout: ScheduledWorkout) => Promise<void>;
  onRefresh: () => Promise<void>;
  onNavigate: (tab: "today" | "food" | "plan" | "exercises" | "settings") => void;
}

export const DashboardView: React.FC<DashboardViewProps> = ({
  data,
  weightEntries,
  onToggleWorkout,
  onRefresh,
  onNavigate,
}) => {
  const [timerSec, setTimerSec] = useState<number>(0);
  const [timerRunning, setTimerRunning] = useState<boolean>(false);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [togglingCheatDay, setTogglingCheatDay] = useState<boolean>(false);

  useEffect(() => {
    if (!timerRunning || timerSec <= 0) {
      if (timerSec === 0 && timerRunning) setTimerRunning(false);
      return;
    }
    const id = window.setInterval(() => {
      setTimerSec((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [timerRunning, timerSec]);

  const startTimer = (seconds: number) => {
    setTimerSec(seconds);
    setTimerRunning(true);
  };

  const { daily_meals, today_schedule, profile, weekly_summary, history_7d } = data;

  const handleToggleTodayCheatDay = async () => {
    if (togglingCheatDay) return;
    setTogglingCheatDay(true);
    try {
      await api.setCheatDay(data.today, !daily_meals.is_cheat_day);
      await onRefresh();
    } finally {
      setTogglingCheatDay(false);
    }
  };
  const weekPct =
    weekly_summary.total_workouts > 0
      ? Math.round((weekly_summary.completed_workouts / weekly_summary.total_workouts) * 100)
      : 0;

  // Total calories burned so far today: prefer Google Health watch total, else elapsed BMR + workouts
  const now = new Date();
  const elapsedHours = Math.max(0.5, now.getHours() + now.getMinutes() / 60);
  const elapsedBmr = Math.round(profile.targets.bmr * (elapsedHours / 24));
  const watchTotalBurn = data.today_health?.estimated_total_calories ?? null;
  const burnFromWatch = watchTotalBurn !== null && watchTotalBurn > 0;
  const totalBurnedToday = burnFromWatch
    ? watchTotalBurn
    : elapsedBmr + today_schedule.completed_calories;
  const projectedDailyBurn = Math.max(profile.targets.tdee, totalBurnedToday);

  // Average daily deficit across days in the last 7 days where meals were logged
  const healthByDate = new Map(data.health_metrics_7d.map((m) => [m.metric_date, m]));
  const loggedDeficits: number[] = [];
  for (const day of history_7d) {
    if (day.calories_in <= 0) continue;
    const isToday = day.date === data.today;
    const h = healthByDate.get(day.date);
    const dayBurn = isToday
      ? totalBurnedToday
      : h?.estimated_total_calories ?? profile.targets.tdee;
    loggedDeficits.push(dayBurn - day.calories_in);
  }
  const avgDeficit7d =
    loggedDeficits.length > 0
      ? Math.round(loggedDeficits.reduce((sum, v) => sum + v, 0) / loggedDeficits.length)
      : null;

  // Yesterday's final recap (uses last synced watch total burn + logged meals + steps + workouts)
  const yesterdayHistory =
    history_7d.length >= 2 ? history_7d[history_7d.length - 2] : null;
  const yesterdayHealth = yesterdayHistory
    ? healthByDate.get(yesterdayHistory.date) ?? null
    : null;
  const yesterdayWatchBurn = yesterdayHealth?.estimated_total_calories ?? null;
  const yesterdayBurnFromWatch = yesterdayWatchBurn !== null && yesterdayWatchBurn > 0;
  const yesterdayBurn = yesterdayBurnFromWatch ? yesterdayWatchBurn : profile.targets.tdee;
  const yesterdayEaten = yesterdayHistory?.calories_in ?? 0;
  const yesterdayHasMeals = yesterdayEaten > 0;
  const yesterdayDeficit = yesterdayHasMeals ? yesterdayBurn - yesterdayEaten : null;
  const yesterdayKcalPerUnit = profile.unit_system === "imperial" ? 3500 : 7700;
  const yesterdayUnitLabel = profile.unit_system === "imperial" ? "lb" : "kg";
  const yesterdayLabel = yesterdayHistory
    ? new Date(`${yesterdayHistory.date}T12:00:00`).toLocaleDateString(undefined, {
        weekday: "short",
        month: "short",
        day: "numeric",
      })
    : null;

  return (
    <div className="space-y-5">
      {/* Header greeting + quick snap */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-emerald-400">
            {today_schedule.day_name} • {data.today}
          </p>
          <h1 className="text-2xl font-bold text-white tracking-tight">
            Hi {profile.name}, let&apos;s hit your targets
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={togglingCheatDay}
            onClick={() => void handleToggleTodayCheatDay()}
            className={`inline-flex items-center gap-2 rounded-2xl px-3.5 py-2.5 text-sm font-semibold border transition active:scale-[0.98] disabled:opacity-60 cursor-pointer ${
              daily_meals.is_cheat_day
                ? "bg-violet-500/20 border-violet-400/50 text-violet-200 hover:bg-violet-500/30 shadow-lg shadow-violet-500/15"
                : "bg-slate-900/90 border-slate-700/90 text-slate-200 hover:bg-slate-800 hover:border-slate-600"
            }`}
          >
            <Pizza className="w-4 h-4 text-violet-300" />
            {daily_meals.is_cheat_day ? "Cheat Day On" : "Cheat Day"}
          </button>
          <button
            type="button"
            onClick={() => onNavigate("food")}
            className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-400 px-4 py-2.5 text-sm font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 hover:brightness-110 active:scale-[0.98] transition cursor-pointer"
          >
            <Camera className="w-4 h-4" />
            Snap Food Photo
          </button>
        </div>
      </div>

      {!data.gemini_configured && (
        <div className="rounded-2xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          <strong>Tip:</strong> Set <code className="font-mono">GEMINI_API_KEY</code> on the server
          to activate AI food photo calorie estimation. Manual logging and weekly workout planning
          are ready to use right now.
        </div>
      )}

      {/* Yesterday Recap Strip */}
      {yesterdayHistory && (
        <section className="glass-card rounded-2xl px-4 py-3.5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Yesterday
              </span>
              {yesterdayLabel && (
                <span className="text-xs text-slate-500">• {yesterdayLabel}</span>
              )}
              {yesterdayHistory.is_cheat_day && (
                <span className="rounded-full bg-violet-500/20 border border-violet-400/35 px-2 py-0.5 text-[10px] font-semibold text-violet-200">
                  Cheat Day
                </span>
              )}
            </div>
            {yesterdayDeficit !== null ? (
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  yesterdayDeficit >= 0
                    ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/25"
                    : "bg-rose-500/15 text-rose-300 border border-rose-500/25"
                }`}
              >
                {yesterdayDeficit >= 0
                  ? `-${yesterdayDeficit.toLocaleString()} kcal deficit (-${(
                      yesterdayDeficit / yesterdayKcalPerUnit
                    ).toFixed(2)} ${yesterdayUnitLabel})`
                  : `+${Math.abs(yesterdayDeficit).toLocaleString()} kcal surplus (+${(
                      Math.abs(yesterdayDeficit) / yesterdayKcalPerUnit
                    ).toFixed(2)} ${yesterdayUnitLabel})`}
              </span>
            ) : (
              <span className="rounded-full bg-slate-800/90 border border-slate-700/80 px-2.5 py-0.5 text-[11px] text-slate-400">
                No meals logged
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
            <div className="rounded-xl bg-slate-900/70 border border-slate-800/80 px-3 py-2 flex items-center justify-between">
              <span className="text-slate-400">Eaten</span>
              <span className="font-semibold text-white">
                {yesterdayHasMeals ? `${yesterdayEaten.toLocaleString()} kcal` : "—"}
              </span>
            </div>
            <div className="rounded-xl bg-slate-900/70 border border-slate-800/80 px-3 py-2 flex items-center justify-between">
              <span className="text-slate-400">
                Burned {yesterdayBurnFromWatch ? "(Watch)" : "(Est)"}
              </span>
              <span className="font-semibold text-amber-300">
                {yesterdayBurn.toLocaleString()} kcal
              </span>
            </div>
            <div className="rounded-xl bg-slate-900/70 border border-slate-800/80 px-3 py-2 flex items-center justify-between">
              <span className="text-slate-400">Steps</span>
              <span className="font-semibold text-cyan-300">
                {yesterdayHealth?.steps != null
                  ? yesterdayHealth.steps.toLocaleString()
                  : "—"}
              </span>
            </div>
            <div className="rounded-xl bg-slate-900/70 border border-slate-800/80 px-3 py-2 flex items-center justify-between">
              <span className="text-slate-400">Workouts</span>
              <span className="font-semibold text-emerald-300">
                {yesterdayHistory.workouts_total > 0
                  ? `${yesterdayHistory.workouts_completed}/${yesterdayHistory.workouts_total}`
                  : "Rest"}
              </span>
            </div>
          </div>
        </section>
      )}

      {/* Calorie Ring */}
      <CalorieRing
        consumed={daily_meals.total_calories}
        target={daily_meals.calorie_target}
        isCheatDay={daily_meals.is_cheat_day}
        totalBurned={totalBurnedToday}
        projectedDailyBurn={projectedDailyBurn}
        burnFromWatch={burnFromWatch}
        unitSystem={profile.unit_system}
        avgDeficit7d={avgDeficit7d}
        loggedDays7d={loggedDeficits.length}
        protein={daily_meals.total_protein_g}
        proteinTarget={profile.targets.protein_g}
        carbs={daily_meals.total_carbs_g}
        carbsTarget={profile.targets.carbs_g}
        fat={daily_meals.total_fat_g}
        fatTarget={profile.targets.fat_g}
      />

      {/* Watch Steps & Heart Rate (Google Health) */}
      <HealthMetricsCard
        status={data.google_health}
        todayMetric={data.today_health}
        metrics7d={data.health_metrics_7d}
        stepGoal={profile.step_goal}
        onSynced={onRefresh}
        onOpenSettings={() => onNavigate("settings")}
      />

      {/* Weight Progress Graph & Quick Logger */}
      <WeightTrendCard
        profile={profile}
        entries={weightEntries}
        onWeightLogged={onRefresh}
      />

      {/* Two column grid on desktop: Today's Workout & Today's Meals */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {/* Today's Workout Card */}
        <section className="glass-card rounded-3xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-white flex items-center gap-2">
                <Flame className="w-4 h-4 text-amber-400" />
                Today&apos;s Workout
              </h2>
              <p className="text-xs text-slate-400 mt-0.5 capitalize">
                {today_schedule.intensity === "rest"
                  ? "Scheduled rest & recovery day"
                  : `${today_schedule.intensity} day • ${today_schedule.total_minutes} min • ~${today_schedule.total_calories} kcal`}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("plan")}
              className="text-xs font-medium text-emerald-400 hover:text-emerald-300 cursor-pointer"
            >
              Edit week →
            </button>
          </div>

          {/* Quick Rest / Interval Timer */}
          {today_schedule.workouts.length > 0 && (
            <div className="flex items-center justify-between gap-2 rounded-2xl bg-slate-900/70 border border-slate-800/80 px-3.5 py-2">
              <div className="flex items-center gap-2 text-xs text-slate-300">
                <Timer className="w-4 h-4 text-sky-400" />
                <span className="font-mono text-sm font-semibold text-white">
                  {Math.floor(timerSec / 60)}:{String(timerSec % 60).padStart(2, "0")}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                {[30, 45, 60].map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => startTimer(s)}
                    className="rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1 text-xs font-medium text-slate-200 transition cursor-pointer"
                  >
                    {s}s
                  </button>
                ))}
                {timerRunning ? (
                  <button
                    type="button"
                    onClick={() => setTimerRunning(false)}
                    className="rounded-lg bg-rose-500/20 text-rose-300 px-2 py-1 text-xs font-medium cursor-pointer"
                  >
                    Stop
                  </button>
                ) : timerSec > 0 ? (
                  <button
                    type="button"
                    onClick={() => setTimerRunning(true)}
                    className="rounded-lg bg-emerald-500/20 text-emerald-300 p-1 cursor-pointer"
                    aria-label="Resume timer"
                  >
                    <Play className="w-3.5 h-3.5" />
                  </button>
                ) : null}
                {timerSec > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setTimerRunning(false);
                      setTimerSec(0);
                    }}
                    className="rounded-lg bg-slate-800 text-slate-400 p-1 cursor-pointer"
                    aria-label="Reset timer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            </div>
          )}

          {today_schedule.workouts.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-700/80 p-6 text-center space-y-2">
              <p className="text-sm text-slate-300 font-medium">Rest day — recover & hydrate</p>
              <p className="text-xs text-slate-400">
                Want to train today? Adjust your day preferences in the Weekly Plan tab.
              </p>
            </div>
          ) : (
            <ul className="space-y-2">
              {today_schedule.workouts.map((w) => {
                const isExpanded = expandedId === w.id;
                return (
                  <li
                    key={w.id}
                    className={`rounded-2xl border transition ${
                      w.completed
                        ? "bg-emerald-500/10 border-emerald-500/25"
                        : "bg-slate-900/60 border-slate-800/80 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center gap-3 p-3">
                      <button
                        type="button"
                        onClick={() => onToggleWorkout(w)}
                        className="flex-shrink-0 text-emerald-400 hover:scale-105 transition cursor-pointer"
                        aria-label={`Toggle ${w.exercise_name}`}
                      >
                        {w.completed ? (
                          <CheckCircle2 className="w-6 h-6 text-emerald-400" />
                        ) : (
                          <Circle className="w-6 h-6 text-slate-500" />
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={() => setExpandedId(isExpanded ? null : w.id)}
                        className="flex-1 text-left cursor-pointer"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`text-sm font-semibold ${
                              w.completed ? "line-through text-slate-400" : "text-white"
                            }`}
                          >
                            {w.exercise_name}
                          </span>
                          <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs font-semibold text-emerald-300">
                            {w.prescription_text}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-400 mt-0.5">
                          <span className="capitalize">{w.category}</span>
                          <span>•</span>
                          <span>{w.estimated_minutes} min</span>
                          <span>•</span>
                          <span>~{w.estimated_calories} kcal</span>
                          <span>•</span>
                          <a
                            href={w.youtube_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            className="text-sky-400 hover:text-sky-300 font-medium underline-offset-2 hover:underline"
                          >
                            How-to ↗
                          </a>
                        </div>
                      </button>
                    </div>
                    {isExpanded && w.instructions && (
                      <div className="px-12 pb-3 text-xs text-slate-300 leading-relaxed">
                        {w.instructions}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        {/* Today's Meals Card */}
        <section className="glass-card rounded-3xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-white flex items-center gap-2">
                <Utensils className="w-4 h-4 text-emerald-400" />
                Today&apos;s Meals
                {daily_meals.is_cheat_day && (
                  <span className="rounded-full bg-violet-500/20 border border-violet-400/35 px-2 py-0.5 text-[10px] font-semibold text-violet-200">
                    Cheat Day
                  </span>
                )}
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                {daily_meals.is_cheat_day
                  ? `Cheat day • ${daily_meals.total_calories.toLocaleString()} kcal budget counted${
                      daily_meals.meals.length > 0
                        ? ` (${daily_meals.meals.length} logged)`
                        : ""
                    }`
                  : `${daily_meals.meals.length} logged • ${daily_meals.total_calories.toLocaleString()} kcal total`}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("food")}
              className="text-xs font-medium text-emerald-400 hover:text-emerald-300 cursor-pointer"
            >
              Log food →
            </button>
          </div>

          {(daily_meals.pending_meals?.length ?? 0) > 0 && (
            <button
              type="button"
              onClick={() => onNavigate("food")}
              className="w-full rounded-2xl border border-amber-500/35 bg-amber-500/10 hover:bg-amber-500/15 px-3.5 py-2.5 flex items-center justify-between gap-2 text-left transition cursor-pointer"
            >
              <span className="inline-flex items-center gap-2 text-xs font-semibold text-amber-200">
                <Clock className="w-3.5 h-3.5 text-amber-300 flex-shrink-0" />
                {daily_meals.pending_meals.length} pending Gemini estimate
                {daily_meals.pending_meals.length === 1 ? "" : "s"} waiting to review
              </span>
              <span className="text-xs font-semibold text-amber-300 flex-shrink-0">Review →</span>
            </button>
          )}

          {daily_meals.meals.length === 0 ? (
            daily_meals.is_cheat_day ? (
              <div className="rounded-2xl border border-dashed border-violet-500/40 bg-violet-500/10 p-6 text-center space-y-3">
                <p className="text-sm text-violet-200 font-semibold flex items-center justify-center gap-1.5">
                  <Pizza className="w-4 h-4 text-violet-300" />
                  Cheat day active
                </p>
                <p className="text-xs text-slate-300">
                  Counting your full {daily_meals.calorie_target.toLocaleString()} kcal daily
                  allocation for today.
                </p>
                <button
                  type="button"
                  disabled={togglingCheatDay}
                  onClick={() => void handleToggleTodayCheatDay()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900/90 hover:bg-slate-800 border border-slate-700 px-3.5 py-2 text-xs font-semibold text-slate-200 transition cursor-pointer disabled:opacity-60"
                >
                  Turn off cheat day
                </button>
              </div>
            ) : (
              <div className="rounded-2xl border border-dashed border-slate-700/80 p-6 text-center space-y-3">
                <p className="text-sm text-slate-300 font-medium">No meals logged yet today</p>
                <p className="text-xs text-slate-400">
                  Take a photo of your plate to estimate calories automatically, or add an entry
                  manually.
                </p>
                <button
                  type="button"
                  onClick={() => onNavigate("food")}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 px-3.5 py-2 text-xs font-semibold text-white transition cursor-pointer"
                >
                  <Camera className="w-3.5 h-3.5 text-emerald-400" />
                  Estimate meal from photo
                </button>
              </div>
            )
          ) : (
            <ul className="space-y-2.5">
              {daily_meals.meals.map((meal) => (
                <li
                  key={meal.id}
                  className="flex items-start gap-3 rounded-2xl bg-slate-900/60 border border-slate-800/80 p-3"
                >
                  {meal.photo_url ? (
                    <img
                      src={meal.photo_url}
                      alt={meal.name}
                      className="w-12 h-12 rounded-xl object-cover flex-shrink-0 border border-slate-700"
                    />
                  ) : (
                    <div className="w-12 h-12 rounded-xl bg-slate-800/90 flex items-center justify-center flex-shrink-0 text-slate-400">
                      <Utensils className="w-5 h-5" />
                    </div>
                  )}
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-white truncate">{meal.name}</p>
                      <span className="text-sm font-bold text-emerald-300 flex-shrink-0">
                        {meal.calories} kcal
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400 capitalize mt-0.5">
                      {meal.meal_type} • P {Math.round(meal.protein_g)}g • C{" "}
                      {Math.round(meal.carbs_g)}g • F {Math.round(meal.fat_g)}g
                    </p>
                    <FoodBreakdownSection items={meal.items} compact />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Weekly Progress + 7-Day Calorie Strip */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Calendar className="w-4 h-4 text-sky-400" />
            <h2 className="text-base font-semibold text-white">7-Day Momentum</h2>
          </div>
          <div className="text-xs text-slate-400">
            Weekly workouts:{" "}
            <span className="text-white font-semibold">
              {weekly_summary.completed_workouts}/{weekly_summary.total_workouts} ({weekPct}%)
            </span>{" "}
            • Burned:{" "}
            <span className="text-amber-300 font-semibold">
              {weekly_summary.completed_calories} / {weekly_summary.total_planned_calories} kcal
            </span>
          </div>
        </div>

        <div className="grid grid-cols-7 gap-2 items-end h-28 pt-2">
          {history_7d.map((day) => {
            const maxRef = Math.max(day.calorie_target * 1.25, day.calories_in, 1);
            const hPct = Math.max(6, Math.round((day.calories_in / maxRef) * 100));
            const targetLinePct = Math.round((day.calorie_target / maxRef) * 100);
            const isOver = day.calories_in > day.calorie_target;
            const shortDay = new Date(`${day.date}T12:00:00`).toLocaleDateString(undefined, {
              weekday: "short",
            });
            return (
              <div key={day.date} className="flex flex-col items-center gap-1.5 h-full">
                <div className="relative w-full max-w-[34px] flex-1 bg-slate-900/80 rounded-xl overflow-hidden flex items-end border border-slate-800/70">
                  <div
                    className="absolute inset-x-0 border-t border-dashed border-slate-500/50"
                    style={{ bottom: `${targetLinePct}%` }}
                  />
                  <div
                    className={`w-full rounded-t-lg transition-all ${
                      day.is_cheat_day
                        ? "bg-violet-400/85"
                        : day.calories_in === 0
                        ? "bg-slate-800"
                        : isOver
                        ? "bg-rose-400/80"
                        : "bg-emerald-400/85"
                    }`}
                    style={{ height: `${hPct}%` }}
                    title={`${day.date}: ${day.calories_in} kcal ${
                      day.is_cheat_day ? "(Cheat Day)" : "eaten"
                    }, ${day.calories_burned} kcal burned`}
                  />
                </div>
                <span
                  className={`text-[10px] font-medium ${
                    day.is_cheat_day ? "text-violet-300 font-semibold" : "text-slate-400"
                  }`}
                >
                  {shortDay}
                </span>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
};
