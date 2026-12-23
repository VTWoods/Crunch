import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Camera,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  ImagePlus,
  Loader2,
  Minus,
  Pizza,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  Utensils,
} from "lucide-react";
import { api } from "../api";
import type { DailyMealsResponse, FoodItemEstimate, Meal, MealType } from "../types";
import { FoodBreakdownSection } from "./FoodBreakdownSection";

interface FoodLoggerViewProps {
  selectedDate: string;
  onDateChange: (newDate: string) => void;
  dailyMeals: DailyMealsResponse;
  geminiConfigured: boolean;
  onMealsChanged: () => Promise<void>;
}

const MEAL_TYPES: { id: MealType; label: string }[] = [
  { id: "breakfast", label: "Breakfast" },
  { id: "lunch", label: "Lunch" },
  { id: "dinner", label: "Dinner" },
  { id: "snack", label: "Snack" },
];

const PENDING_DRAFT_PREFIX = "crunch_pending_meal_draft_";
const PORTION_STEP_PCT = 25;
const MIN_PORTION_PCT = 25;
const MAX_PORTION_PCT = 500;

interface PendingDraft {
  name: string;
  calories: string;
  protein: string;
  carbs: string;
  fat: string;
  mealType: MealType;
  mealDate: string;
  portionPct: number;
}

function clampPortionPct(pct: number): number {
  const snapped = Math.round(pct / PORTION_STEP_PCT) * PORTION_STEP_PCT;
  return Math.min(MAX_PORTION_PCT, Math.max(MIN_PORTION_PCT, snapped));
}

function scaleFoodItems(items: FoodItemEstimate[], portionPct: number): FoodItemEstimate[] {
  if (portionPct === 100) return items;
  const factor = portionPct / 100;
  return items.map((item) => ({
    ...item,
    portion: item.portion ? `${item.portion} (${portionPct}%)` : `${portionPct}%`,
    calories: Math.max(0, Math.round(item.calories * factor)),
    protein_g: Math.max(0, Math.round(item.protein_g * factor * 10) / 10),
    carbs_g: Math.max(0, Math.round(item.carbs_g * factor * 10) / 10),
    fat_g: Math.max(0, Math.round(item.fat_g * factor * 10) / 10),
  }));
}

function formatAdjustedPortionNotes(
  originalNotes: string | null,
  portionPct: number
): string | null {
  if (portionPct === 100) return originalNotes;
  const trimmed = originalNotes?.trim();
  if (trimmed) {
    return `${trimmed} (Adjusted to ${portionPct}% portion)`;
  }
  return `Adjusted to ${portionPct}% of AI estimate.`;
}

function loadPendingDraft(meal: Meal): PendingDraft {
  const fallback: PendingDraft = {
    name: meal.name,
    calories: String(meal.calories),
    protein: String(Math.round(meal.protein_g)),
    carbs: String(Math.round(meal.carbs_g)),
    fat: String(Math.round(meal.fat_g)),
    mealType: meal.meal_type,
    mealDate: meal.meal_date,
    portionPct: 100,
  };
  try {
    const raw = window.localStorage.getItem(`${PENDING_DRAFT_PREFIX}${meal.id}`);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<PendingDraft>;
    return {
      name: typeof parsed.name === "string" ? parsed.name : fallback.name,
      calories: typeof parsed.calories === "string" ? parsed.calories : fallback.calories,
      protein: typeof parsed.protein === "string" ? parsed.protein : fallback.protein,
      carbs: typeof parsed.carbs === "string" ? parsed.carbs : fallback.carbs,
      fat: typeof parsed.fat === "string" ? parsed.fat : fallback.fat,
      mealType:
        parsed.mealType === "breakfast" ||
        parsed.mealType === "lunch" ||
        parsed.mealType === "dinner" ||
        parsed.mealType === "snack"
          ? parsed.mealType
          : fallback.mealType,
      mealDate:
        typeof parsed.mealDate === "string" && /^\d{4}-\d{2}-\d{2}$/.test(parsed.mealDate)
          ? parsed.mealDate
          : fallback.mealDate,
      portionPct:
        typeof parsed.portionPct === "number" && Number.isFinite(parsed.portionPct)
          ? clampPortionPct(parsed.portionPct)
          : fallback.portionPct,
    };
  } catch {
    return fallback;
  }
}

function savePendingDraft(mealId: number, draft: PendingDraft): void {
  try {
    window.localStorage.setItem(`${PENDING_DRAFT_PREFIX}${mealId}`, JSON.stringify(draft));
  } catch {
    // ignore storage quota / privacy mode errors
  }
}

function clearPendingDraft(mealId: number): void {
  try {
    window.localStorage.removeItem(`${PENDING_DRAFT_PREFIX}${mealId}`);
  } catch {
    // ignore
  }
}

function shiftDate(iso: string, deltaDays: number): string {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + deltaDays);
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, "0");
  const dy = String(d.getDate()).padStart(2, "0");
  return `${yr}-${mo}-${dy}`;
}

function defaultMealTypeForHour(now: Date = new Date()): MealType {
  const hour = now.getHours();
  if (hour >= 5 && hour < 11) return "breakfast";
  if (hour >= 11 && hour < 16) return "lunch";
  if (hour >= 16 && hour < 21) return "dinner";
  return "snack";
}

interface PendingMealCardProps {
  meal: Meal;
  selectedDate: string;
  onConfirm: (meal: Meal, draft: PendingDraft) => Promise<void>;
  onDiscard: (mealId: number) => Promise<void>;
}

const PendingMealCard: React.FC<PendingMealCardProps> = ({
  meal,
  selectedDate,
  onConfirm,
  onDiscard,
}) => {
  const [draft, setDraft] = useState<PendingDraft>(() => loadPendingDraft(meal));
  const [submitting, setSubmitting] = useState<"log" | "discard" | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const displayedItems = useMemo(
    () => scaleFoodItems(meal.items, draft.portionPct),
    [meal.items, draft.portionPct]
  );

  const updateDraft = (patch: Partial<PendingDraft>) => {
    setDraft((prev) => {
      const next = { ...prev, ...patch };
      savePendingDraft(meal.id, next);
      return next;
    });
  };

  const applyPortionPct = (targetPct: number) => {
    const nextPct = clampPortionPct(targetPct);
    const factor = nextPct / 100;
    updateDraft({
      portionPct: nextPct,
      calories: String(Math.min(10000, Math.max(0, Math.round(meal.calories * factor)))),
      protein: String(Math.min(1000, Math.max(0, Math.round(meal.protein_g * factor)))),
      carbs: String(Math.min(1500, Math.max(0, Math.round(meal.carbs_g * factor)))),
      fat: String(Math.min(1000, Math.max(0, Math.round(meal.fat_g * factor)))),
    });
  };

  const handleConfirm = async () => {
    const kcal = parseInt(draft.calories, 10);
    if (!draft.name.trim() || Number.isNaN(kcal) || kcal < 0) {
      setLocalError("Please enter a meal name and valid calorie count.");
      return;
    }
    setLocalError(null);
    setSubmitting("log");
    try {
      await onConfirm(meal, draft);
      clearPendingDraft(meal.id);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Failed to log meal.");
    } finally {
      setSubmitting(null);
    }
  };

  const handleDiscard = async () => {
    setLocalError(null);
    setSubmitting("discard");
    try {
      await onDiscard(meal.id);
      clearPendingDraft(meal.id);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Failed to discard pending estimate.");
      setSubmitting(null);
    }
  };

  return (
    <div className="rounded-2xl border border-amber-500/30 bg-slate-950/80 p-4 space-y-3.5">
      <div className="flex flex-col sm:flex-row gap-4">
        {meal.photo_url && (
          <img
            src={meal.photo_url}
            alt={draft.name || meal.name}
            className="w-full sm:w-32 h-32 rounded-2xl object-cover border border-slate-800 flex-shrink-0"
          />
        )}
        <div className="flex-1 space-y-3 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 border border-amber-500/30 px-2.5 py-0.5 text-[11px] font-semibold text-amber-200">
                <Clock className="w-3 h-3" />
                Pending Review
              </span>
              <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                {meal.source === "photo" ? "Photo" : "Text"}
              </span>
              {draft.mealDate !== selectedDate && (
                <span className="rounded-full bg-sky-500/15 border border-sky-500/30 px-2 py-0.5 text-[10px] font-semibold text-sky-200">
                  For {draft.mealDate}
                </span>
              )}
            </div>
            {meal.confidence && (
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                  meal.confidence === "high"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : meal.confidence === "medium"
                    ? "bg-amber-500/20 text-amber-300"
                    : "bg-rose-500/20 text-rose-300"
                }`}
              >
                {meal.confidence} confidence
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1">
              {MEAL_TYPES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => updateDraft({ mealType: m.id })}
                  className={`rounded-lg px-2 py-1 text-[11px] font-medium transition cursor-pointer ${
                    draft.mealType === m.id
                      ? "bg-emerald-500 text-slate-950 font-semibold"
                      : "bg-slate-900 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
            <input
              type="date"
              value={draft.mealDate}
              onChange={(e) => e.target.value && updateDraft({ mealDate: e.target.value })}
              aria-label="Pending meal date"
              className="rounded-lg bg-slate-900 border border-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 focus:border-emerald-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <input
              type="text"
              value={draft.name}
              onChange={(e) => updateDraft({ name: e.target.value })}
              placeholder="Meal name"
              className="rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
            />
            <div className="relative">
              <input
                type="number"
                value={draft.calories}
                onChange={(e) => updateDraft({ calories: e.target.value })}
                className="w-full rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm font-bold text-emerald-300"
              />
              <span className="absolute right-3 top-2.5 text-xs text-slate-400">kcal</span>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <label className="block">
              <span className="text-[11px] text-slate-400">Protein (g)</span>
              <input
                type="number"
                value={draft.protein}
                onChange={(e) => updateDraft({ protein: e.target.value })}
                className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
              />
            </label>
            <label className="block">
              <span className="text-[11px] text-slate-400">Carbs (g)</span>
              <input
                type="number"
                value={draft.carbs}
                onChange={(e) => updateDraft({ carbs: e.target.value })}
                className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
              />
            </label>
            <label className="block">
              <span className="text-[11px] text-slate-400">Fat (g)</span>
              <input
                type="number"
                value={draft.fat}
                onChange={(e) => updateDraft({ fat: e.target.value })}
                className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
              />
            </label>
          </div>

          <div
            className={`rounded-xl border px-3 py-2 flex flex-wrap items-center justify-between gap-2 transition ${
              draft.portionPct !== 100
                ? "border-emerald-500/35 bg-emerald-500/5"
                : "border-slate-800 bg-slate-900/80"
            }`}
          >
            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
              <span className="text-[11px] font-medium text-slate-400">Portion</span>
              <span
                className={`rounded-md px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${
                  draft.portionPct > 100
                    ? "bg-emerald-500/20 text-emerald-300"
                    : draft.portionPct < 100
                    ? "bg-amber-500/20 text-amber-200"
                    : "bg-slate-800 text-slate-200"
                }`}
              >
                {draft.portionPct}%
                {draft.portionPct !== 100 &&
                  ` (${draft.portionPct > 100 ? "+" : ""}${draft.portionPct - 100}%)`}
              </span>
              {draft.portionPct !== 100 && (
                <>
                  <span className="text-[11px] text-slate-500 tabular-nums">
                    orig {meal.calories} kcal
                  </span>
                  <button
                    type="button"
                    disabled={submitting !== null}
                    onClick={() => applyPortionPct(100)}
                    className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-40 transition cursor-pointer"
                    aria-label="Reset portion to 100%"
                  >
                    <RotateCcw className="w-3 h-3" />
                    Reset
                  </button>
                </>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={submitting !== null || draft.portionPct <= MIN_PORTION_PCT}
                onClick={() => applyPortionPct(draft.portionPct - PORTION_STEP_PCT)}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 px-2.5 py-1.5 text-xs font-semibold text-slate-100 active:scale-95 disabled:opacity-40 disabled:cursor-not-allowed transition cursor-pointer select-none touch-manipulation"
                aria-label="Decrease portion by 25%"
              >
                <Minus className="w-3.5 h-3.5 text-amber-300" />
                25%
              </button>
              <button
                type="button"
                disabled={submitting !== null || draft.portionPct >= MAX_PORTION_PCT}
                onClick={() => applyPortionPct(draft.portionPct + PORTION_STEP_PCT)}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 px-2.5 py-1.5 text-xs font-semibold text-slate-100 active:scale-95 disabled:opacity-40 disabled:cursor-not-allowed transition cursor-pointer select-none touch-manipulation"
                aria-label="Increase portion by 25%"
              >
                <Plus className="w-3.5 h-3.5 text-emerald-400" />
                25%
              </button>
            </div>
          </div>

          {meal.portion_notes && (
            <p className="text-xs text-slate-400 leading-relaxed">{meal.portion_notes}</p>
          )}
        </div>
      </div>

      <FoodBreakdownSection items={displayedItems} />

      {localError && (
        <div className="rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {localError}
        </div>
      )}

      <div className="flex justify-end gap-2 pt-1">
        <button
          type="button"
          disabled={submitting !== null}
          onClick={() => void handleDiscard()}
          className="rounded-xl px-3.5 py-2 text-xs font-medium text-slate-300 hover:text-rose-300 hover:bg-rose-500/10 disabled:opacity-50 transition cursor-pointer"
        >
          {submitting === "discard" ? "Discarding..." : "Discard"}
        </button>
        <button
          type="button"
          disabled={submitting !== null}
          onClick={() => void handleConfirm()}
          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 disabled:opacity-60 transition cursor-pointer"
        >
          <Check className="w-4 h-4" />
          {submitting === "log" ? "Logging..." : "Log This Meal"}
        </button>
      </div>
    </div>
  );
};

export const FoodLoggerView: React.FC<FoodLoggerViewProps> = ({
  selectedDate,
  onDateChange,
  dailyMeals,
  geminiConfigured,
  onMealsChanged,
}) => {
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const userPickedMealTypeRef = useRef<boolean>(false);
  const analyzingRef = useRef<boolean>(false);

  const [mealType, setMealType] = useState<MealType>(() => defaultMealTypeForHour());
  const [photoNote, setPhotoNote] = useState("");
  const [analyzingMode, setAnalyzingMode] = useState<"photo" | "text" | null>(null);
  const [savingManual, setSavingManual] = useState(false);
  const [togglingCheatDay, setTogglingCheatDay] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const analyzing = analyzingMode !== null;
  analyzingRef.current = analyzing;

  const pendingMeals = dailyMeals.pending_meals ?? [];

  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        if (!userPickedMealTypeRef.current && pendingMeals.length === 0) {
          setMealType(defaultMealTypeForHour());
        }
        // If a Gemini call was in flight when the tab was backgrounded, refresh to pick up any saved pending item
        if (analyzingRef.current) {
          void onMealsChanged();
        }
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => document.removeEventListener("visibilitychange", onVisibilityChange);
  }, [pendingMeals.length, onMealsChanged]);

  // Manual entry fields
  const [draftName, setDraftName] = useState("");
  const [draftCalories, setDraftCalories] = useState("");
  const [draftProtein, setDraftProtein] = useState("");
  const [draftCarbs, setDraftCarbs] = useState("");
  const [draftFat, setDraftFat] = useState("");
  const [manualOpen, setManualOpen] = useState(false);

  const handleFileSelected = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setAnalyzingMode("photo");
    try {
      await api.analyzeFoodPhoto(file, mealType, photoNote, selectedDate);
      setPhotoNote("");
      setManualOpen(false);
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not analyze photo.");
      // Refresh in case the server completed saving the pending result despite a connection drop
      void onMealsChanged();
    } finally {
      setAnalyzingMode(null);
    }
  };

  const handleAnalyzeText = async (textOverride?: string) => {
    const desc = (textOverride ?? photoNote).trim();
    if (desc.length < 2) {
      setError("Describe what you ate (e.g. '2 eggs, toast with butter, latte') to estimate calories.");
      return;
    }
    setError(null);
    setAnalyzingMode("text");
    try {
      await api.analyzeFoodText(desc, mealType, selectedDate);
      setPhotoNote("");
      if (textOverride) {
        setDraftName("");
      }
      setManualOpen(false);
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not estimate calories from text.");
      void onMealsChanged();
    } finally {
      setAnalyzingMode(null);
    }
  };

  const handleConfirmPendingMeal = async (meal: Meal, draft: PendingDraft) => {
    const kcal = parseInt(draft.calories, 10);
    const isAdjusted = draft.portionPct !== 100;
    await api.updateMeal(meal.id, {
      meal_date: draft.mealDate,
      meal_type: draft.mealType,
      name: draft.name.trim(),
      calories: kcal,
      protein_g: parseFloat(draft.protein) || 0,
      carbs_g: parseFloat(draft.carbs) || 0,
      fat_g: parseFloat(draft.fat) || 0,
      ...(isAdjusted
        ? {
            items: scaleFoodItems(meal.items, draft.portionPct),
            portion_notes: formatAdjustedPortionNotes(meal.portion_notes, draft.portionPct),
          }
        : {}),
      status: "logged",
    });
    userPickedMealTypeRef.current = false;
    setMealType(defaultMealTypeForHour());
    await onMealsChanged();
  };

  const handleDiscardPendingMeal = async (mealId: number) => {
    await api.deleteMeal(mealId);
    await onMealsChanged();
  };

  const handleSaveManualMeal = async () => {
    const kcal = parseInt(draftCalories, 10);
    if (!draftName.trim() || Number.isNaN(kcal) || kcal < 0) {
      setError("Please enter a meal name and valid calorie count.");
      return;
    }
    setSavingManual(true);
    setError(null);
    try {
      await api.createMeal({
        meal_date: selectedDate,
        meal_type: mealType,
        name: draftName.trim(),
        calories: kcal,
        protein_g: parseFloat(draftProtein) || 0,
        carbs_g: parseFloat(draftCarbs) || 0,
        fat_g: parseFloat(draftFat) || 0,
        items: [],
        photo_filename: null,
        source: "manual",
        status: "logged",
      });
      setDraftName("");
      setDraftCalories("");
      setDraftProtein("");
      setDraftCarbs("");
      setDraftFat("");
      setManualOpen(false);
      userPickedMealTypeRef.current = false;
      setMealType(defaultMealTypeForHour());
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save meal.");
    } finally {
      setSavingManual(false);
    }
  };

  const handleDeleteMeal = async (id: number) => {
    try {
      await api.deleteMeal(id);
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete meal.");
    }
  };

  const handleToggleCheatDay = async () => {
    if (togglingCheatDay) return;
    setTogglingCheatDay(true);
    setError(null);
    try {
      await api.setCheatDay(selectedDate, !dailyMeals.is_cheat_day);
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update cheat day.");
    } finally {
      setTogglingCheatDay(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Date bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Food &amp; Calories</h1>
          <p className="text-xs text-slate-400">
            Snap a picture or describe your meal to estimate calories &amp; macros with Gemini AI
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={togglingCheatDay}
            onClick={() => void handleToggleCheatDay()}
            className={`inline-flex items-center gap-1.5 rounded-2xl border px-3 py-2 text-xs font-semibold transition disabled:opacity-60 cursor-pointer ${
              dailyMeals.is_cheat_day
                ? "bg-violet-500/20 border-violet-400/50 text-violet-200 hover:bg-violet-500/30"
                : "bg-slate-900/90 border-slate-800 text-slate-200 hover:bg-slate-800 hover:border-slate-700"
            }`}
          >
            <Pizza className="w-3.5 h-3.5 text-violet-300" />
            {dailyMeals.is_cheat_day ? "Cheat Day On" : "Mark Cheat Day"}
          </button>
          <div className="flex items-center gap-2 rounded-2xl bg-slate-900/90 border border-slate-800 px-2 py-1.5">
            <button
              type="button"
              onClick={() => onDateChange(shiftDate(selectedDate, -1))}
              className="p-1.5 rounded-xl hover:bg-slate-800 text-slate-300 cursor-pointer"
              aria-label="Previous day"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => e.target.value && onDateChange(e.target.value)}
              className="bg-transparent text-xs font-semibold text-white focus:outline-none px-1"
            />
            <button
              type="button"
              onClick={() => onDateChange(shiftDate(selectedDate, 1))}
              className="p-1.5 rounded-xl hover:bg-slate-800 text-slate-300 cursor-pointer"
              aria-label="Next day"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>

      {/* Photo & Text Estimator Card */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-emerald-400" />
            <h2 className="text-base font-semibold text-white">Estimate Calories with AI</h2>
          </div>
          <div className="flex gap-1.5">
            {MEAL_TYPES.map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => {
                  userPickedMealTypeRef.current = true;
                  setMealType(m.id);
                }}
                className={`rounded-xl px-2.5 py-1 text-xs font-medium transition cursor-pointer ${
                  mealType === m.id
                    ? "bg-emerald-500 text-slate-950 font-semibold"
                    : "bg-slate-800/90 text-slate-300 hover:bg-slate-700"
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleAnalyzeText();
          }}
          className="flex flex-col sm:flex-row gap-2"
        >
          <input
            type="text"
            value={photoNote}
            onChange={(e) => setPhotoNote(e.target.value)}
            placeholder="Describe food to estimate (e.g. '2 eggs, toast with butter, latte') or add a photo hint"
            className="flex-1 rounded-2xl bg-slate-950/70 border border-slate-800 px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={analyzing || photoNote.trim().length < 2}
            className="inline-flex items-center justify-center gap-1.5 rounded-2xl bg-sky-500/20 hover:bg-sky-500/30 border border-sky-500/35 px-4 py-2.5 text-xs font-semibold text-sky-200 disabled:opacity-45 transition cursor-pointer flex-shrink-0"
          >
            {analyzingMode === "text" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Sparkles className="w-3.5 h-3.5" />
            )}
            {analyzingMode === "text" ? "Estimating..." : "Estimate Text"}
          </button>
        </form>

        {/* Hidden native file inputs */}
        <input
          ref={cameraInputRef}
          type="file"
          accept="image/*"
          capture="environment"
          className="hidden"
          onChange={(e) => {
            void handleFileSelected(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <input
          ref={uploadInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            void handleFileSelected(e.target.files?.[0]);
            e.target.value = "";
          }}
        />

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <button
            type="button"
            disabled={analyzing}
            onClick={() => cameraInputRef.current?.click()}
            className="flex items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-400 px-4 py-3 text-sm font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 hover:brightness-110 disabled:opacity-60 transition cursor-pointer"
          >
            {analyzingMode === "photo" ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Camera className="w-4 h-4" />
            )}
            {analyzingMode === "photo" ? "Analyzing photo..." : "Take Photo"}
          </button>
          <button
            type="button"
            disabled={analyzing}
            onClick={() => uploadInputRef.current?.click()}
            className="flex items-center justify-center gap-2 rounded-2xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-4 py-3 text-sm font-medium text-white disabled:opacity-60 transition cursor-pointer"
          >
            <ImagePlus className="w-4 h-4 text-sky-400" />
            Upload Photo
          </button>
          <button
            type="button"
            onClick={() => setManualOpen((v) => !v)}
            className="flex items-center justify-center gap-2 rounded-2xl bg-slate-900 hover:bg-slate-800 border border-slate-800 px-4 py-3 text-sm font-medium text-slate-200 transition cursor-pointer"
          >
            <Plus className="w-4 h-4 text-emerald-400" />
            Manual Entry
          </button>
        </div>

        {!geminiConfigured && (
          <p className="text-xs text-amber-300/90">
            Note: <code className="font-mono">GEMINI_API_KEY</code> is not set in the container yet,
            so AI food estimation will return a setup notice until configured.
          </p>
        )}

        {error && (
          <div className="rounded-2xl border border-rose-500/35 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
            {error}
          </div>
        )}

        {/* Persisted Pending Gemini Estimates */}
        {pendingMeals.length > 0 && (
          <div className="space-y-3 pt-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Clock className="w-4 h-4 text-amber-300" />
                <h3 className="text-sm font-semibold text-white">
                  Pending Gemini Results ({pendingMeals.length})
                </h3>
              </div>
              <p className="text-[11px] text-slate-400">
                Saved automatically — won&apos;t count toward calories until logged
              </p>
            </div>
            <div className="space-y-3">
              {pendingMeals.map((meal) => (
                <PendingMealCard
                  key={meal.id}
                  meal={meal}
                  selectedDate={selectedDate}
                  onConfirm={handleConfirmPendingMeal}
                  onDiscard={handleDiscardPendingMeal}
                />
              ))}
            </div>
          </div>
        )}

        {/* Manual Entry Form */}
        {manualOpen && (
          <div className="rounded-2xl border border-slate-800 bg-slate-950/75 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Manual Food Entry
              </div>
              <button
                type="button"
                disabled={analyzing || draftName.trim().length < 2}
                onClick={() => void handleAnalyzeText(draftName)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500/20 hover:bg-sky-500/30 border border-sky-500/35 px-3 py-1.5 text-[11px] font-semibold text-sky-200 disabled:opacity-45 transition cursor-pointer"
              >
                {analyzingMode === "text" ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : (
                  <Sparkles className="w-3 h-3" />
                )}
                Estimate Calories with Gemini
              </button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <input
                type="text"
                value={draftName}
                onChange={(e) => setDraftName(e.target.value)}
                placeholder="Food or meal description (e.g. 'turkey club sandwich and chips')"
                className="rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
              />
              <input
                type="number"
                value={draftCalories}
                onChange={(e) => setDraftCalories(e.target.value)}
                placeholder="Calories (kcal)"
                className="rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <input
                type="number"
                value={draftProtein}
                onChange={(e) => setDraftProtein(e.target.value)}
                placeholder="Protein (g)"
                className="rounded-xl bg-slate-900 border border-slate-800 px-3 py-2 text-xs text-white"
              />
              <input
                type="number"
                value={draftCarbs}
                onChange={(e) => setDraftCarbs(e.target.value)}
                placeholder="Carbs (g)"
                className="rounded-xl bg-slate-900 border border-slate-800 px-3 py-2 text-xs text-white"
              />
              <input
                type="number"
                value={draftFat}
                onChange={(e) => setDraftFat(e.target.value)}
                placeholder="Fat (g)"
                className="rounded-xl bg-slate-900 border border-slate-800 px-3 py-2 text-xs text-white"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setManualOpen(false)}
                className="rounded-xl px-3.5 py-2 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={savingManual}
                onClick={() => void handleSaveManualMeal()}
                className="rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                {savingManual ? "Saving..." : "Add Meal"}
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Daily Summary & Log */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              Diary for {dailyMeals.date}
              {dailyMeals.is_cheat_day && (
                <span className="rounded-full bg-violet-500/20 border border-violet-400/35 px-2 py-0.5 text-[10px] font-semibold text-violet-200">
                  Cheat Day
                </span>
              )}
            </h2>
            <p className="text-xs text-slate-400">
              {dailyMeals.total_calories.toLocaleString()} /{" "}
              {dailyMeals.calorie_target.toLocaleString()} kcal •{" "}
              {dailyMeals.is_cheat_day
                ? "Full daily budget counted"
                : dailyMeals.remaining_calories >= 0
                ? `${dailyMeals.remaining_calories.toLocaleString()} left`
                : `${Math.abs(dailyMeals.remaining_calories).toLocaleString()} over`}
            </p>
          </div>
          <div className="flex gap-3 text-xs text-slate-300">
            <span>P {Math.round(dailyMeals.total_protein_g)}g</span>
            <span>C {Math.round(dailyMeals.total_carbs_g)}g</span>
            <span>F {Math.round(dailyMeals.total_fat_g)}g</span>
          </div>
        </div>

        {dailyMeals.is_cheat_day && (
          <div className="rounded-2xl border border-violet-500/35 bg-violet-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-0.5">
              <p className="text-xs font-semibold text-violet-200 flex items-center gap-1.5">
                <Pizza className="w-3.5 h-3.5 text-violet-300" />
                Cheat day active — counting your full{" "}
                {dailyMeals.calorie_target.toLocaleString()} kcal daily allocation.
              </p>
              {dailyMeals.meals.length > 0 && (
                <p className="text-[11px] text-slate-300">
                  {dailyMeals.meals.length} logged meal{dailyMeals.meals.length === 1 ? "" : "s"} (
                  {dailyMeals.logged_calories.toLocaleString()} kcal) preserved below if you switch
                  back.
                </p>
              )}
            </div>
            <button
              type="button"
              disabled={togglingCheatDay}
              onClick={() => void handleToggleCheatDay()}
              className="rounded-xl bg-slate-900/90 hover:bg-slate-800 border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 transition cursor-pointer disabled:opacity-60"
            >
              Turn Off
            </button>
          </div>
        )}

        {dailyMeals.meals.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
            {dailyMeals.is_cheat_day
              ? `Cheat day marked for ${dailyMeals.date} — no meals need to be logged.`
              : `No food logged on ${dailyMeals.date}.`}
          </div>
        ) : (
          <div className="space-y-3">
            {dailyMeals.meals.map((meal) => (
              <div
                key={meal.id}
                className="rounded-2xl bg-slate-900/70 border border-slate-800/80 p-3.5 flex gap-3.5 items-start"
              >
                {meal.photo_url ? (
                  <img
                    src={meal.photo_url}
                    alt={meal.name}
                    className="w-16 h-16 rounded-xl object-cover border border-slate-700 flex-shrink-0"
                  />
                ) : (
                  <div className="w-16 h-16 rounded-xl bg-slate-800 flex items-center justify-center flex-shrink-0 text-slate-400">
                    <Utensils className="w-6 h-6" />
                  </div>
                )}
                <div className="flex-1 min-w-0">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <span className="inline-block rounded-md bg-slate-800 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-slate-300 mb-1">
                        {meal.meal_type}
                      </span>
                      <h3 className="text-sm font-semibold text-white">{meal.name}</h3>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-bold text-emerald-300">
                        {meal.calories} kcal
                      </span>
                      <button
                        type="button"
                        onClick={() => void handleDeleteMeal(meal.id)}
                        className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 transition cursor-pointer"
                        aria-label={`Delete ${meal.name}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                  <p className="text-xs text-slate-400 mt-1">
                    Protein {Math.round(meal.protein_g)}g • Carbs {Math.round(meal.carbs_g)}g • Fat{" "}
                    {Math.round(meal.fat_g)}g
                  </p>
                  {meal.portion_notes && (
                    <p className="text-xs text-slate-500 mt-1">{meal.portion_notes}</p>
                  )}
                  <FoodBreakdownSection items={meal.items} />
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
