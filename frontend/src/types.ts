export type SexType = "male" | "female" | "other";
export type ActivityLevel = "sedentary" | "light" | "moderate" | "active" | "very_active";
export type FitnessLevel = "beginner" | "intermediate" | "advanced";
export type UnitSystem = "imperial" | "metric";
export type MealType = "breakfast" | "lunch" | "dinner" | "snack";
export type MealStatus = "logged" | "pending";
export type DayIntensity = "rest" | "light" | "moderate" | "heavy";
export type DayFocus = "balanced" | "cardio" | "strength" | "hiit" | "core" | "mobility";
export type ExerciseCategory = "cardio" | "strength" | "core" | "hiit" | "mobility";
export type PrescriptionType = "reps" | "seconds" | "minutes";

export interface CalorieTargets {
  bmr: number;
  tdee: number;
  daily_deficit: number;
  daily_calorie_target: number;
  safe_floor_applied: boolean;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  estimated_weeks_to_goal: number | null;
  bmi: number;
}

export interface Profile {
  name: string;
  sex: SexType;
  age: number;
  height_cm: number;
  weight_kg: number;
  goal_weight_kg: number;
  activity_level: ActivityLevel;
  weekly_loss_kg: number;
  fitness_level: FitnessLevel;
  available_equipment: string[];
  unit_system: UnitSystem;
  custom_calorie_target: number | null;
  step_goal: number;
  targets: CalorieTargets;
}

export type ProfileUpdatePayload = Omit<Profile, "targets">;

export interface WeightEntry {
  id: number;
  recorded_date: string;
  weight_kg: number;
  note: string | null;
}

export interface FoodItemEstimate {
  name: string;
  portion: string;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

export interface AnalyzePhotoResponse {
  meal_name: string;
  estimated_calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  confidence: "low" | "medium" | "high";
  portion_notes: string;
  items: FoodItemEstimate[];
  photo_filename: string | null;
  photo_url: string | null;
  pending_meal_id?: number | null;
}

export interface Meal {
  id: number;
  meal_date: string;
  meal_type: MealType;
  name: string;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  confidence: string | null;
  portion_notes: string | null;
  items: FoodItemEstimate[];
  photo_url: string | null;
  source: string;
  status: MealStatus;
}

export interface DailyMealsResponse {
  date: string;
  calorie_target: number;
  total_calories: number;
  logged_calories: number;
  remaining_calories: number;
  is_cheat_day: boolean;
  total_protein_g: number;
  total_carbs_g: number;
  total_fat_g: number;
  meals: Meal[];
  pending_meals: Meal[];
}

export interface Exercise {
  id: number;
  slug: string;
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
  video_url: string | null;
  youtube_url: string;
  is_selected: boolean;
  is_custom: boolean;
  estimated_calories_per_session: number;
}

export interface DayPreference {
  day_of_week: number;
  intensity: DayIntensity;
  preferred_focus: DayFocus;
}

export interface ScheduledWorkout {
  id: number;
  week_start: string;
  day_of_week: number;
  exercise_id: number;
  exercise_name: string;
  category: string;
  muscle_group: string;
  equipment: string;
  instructions: string;
  video_url: string | null;
  youtube_url: string;
  sets: number;
  amount: number;
  unit_label: string;
  prescription_text: string;
  estimated_minutes: number;
  estimated_calories: number;
  sort_order: number;
  completed: boolean;
}

export interface DaySchedule {
  day_of_week: number;
  day_name: string;
  date: string;
  intensity: DayIntensity;
  preferred_focus: DayFocus;
  total_minutes: number;
  total_calories: number;
  completed_calories: number;
  completed_count: number;
  total_count: number;
  workouts: ScheduledWorkout[];
}

export interface WeeklySchedule {
  week_start: string;
  total_planned_minutes: number;
  total_planned_calories: number;
  completed_calories: number;
  completed_workouts: number;
  total_workouts: number;
  days: DaySchedule[];
}

export interface HistoryDay {
  date: string;
  calories_in: number;
  calories_burned: number;
  calorie_target: number;
  workouts_completed: number;
  workouts_total: number;
  is_cheat_day: boolean;
}

export interface DailyHealthMetric {
  metric_date: string;
  steps: number | null;
  avg_heart_rate: number | null;
  min_heart_rate: number | null;
  max_heart_rate: number | null;
  resting_heart_rate: number | null;
  watch_calories_burned: number | null;
  estimated_active_calories: number | null;
  estimated_total_calories: number | null;
  burn_estimate_source: string;
  source: string;
  synced_at: string | null;
}

export interface GoogleHealthStatus {
  configured: boolean;
  connected: boolean;
  needs_reauth: boolean;
  redirect_uri: string;
  scopes: string[];
  has_device_scope: boolean;
  watch_device_name: string | null;
  watch_last_synced_at: string | null;
  watch_battery_level: number | null;
  last_synced_at: string | null;
  last_sync_error: string | null;
}

export interface CurrentUser {
  id: number;
  username: string;
  email: string | null;
  display_name: string;
  auth_source: "caddy_oauth" | "local";
  logout_url: string | null;
}

export interface DashboardData {
  today: string;
  week_start: string;
  current_user: CurrentUser;
  profile: Profile;
  daily_meals: DailyMealsResponse;
  today_schedule: DaySchedule;
  weekly_summary: {
    total_planned_minutes: number;
    total_planned_calories: number;
    completed_calories: number;
    completed_workouts: number;
    total_workouts: number;
  };
  history_7d: HistoryDay[];
  gemini_configured: boolean;
  google_health: GoogleHealthStatus;
  today_health: DailyHealthMetric | null;
  health_metrics_7d: DailyHealthMetric[];
}
