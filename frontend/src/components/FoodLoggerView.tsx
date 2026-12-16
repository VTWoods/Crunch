import React, { useEffect, useRef, useState } from "react";
import {
  Camera,
  Check,
  ChevronLeft,
  ChevronRight,
  ImagePlus,
  Loader2,
  Plus,
  Sparkles,
  Trash2,
  Utensils,
} from "lucide-react";
import { api } from "../api";
import type { AnalyzePhotoResponse, DailyMealsResponse, MealType } from "../types";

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

  const [mealType, setMealType] = useState<MealType>(() => defaultMealTypeForHour());
  const [photoNote, setPhotoNote] = useState("");
  const [analyzing, setAnalyzing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [estimate, setEstimate] = useState<AnalyzePhotoResponse | null>(null);
  const [estimateSource, setEstimateSource] = useState<"photo" | "text">("photo");

  useEffect(() => {
    const syncMealByTime = () => {
      if (document.visibilityState === "visible" && !userPickedMealTypeRef.current && !estimate) {
        setMealType(defaultMealTypeForHour());
      }
    };
    document.addEventListener("visibilitychange", syncMealByTime);
    return () => document.removeEventListener("visibilitychange", syncMealByTime);
  }, [estimate]);

  // Editable draft fields (shared between AI result and manual entry)
  const [draftName, setDraftName] = useState("");
  const [draftCalories, setDraftCalories] = useState("");
  const [draftProtein, setDraftProtein] = useState("");
  const [draftCarbs, setDraftCarbs] = useState("");
  const [draftFat, setDraftFat] = useState("");
  const [manualOpen, setManualOpen] = useState(false);

  const handleFileSelected = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setAnalyzing(true);
    setEstimate(null);
    try {
      const result = await api.analyzeFoodPhoto(file, mealType, photoNote);
      setEstimate(result);
      setEstimateSource("photo");
      setDraftName(result.meal_name);
      setDraftCalories(String(result.estimated_calories));
      setDraftProtein(String(Math.round(result.protein_g)));
      setDraftCarbs(String(Math.round(result.carbs_g)));
      setDraftFat(String(Math.round(result.fat_g)));
      setManualOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not analyze photo.");
    } finally {
      setAnalyzing(false);
    }
  };

  const handleAnalyzeText = async (textOverride?: string) => {
    const desc = (textOverride ?? photoNote).trim();
    if (desc.length < 2) {
      setError("Describe what you ate (e.g. '2 eggs, toast with butter, latte') to estimate calories.");
      return;
    }
    setError(null);
    setAnalyzing(true);
    setEstimate(null);
    try {
      const result = await api.analyzeFoodText(desc, mealType);
      setEstimate(result);
      setEstimateSource("text");
      setDraftName(result.meal_name);
      setDraftCalories(String(result.estimated_calories));
      setDraftProtein(String(Math.round(result.protein_g)));
      setDraftCarbs(String(Math.round(result.carbs_g)));
      setDraftFat(String(Math.round(result.fat_g)));
      setManualOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not estimate calories from text.");
    } finally {
      setAnalyzing(false);
    }
  };

  const handleSaveMeal = async (source: "photo" | "text" | "manual") => {
    const kcal = parseInt(draftCalories, 10);
    if (!draftName.trim() || Number.isNaN(kcal) || kcal < 0) {
      setError("Please enter a meal name and valid calorie count.");
      return;
    }
    setSaving(true);
    setError(null);
    const hasAiEstimate = source !== "manual" && estimate !== null;
    try {
      await api.createMeal({
        meal_date: selectedDate,
        meal_type: mealType,
        name: draftName.trim(),
        calories: kcal,
        protein_g: parseFloat(draftProtein) || 0,
        carbs_g: parseFloat(draftCarbs) || 0,
        fat_g: parseFloat(draftFat) || 0,
        confidence: hasAiEstimate ? estimate.confidence : null,
        portion_notes: hasAiEstimate ? estimate.portion_notes : null,
        items: hasAiEstimate ? estimate.items : [],
        photo_filename: source === "photo" && estimate ? estimate.photo_filename : null,
        source,
      });
      setEstimate(null);
      setDraftName("");
      setDraftCalories("");
      setDraftProtein("");
      setDraftCarbs("");
      setDraftFat("");
      setPhotoNote("");
      setManualOpen(false);
      userPickedMealTypeRef.current = false;
      setMealType(defaultMealTypeForHour());
      await onMealsChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save meal.");
    } finally {
      setSaving(false);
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

  return (
    <div className="space-y-5">
      {/* Date bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Food &amp; Calories</h1>
          <p className="text-xs text-slate-400">
            Snap a picture before you eat to estimate calories &amp; macros with Gemini AI
          </p>
        </div>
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

      {/* Photo Estimator Card */}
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
            {analyzing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
            Estimate Text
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
            handleFileSelected(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <input
          ref={uploadInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            handleFileSelected(e.target.files?.[0]);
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
            {analyzing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Camera className="w-4 h-4" />}
            {analyzing ? "Analyzing photo..." : "Take Photo"}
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
            onClick={() => {
              setManualOpen((v) => !v);
              setEstimate(null);
            }}
            className="flex items-center justify-center gap-2 rounded-2xl bg-slate-900 hover:bg-slate-800 border border-slate-800 px-4 py-3 text-sm font-medium text-slate-200 transition cursor-pointer"
          >
            <Plus className="w-4 h-4 text-emerald-400" />
            Manual Entry
          </button>
        </div>

        {!geminiConfigured && (
          <p className="text-xs text-amber-300/90">
            Note: <code className="font-mono">GEMINI_API_KEY</code> is not set in the container yet,
            so photo analysis will return a setup notice until configured.
          </p>
        )}

        {error && (
          <div className="rounded-2xl border border-rose-500/35 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
            {error}
          </div>
        )}

        {/* AI Estimation Review Card */}
        {estimate && (
          <div className="rounded-2xl border border-emerald-500/30 bg-slate-950/75 p-4 space-y-4">
            <div className="flex flex-col sm:flex-row gap-4">
              {estimate.photo_url && (
                <img
                  src={estimate.photo_url}
                  alt={estimate.meal_name}
                  className="w-full sm:w-36 h-36 rounded-2xl object-cover border border-slate-800 flex-shrink-0"
                />
              )}
              <div className="flex-1 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
                    AI Estimate Ready — Adjust if needed
                  </span>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${
                      estimate.confidence === "high"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : estimate.confidence === "medium"
                        ? "bg-amber-500/20 text-amber-300"
                        : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {estimate.confidence} confidence
                  </span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="text"
                    value={draftName}
                    onChange={(e) => setDraftName(e.target.value)}
                    placeholder="Meal name"
                    className="rounded-xl bg-slate-900 border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                  <div className="relative">
                    <input
                      type="number"
                      value={draftCalories}
                      onChange={(e) => setDraftCalories(e.target.value)}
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
                      value={draftProtein}
                      onChange={(e) => setDraftProtein(e.target.value)}
                      className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
                    />
                  </label>
                  <label className="block">
                    <span className="text-[11px] text-slate-400">Carbs (g)</span>
                    <input
                      type="number"
                      value={draftCarbs}
                      onChange={(e) => setDraftCarbs(e.target.value)}
                      className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
                    />
                  </label>
                  <label className="block">
                    <span className="text-[11px] text-slate-400">Fat (g)</span>
                    <input
                      type="number"
                      value={draftFat}
                      onChange={(e) => setDraftFat(e.target.value)}
                      className="mt-0.5 w-full rounded-xl bg-slate-900 border border-slate-800 px-2.5 py-1.5 text-xs text-white"
                    />
                  </label>
                </div>

                {estimate.portion_notes && (
                  <p className="text-xs text-slate-400 leading-relaxed">{estimate.portion_notes}</p>
                )}
              </div>
            </div>

            {estimate.items.length > 0 && (
              <div className="rounded-xl bg-slate-900/80 border border-slate-800 p-3 space-y-1.5">
                <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-400">
                  Itemized Breakdown
                </div>
                {estimate.items.map((item, idx) => (
                  <div
                    key={`${item.name}-${idx}`}
                    className="flex items-center justify-between text-xs py-1 border-b border-slate-800/70 last:border-0"
                  >
                    <div>
                      <span className="text-slate-100 font-medium">{item.name}</span>
                      <span className="text-slate-400 ml-1.5">({item.portion})</span>
                    </div>
                    <span className="font-semibold text-emerald-300">{item.calories} kcal</span>
                  </div>
                ))}
              </div>
            )}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setEstimate(null)}
                className="rounded-xl px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800 cursor-pointer"
              >
                Discard
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => handleSaveMeal(estimateSource)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 transition cursor-pointer"
              >
                <Check className="w-4 h-4" />
                {saving ? "Saving..." : "Log This Meal"}
              </button>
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
                {analyzing ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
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
                disabled={saving}
                onClick={() => handleSaveMeal("manual")}
                className="rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
              >
                {saving ? "Saving..." : "Add Meal"}
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Daily Summary & Log */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">Diary for {dailyMeals.date}</h2>
            <p className="text-xs text-slate-400">
              {dailyMeals.total_calories.toLocaleString()} /{" "}
              {dailyMeals.calorie_target.toLocaleString()} kcal •{" "}
              {dailyMeals.remaining_calories >= 0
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

        {dailyMeals.meals.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
            No food logged on {dailyMeals.date}.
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
                        onClick={() => handleDeleteMeal(meal.id)}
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
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
