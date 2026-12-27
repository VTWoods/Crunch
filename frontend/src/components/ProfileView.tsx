import React, { useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  Copy,
  RefreshCw,
  Scale,
  Sparkles,
  Trash2,
  Unplug,
  Watch,
} from "lucide-react";
import { api, localIsoDate } from "../api";
import type {
  ActivityLevel,
  FitnessLevel,
  GoogleHealthStatus,
  Profile,
  SexType,
  UnitSystem,
  WeightEntry,
} from "../types";

interface ProfileViewProps {
  profile: Profile;
  googleHealth: GoogleHealthStatus;
  weightEntries: WeightEntry[];
  onRefresh: () => Promise<void>;
  onBack?: () => void;
}

const EQUIPMENT_LIST = [
  { id: "bodyweight", label: "Bodyweight (No Equipment)" },
  { id: "dumbbells", label: "Dumbbells" },
  { id: "resistance_bands", label: "Resistance Bands" },
  { id: "kettlebell", label: "Kettlebell" },
  { id: "jump_rope", label: "Jump Rope" },
  { id: "pullup_bar", label: "Pull-Up Bar" },
  { id: "cardio_machine", label: "Bike / Treadmill" },
];

const KG_PER_LB = 0.45359237;
const CM_PER_INCH = 2.54;

function cmToFeetInches(cm: number): { feet: number; inches: number } {
  const totalIn = Math.round(cm / CM_PER_INCH);
  return { feet: Math.floor(totalIn / 12), inches: totalIn % 12 };
}

export const ProfileView: React.FC<ProfileViewProps> = ({
  profile,
  googleHealth,
  weightEntries,
  onRefresh,
  onBack,
}) => {
  const [unit, setUnit] = useState<UnitSystem>(profile.unit_system);
  const [name, setName] = useState(profile.name);
  const [sex, setSex] = useState<SexType>(profile.sex);
  const [age, setAge] = useState(profile.age);
  const [heightCm, setHeightCm] = useState(profile.height_cm);
  const [feet, setFeet] = useState(cmToFeetInches(profile.height_cm).feet);
  const [inches, setInches] = useState(cmToFeetInches(profile.height_cm).inches);
  const [weightInput, setWeightInput] = useState(
    profile.unit_system === "imperial"
      ? (profile.weight_kg / KG_PER_LB).toFixed(1)
      : profile.weight_kg.toFixed(1)
  );
  const [goalWeightInput, setGoalWeightInput] = useState(
    profile.unit_system === "imperial"
      ? (profile.goal_weight_kg / KG_PER_LB).toFixed(1)
      : profile.goal_weight_kg.toFixed(1)
  );
  const [activityLevel, setActivityLevel] = useState<ActivityLevel>(profile.activity_level);
  const [weeklyLossKg, setWeeklyLossKg] = useState(profile.weekly_loss_kg);
  const [fitnessLevel, setFitnessLevel] = useState<FitnessLevel>(profile.fitness_level);
  const [equipment, setEquipment] = useState<string[]>(profile.available_equipment);
  const [customCalories, setCustomCalories] = useState<string>(
    profile.custom_calorie_target ? String(profile.custom_calorie_target) : ""
  );
  const [stepGoal, setStepGoal] = useState<number>(profile.step_goal ?? 8000);

  const [saving, setSaving] = useState(false);
  const [savedBanner, setSavedBanner] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Google Health controls
  const [ghBusy, setGhBusy] = useState(false);
  const [ghError, setGhError] = useState<string | null>(null);
  const [copiedUri, setCopiedUri] = useState(false);

  // Weight check-in form
  const [checkinWeight, setCheckinWeight] = useState(weightInput);
  const [checkinNote, setCheckinNote] = useState("");

  useEffect(() => {
    setUnit(profile.unit_system);
    setName(profile.name);
    setSex(profile.sex);
    setAge(profile.age);
    setHeightCm(profile.height_cm);
    const fi = cmToFeetInches(profile.height_cm);
    setFeet(fi.feet);
    setInches(fi.inches);
    const wStr =
      profile.unit_system === "imperial"
        ? (profile.weight_kg / KG_PER_LB).toFixed(1)
        : profile.weight_kg.toFixed(1);
    const gStr =
      profile.unit_system === "imperial"
        ? (profile.goal_weight_kg / KG_PER_LB).toFixed(1)
        : profile.goal_weight_kg.toFixed(1);
    setWeightInput(wStr);
    setGoalWeightInput(gStr);
    setCheckinWeight(wStr);
    setActivityLevel(profile.activity_level);
    setWeeklyLossKg(profile.weekly_loss_kg);
    setFitnessLevel(profile.fitness_level);
    setEquipment(profile.available_equipment);
    setCustomCalories(profile.custom_calorie_target ? String(profile.custom_calorie_target) : "");
    setStepGoal(profile.step_goal ?? 8000);
  }, [profile]);

  const switchUnit = (next: UnitSystem) => {
    if (next === unit) return;
    const currW = parseFloat(weightInput) || 0;
    const currG = parseFloat(goalWeightInput) || 0;
    if (next === "metric") {
      const totalCm = Math.round((feet * 12 + inches) * CM_PER_INCH);
      setHeightCm(totalCm);
      setWeightInput((currW * KG_PER_LB).toFixed(1));
      setGoalWeightInput((currG * KG_PER_LB).toFixed(1));
      setCheckinWeight((currW * KG_PER_LB).toFixed(1));
    } else {
      const fi = cmToFeetInches(heightCm);
      setFeet(fi.feet);
      setInches(fi.inches);
      setWeightInput((currW / KG_PER_LB).toFixed(1));
      setGoalWeightInput((currG / KG_PER_LB).toFixed(1));
      setCheckinWeight((currW / KG_PER_LB).toFixed(1));
    }
    setUnit(next);
  };

  const toggleEquip = (id: string) => {
    if (id === "bodyweight") return;
    setEquipment((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSavedBanner(false);
    try {
      const finalHeightCm =
        unit === "imperial" ? Number(((feet * 12 + inches) * CM_PER_INCH).toFixed(1)) : heightCm;
      const wVal = parseFloat(weightInput);
      const gVal = parseFloat(goalWeightInput);
      const finalWeightKg = unit === "imperial" ? wVal * KG_PER_LB : wVal;
      const finalGoalKg = unit === "imperial" ? gVal * KG_PER_LB : gVal;

      await api.updateProfile({
        name: name.trim() || "Athlete",
        sex,
        age,
        height_cm: finalHeightCm,
        weight_kg: Number(finalWeightKg.toFixed(2)),
        goal_weight_kg: Number(finalGoalKg.toFixed(2)),
        activity_level: activityLevel,
        weekly_loss_kg: weeklyLossKg,
        fitness_level: fitnessLevel,
        available_equipment: equipment,
        unit_system: unit,
        custom_calorie_target: customCalories.trim() ? parseInt(customCalories, 10) : null,
        step_goal: Math.max(1000, Math.min(50000, Number(stepGoal) || 8000)),
      });
      await onRefresh();
      setSavedBanner(true);
      window.setTimeout(() => setSavedBanner(false), 3000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile.");
    } finally {
      setSaving(false);
    }
  };

  const handleLogWeight = async (e: React.FormEvent) => {
    e.preventDefault();
    const val = parseFloat(checkinWeight);
    if (Number.isNaN(val) || val <= 0) return;
    const kg = unit === "imperial" ? val * KG_PER_LB : val;
    await api.addWeight({
      recorded_date: localIsoDate(),
      weight_kg: Number(kg.toFixed(2)),
      note: checkinNote.trim() || undefined,
    });
    setCheckinNote("");
    await onRefresh();
  };

  const handleConnectGoogleHealth = async () => {
    setGhBusy(true);
    setGhError(null);
    try {
      const { auth_url } = await api.getGoogleHealthAuthUrl();
      window.location.href = auth_url;
    } catch (err) {
      setGhError(err instanceof Error ? err.message : "Could not start Google Health sign-in.");
      setGhBusy(false);
    }
  };

  const handleSyncGoogleHealth = async () => {
    setGhBusy(true);
    setGhError(null);
    try {
      await api.syncGoogleHealth(7);
      await onRefresh();
    } catch (err) {
      setGhError(err instanceof Error ? err.message : "Sync failed.");
      await onRefresh().catch(() => {});
    } finally {
      setGhBusy(false);
    }
  };

  const handleDisconnectGoogleHealth = async () => {
    setGhBusy(true);
    setGhError(null);
    try {
      await api.disconnectGoogleHealth();
      await onRefresh();
    } catch (err) {
      setGhError(err instanceof Error ? err.message : "Disconnect failed.");
    } finally {
      setGhBusy(false);
    }
  };

  const handleCopyRedirectUri = async () => {
    try {
      await navigator.clipboard.writeText(googleHealth.redirect_uri);
      setCopiedUri(true);
      window.setTimeout(() => setCopiedUri(false), 2000);
    } catch {
      // ignore clipboard errors on insecure contexts
    }
  };

  const formatLocalDateTime = (iso: string | null): string => {
    if (!iso) return "Never";
    const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`;
    const d = new Date(normalized);
    return Number.isNaN(d.getTime()) ? "Unknown" : d.toLocaleString();
  };

  const { targets } = profile;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-emerald-300 mb-1.5 transition cursor-pointer"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back
            </button>
          )}
          <h1 className="text-2xl font-bold text-white tracking-tight">Settings</h1>
          <p className="text-xs text-slate-400">
            Configure your physique, daily calorie target, equipment, and weight history
          </p>
        </div>

        <div className="inline-flex rounded-2xl bg-slate-900 border border-slate-800 p-1">
          <button
            type="button"
            onClick={() => switchUnit("imperial")}
            className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
              unit === "imperial" ? "bg-emerald-500 text-slate-950" : "text-slate-400"
            }`}
          >
            Imperial (lb / ft)
          </button>
          <button
            type="button"
            onClick={() => switchUnit("metric")}
            className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
              unit === "metric" ? "bg-emerald-500 text-slate-950" : "text-slate-400"
            }`}
          >
            Metric (kg / cm)
          </button>
        </div>
      </div>

      {/* Calculated Target Breakdown */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-emerald-400" />
          <h2 className="text-base font-semibold text-white">Your Daily Nutrition Blueprint</h2>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="rounded-2xl bg-emerald-500/15 border border-emerald-500/30 p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-emerald-300">Daily Target</div>
            <div className="text-2xl font-bold text-white mt-0.5">
              {targets.daily_calorie_target.toLocaleString()}
            </div>
            <div className="text-[11px] text-emerald-200/80">kcal / day</div>
          </div>
          <div className="rounded-2xl bg-slate-900/75 border border-slate-800 p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Maintenance (TDEE)</div>
            <div className="text-xl font-bold text-white mt-0.5">{targets.tdee.toLocaleString()}</div>
            <div className="text-[11px] text-slate-400">BMR {targets.bmr} kcal</div>
          </div>
          <div className="rounded-2xl bg-slate-900/75 border border-slate-800 p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Daily Deficit</div>
            <div className="text-xl font-bold text-sky-300 mt-0.5">-{targets.daily_deficit}</div>
            <div className="text-[11px] text-slate-400">
              {targets.estimated_weeks_to_goal
                ? `~${targets.estimated_weeks_to_goal} wks to goal`
                : "At/near goal"}
            </div>
          </div>
          <div className="rounded-2xl bg-slate-900/75 border border-slate-800 p-3.5">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Macro Split</div>
            <div className="text-sm font-bold text-white mt-1">
              P {targets.protein_g}g • C {targets.carbs_g}g • F {targets.fat_g}g
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">BMI {targets.bmi}</div>
          </div>
        </div>

        {targets.safe_floor_applied && (
          <p className="text-xs text-amber-300">
            Note: A safe minimum daily floor was automatically applied to protect nutrition &amp;
            energy levels.
          </p>
        )}
      </section>

      {/* Profile Form */}
      <form onSubmit={handleSaveProfile} className="glass-card rounded-3xl p-5 space-y-5">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Name</span>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Sex (for BMR formula)</span>
            <select
              value={sex}
              onChange={(e) => setSex(e.target.value as SexType)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            >
              <option value="male">Male</option>
              <option value="female">Female</option>
              <option value="other">Other / Neutral</option>
            </select>
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Age</span>
            <input
              type="number"
              min={13}
              max={105}
              value={age}
              onChange={(e) => setAge(Number(e.target.value))}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            />
          </label>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {unit === "imperial" ? (
            <div className="space-y-1">
              <span className="text-xs text-slate-400">Height (ft / in)</span>
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="number"
                  min={3}
                  max={8}
                  value={feet}
                  onChange={(e) => setFeet(Number(e.target.value))}
                  className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
                />
                <input
                  type="number"
                  min={0}
                  max={11}
                  value={inches}
                  onChange={(e) => setInches(Number(e.target.value))}
                  className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
                />
              </div>
            </div>
          ) : (
            <label className="block space-y-1">
              <span className="text-xs text-slate-400">Height (cm)</span>
              <input
                type="number"
                min={100}
                max={240}
                value={heightCm}
                onChange={(e) => setHeightCm(Number(e.target.value))}
                className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
              />
            </label>
          )}

          <label className="block space-y-1">
            <span className="text-xs text-slate-400">
              Current Weight ({unit === "imperial" ? "lb" : "kg"})
            </span>
            <input
              type="number"
              step="0.1"
              value={weightInput}
              onChange={(e) => setWeightInput(e.target.value)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs text-slate-400">
              Goal Weight ({unit === "imperial" ? "lb" : "kg"})
            </span>
            <input
              type="number"
              step="0.1"
              value={goalWeightInput}
              onChange={(e) => setGoalWeightInput(e.target.value)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            />
          </label>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Daily Activity Level</span>
            <select
              value={activityLevel}
              onChange={(e) => setActivityLevel(e.target.value as ActivityLevel)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            >
              <option value="sedentary">Sedentary (desk job)</option>
              <option value="light">Lightly active (1–3 days/wk)</option>
              <option value="moderate">Moderately active (3–5 days/wk)</option>
              <option value="active">Very active (6–7 days/wk)</option>
              <option value="very_active">Athlete / physical job</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Weight Loss Pace</span>
            <select
              value={String(weeklyLossKg)}
              onChange={(e) => setWeeklyLossKg(Number(e.target.value))}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            >
              <option value="0">Maintain weight (0 / wk)</option>
              <option value="0.25">Gentle (~0.5 lb / 0.25 kg per wk)</option>
              <option value="0.5">Steady (~1.0 lb / 0.5 kg per wk)</option>
              <option value="0.75">Brisk (~1.5 lb / 0.75 kg per wk)</option>
              <option value="1">Aggressive (~2.0 lb / 1.0 kg per wk)</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Exercise Fitness Level</span>
            <select
              value={fitnessLevel}
              onChange={(e) => setFitnessLevel(e.target.value as FitnessLevel)}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2.5 text-sm text-white"
            >
              <option value="beginner">Beginner (lighter volume)</option>
              <option value="intermediate">Intermediate (standard volume)</option>
              <option value="advanced">Advanced (higher volume)</option>
            </select>
          </label>
        </div>

        <div className="space-y-2">
          <span className="text-xs text-slate-400 block">Equipment You Have Available</span>
          <div className="flex flex-wrap gap-2">
            {EQUIPMENT_LIST.map((eq) => {
              const active = equipment.includes(eq.id);
              return (
                <button
                  key={eq.id}
                  type="button"
                  onClick={() => toggleEquip(eq.id)}
                  className={`rounded-xl px-3 py-1.5 text-xs font-medium border transition cursor-pointer ${
                    active
                      ? "bg-emerald-500/20 text-emerald-200 border-emerald-500/40"
                      : "bg-slate-950 text-slate-400 border-slate-800 hover:text-slate-200"
                  }`}
                >
                  {eq.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 max-w-xl">
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">
              Optional Custom Calorie Override (blank = auto)
            </span>
            <input
              type="number"
              min={1000}
              max={6000}
              value={customCalories}
              onChange={(e) => setCustomCalories(e.target.value)}
              placeholder="Auto-calculated"
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-sm text-white"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-slate-400">Daily Step Goal</span>
            <input
              type="number"
              min={1000}
              max={50000}
              step={500}
              value={stepGoal}
              onChange={(e) => setStepGoal(Number(e.target.value))}
              className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-sm text-white"
            />
          </label>
        </div>

        {error && (
          <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        <div className="flex items-center justify-between pt-1">
          {savedBanner ? (
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-400">
              <Check className="w-4 h-4" /> Profile &amp; targets updated!
            </span>
          ) : (
            <span className="text-xs text-slate-500">
              Recalculates your calorie budget immediately
            </span>
          )}
          <button
            type="submit"
            disabled={saving}
            className="rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-400 px-5 py-2.5 text-sm font-semibold text-slate-950 shadow-lg shadow-emerald-500/20 hover:brightness-110 transition cursor-pointer"
          >
            {saving ? "Saving..." : "Save Physique"}
          </button>
        </div>
      </form>

      {/* Google Health Watch Sync */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Watch className="w-4 h-4 text-cyan-400" />
              Google Health Watch Sync
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Connect via Google Cloud OAuth 2.0 to import daily steps, average/min–max heart rate,
              and resting heart rate
            </p>
          </div>
          <span
            className={`rounded-full px-3 py-1 text-[11px] font-semibold ${
              googleHealth.connected && googleHealth.needs_reauth
                ? "bg-amber-500/20 text-amber-300 border border-amber-500/35"
                : googleHealth.connected
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                : googleHealth.configured
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/30"
                : "bg-amber-500/15 text-amber-300 border border-amber-500/30"
            }`}
          >
            {googleHealth.connected && googleHealth.needs_reauth
              ? "Reconnect required"
              : googleHealth.connected
              ? "Connected"
              : googleHealth.configured
              ? "Ready to connect"
              : "Needs OAuth env vars"}
          </span>
        </div>

        <div className="rounded-2xl bg-slate-950/75 border border-slate-800 p-3.5 space-y-2 text-xs">
          <div className="text-slate-400">
            Authorized Redirect URI (add to Google Cloud OAuth Client):
          </div>
          <div className="flex items-center justify-between gap-2 rounded-xl bg-slate-900 border border-slate-800 px-3 py-2">
            <code className="text-[11px] text-cyan-300 truncate font-mono">
              {googleHealth.redirect_uri}
            </code>
            <button
              type="button"
              onClick={handleCopyRedirectUri}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-2.5 py-1 text-[11px] text-slate-200 flex-shrink-0 cursor-pointer"
            >
              {copiedUri ? (
                <Check className="w-3 h-3 text-emerald-400" />
              ) : (
                <Copy className="w-3 h-3" />
              )}
              {copiedUri ? "Copied" : "Copy"}
            </button>
          </div>
          {!googleHealth.configured && (
            <p className="text-amber-300/90 leading-relaxed pt-1">
              Set <code className="font-mono">GOOGLE_HEALTH_CLIENT_ID</code> and{" "}
              <code className="font-mono">GOOGLE_HEALTH_CLIENT_SECRET</code> in your{" "}
              <code className="font-mono">.env</code> and restart Crunch, then click{" "}
              <strong>Connect Google Health</strong> below.
            </p>
          )}
        </div>

        {googleHealth.connected && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
            <div className="rounded-xl bg-slate-900/80 border border-slate-800 px-3 py-2.5">
              <div className="text-[11px] text-slate-400">Watch → Google</div>
              <div className="font-semibold text-white mt-0.5">
                {googleHealth.watch_last_synced_at
                  ? formatLocalDateTime(googleHealth.watch_last_synced_at)
                  : googleHealth.has_device_scope
                  ? "No paired device reported"
                  : "Reconnect to enable"}
              </div>
              {googleHealth.watch_device_name && (
                <div className="text-[11px] text-slate-400 mt-0.5">
                  {googleHealth.watch_device_name}
                  {googleHealth.watch_battery_level !== null
                    ? ` • ${googleHealth.watch_battery_level}% battery`
                    : ""}
                </div>
              )}
            </div>
            <div className="rounded-xl bg-slate-900/80 border border-slate-800 px-3 py-2.5">
              <div className="text-[11px] text-slate-400">Crunch Last Fetched</div>
              <div className="font-semibold text-white mt-0.5">
                {formatLocalDateTime(googleHealth.last_synced_at)}
              </div>
            </div>
          </div>
        )}

        {(ghError || googleHealth.last_sync_error) && (
          <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {ghError || googleHealth.last_sync_error}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2.5">
          {googleHealth.connected ? (
            <>
              {googleHealth.needs_reauth ? (
                <button
                  type="button"
                  disabled={ghBusy || !googleHealth.configured}
                  onClick={handleConnectGoogleHealth}
                  className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-amber-400 to-orange-400 px-4 py-2.5 text-xs font-semibold text-slate-950 shadow-lg shadow-amber-500/15 hover:brightness-110 disabled:opacity-45 transition cursor-pointer"
                >
                  <Watch className="w-4 h-4" />
                  {ghBusy ? "Redirecting to Google..." : "Reconnect Google Health"}
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={ghBusy}
                    onClick={handleSyncGoogleHealth}
                    className="inline-flex items-center gap-1.5 rounded-2xl bg-gradient-to-r from-emerald-500 to-cyan-400 px-4 py-2.5 text-xs font-semibold text-slate-950 hover:brightness-110 transition cursor-pointer disabled:opacity-60"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${ghBusy ? "animate-spin" : ""}`} />
                    {ghBusy ? "Syncing..." : "Sync Last 7 Days"}
                  </button>
                  {googleHealth.configured && (
                    <button
                      type="button"
                      disabled={ghBusy}
                      onClick={handleConnectGoogleHealth}
                      className="inline-flex items-center gap-1.5 rounded-2xl bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-500/35 px-4 py-2.5 text-xs font-semibold text-cyan-200 transition cursor-pointer disabled:opacity-60"
                    >
                      <Watch className="w-3.5 h-3.5" />
                      {!googleHealth.has_device_scope
                        ? "Reconnect for Watch Sync Time"
                        : "Reconnect"}
                    </button>
                  )}
                </>
              )}
              <button
                type="button"
                disabled={ghBusy}
                onClick={handleDisconnectGoogleHealth}
                className="inline-flex items-center gap-1.5 rounded-2xl bg-slate-900 hover:bg-rose-500/15 border border-slate-800 hover:border-rose-500/35 px-4 py-2.5 text-xs font-semibold text-slate-300 hover:text-rose-300 transition cursor-pointer"
              >
                <Unplug className="w-3.5 h-3.5" />
                Disconnect
              </button>
            </>
          ) : (
            <button
              type="button"
              disabled={ghBusy || !googleHealth.configured}
              onClick={handleConnectGoogleHealth}
              className="inline-flex items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-cyan-400 px-4 py-2.5 text-xs font-semibold text-slate-950 shadow-lg shadow-emerald-500/15 hover:brightness-110 disabled:opacity-45 transition cursor-pointer"
            >
              <Watch className="w-4 h-4" />
              {ghBusy ? "Redirecting to Google..." : "Connect Google Health"}
            </button>
          )}
        </div>
      </section>

      {/* Weight Check-In Log */}
      <section className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex items-center gap-2">
          <Scale className="w-4 h-4 text-sky-400" />
          <h2 className="text-base font-semibold text-white">Weight Check-In</h2>
        </div>

        <form onSubmit={handleLogWeight} className="grid grid-cols-1 sm:grid-cols-4 gap-2.5">
          <input
            type="number"
            step="0.1"
            value={checkinWeight}
            onChange={(e) => setCheckinWeight(e.target.value)}
            placeholder={`Weight (${unit === "imperial" ? "lb" : "kg"})`}
            className="rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-sm text-white"
          />
          <input
            type="text"
            value={checkinNote}
            onChange={(e) => setCheckinNote(e.target.value)}
            placeholder="Optional note (e.g. morning weigh-in)"
            className="sm:col-span-2 rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-sm text-white"
          />
          <button
            type="submit"
            className="rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 px-4 py-2 text-xs font-semibold text-white transition cursor-pointer"
          >
            Log Weigh-In
          </button>
        </form>

        {weightEntries.length > 0 && (
          <div className="space-y-2 pt-1">
            {weightEntries
              .slice()
              .reverse()
              .slice(0, 8)
              .map((entry) => {
                const displayW =
                  unit === "imperial"
                    ? `${(entry.weight_kg / KG_PER_LB).toFixed(1)} lb`
                    : `${entry.weight_kg.toFixed(1)} kg`;
                return (
                  <div
                    key={entry.id}
                    className="flex items-center justify-between rounded-xl bg-slate-900/70 border border-slate-800/80 px-3.5 py-2 text-xs"
                  >
                    <div className="flex items-center gap-3">
                      <span className="text-slate-400 font-mono">{entry.recorded_date}</span>
                      <span className="font-bold text-white">{displayW}</span>
                      {entry.note && <span className="text-slate-400">— {entry.note}</span>}
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        await api.deleteWeight(entry.id);
                        await onRefresh();
                      }}
                      className="text-slate-500 hover:text-rose-400 p-1 cursor-pointer"
                      aria-label="Delete weigh-in"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })}
          </div>
        )}
      </section>
    </div>
  );
};
