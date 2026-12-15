import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  Flame,
  Minus,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { api } from "../api";
import type {
  DayFocus,
  DayIntensity,
  DayPreference,
  Exercise,
  ScheduledWorkout,
  WeeklySchedule,
} from "../types";

interface WeeklyPlanViewProps {
  schedule: WeeklySchedule;
  preferences: DayPreference[];
  exercises: Exercise[];
  onWeekChange: (weekStart: string) => void;
  onRefresh: () => Promise<void>;
}

const SHORT_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const INTENSITIES: { id: DayIntensity; label: string; color: string }[] = [
  { id: "rest", label: "Rest", color: "bg-slate-800 text-slate-400" },
  { id: "light", label: "Light", color: "bg-sky-500/20 text-sky-300 border-sky-500/35" },
  { id: "moderate", label: "Mod", color: "bg-emerald-500/20 text-emerald-300 border-emerald-500/35" },
  { id: "heavy", label: "Heavy", color: "bg-amber-500/20 text-amber-300 border-amber-500/35" },
];

const FOCUSES: { id: DayFocus; label: string }[] = [
  { id: "balanced", label: "Balanced" },
  { id: "cardio", label: "Cardio" },
  { id: "strength", label: "Strength" },
  { id: "hiit", label: "HIIT" },
  { id: "core", label: "Core" },
  { id: "mobility", label: "Mobility" },
];

function shiftWeek(weekStartIso: string, deltaWeeks: number): string {
  const d = new Date(`${weekStartIso}T12:00:00`);
  d.setDate(d.getDate() + deltaWeeks * 7);
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, "0");
  const dy = String(d.getDate()).padStart(2, "0");
  return `${yr}-${mo}-${dy}`;
}

export const WeeklyPlanView: React.FC<WeeklyPlanViewProps> = ({
  schedule,
  preferences,
  exercises,
  onWeekChange,
  onRefresh,
}) => {
  const [localPrefs, setLocalPrefs] = useState<DayPreference[]>(preferences);
  const [showPrefs, setShowPrefs] = useState<boolean>(true);
  const [generating, setGenerating] = useState<boolean>(false);
  const [addingDay, setAddingDay] = useState<number | null>(null);
  const [selectedExId, setSelectedExId] = useState<number>(exercises[0]?.id ?? 0);
  const [addSets, setAddSets] = useState<number>(3);
  const [addAmount, setAddAmount] = useState<number>(12);
  const [error, setError] = useState<string | null>(null);

  React.useEffect(() => {
    setLocalPrefs(preferences);
  }, [preferences]);

  const updatePref = (
    dow: number,
    patch: Partial<Pick<DayPreference, "intensity" | "preferred_focus">>
  ) => {
    setLocalPrefs((prev) =>
      prev.map((p) => (p.day_of_week === dow ? { ...p, ...patch } : p))
    );
  };

  const handleSaveAndGenerate = async () => {
    setGenerating(true);
    setError(null);
    try {
      await api.updatePreferences(localPrefs);
      await api.generateSchedule(schedule.week_start);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate schedule.");
    } finally {
      setGenerating(false);
    }
  };

  const handleToggle = async (w: ScheduledWorkout) => {
    await api.updateScheduledWorkout(w.id, { completed: !w.completed });
    await onRefresh();
  };

  const handleAdjustAmount = async (w: ScheduledWorkout, delta: number) => {
    const step = w.unit_label === "min" || w.unit_label === "sec" ? 5 : 2;
    const nextAmount = Math.max(1, w.amount + delta * step);
    await api.updateScheduledWorkout(w.id, { amount: nextAmount });
    await onRefresh();
  };

  const handleAdjustSets = async (w: ScheduledWorkout, delta: number) => {
    const nextSets = Math.max(1, Math.min(10, w.sets + delta));
    await api.updateScheduledWorkout(w.id, { sets: nextSets });
    await onRefresh();
  };

  const handleDeleteEntry = async (id: number) => {
    await api.deleteScheduledWorkout(id);
    await onRefresh();
  };

  const openAddModal = (dow: number) => {
    const first = exercises.find((e) => e.is_selected) ?? exercises[0];
    if (first) {
      setSelectedExId(first.id);
      setAddSets(first.base_sets);
      setAddAmount(first.base_amount);
    }
    setAddingDay(dow);
  };

  const handleAddSubmit = async () => {
    if (addingDay === null || !selectedExId) return;
    const ex = exercises.find((e) => e.id === selectedExId);
    await api.addScheduledWorkout({
      week_start: schedule.week_start,
      day_of_week: addingDay,
      exercise_id: selectedExId,
      sets: addSets,
      amount: addAmount,
      unit_label: ex?.unit_label,
    });
    setAddingDay(null);
    await onRefresh();
  };

  return (
    <div className="space-y-5">
      {/* Header & Week Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Weekly Exercise Plan</h1>
          <p className="text-xs text-slate-400">
            Configure heavier &amp; lighter days, then generate exact prescriptions from your
            selected exercises
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1 rounded-2xl bg-slate-900 border border-slate-800 px-2 py-1.5">
            <button
              type="button"
              onClick={() => onWeekChange(shiftWeek(schedule.week_start, -1))}
              className="p-1 rounded-lg hover:bg-slate-800 text-slate-300 cursor-pointer"
              aria-label="Previous week"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <span className="px-2 text-xs font-semibold text-white">
              Week of {schedule.week_start}
            </span>
            <button
              type="button"
              onClick={() => onWeekChange(shiftWeek(schedule.week_start, 1))}
              className="p-1 rounded-lg hover:bg-slate-800 text-slate-300 cursor-pointer"
              aria-label="Next week"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
          <button
            type="button"
            onClick={() => setShowPrefs((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-900 border border-slate-800 hover:border-slate-700 px-3 py-2 text-xs font-medium text-slate-200 cursor-pointer"
          >
            <SlidersHorizontal className="w-3.5 h-3.5 text-emerald-400" />
            {showPrefs ? "Hide Day Config" : "Day Preferences"}
          </button>
        </div>
      </div>

      {/* Weekly Totals Banner */}
      <div className="grid grid-cols-3 gap-3">
        <div className="glass-card rounded-2xl p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Planned Time</div>
          <div className="text-xl font-bold text-white mt-0.5">
            {schedule.total_planned_minutes} <span className="text-xs font-normal text-slate-400">min</span>
          </div>
        </div>
        <div className="glass-card rounded-2xl p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Est. Weekly Burn</div>
          <div className="text-xl font-bold text-amber-300 mt-0.5">
            {schedule.total_planned_calories.toLocaleString()}{" "}
            <span className="text-xs font-normal text-slate-400">kcal</span>
          </div>
        </div>
        <div className="glass-card rounded-2xl p-3.5">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Completed</div>
          <div className="text-xl font-bold text-emerald-300 mt-0.5">
            {schedule.completed_workouts}/{schedule.total_workouts}
          </div>
        </div>
      </div>

      {/* Day Preference Configurator */}
      {showPrefs && (
        <section className="glass-card rounded-3xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-white">Day-by-Day Intensity Preferences</h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Pick which days you prefer heavier workouts, lighter activity, or full rest
              </p>
            </div>
            <button
              type="button"
              disabled={generating}
              onClick={handleSaveAndGenerate}
              className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-400 px-4 py-2.5 text-xs font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 hover:brightness-110 disabled:opacity-60 transition cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${generating ? "animate-spin" : ""}`} />
              {generating ? "Building Plan..." : "Save & Generate Week"}
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-7 gap-2.5">
            {localPrefs.map((pref) => (
              <div
                key={pref.day_of_week}
                className="rounded-2xl bg-slate-900/75 border border-slate-800/90 p-3 flex flex-col gap-2"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-white">
                    {SHORT_DAYS[pref.day_of_week]}
                  </span>
                  <span className="text-[10px] uppercase tracking-wider text-slate-400">
                    {pref.intensity}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1">
                  {INTENSITIES.map((lvl) => (
                    <button
                      key={lvl.id}
                      type="button"
                      onClick={() => updatePref(pref.day_of_week, { intensity: lvl.id })}
                      className={`rounded-lg px-1.5 py-1 text-[11px] font-medium border transition cursor-pointer ${
                        pref.intensity === lvl.id
                          ? `${lvl.color} border-current font-semibold`
                          : "bg-slate-950/60 text-slate-500 border-slate-800/80 hover:text-slate-300"
                      }`}
                    >
                      {lvl.label}
                    </button>
                  ))}
                </div>
                {pref.intensity !== "rest" && (
                  <select
                    value={pref.preferred_focus}
                    onChange={(e) =>
                      updatePref(pref.day_of_week, {
                        preferred_focus: e.target.value as DayFocus,
                      })
                    }
                    className="rounded-lg bg-slate-950 border border-slate-800 px-2 py-1 text-[11px] text-slate-300 focus:border-emerald-500 focus:outline-none"
                  >
                    {FOCUSES.map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.label}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            ))}
          </div>

          {error && (
            <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}
        </section>
      )}

      {/* 7-Day Workout Cards */}
      <div className="space-y-3.5">
        {schedule.days.map((day) => (
          <section key={day.day_of_week} className="glass-card rounded-3xl p-4 sm:p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <h3 className="text-base font-bold text-white">{day.day_name}</h3>
                <span className="text-xs text-slate-500">{day.date}</span>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                    day.intensity === "heavy"
                      ? "bg-amber-500/20 text-amber-300"
                      : day.intensity === "moderate"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : day.intensity === "light"
                      ? "bg-sky-500/20 text-sky-300"
                      : "bg-slate-800 text-slate-400"
                  }`}
                >
                  {day.intensity}
                </span>
              </div>

              <div className="flex items-center gap-3">
                {day.total_count > 0 && (
                  <span className="text-xs text-slate-400 flex items-center gap-1">
                    <Flame className="w-3.5 h-3.5 text-amber-400" />
                    {day.total_minutes} min • ~{day.total_calories} kcal
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => openAddModal(day.day_of_week)}
                  className="inline-flex items-center gap-1 rounded-xl bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5 text-emerald-400" />
                  Add
                </button>
              </div>
            </div>

            {day.workouts.length === 0 ? (
              <p className="text-xs text-slate-500 py-1">
                Rest &amp; recovery day — tap &ldquo;Add&rdquo; if you want to include an optional
                walk or stretch.
              </p>
            ) : (
              <div className="space-y-2">
                {day.workouts.map((w) => (
                  <div
                    key={w.id}
                    className={`rounded-2xl border p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 transition ${
                      w.completed
                        ? "bg-emerald-500/10 border-emerald-500/25"
                        : "bg-slate-900/65 border-slate-800/80"
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <button
                        type="button"
                        onClick={() => handleToggle(w)}
                        className="mt-0.5 flex-shrink-0 cursor-pointer"
                        aria-label={`Mark ${w.exercise_name} complete`}
                      >
                        {w.completed ? (
                          <CheckCircle2 className="w-5 h-5 text-emerald-400" />
                        ) : (
                          <Circle className="w-5 h-5 text-slate-500 hover:text-slate-300" />
                        )}
                      </button>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`text-sm font-semibold ${
                              w.completed ? "line-through text-slate-400" : "text-white"
                            }`}
                          >
                            {w.exercise_name}
                          </span>
                          <span className="rounded-lg bg-emerald-500/15 border border-emerald-500/25 px-2 py-0.5 text-xs font-bold text-emerald-300">
                            {w.prescription_text}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-400 mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                          <span className="capitalize">{w.category}</span>
                          <span>•</span>
                          <span className="capitalize">{w.equipment.replace("_", " ")}</span>
                          <span>•</span>
                          <span>{w.estimated_minutes} min</span>
                          <span>•</span>
                          <span>~{w.estimated_calories} kcal</span>
                          <span>•</span>
                          <a
                            href={w.youtube_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-sky-400 hover:text-sky-300 font-medium underline-offset-2 hover:underline"
                          >
                            How-to ↗
                          </a>
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 self-end sm:self-center">
                      {w.unit_label !== "min" && (
                        <div className="flex items-center gap-1 rounded-xl bg-slate-950/80 border border-slate-800 px-1.5 py-1 text-[11px]">
                          <button
                            type="button"
                            onClick={() => handleAdjustSets(w, -1)}
                            className="p-0.5 text-slate-400 hover:text-white cursor-pointer"
                            title="Decrease sets"
                          >
                            <Minus className="w-3 h-3" />
                          </button>
                          <span className="px-1 text-slate-300">{w.sets}s</span>
                          <button
                            type="button"
                            onClick={() => handleAdjustSets(w, 1)}
                            className="p-0.5 text-slate-400 hover:text-white cursor-pointer"
                            title="Increase sets"
                          >
                            <Plus className="w-3 h-3" />
                          </button>
                        </div>
                      )}
                      <div className="flex items-center gap-1 rounded-xl bg-slate-950/80 border border-slate-800 px-1.5 py-1 text-[11px]">
                        <button
                          type="button"
                          onClick={() => handleAdjustAmount(w, -1)}
                          className="p-0.5 text-slate-400 hover:text-white cursor-pointer"
                          title={`Decrease ${w.unit_label}`}
                        >
                          <Minus className="w-3 h-3" />
                        </button>
                        <span className="px-1 text-slate-200 font-medium">
                          {w.amount} {w.unit_label}
                        </span>
                        <button
                          type="button"
                          onClick={() => handleAdjustAmount(w, 1)}
                          className="p-0.5 text-slate-400 hover:text-white cursor-pointer"
                          title={`Increase ${w.unit_label}`}
                        >
                          <Plus className="w-3 h-3" />
                        </button>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleDeleteEntry(w.id)}
                        className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 cursor-pointer"
                        aria-label={`Remove ${w.exercise_name}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        ))}
      </div>

      {/* Add Exercise Modal */}
      {addingDay !== null && (
        <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="glass-card rounded-3xl p-5 w-full max-w-md space-y-4">
            <h3 className="text-lg font-bold text-white">
              Add Exercise to {SHORT_DAYS[addingDay]}
            </h3>

            <label className="block space-y-1">
              <span className="text-xs text-slate-400">Exercise</span>
              <select
                value={selectedExId}
                onChange={(e) => {
                  const id = Number(e.target.value);
                  setSelectedExId(id);
                  const found = exercises.find((ex) => ex.id === id);
                  if (found) {
                    setAddSets(found.base_sets);
                    setAddAmount(found.base_amount);
                  }
                }}
                className="w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2.5 text-sm text-white"
              >
                {exercises.map((ex) => (
                  <option key={ex.id} value={ex.id}>
                    {ex.name} ({ex.equipment.replace("_", " ")})
                  </option>
                ))}
              </select>
            </label>

            <div className="grid grid-cols-2 gap-3">
              <label className="block space-y-1">
                <span className="text-xs text-slate-400">Sets</span>
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={addSets}
                  onChange={(e) => setAddSets(Math.max(1, Number(e.target.value)))}
                  className="w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs text-slate-400">
                  Amount ({exercises.find((e) => e.id === selectedExId)?.unit_label ?? "reps"})
                </span>
                <input
                  type="number"
                  min={1}
                  max={180}
                  value={addAmount}
                  onChange={(e) => setAddAmount(Math.max(1, Number(e.target.value)))}
                  className="w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </label>
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setAddingDay(null)}
                className="rounded-xl px-4 py-2 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleAddSubmit}
                className="rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                Add to Day
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
