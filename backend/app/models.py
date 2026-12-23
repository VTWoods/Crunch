from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(120), default="athlete")
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="Athlete")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class UserProfile(Base):
    __tablename__ = "user_profile"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(80), default="Athlete")
    sex: Mapped[str] = mapped_column(String(16), default="male")  # male, female, other
    age: Mapped[int] = mapped_column(Integer, default=32)
    height_cm: Mapped[float] = mapped_column(Float, default=175.0)
    weight_kg: Mapped[float] = mapped_column(Float, default=85.0)
    goal_weight_kg: Mapped[float] = mapped_column(Float, default=77.0)
    activity_level: Mapped[str] = mapped_column(
        String(24), default="light"
    )  # sedentary, light, moderate, active, very_active
    weekly_loss_kg: Mapped[float] = mapped_column(Float, default=0.5)
    fitness_level: Mapped[str] = mapped_column(
        String(24), default="beginner"
    )  # beginner, intermediate, advanced
    available_equipment_json: Mapped[str] = mapped_column(
        Text, default='["bodyweight", "dumbbells", "resistance_bands"]'
    )
    unit_system: Mapped[str] = mapped_column(String(16), default="imperial")  # imperial, metric
    custom_calorie_target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    step_goal: Mapped[int] = mapped_column(Integer, default=8000)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class WeightEntry(Base):
    __tablename__ = "weight_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=1
    )
    recorded_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    weight_kg: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class MealLog(Base):
    __tablename__ = "meal_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=1
    )
    meal_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    meal_type: Mapped[str] = mapped_column(
        String(24), default="lunch"
    )  # breakfast, lunch, dinner, snack
    name: Mapped[str] = mapped_column(String(160))
    calories: Mapped[int] = mapped_column(Integer)
    protein_g: Mapped[float] = mapped_column(Float, default=0.0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0.0)
    fat_g: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    portion_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    items_json: Mapped[str] = mapped_column(Text, default="[]")
    photo_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="manual")  # photo, text, manual
    status: Mapped[str] = mapped_column(String(16), default="logged", index=True)  # logged, pending
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class CheatDay(Base):
    __tablename__ = "cheat_days"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    cheat_date: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Exercise(Base):
    __tablename__ = "exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )  # NULL = built-in catalog shared by all users; set = user's custom exercise
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(
        String(24)
    )  # cardio, strength, core, hiit, mobility
    muscle_group: Mapped[str] = mapped_column(
        String(32)
    )  # full_body, upper, lower, core, cardio, mobility
    equipment: Mapped[str] = mapped_column(
        String(32)
    )  # bodyweight, dumbbells, resistance_bands, kettlebell, jump_rope, pullup_bar, cardio_machine
    difficulty: Mapped[str] = mapped_column(
        String(24), default="beginner"
    )  # beginner, intermediate, advanced
    prescription_type: Mapped[str] = mapped_column(
        String(16), default="reps"
    )  # reps, seconds, minutes
    base_sets: Mapped[int] = mapped_column(Integer, default=3)
    base_amount: Mapped[int] = mapped_column(Integer, default=12)
    unit_label: Mapped[str] = mapped_column(String(16), default="reps")
    met_value: Mapped[float] = mapped_column(Float, default=5.0)
    instructions: Mapped[str] = mapped_column(Text, default="")
    video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_selected: Mapped[bool] = mapped_column(Boolean, default=True)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)

    scheduled_entries: Mapped[list["ScheduledWorkout"]] = relationship(
        back_populates="exercise", cascade="all, delete-orphan"
    )


class UserExercisePreference(Base):
    __tablename__ = "user_exercise_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    exercise_id: Mapped[int] = mapped_column(
        ForeignKey("exercises.id", ondelete="CASCADE"), primary_key=True
    )
    is_selected: Mapped[bool] = mapped_column(Boolean, default=True)
    video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)


class DayPreference(Base):
    __tablename__ = "day_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day_of_week: Mapped[int] = mapped_column(Integer, primary_key=True)  # 0=Mon .. 6=Sun
    intensity: Mapped[str] = mapped_column(
        String(16), default="moderate"
    )  # rest, light, moderate, heavy
    preferred_focus: Mapped[str] = mapped_column(
        String(24), default="balanced"
    )  # balanced, cardio, strength, hiit, core, mobility


class ScheduledWorkout(Base):
    __tablename__ = "scheduled_workouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=1
    )
    week_start: Mapped[str] = mapped_column(String(10), index=True)  # Monday YYYY-MM-DD
    day_of_week: Mapped[int] = mapped_column(Integer, index=True)  # 0=Mon .. 6=Sun
    exercise_id: Mapped[int] = mapped_column(ForeignKey("exercises.id", ondelete="CASCADE"))
    sets: Mapped[int] = mapped_column(Integer, default=3)
    amount: Mapped[int] = mapped_column(Integer, default=12)
    unit_label: Mapped[str] = mapped_column(String(16), default="reps")
    estimated_minutes: Mapped[int] = mapped_column(Integer, default=6)
    estimated_calories: Mapped[int] = mapped_column(Integer, default=45)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    exercise: Mapped[Exercise] = relationship(back_populates="scheduled_entries")


class GoogleHealthConnection(Base):
    __tablename__ = "google_health_connection"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    access_token: Mapped[str] = mapped_column(Text)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scopes: Mapped[str] = mapped_column(Text, default="")
    watch_device_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    watch_last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    watch_battery_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DailyHealthMetric(Base):
    __tablename__ = "daily_health_metrics"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    metric_date: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD
    steps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_heart_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_heart_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_heart_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resting_heart_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    calories_burned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="google_health")
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
