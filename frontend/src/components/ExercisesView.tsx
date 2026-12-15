import React, { useMemo, useState } from "react";
import { Check, Dumbbell, Flame, Link2, Plus, Search, Trash2, Youtube } from "lucide-react";
import { api } from "../api";
import type { Exercise, ExerciseCategory, FitnessLevel, PrescriptionType } from "../types";

interface ExercisesViewProps {
  exercises: Exercise[];
  onRefresh: () => Promise<void>;
}

const EQUIPMENT_OPTIONS = [
  { id: "all", label: "All Equipment" },
  { id: "bodyweight", label: "Bodyweight" },
  { id: "dumbbells", label: "Dumbbells" },
  { id: "resistance_bands", label: "Bands" },
  { id: "kettlebell", label: "Kettlebell" },
  { id: "jump_rope", label: "Jump Rope" },
  { id: "pullup_bar", label: "Pull-Up Bar" },
  { id: "cardio_machine", label: "Cardio Machine" },
];

const CATEGORY_OPTIONS = ["all", "hiit", "cardio", "strength", "core", "mobility"] as const;

export const ExercisesView: React.FC<ExercisesViewProps> = ({ exercises, onRefresh }) => {
  const [search, setSearch] = useState("");
  const [equipmentFilter, setEquipmentFilter] = useState("all");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [showCreate, setShowCreate] = useState(false);

  // Custom exercise form
  const [name, setName] = useState("");
  const [category, setCategory] = useState<ExerciseCategory>("strength");
  const [muscleGroup, setMuscleGroup] = useState("full_body");
  const [equipment, setEquipment] = useState("bodyweight");
  const [difficulty, setDifficulty] = useState<FitnessLevel>("beginner");
  const [prescriptionType, setPrescriptionType] = useState<PrescriptionType>("reps");
  const [baseSets, setBaseSets] = useState(3);
  const [baseAmount, setBaseAmount] = useState(12);
  const [metValue, setMetValue] = useState(6.0);
  const [instructions, setInstructions] = useState("");
  const [videoUrl, setVideoUrl] = useState("");

  // Inline custom YouTube URL editor per exercise
  const [editingVideoId, setEditingVideoId] = useState<number | null>(null);
  const [editingVideoUrl, setEditingVideoUrl] = useState("");
  const [videoError, setVideoError] = useState<string | null>(null);

  const selectedCount = useMemo(
    () => exercises.filter((e) => e.is_selected).length,
    [exercises]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return exercises.filter((ex) => {
      if (equipmentFilter !== "all" && ex.equipment !== equipmentFilter) return false;
      if (categoryFilter !== "all" && ex.category !== categoryFilter) return false;
      if (
        q &&
        !ex.name.toLowerCase().includes(q) &&
        !ex.instructions.toLowerCase().includes(q) &&
        !ex.muscle_group.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [exercises, search, equipmentFilter, categoryFilter]);

  const handleToggle = async (id: number) => {
    await api.toggleExercise(id);
    await onRefresh();
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    const unitLabel =
      prescriptionType === "minutes" ? "min" : prescriptionType === "seconds" ? "sec" : "reps";
    await api.createExercise({
      name: name.trim(),
      category,
      muscle_group: muscleGroup,
      equipment,
      difficulty,
      prescription_type: prescriptionType,
      base_sets: prescriptionType === "minutes" ? 1 : baseSets,
      base_amount: baseAmount,
      unit_label: unitLabel,
      met_value: metValue,
      instructions: instructions.trim(),
      video_url: videoUrl.trim() || null,
      is_selected: true,
    });
    setName("");
    setInstructions("");
    setVideoUrl("");
    setShowCreate(false);
    await onRefresh();
  };

  const handleSaveVideoUrl = async (id: number) => {
    setVideoError(null);
    try {
      await api.updateExerciseVideo(id, editingVideoUrl.trim() || null);
      setEditingVideoId(null);
      setEditingVideoUrl("");
      await onRefresh();
    } catch (err) {
      setVideoError(err instanceof Error ? err.message : "Invalid video URL.");
    }
  };

  const handleDelete = async (id: number) => {
    await api.deleteExercise(id);
    await onRefresh();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Exercise Selector</h1>
          <p className="text-xs text-slate-400">
            Choose the exercises you enjoy — Crunch builds your weekly schedule from your{" "}
            <span className="text-emerald-300 font-semibold">{selectedCount} selected</span>{" "}
            exercises
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowCreate((v) => !v)}
          className="inline-flex items-center gap-1.5 rounded-2xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2.5 text-xs font-semibold text-slate-950 transition cursor-pointer"
        >
          <Plus className="w-4 h-4" />
          New Custom Exercise
        </button>
      </div>

      {/* Custom Exercise Form */}
      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="glass-card rounded-3xl p-5 space-y-3 border-emerald-500/30"
        >
          <h2 className="text-sm font-semibold text-white">Create Custom Exercise</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <input
              required
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Exercise name (e.g. 'Kettlebell Goblet Hold')"
              className="rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-sm text-white"
            />
            <div className="grid grid-cols-2 gap-2">
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value as ExerciseCategory)}
                className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
              >
                <option value="strength">Strength</option>
                <option value="cardio">Cardio</option>
                <option value="hiit">HIIT</option>
                <option value="core">Core</option>
                <option value="mobility">Mobility</option>
              </select>
              <select
                value={equipment}
                onChange={(e) => setEquipment(e.target.value)}
                className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
              >
                {EQUIPMENT_OPTIONS.filter((o) => o.id !== "all").map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
            <select
              value={muscleGroup}
              onChange={(e) => setMuscleGroup(e.target.value)}
              className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
            >
              <option value="full_body">Full Body</option>
              <option value="upper">Upper</option>
              <option value="lower">Lower</option>
              <option value="core">Core</option>
              <option value="cardio">Cardio</option>
              <option value="mobility">Mobility</option>
            </select>
            <select
              value={prescriptionType}
              onChange={(e) => setPrescriptionType(e.target.value as PrescriptionType)}
              className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
            >
              <option value="reps">Reps</option>
              <option value="seconds">Seconds</option>
              <option value="minutes">Minutes</option>
            </select>
            <input
              type="number"
              min={1}
              max={10}
              value={baseSets}
              onChange={(e) => setBaseSets(Number(e.target.value))}
              placeholder="Sets"
              className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
            />
            <input
              type="number"
              min={1}
              max={200}
              value={baseAmount}
              onChange={(e) => setBaseAmount(Number(e.target.value))}
              placeholder="Amount"
              className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
            />
            <select
              value={difficulty}
              onChange={(e) => setDifficulty(e.target.value as FitnessLevel)}
              className="rounded-xl bg-slate-950 border border-slate-800 px-2.5 py-2 text-xs text-white"
            >
              <option value="beginner">Beginner</option>
              <option value="intermediate">Intermediate</option>
              <option value="advanced">Advanced</option>
            </select>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
            <input
              type="text"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Short form cue or note"
              className="sm:col-span-3 rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-xs text-white"
            />
            <input
              type="number"
              step="0.5"
              min={2}
              max={14}
              value={metValue}
              onChange={(e) => setMetValue(Number(e.target.value))}
              placeholder="MET (e.g. 6.0)"
              className="rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-xs text-white"
            />
          </div>

          <input
            type="url"
            value={videoUrl}
            onChange={(e) => setVideoUrl(e.target.value)}
            placeholder="Optional YouTube video URL (leave blank for automatic YouTube form tutorial link)"
            className="w-full rounded-xl bg-slate-950 border border-slate-800 px-3 py-2 text-xs text-white placeholder:text-slate-500"
          />

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded-xl px-3.5 py-2 text-xs text-slate-400 hover:bg-slate-800 cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-xl bg-emerald-500 hover:bg-emerald-400 px-4 py-2 text-xs font-semibold text-slate-950 cursor-pointer"
            >
              Save Exercise
            </button>
          </div>
        </form>
      )}

      {/* Search & Filters */}
      <div className="glass-card rounded-3xl p-4 space-y-3">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search exercises (e.g. jumping jacks, squats, dumbbells...)"
            className="w-full rounded-2xl bg-slate-950/75 border border-slate-800 pl-10 pr-4 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap gap-1.5">
          {EQUIPMENT_OPTIONS.map((eq) => (
            <button
              key={eq.id}
              type="button"
              onClick={() => setEquipmentFilter(eq.id)}
              className={`rounded-xl px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                equipmentFilter === eq.id
                  ? "bg-emerald-500 text-slate-950 font-semibold"
                  : "bg-slate-900 text-slate-300 border border-slate-800 hover:border-slate-700"
              }`}
            >
              {eq.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap gap-1.5">
          {CATEGORY_OPTIONS.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategoryFilter(cat)}
              className={`rounded-xl px-2.5 py-1 text-[11px] font-medium capitalize transition cursor-pointer ${
                categoryFilter === cat
                  ? "bg-sky-500/25 text-sky-200 border border-sky-500/40"
                  : "bg-slate-900/70 text-slate-400 border border-slate-800/80 hover:text-slate-200"
              }`}
            >
              {cat}
            </button>
          ))}
        </div>
      </div>

      {/* Exercise Cards Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {filtered.map((ex) => (
          <div
            key={ex.id}
            className={`rounded-2xl border p-4 transition flex flex-col justify-between gap-3 ${
              ex.is_selected
                ? "bg-emerald-500/10 border-emerald-500/35"
                : "bg-slate-900/65 border-slate-800/90 hover:border-slate-700"
            }`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <Dumbbell className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                  <h3 className="text-sm font-bold text-white">{ex.name}</h3>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="rounded-md bg-slate-800 px-2 py-0.5 text-slate-200 capitalize">
                    {ex.category}
                  </span>
                  <span className="rounded-md bg-slate-800/80 px-2 py-0.5 text-slate-300 capitalize">
                    {ex.equipment.replace("_", " ")}
                  </span>
                  <span className="rounded-md bg-slate-800/80 px-2 py-0.5 text-slate-400 capitalize">
                    {ex.difficulty}
                  </span>
                </div>
              </div>

              <div className="flex items-center gap-1.5">
                {ex.is_custom && (
                  <button
                    type="button"
                    onClick={() => handleDelete(ex.id)}
                    className="p-2 rounded-xl text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 cursor-pointer"
                    aria-label={`Delete ${ex.name}`}
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => handleToggle(ex.id)}
                  className={`inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                    ex.is_selected
                      ? "bg-emerald-500 text-slate-950"
                      : "bg-slate-800 text-slate-200 hover:bg-slate-700"
                  }`}
                >
                  {ex.is_selected ? (
                    <>
                      <Check className="w-3.5 h-3.5" /> Selected
                    </>
                  ) : (
                    <>
                      <Plus className="w-3.5 h-3.5" /> Select
                    </>
                  )}
                </button>
              </div>
            </div>

            {ex.instructions && (
              <p className="text-xs text-slate-400 leading-relaxed">{ex.instructions}</p>
            )}

            {editingVideoId === ex.id && (
              <div className="rounded-xl bg-slate-950/85 border border-slate-800 p-2.5 space-y-2">
                <input
                  type="url"
                  value={editingVideoUrl}
                  onChange={(e) => setEditingVideoUrl(e.target.value)}
                  placeholder="https://www.youtube.com/watch?v=... (blank resets to auto)"
                  className="w-full rounded-lg bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
                />
                {videoError && <p className="text-[11px] text-rose-300">{videoError}</p>}
                <div className="flex justify-end gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingVideoId(null);
                      setVideoError(null);
                    }}
                    className="rounded-lg px-2.5 py-1 text-[11px] text-slate-400 hover:bg-slate-800 cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSaveVideoUrl(ex.id)}
                    className="rounded-lg bg-emerald-500 px-2.5 py-1 text-[11px] font-semibold text-slate-950 cursor-pointer"
                  >
                    Save Link
                  </button>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs pt-1 border-t border-slate-800/70">
              <span className="text-slate-300 font-medium">
                Base:{" "}
                {ex.unit_label === "min" && ex.base_sets === 1
                  ? `${ex.base_amount} min`
                  : `${ex.base_sets} × ${ex.base_amount} ${ex.unit_label}`}
              </span>
              <div className="flex items-center gap-2">
                <a
                  href={ex.youtube_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/30 px-2 py-1 text-[11px] font-semibold text-rose-300 transition"
                >
                  <Youtube className="w-3.5 h-3.5" />
                  Watch Form
                </a>
                <button
                  type="button"
                  title="Pin a specific YouTube video URL"
                  onClick={() => {
                    setEditingVideoId(editingVideoId === ex.id ? null : ex.id);
                    setEditingVideoUrl(ex.video_url ?? "");
                    setVideoError(null);
                  }}
                  className={`p-1 rounded-lg border transition cursor-pointer ${
                    ex.video_url
                      ? "bg-emerald-500/15 border-emerald-500/35 text-emerald-300"
                      : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                  }`}
                  aria-label={`Set custom video link for ${ex.name}`}
                >
                  <Link2 className="w-3.5 h-3.5" />
                </button>
                <span className="text-amber-300 font-medium flex items-center gap-1">
                  <Flame className="w-3.5 h-3.5" />~{ex.estimated_calories_per_session} kcal
                </span>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
