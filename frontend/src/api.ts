import type {
  AnalyzePhotoResponse,
  DailyMealsResponse,
  DashboardData,
  DayPreference,
  Exercise,
  ExerciseCategory,
  FitnessLevel,
  FoodItemEstimate,
  Meal,
  MealStatus,
  MealType,
  PrescriptionType,
  Profile,
  ProfileUpdatePayload,
  ScheduledWorkout,
  WeeklySchedule,
  WeightEntry,
} from "./types";

function redirectToSsoLogin(res: Response): boolean {
  const ssoLocation =
    res.headers.get("x-tinyauth-location") || res.headers.get("location");
  if (ssoLocation) {
    try {
      const target = new URL(ssoLocation, window.location.origin);
      target.searchParams.set("redirect_uri", window.location.href);
      window.location.assign(target.toString());
    } catch {
      window.location.assign(ssoLocation);
    }
    return true;
  }
  return false;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  const res = await fetch(path, {
    ...init,
    headers,
    credentials: "same-origin",
    redirect: "manual",
  });

  if (res.type === "opaqueredirect") {
    if (!redirectToSsoLogin(res)) {
      window.location.assign(window.location.href);
    }
    throw new Error("Redirecting to sign in...");
  }

  if (res.status === 401 && redirectToSsoLogin(res)) {
    throw new Error("Redirecting to sign in...");
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") {
        detail = data.detail;
      }
    } catch {
      // ignore non-json error bodies
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

function jsonInit(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

export function localIsoDate(d: Date = new Date()): string {
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, "0");
  const dy = String(d.getDate()).padStart(2, "0");
  return `${yr}-${mo}-${dy}`;
}

export function mondayIsoDate(d: Date = new Date()): string {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const day = copy.getDay(); // 0=Sun .. 6=Sat
  const diff = day === 0 ? -6 : 1 - day;
  copy.setDate(copy.getDate() + diff);
  return localIsoDate(copy);
}

export const api = {
  getDashboard: (date?: string) =>
    request<DashboardData>(`/api/dashboard${date ? `?date=${encodeURIComponent(date)}` : ""}`),

  getProfile: () => request<Profile>("/api/profile"),
  updateProfile: (payload: ProfileUpdatePayload) =>
    request<Profile>("/api/profile", jsonInit("PUT", payload)),

  listWeight: () => request<WeightEntry[]>("/api/weight?limit=90"),
  addWeight: (payload: { recorded_date: string; weight_kg: number; note?: string }) =>
    request<WeightEntry>("/api/weight", jsonInit("POST", payload)),
  deleteWeight: (id: number) => request<{ deleted: number }>(`/api/weight/${id}`, { method: "DELETE" }),

  getMeals: (date: string) =>
    request<DailyMealsResponse>(`/api/meals?date=${encodeURIComponent(date)}`),

  setCheatDay: (date: string, is_cheat_day: boolean) =>
    request<DailyMealsResponse>("/api/meals/cheat-day", jsonInit("PUT", { date, is_cheat_day })),

  analyzeFoodPhoto: (file: File, mealType: MealType, note?: string, mealDate?: string) => {
    const form = new FormData();
    form.append("photo", file);
    form.append("meal_type", mealType);
    if (note && note.trim()) {
      form.append("note", note.trim());
    }
    if (mealDate) {
      form.append("meal_date", mealDate);
    }
    return request<AnalyzePhotoResponse>("/api/meals/analyze-photo", {
      method: "POST",
      body: form,
    });
  },

  analyzeFoodText: (description: string, mealType: MealType, mealDate?: string) =>
    request<AnalyzePhotoResponse>(
      "/api/meals/analyze-text",
      jsonInit("POST", {
        description: description.trim(),
        meal_type: mealType,
        ...(mealDate ? { meal_date: mealDate } : {}),
      })
    ),

  createMeal: (payload: {
    meal_date: string;
    meal_type: MealType;
    name: string;
    calories: number;
    protein_g: number;
    carbs_g: number;
    fat_g: number;
    confidence?: string | null;
    portion_notes?: string | null;
    items?: FoodItemEstimate[];
    photo_filename?: string | null;
    source: "photo" | "text" | "manual";
    status?: MealStatus;
  }) => request<Meal>("/api/meals", jsonInit("POST", payload)),

  updateMeal: (
    id: number,
    payload: {
      meal_date?: string;
      meal_type?: MealType;
      name?: string;
      calories?: number;
      protein_g?: number;
      carbs_g?: number;
      fat_g?: number;
      portion_notes?: string | null;
      items?: FoodItemEstimate[];
      status?: MealStatus;
    }
  ) => request<Meal>(`/api/meals/${id}`, jsonInit("PATCH", payload)),

  deleteMeal: (id: number) => request<{ deleted: number }>(`/api/meals/${id}`, { method: "DELETE" }),

  listExercises: () => request<Exercise[]>("/api/exercises"),
  toggleExercise: (id: number) =>
    request<Exercise>(`/api/exercises/${id}/toggle`, { method: "PATCH" }),
  updateExerciseVideo: (id: number, videoUrl: string | null) =>
    request<Exercise>(`/api/exercises/${id}`, jsonInit("PATCH", { video_url: videoUrl })),
  createExercise: (payload: {
    name: string;
    category: ExerciseCategory;
    muscle_group: string;
    equipment: string;
    difficulty: FitnessLevel;
    prescription_type: PrescriptionType;
    base_sets: number;
    base_amount: number;
    unit_label: string;
    met_value: number;
    instructions: string;
    video_url?: string | null;
    is_selected: boolean;
  }) => request<Exercise>("/api/exercises", jsonInit("POST", payload)),
  deleteExercise: (id: number) =>
    request<{ deleted: number }>(`/api/exercises/${id}`, { method: "DELETE" }),

  getPreferences: () => request<DayPreference[]>("/api/schedule/preferences"),
  updatePreferences: (days: DayPreference[]) =>
    request<DayPreference[]>("/api/schedule/preferences", jsonInit("PUT", { days })),

  getSchedule: (weekStart: string) =>
    request<WeeklySchedule>(`/api/schedule?week_start=${encodeURIComponent(weekStart)}`),
  generateSchedule: (weekStart: string) =>
    request<WeeklySchedule>("/api/schedule/generate", jsonInit("POST", { week_start: weekStart })),
  addScheduledWorkout: (payload: {
    week_start: string;
    day_of_week: number;
    exercise_id: number;
    sets: number;
    amount: number;
    unit_label?: string;
  }) => request<ScheduledWorkout>("/api/schedule/entries", jsonInit("POST", payload)),
  updateScheduledWorkout: (
    id: number,
    payload: { sets?: number; amount?: number; completed?: boolean }
  ) => request<ScheduledWorkout>(`/api/schedule/entries/${id}`, jsonInit("PATCH", payload)),
  deleteScheduledWorkout: (id: number) =>
    request<{ deleted: number }>(`/api/schedule/entries/${id}`, { method: "DELETE" }),

  getGoogleHealthAuthUrl: () =>
    request<{ auth_url: string; redirect_uri: string }>("/api/google-health/auth-url"),
  syncGoogleHealth: (days = 7) =>
    request<{
      synced_days: number;
      last_synced_at: string | null;
      watch_device_name: string | null;
      watch_last_synced_at: string | null;
      watch_battery_level: number | null;
      last_sync_error: string | null;
    }>(`/api/google-health/sync?days=${days}`, { method: "POST" }),
  disconnectGoogleHealth: () =>
    request<{ disconnected: boolean }>("/api/google-health/disconnect", { method: "DELETE" }),
};
