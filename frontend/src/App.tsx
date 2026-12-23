import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  CalendarDays,
  Camera,
  Dumbbell,
  Loader2,
  LogOut,
  MoreVertical,
  Settings,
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

export type TabId = "today" | "food" | "plan" | "exercises" | "settings";
type MainTabId = Exclude<TabId, "settings">;

const NAV_ITEMS: {
  id: MainTabId;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}[] = [
  { id: "today", label: "Today", icon: Activity },
  { id: "food", label: "Food", icon: Camera },
  { id: "plan", label: "Plan", icon: CalendarDays },
  { id: "exercises", label: "Exercises", icon: Dumbbell },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>("today");
  const [previousTab, setPreviousTab] = useState<MainTabId>("today");
  const [menuOpen, setMenuOpen] = useState<boolean>(false);
  const menuRef = useRef<HTMLDivElement>(null);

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
  const [oauthNotice, setOauthNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null
  );

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const gh = params.get("google_health");
    if (gh === "connected") {
      setOauthNotice({ kind: "ok", text: "Google Health connected and synced!" });
      window.history.replaceState({}, "", window.location.pathname);
    } else if (gh === "error") {
      const reason = params.get("reason") || "authorization failed";
      setOauthNotice({ kind: "error", text: `Google Health connection error: ${reason}` });
      setActiveTab("settings");
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      // Load dashboard first so auth redirects / first-time user provisioning happen cleanly once
      const dash = await api.getDashboard(localIsoDate());
      const [meals, sched, prefs, exs, weights] = await Promise.all([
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

  // Quietly refresh dashboard state when returning to the PWA after > 60s away
  // so scheduled background watch syncs appear automatically without manual reload.
  const hiddenAtRef = useRef<number | null>(null);
  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        hiddenAtRef.current = Date.now();
      } else if (document.visibilityState === "visible" && hiddenAtRef.current !== null) {
        const awayMs = Date.now() - hiddenAtRef.current;
        hiddenAtRef.current = null;
        if (awayMs >= 60_000) {
          void loadAll();
        }
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => document.removeEventListener("visibilitychange", onVisibilityChange);
  }, [loadAll]);

  useEffect(() => {
    if (!menuOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  const navigateTo = (tab: TabId) => {
    if (tab === "settings" && activeTab !== "settings") {
      setPreviousTab(activeTab);
    }
    setActiveTab(tab);
    setMenuOpen(false);
  };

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

  const pendingMealCount =
    dailyMeals?.pending_meals?.length ?? dashboard?.daily_meals.pending_meals?.length ?? 0;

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
                onClick={() => navigateTo(id)}
                className={`w-full flex items-center gap-3 rounded-2xl px-3.5 py-2.5 text-sm font-medium transition cursor-pointer ${
                  active
                    ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                }`}
              >
                <Icon className="w-4 h-4" />
                <span className="flex-1 text-left">{label}</span>
                {id === "food" && pendingMealCount > 0 && (
                  <span className="rounded-full bg-amber-500/20 border border-amber-400/40 px-2 py-0.5 text-[10px] font-bold text-amber-200">
                    {pendingMealCount}
                  </span>
                )}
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
            <div
              className={`text-[11px] ${
                dashboard.daily_meals.is_cheat_day ? "text-violet-300" : "text-emerald-400"
              }`}
            >
              {dashboard.daily_meals.is_cheat_day
                ? "Cheat day • full budget counted"
                : dashboard.daily_meals.remaining_calories >= 0
                ? `${dashboard.daily_meals.remaining_calories.toLocaleString()} kcal remaining today`
                : `${Math.abs(dashboard.daily_meals.remaining_calories).toLocaleString()} kcal over`}
            </div>
          </div>
        )}
      </aside>

      {/* Main Column */}
      <div className="flex-1 md:pl-64 flex flex-col min-h-screen">
        {/* Top Bar (Mobile & Desktop) with Three-Dot Menu at Top Right */}
        <header className="sticky top-0 z-30 backdrop-blur-md bg-[#090d16]/85 border-b border-slate-800/70">
          <div className="max-w-5xl mx-auto px-4 sm:px-6 py-3 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="md:hidden w-8 h-8 rounded-xl bg-gradient-to-br from-emerald-400 to-cyan-500 flex items-center justify-center">
                <Zap className="w-4 h-4 text-slate-950 fill-slate-950" />
              </div>
              <span className="md:hidden text-base font-extrabold tracking-tight text-white">
                Crunch
              </span>
              <span className="hidden md:inline text-xs font-medium uppercase tracking-wider text-slate-400">
                {activeTab === "settings"
                  ? "Settings"
                  : NAV_ITEMS.find((n) => n.id === activeTab)?.label ?? "Today"}
              </span>
            </div>

            <div className="flex items-center gap-2.5">
              {dashboard && (
                <span
                  className={`md:hidden rounded-full bg-slate-900 border px-3 py-1 text-xs font-semibold ${
                    dashboard.daily_meals.is_cheat_day
                      ? "border-violet-500/40 text-violet-300"
                      : "border-slate-800 text-emerald-300"
                  }`}
                >
                  {dashboard.daily_meals.is_cheat_day
                    ? `Cheat • ${dashboard.daily_meals.total_calories} kcal`
                    : `${dashboard.daily_meals.total_calories} / ${dashboard.profile.targets.daily_calorie_target} kcal`}
                </span>
              )}

              {/* Three-Dot Overflow Menu */}
              <div className="relative" ref={menuRef}>
                <button
                  type="button"
                  onClick={() => setMenuOpen((open) => !open)}
                  aria-label="More options"
                  aria-expanded={menuOpen}
                  aria-haspopup="menu"
                  className={`p-2 rounded-xl border transition cursor-pointer ${
                    menuOpen || activeTab === "settings"
                      ? "bg-slate-800 border-emerald-500/40 text-emerald-300"
                      : "bg-slate-900/80 border-slate-800 text-slate-300 hover:text-white hover:border-slate-700"
                  }`}
                >
                  <MoreVertical className="w-5 h-5" />
                </button>

                {menuOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 mt-2 w-64 rounded-2xl bg-[#101828] border border-slate-700/80 shadow-2xl shadow-black/70 py-1.5 z-50"
                  >
                    {dashboard?.current_user && (
                      <div className="px-4 py-2.5 border-b border-slate-800/90 flex items-center gap-2.5">
                        <UserCircle2 className="w-5 h-5 text-slate-400 flex-shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-white truncate">
                            {dashboard.current_user.display_name}
                          </div>
                          <div className="text-[11px] text-slate-400 truncate">
                            {dashboard.current_user.email || dashboard.current_user.username}
                          </div>
                        </div>
                      </div>
                    )}
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => navigateTo("settings")}
                      className={`w-full flex items-center gap-3 px-4 py-2.5 text-left transition cursor-pointer ${
                        activeTab === "settings"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "text-slate-200 hover:bg-slate-800/80"
                      }`}
                    >
                      <Settings className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                      <div>
                        <div className="text-sm font-semibold">Settings</div>
                        <div className="text-[11px] text-slate-400">
                          Physique, calorie target &amp; units
                        </div>
                      </div>
                    </button>
                    {dashboard?.current_user.logout_url && (
                      <a
                        href={dashboard.current_user.logout_url}
                        role="menuitem"
                        className="w-full flex items-center gap-3 px-4 py-2.5 text-left text-slate-300 hover:text-rose-300 hover:bg-rose-500/10 border-t border-slate-800/90 transition"
                      >
                        <LogOut className="w-4 h-4 flex-shrink-0" />
                        <span className="text-sm font-medium">Sign out</span>
                      </a>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        </header>

        {/* Main Content */}
        <main className="flex-1 pb-24 md:pb-10">
          <div className="max-w-5xl mx-auto px-4 sm:px-6 py-5 sm:py-7">
            {loading ? (
              <div className="flex flex-col items-center justify-center py-24 gap-3 text-slate-400">
                <Loader2 className="w-8 h-8 animate-spin text-emerald-400" />
                <p className="text-sm">Loading Crunch...</p>
              </div>
            ) : error ? (
              <div className="glass-card rounded-3xl p-6 text-center space-y-3">
                <p className="text-sm text-rose-300 font-medium">{error}</p>
                <div className="flex items-center justify-center gap-2.5">
                  <button
                    type="button"
                    onClick={() => void loadAll()}
                    className="rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
                  >
                    Retry
                  </button>
                  <button
                    type="button"
                    onClick={() => window.location.reload()}
                    className="rounded-xl bg-slate-800 border border-slate-700 px-4 py-2 text-xs font-semibold text-slate-200 cursor-pointer"
                  >
                    Reload Page
                  </button>
                </div>
              </div>
            ) : (
              <>
                {oauthNotice && (
                  <div
                    className={`mb-5 rounded-2xl border px-4 py-3 text-xs flex items-center justify-between gap-3 ${
                      oauthNotice.kind === "ok"
                        ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
                        : "border-rose-500/35 bg-rose-500/10 text-rose-200"
                    }`}
                  >
                    <span>{oauthNotice.text}</span>
                    <button
                      type="button"
                      onClick={() => setOauthNotice(null)}
                      className="text-slate-300 hover:text-white font-semibold cursor-pointer"
                    >
                      Dismiss
                    </button>
                  </div>
                )}
                {activeTab === "today" && dashboard && (
                  <DashboardView
                    data={dashboard}
                    weightEntries={weightEntries}
                    onToggleWorkout={handleToggleWorkout}
                    onRefresh={loadAll}
                    onNavigate={navigateTo}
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
                {activeTab === "settings" && dashboard && (
                  <ProfileView
                    profile={dashboard.profile}
                    googleHealth={dashboard.google_health}
                    weightEntries={weightEntries}
                    onRefresh={loadAll}
                    onBack={() => navigateTo(previousTab)}
                  />
                )}
              </>
            )}
          </div>
        </main>
      </div>

      {/* Mobile Bottom Navigation */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 backdrop-blur-xl bg-[#0c1220]/95 border-t border-slate-800/80 safe-bottom">
        <div className="grid grid-cols-4 px-1 pt-1.5">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => navigateTo(id)}
                className={`flex flex-col items-center gap-0.5 py-1.5 rounded-xl transition cursor-pointer ${
                  active ? "text-emerald-400" : "text-slate-400"
                }`}
              >
                <span className="relative">
                  <Icon className="w-5 h-5" />
                  {id === "food" && pendingMealCount > 0 && (
                    <span className="absolute -top-1.5 -right-2.5 min-w-[16px] h-4 px-1 rounded-full bg-amber-400 text-slate-950 text-[10px] font-extrabold flex items-center justify-center">
                      {pendingMealCount}
                    </span>
                  )}
                </span>
                <span className="text-[10px] font-medium">{label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
