from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


SexType = Literal["male", "female", "other"]
ActivityLevel = Literal["sedentary", "light", "moderate", "active", "very_active"]
FitnessLevel = Literal["beginner", "intermediate", "advanced"]
UnitSystem = Literal["imperial", "metric"]
MealType = Literal["breakfast", "lunch", "dinner", "snack"]
MealStatus = Literal["logged", "pending"]
DayIntensity = Literal["rest", "light", "moderate", "heavy"]
DayFocus = Literal["balanced", "cardio", "strength", "hiit", "core", "mobility"]
ExerciseCategory = Literal["cardio", "strength", "core", "hiit", "mobility"]
PrescriptionType = Literal["reps", "seconds", "minutes"]


class CalorieTargets(BaseModel):
    bmr: int
    tdee: int
    daily_deficit: int
    daily_calorie_target: int
    safe_floor_applied: bool
    protein_g: int
    carbs_g: int
    fat_g: int
    estimated_weeks_to_goal: float | None = None
    bmi: float


class ProfileUpdate(BaseModel):
    name: str = Field(default="Athlete", min_length=1, max_length=80)
    sex: SexType = "male"
    age: int = Field(ge=13, le=110)
    height_cm: float = Field(ge=100.0, le=250.0)
    weight_kg: float = Field(ge=30.0, le=300.0)
    goal_weight_kg: float = Field(ge=30.0, le=300.0)
    activity_level: ActivityLevel = "light"
    weekly_loss_kg: float = Field(ge=0.0, le=1.25)
    fitness_level: FitnessLevel = "beginner"
    available_equipment: list[str] = Field(default_factory=lambda: ["bodyweight"])
    unit_system: UnitSystem = "imperial"
    custom_calorie_target: int | None = Field(default=None, ge=1000, le=6000)
    step_goal: int = Field(default=8000, ge=1000, le=50000)


class ProfileResponse(BaseModel):
    name: str
    sex: SexType
    age: int
    height_cm: float
    weight_kg: float
    goal_weight_kg: float
    activity_level: ActivityLevel
    weekly_loss_kg: float
    fitness_level: FitnessLevel
    available_equipment: list[str]
    unit_system: UnitSystem
    custom_calorie_target: int | None
    step_goal: int
    targets: CalorieTargets


class WeightEntryCreate(BaseModel):
    recorded_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    weight_kg: float = Field(ge=30.0, le=300.0)
    note: str | None = Field(default=None, max_length=240)


class WeightEntryResponse(BaseModel):
    id: int
    recorded_date: str
    weight_kg: float
    note: str | None


class FoodItemEstimate(BaseModel):
    name: str = Field(description="Short food item name, e.g. 'Grilled chicken breast'.")
    portion: str = Field(description="Estimated serving size, e.g. '6 oz (170g)' or '1 cup'.")
    calories: int = Field(ge=0, description="Estimated kilocalories for this item.")
    protein_g: float = Field(ge=0, description="Estimated grams of protein.")
    carbs_g: float = Field(ge=0, description="Estimated grams of carbohydrates.")
    fat_g: float = Field(ge=0, description="Estimated grams of fat.")


class FoodPhotoEstimate(BaseModel):
    meal_name: str = Field(description="Concise descriptive name for the overall meal.")
    estimated_calories: int = Field(ge=0, description="Total estimated kilocalories.")
    protein_g: float = Field(ge=0, description="Total estimated grams of protein.")
    carbs_g: float = Field(ge=0, description="Total estimated grams of carbohydrates.")
    fat_g: float = Field(ge=0, description="Total estimated grams of fat.")
    confidence: Literal["low", "medium", "high"] = Field(
        description="Visual estimation confidence based on image clarity and visible ingredients."
    )
    portion_notes: str = Field(
        description="Brief 1-2 sentence explanation of portion assumptions or hidden calories like oils/sauces."
    )
    items: list[FoodItemEstimate] = Field(
        description="Itemized breakdown of each visible food or drink component."
    )


class AnalyzePhotoResponse(FoodPhotoEstimate):
    photo_filename: str | None = None
    photo_url: str | None = None
    pending_meal_id: int | None = None


class AnalyzeTextRequest(BaseModel):
    description: str = Field(min_length=2, max_length=600)
    meal_type: MealType = "lunch"
    meal_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class MealCreate(BaseModel):
    meal_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    meal_type: MealType = "lunch"
    name: str = Field(min_length=1, max_length=160)
    calories: int = Field(ge=0, le=10000)
    protein_g: float = Field(default=0.0, ge=0.0, le=1000.0)
    carbs_g: float = Field(default=0.0, ge=0.0, le=1500.0)
    fat_g: float = Field(default=0.0, ge=0.0, le=1000.0)
    confidence: str | None = None
    portion_notes: str | None = None
    items: list[FoodItemEstimate] = Field(default_factory=list)
    photo_filename: str | None = None
    source: Literal["photo", "text", "manual"] = "manual"
    status: MealStatus = "logged"


class MealUpdate(BaseModel):
    meal_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    meal_type: MealType | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    calories: int | None = Field(default=None, ge=0, le=10000)
    protein_g: float | None = Field(default=None, ge=0.0, le=1000.0)
    carbs_g: float | None = Field(default=None, ge=0.0, le=1500.0)
    fat_g: float | None = Field(default=None, ge=0.0, le=1000.0)
    portion_notes: str | None = None
    items: list[FoodItemEstimate] | None = None
    status: MealStatus | None = None


class MealResponse(BaseModel):
    id: int
    meal_date: str
    meal_type: MealType
    name: str
    calories: int
    protein_g: float
    carbs_g: float
    fat_g: float
    confidence: str | None
    portion_notes: str | None
    items: list[FoodItemEstimate]
    photo_url: str | None
    source: str
    status: MealStatus = "logged"


class CheatDayUpdate(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    is_cheat_day: bool


class DailyMealsResponse(BaseModel):
    date: str
    calorie_target: int
    total_calories: int
    logged_calories: int = 0
    remaining_calories: int
    is_cheat_day: bool = False
    total_protein_g: float
    total_carbs_g: float
    total_fat_g: float
    meals: list[MealResponse]
    pending_meals: list[MealResponse] = Field(default_factory=list)


class ExerciseCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category: ExerciseCategory = "strength"
    muscle_group: str = Field(default="full_body", min_length=2, max_length=32)
    equipment: str = Field(default="bodyweight", min_length=2, max_length=32)
    difficulty: FitnessLevel = "beginner"
    prescription_type: PrescriptionType = "reps"
    base_sets: int = Field(default=3, ge=1, le=10)
    base_amount: int = Field(default=12, ge=1, le=300)
    unit_label: str = Field(default="reps", min_length=1, max_length=16)
    met_value: float = Field(default=5.0, ge=1.5, le=16.0)
    instructions: str = Field(default="", max_length=500)
    video_url: str | None = Field(default=None, max_length=500)
    is_selected: bool = True


class ExerciseUpdate(BaseModel):
    video_url: str | None = Field(default=None, max_length=500)


class ExerciseResponse(BaseModel):
    id: int
    slug: str
    name: str
    category: str
    muscle_group: str
    equipment: str
    difficulty: str
    prescription_type: str
    base_sets: int
    base_amount: int
    unit_label: str
    met_value: float
    instructions: str
    video_url: str | None
    youtube_url: str
    is_selected: bool
    is_custom: bool
    estimated_calories_per_session: int


class ExerciseToggleBatch(BaseModel):
    selected_ids: list[int]


class DayPreferenceItem(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    intensity: DayIntensity
    preferred_focus: DayFocus = "balanced"


class DayPreferencesUpdate(BaseModel):
    days: list[DayPreferenceItem]


class ScheduledWorkoutCreate(BaseModel):
    week_start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    day_of_week: int = Field(ge=0, le=6)
    exercise_id: int
    sets: int = Field(default=3, ge=1, le=12)
    amount: int = Field(default=12, ge=1, le=300)
    unit_label: str | None = None


class ScheduledWorkoutUpdate(BaseModel):
    sets: int | None = Field(default=None, ge=1, le=12)
    amount: int | None = Field(default=None, ge=1, le=300)
    completed: bool | None = None


class ScheduledWorkoutResponse(BaseModel):
    id: int
    week_start: str
    day_of_week: int
    exercise_id: int
    exercise_name: str
    category: str
    muscle_group: str
    equipment: str
    instructions: str
    video_url: str | None
    youtube_url: str
    sets: int
    amount: int
    unit_label: str
    prescription_text: str
    estimated_minutes: int
    estimated_calories: int
    sort_order: int
    completed: bool


class DayScheduleResponse(BaseModel):
    day_of_week: int
    day_name: str
    date: str
    intensity: DayIntensity
    preferred_focus: DayFocus
    total_minutes: int
    total_calories: int
    completed_calories: int
    completed_count: int
    total_count: int
    workouts: list[ScheduledWorkoutResponse]


class WeeklyScheduleResponse(BaseModel):
    week_start: str
    total_planned_minutes: int
    total_planned_calories: int
    completed_calories: int
    completed_workouts: int
    total_workouts: int
    days: list[DayScheduleResponse]


class GenerateScheduleRequest(BaseModel):
    week_start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class HistoryDay(BaseModel):
    date: str
    calories_in: int
    calories_burned: int
    calorie_target: int
    workouts_completed: int
    workouts_total: int
    is_cheat_day: bool = False


class DailyHealthMetricResponse(BaseModel):
    metric_date: str
    steps: int | None = None
    avg_heart_rate: int | None = None
    min_heart_rate: int | None = None
    max_heart_rate: int | None = None
    resting_heart_rate: int | None = None
    watch_calories_burned: int | None = None
    estimated_active_calories: int | None = None
    estimated_total_calories: int | None = None
    burn_estimate_source: str = "none"
    source: str
    synced_at: str | None = None


class DailyHealthMetricUpsert(BaseModel):
    metric_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    steps: int | None = Field(default=None, ge=0, le=200000)
    avg_heart_rate: int | None = Field(default=None, ge=25, le=240)
    min_heart_rate: int | None = Field(default=None, ge=25, le=240)
    max_heart_rate: int | None = Field(default=None, ge=25, le=240)
    resting_heart_rate: int | None = Field(default=None, ge=25, le=200)
    calories_burned: int | None = Field(default=None, ge=0, le=25000)


class GoogleHealthStatusResponse(BaseModel):
    configured: bool
    connected: bool
    needs_reauth: bool = False
    redirect_uri: str
    scopes: list[str]
    has_device_scope: bool = False
    watch_device_name: str | None = None
    watch_last_synced_at: str | None = None
    watch_battery_level: int | None = None
    last_synced_at: str | None = None
    last_sync_error: str | None = None


class GoogleHealthAuthUrlResponse(BaseModel):
    auth_url: str
    redirect_uri: str


class GoogleHealthSyncResponse(BaseModel):
    synced_days: int
    last_synced_at: str | None = None
    watch_device_name: str | None = None
    watch_last_synced_at: str | None = None
    watch_battery_level: int | None = None
    last_sync_error: str | None = None
    metrics: list[DailyHealthMetricResponse]


class CurrentUserResponse(BaseModel):
    id: int
    username: str
    email: str | None = None
    display_name: str
    auth_source: Literal["caddy_oauth", "local"] = "local"
    logout_url: str | None = None


class DashboardResponse(BaseModel):
    today: str
    week_start: str
    current_user: CurrentUserResponse
    profile: ProfileResponse
    daily_meals: DailyMealsResponse
    today_schedule: DayScheduleResponse
    weekly_summary: dict
    history_7d: list[HistoryDay]
    gemini_configured: bool
    google_health: GoogleHealthStatusResponse
    today_health: DailyHealthMetricResponse | None = None
    health_metrics_7d: list[DailyHealthMetricResponse] = Field(default_factory=list)
