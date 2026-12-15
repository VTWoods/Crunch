import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CalendarDays,
  Camera,
  Dumbbell,
  Loader2,
  UserCircle2,
  Zap,
} from "lucide-react";
import { api, localIsoDate, mondayIsoDate } from "./api";
import type {
  DailyMealsResponse,
  DashboardData,
  DayPreference,
  Exercise,
  ScheduledWorkout,
  WeeklySchedule,
  WeightEntry,
} from "./types";
import { DashboardView } from "./components/DashboardView";
import { FoodLoggerView } from "./components/FoodLoggerView";
import { WeeklyPlanView } from "./components/WeeklyPlanView";
import { ExercisesView } from "./components/ExercisesView";
import { ProfileView } from "./components/ProfileView";

type TabId = "today" | "food" | "plan" | "exercises" | "profile";

const NAV_ITEMS: { id: TabId; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "today", label: "Today", icon: Activity },
  { id: "food", label: "Food", icon: Camera },
  { id: "plan", label: "Plan", icon: CalendarDays },
  { id: "exercises", label: "Exercises", icon: Dumbbell },
  { id: "profile", label: "Physique", icon: UserCircle2 },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>("today");
  const [selectedDate, setSelectedDate] = useState<string>(() => localIsoDate());
  const [weekStart, setWeekStart] = useState<string>(() => mondayIsoDate());

  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [dailyMeals, setDailyMeals] = useState<DailyMealsResponse | null>(null);
  const [schedule, setSchedule] = useState<WeeklySchedule | null>(null);
  const [preferences, setPreferences] = useState<DayPreference[]>([]);
  const [exercises, setExercises] = useState<Exercise[]>([]);
  const [weightEntries, setWeightEntries] = useState<WeightEntry[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const [dash, meals, sched, prefs, exs, weights] = await Promise.all([
        api.getDashboard(localIsoDate()),
        api.getMeals(selectedDate),
        api.getSchedule(weekStart),
        api.getPreferences(),
        api.listExercises(),
        api.listWeight(),
      ]);
      setDashboard(dash);
      setDailyMeals(meals);
      setSchedule(sched);
      setPreferences(prefs);
      setExercises(exs);
      setWeightEntries(weights);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to connect to Crunch API.");
    } finally {
      setLoading(false);
    }
  }, [selectedDate, weekStart]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleDateChange = async (newDate: string) => {
    setSelectedDate(newDate);
    try {
      const meals = await api.getMeals(newDate);
      setDailyMeals(meals);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load meals.");
    }
  };

  const handleWeekChange = async (newWeekStart: string) => {
    setWeekStart(newWeekStart);
    try {
      const sched = await api.getSchedule(newWeekStart);
      setSchedule(sched);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load schedule.");
    }
  };

  const handleToggleWorkout = async (workout: ScheduledWorkout) => {
    await api.updateScheduledWorkout(workout.id, { completed: !workout.completed });
    await loadAll();
  };

  return (
    <div className="min-h-screen bg-[#090d16] text-slate-100 flex flex-col md:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden md:flex md:w-64 md:flex-col md:fixed md:inset-y-0 border-r border-slate-800/80 bg-[#0c1220]/95 px-4 py-6">
        <div className="flex items-center gap-3 px-2 mb-8">
          <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-emerald-400 to-cyan-500 flex items-center justify-center shadow-lg shadow-emerald-500/20">
            <Zap className="w-5 h-5 text-slate-950 fill-slate-950" />
          </div>
          <div>
            <div className="text-lg font-extrabold tracking-tight text-white">Crunch</div>
            <div className="text-[11px] text-slate-400">Calories &amp; Weekly Fitness</div>
          </div>
        </div>

        <nav className="space-y-1.5 flex-1">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setActiveTab(id)}
                className={`w-full flex items-center gap-3 rounded-2xl px-3.5 py-2.5 text-sm font-medium transition cursor-pointer ${
                  active
                    ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                }`}
              >
                <Icon className="w-4 h-4" />
                {label}
              </button>
            );
          })}
        </nav>

        {dashboard && (
          <div className="rounded-2xl bg-slate-900/80 border border-slate-800 p-3.5 text-xs space-y-1">
            <div className="text-slate-400">Daily Target</div>
            <div className="text-lg font-bold text-white">
              {dashboard.profile.targets.daily_calorie_target.toLocaleString()} kcal
            </div>
            <div className="text-[11px] text-emerald-400">
              {dashboard.daily_meals.remaining_calories >= 0
                ? `${dashboard.daily_meals.remaining_calories.toLocaleString()} kcal remaining today`
                : `${Math.abs(dashboard.daily_meals.remaining_calories).toLocaleString()} kcal over`}
            </div>
          </div>
        )}
      </aside>

      {/* Mobile Top Bar */}
      <header className="md:hidden sticky top-0 z-30 backdrop-blur-md bg-[#090d16]/85 border-b border-slate-800/70 px-4 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-emerald-400 to-cyan-500 flex items-center justify-center">
            <Zap className="w-4 h-4 text-slate-950 fill-slate-950" />
          </div>
          <span className="text-base font-extrabold tracking-tight text-white">Crunch</span>
        </div>
        {dashboard && (
          <span className="rounded-full bg-slate-900 border border-slate-800 px-3 py-1 text-xs font-semibold text-emerald-300">
            {dashboard.daily_meals.total_calories} /{" "}
            {dashboard.profile.targets.daily_calorie_target} kcal
          </span>
        )}
      </header>

      {/* Main Content */}
      <main className="flex-1 md:pl-64 pb-24 md:pb-10">
        <div className="max-w-5xl mx-auto px-4 sm:px-6 py-5 sm:py-7">
          {loading ? (
            <div className="flex flex-col items-center justify-center py-24 gap-3 text-slate-400">
              <Loader2 className="w-8 h-8 animate-spin text-emerald-400" />
              <p className="text-sm">Loading Crunch...</p>
            </div>
          ) : error ? (
            <div className="glass-card rounded-3xl p-6 text-center space-y-3">
              <p className="text-sm text-rose-300 font-medium">{error}</p>
              <button
                type="button"
                onClick={() => void loadAll()}
                className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                Retry
              </button>
            </div>
          ) : (
            <>
              {activeTab === "today" && dashboard && (
                <DashboardView
                  data={dashboard}
                  weightEntries={weightEntries}
                  onToggleWorkout={handleToggleWorkout}
                  onRefresh={loadAll}
                  onNavigate={setActiveTab}
                />
              )}
              {activeTab === "food" && dailyMeals && dashboard && (
                <FoodLoggerView
                  selectedDate={selectedDate}
                  onDateChange={handleDateChange}
                  dailyMeals={dailyMeals}
                  geminiConfigured={dashboard.gemini_configured}
                  onMealsChanged={loadAll}
                />
              )}
              {activeTab === "plan" && schedule && (
                <WeeklyPlanView
                  schedule={schedule}
                  preferences={preferences}
                  exercises={exercises}
                  onWeekChange={handleWeekChange}
                  onRefresh={loadAll}
                />
              )}
              {activeTab === "exercises" && (
                <ExercisesView exercises={exercises} onRefresh={loadAll} />
              )}
              {activeTab === "profile" && dashboard && (
                <ProfileView
                  profile={dashboard.profile}
                  weightEntries={weightEntries}
                  onRefresh={loadAll}
                />
              )}
            </>
          )}
        </div>
      </main>

      {/* Mobile Bottom Navigation */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 backdrop-blur-xl bg-[#0c1220]/95 border-t border-slate-800/80 safe-bottom">
        <div className="grid grid-cols-5 px-1 pt-1.5">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setActiveTab(id)}
                className={`flex flex-col items-center gap-0.5 py-1.5 rounded-xl transition cursor-pointer ${
                  active ? "text-emerald-400" : "text-slate-400"
                }`}
              >
                <Icon className="w-5 h-5" />
                <span className="text-[10px] font-medium">{label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
