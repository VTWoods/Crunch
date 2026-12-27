"""Embedded Model Context Protocol (MCP) server for Crunch."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote_plus

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session, joinedload

from ..config import settings
from ..database import SessionLocal
from ..models import (
    CheatDay,
    DailyHealthMetric,
    DayPreference,
    Exercise,
    GoogleHealthConnection,
    MealLog,
    ScheduledWorkout,
    User,
    UserExercisePreference,
    UserProfile,
    WeightEntry,
)
from ..schemas import FoodItemEstimate
from .auth import resolve_or_create_user_by_identity
from .exercise_catalog import ensure_user_initialized
from .food_vision import analyze_food_text
from .google_health import (
    estimate_daily_burn,
    has_device_scope,
    is_google_health_configured,
    needs_reauth,
    sync_google_health,
)
from .mcp_auth import (
    CloudflareAccessMCPMiddleware,
    CloudflareAccessVerifier,
    MCPRequestIdentity,
    build_transport_security_settings,
    get_current_mcp_identity,
)
from .nutrition import calculate_calorie_targets
from .scheduler import (
    DAY_NAMES,
    estimate_exercise_duration_and_burn,
    format_prescription,
    generate_weekly_schedule,
    monday_of_week,
)

logger = logging.getLogger("crunch.mcp")

KG_PER_LB = 0.45359237
LB_PER_KG = 2.20462262

VALID_SEXES = {"male", "female", "other"}
VALID_ACTIVITY_LEVELS = {"sedentary", "light", "moderate", "active", "very_active"}
VALID_FITNESS_LEVELS = {"beginner", "intermediate", "advanced"}
VALID_UNIT_SYSTEMS = {"imperial", "metric"}
VALID_MEAL_TYPES = {"breakfast", "lunch", "dinner", "snack"}
VALID_MEAL_STATUSES = {"logged", "pending"}
VALID_INTENSITIES = {"rest", "light", "moderate", "heavy"}
VALID_FOCUSES = {"balanced", "cardio", "strength", "hiit", "core", "mobility"}
VALID_CATEGORIES = {"cardio", "strength", "core", "hiit", "mobility"}
VALID_PRESCRIPTION_TYPES = {"reps", "seconds", "minutes"}

CRUNCH_MCP_INSTRUCTIONS = (
    "Crunch is the user's personal calorie tracker, weight check-in log, weekly workout "
    "planner, and Google Health (watch steps & heart rate) tracker. "
    "Call get_dashboard for a full snapshot of today's calories, macros, scheduled workouts, "
    "7-day trend, and watch metrics. "
    "When logging meals directly from conversation or a meal photo you already analyzed, use "
    "log_meal with your estimated calories and macros (protein_g, carbs_g, fat_g). "
    "When logging body weight, pass either weight_lb or weight_kg (respect the user's "
    "unit_system from get_profile when reporting numbers back). "
    "Workout weeks run Monday (day_of_week=0) through Sunday (day_of_week=6)."
)


def _kg_to_lb(weight_kg: float) -> float:
    return round(float(weight_kg) * LB_PER_KG, 1)


def _lb_to_kg(weight_lb: float) -> float:
    return round(float(weight_lb) * KG_PER_LB, 2)


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_iso_date(raw: str | None, fallback: date | None = None) -> date:
    cleaned = (raw or "").strip()
    if not cleaned:
        return fallback or date.today()
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid YYYY-MM-DD date: {cleaned!r}") from exc


def _resolve_week_monday(raw_week_start: str = "") -> date:
    return monday_of_week(_parse_iso_date(raw_week_start))


def _youtube_url(name: str, video_url: str | None) -> str:
    if video_url and (video_url.startswith("https://") or video_url.startswith("http://")):
        return video_url
    query = quote_plus(f"how to do {name} proper form")
    return f"https://www.youtube.com/results?search_query={query}"


def _resolve_mcp_user(db: Session, identity: MCPRequestIdentity | None) -> User:
    """Resolve the Crunch User for the current MCP request."""
    if identity is None:
        default_email = settings.mcp_default_user_email
        if default_email:
            username = default_email.split("@", 1)[0]
            user, _ = resolve_or_create_user_by_identity(
                db,
                (default_email, username, default_email, username),
                auth_source="local",
                require_identity=True,
            )
            return user
        user, _ = resolve_or_create_user_by_identity(db, None, auth_source="local")
        return user

    if identity.auth_source == "cf_access":
        if not identity.email:
            raise ValueError("Authenticated Cloudflare Access identity is missing email")
        email = identity.email.strip().lower()
        username = identity.username or email.split("@", 1)[0]
        display_name = identity.display_name or username
        user, _ = resolve_or_create_user_by_identity(
            db,
            (email, username, email, display_name),
            auth_source="cf_access",
            require_identity=True,
        )
        return user

    if identity.auth_source == "proxy_headers":
        email = identity.email.strip().lower() if identity.email else None
        username = identity.username or (email.split("@", 1)[0] if email else "athlete")
        external_key = email or username.lower()
        display_name = identity.display_name or username
        user, _ = resolve_or_create_user_by_identity(
            db,
            (external_key, username, email, display_name),
            auth_source="caddy_oauth",
            require_identity=True,
        )
        return user

    # Local mode (no CF Access configured, no proxy headers)
    if identity.email:
        email = identity.email.strip().lower()
        username = identity.username or email.split("@", 1)[0]
        display_name = identity.display_name or username
        user, _ = resolve_or_create_user_by_identity(
            db,
            (email, username, email, display_name),
            auth_source="local",
            require_identity=True,
        )
        return user

    try:
        user, _ = resolve_or_create_user_by_identity(db, None, auth_source="local")
        return user
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc


async def _run_db(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Execute a synchronous SQLAlchemy domain handler safely off the event loop."""
    identity = get_current_mcp_identity()

    def _wrapped() -> Any:
        with SessionLocal() as db:
            user = _resolve_mcp_user(db, identity)
            return fn(db, user, *args, **kwargs)

    try:
        return await asyncio.to_thread(_wrapped)
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc


# ---------------------------------------------------------------------------
# Serialization helpers (shared by MCP domain handlers)
# ---------------------------------------------------------------------------


def _get_or_init_profile(db: Session, user: User) -> UserProfile:
    profile = db.get(UserProfile, user.id)
    if profile is None:
        profile = ensure_user_initialized(db, user.id, default_name=user.display_name)
    return profile


def _user_exercise_pref_map(
    db: Session, user_id: int
) -> dict[int, UserExercisePreference]:
    rows = db.scalars(
        select(UserExercisePreference).where(UserExercisePreference.user_id == user_id)
    ).all()
    return {r.exercise_id: r for r in rows}


def _serialize_profile(profile: UserProfile) -> dict[str, Any]:
    try:
        equipment = json.loads(profile.available_equipment_json or '["bodyweight"]')
    except json.JSONDecodeError:
        equipment = ["bodyweight"]
    targets = calculate_calorie_targets(profile)
    return {
        "name": profile.name,
        "sex": profile.sex,
        "age": profile.age,
        "height_cm": profile.height_cm,
        "weight_kg": profile.weight_kg,
        "weight_lb": _kg_to_lb(profile.weight_kg),
        "goal_weight_kg": profile.goal_weight_kg,
        "goal_weight_lb": _kg_to_lb(profile.goal_weight_kg),
        "activity_level": profile.activity_level,
        "weekly_loss_kg": profile.weekly_loss_kg,
        "weekly_loss_lb": _kg_to_lb(profile.weekly_loss_kg),
        "fitness_level": profile.fitness_level,
        "available_equipment": equipment,
        "unit_system": profile.unit_system,
        "custom_calorie_target": profile.custom_calorie_target,
        "step_goal": profile.step_goal or 8000,
        "targets": targets.model_dump(),
    }


def _serialize_meal(meal: MealLog) -> dict[str, Any]:
    try:
        raw_items = json.loads(meal.items_json or "[]")
        items = [FoodItemEstimate.model_validate(item).model_dump() for item in raw_items]
    except Exception:
        items = []
    status = meal.status if meal.status in VALID_MEAL_STATUSES else "logged"
    return {
        "id": meal.id,
        "meal_date": meal.meal_date,
        "meal_type": meal.meal_type,
        "name": meal.name,
        "calories": meal.calories,
        "protein_g": round(meal.protein_g, 1),
        "carbs_g": round(meal.carbs_g, 1),
        "fat_g": round(meal.fat_g, 1),
        "confidence": meal.confidence,
        "portion_notes": meal.portion_notes,
        "items": items,
        "source": meal.source,
        "status": status,
    }


def _build_daily_meals(
    db: Session, user_id: int, target_date: str, profile: UserProfile
) -> dict[str, Any]:
    targets = calculate_calorie_targets(profile)
    meals = list(
        db.scalars(
            select(MealLog)
            .where(
                MealLog.user_id == user_id,
                MealLog.meal_date == target_date,
                MealLog.status == "logged",
            )
            .order_by(MealLog.created_at.asc(), MealLog.id.asc())
        ).all()
    )
    pending_meals = list(
        db.scalars(
            select(MealLog)
            .where(
                MealLog.user_id == user_id,
                MealLog.status == "pending",
            )
            .order_by(MealLog.created_at.desc(), MealLog.id.desc())
        ).all()
    )
    is_cheat_day = db.get(CheatDay, (user_id, target_date)) is not None
    logged_cal = sum(m.calories for m in meals)
    total_cal = targets.daily_calorie_target if is_cheat_day else logged_cal
    return {
        "date": target_date,
        "calorie_target": targets.daily_calorie_target,
        "total_calories": total_cal,
        "logged_calories": logged_cal,
        "remaining_calories": targets.daily_calorie_target - total_cal,
        "is_cheat_day": is_cheat_day,
        "total_protein_g": round(sum(m.protein_g for m in meals), 1),
        "total_carbs_g": round(sum(m.carbs_g for m in meals), 1),
        "total_fat_g": round(sum(m.fat_g for m in meals), 1),
        "macro_targets": {
            "protein_g": targets.protein_g,
            "carbs_g": targets.carbs_g,
            "fat_g": targets.fat_g,
        },
        "meals": [_serialize_meal(m) for m in meals],
        "pending_meals": [_serialize_meal(m) for m in pending_meals],
    }


def _serialize_exercise(
    ex: Exercise,
    weight_kg: float,
    pref: UserExercisePreference | None = None,
) -> dict[str, Any]:
    _, est_cal = estimate_exercise_duration_and_burn(
        ex, ex.base_sets, ex.base_amount, weight_kg
    )
    is_selected = pref.is_selected if pref is not None else ex.is_selected
    effective_video = pref.video_url if pref is not None else ex.video_url
    return {
        "id": ex.id,
        "slug": ex.slug,
        "name": ex.name,
        "category": ex.category,
        "muscle_group": ex.muscle_group,
        "equipment": ex.equipment,
        "difficulty": ex.difficulty,
        "prescription_type": ex.prescription_type,
        "base_sets": ex.base_sets,
        "base_amount": ex.base_amount,
        "unit_label": ex.unit_label,
        "met_value": ex.met_value,
        "instructions": ex.instructions,
        "video_url": effective_video,
        "youtube_url": _youtube_url(ex.name, effective_video),
        "is_selected": is_selected,
        "is_custom": ex.is_custom,
        "estimated_calories_per_session": est_cal,
    }


def _serialize_scheduled(
    entry: ScheduledWorkout,
    pref_map: dict[int, UserExercisePreference] | None = None,
) -> dict[str, Any]:
    ex = entry.exercise
    pref = pref_map.get(ex.id) if pref_map else None
    effective_video = pref.video_url if pref is not None else ex.video_url
    return {
        "id": entry.id,
        "week_start": entry.week_start,
        "day_of_week": entry.day_of_week,
        "day_name": DAY_NAMES[entry.day_of_week],
        "exercise_id": entry.exercise_id,
        "exercise_name": ex.name,
        "category": ex.category,
        "muscle_group": ex.muscle_group,
        "equipment": ex.equipment,
        "instructions": ex.instructions,
        "youtube_url": _youtube_url(ex.name, effective_video),
        "sets": entry.sets,
        "amount": entry.amount,
        "unit_label": entry.unit_label,
        "prescription_text": format_prescription(entry.sets, entry.amount, entry.unit_label),
        "estimated_minutes": entry.estimated_minutes,
        "estimated_calories": entry.estimated_calories,
        "sort_order": entry.sort_order,
        "completed": entry.completed,
    }


def _build_weekly_schedule(
    db: Session, user_id: int, week_start_date: date
) -> dict[str, Any]:
    monday = monday_of_week(week_start_date)
    week_start_str = monday.isoformat()
    week_end_str = (monday + timedelta(days=6)).isoformat()

    prefs = {
        p.day_of_week: p
        for p in db.scalars(
            select(DayPreference)
            .where(DayPreference.user_id == user_id)
            .order_by(DayPreference.day_of_week)
        ).all()
    }
    pref_map = _user_exercise_pref_map(db, user_id)
    entries = list(
        db.scalars(
            select(ScheduledWorkout)
            .options(joinedload(ScheduledWorkout.exercise))
            .where(
                ScheduledWorkout.user_id == user_id,
                ScheduledWorkout.week_start == week_start_str,
            )
            .order_by(
                ScheduledWorkout.day_of_week.asc(),
                ScheduledWorkout.sort_order.asc(),
                ScheduledWorkout.id.asc(),
            )
        ).all()
    )

    by_day: dict[int, list[ScheduledWorkout]] = {i: [] for i in range(7)}
    for entry in entries:
        by_day.setdefault(entry.day_of_week, []).append(entry)

    days: list[dict[str, Any]] = []
    total_min = 0
    total_cal = 0
    completed_cal = 0
    completed_count = 0
    total_count = 0

    for dow in range(7):
        day_date = (monday + timedelta(days=dow)).isoformat()
        pref = prefs.get(dow)
        intensity = pref.intensity if pref else "rest"
        focus = pref.preferred_focus if pref else "balanced"
        day_entries = by_day.get(dow, [])
        d_min = sum(e.estimated_minutes for e in day_entries)
        d_cal = sum(e.estimated_calories for e in day_entries)
        d_comp_cal = sum(e.estimated_calories for e in day_entries if e.completed)
        d_comp = sum(1 for e in day_entries if e.completed)

        total_min += d_min
        total_cal += d_cal
        completed_cal += d_comp_cal
        completed_count += d_comp
        total_count += len(day_entries)

        days.append(
            {
                "day_of_week": dow,
                "day_name": DAY_NAMES[dow],
                "date": day_date,
                "intensity": intensity,
                "preferred_focus": focus,
                "total_minutes": d_min,
                "total_calories": d_cal,
                "completed_calories": d_comp_cal,
                "completed_count": d_comp,
                "total_count": len(day_entries),
                "workouts": [_serialize_scheduled(e, pref_map=pref_map) for e in day_entries],
            }
        )

    return {
        "today": date.today().isoformat(),
        "week_start": week_start_str,
        "week_end": week_end_str,
        "total_planned_minutes": total_min,
        "total_planned_calories": total_cal,
        "completed_calories": completed_cal,
        "completed_workouts": completed_count,
        "total_workouts": total_count,
        "days": days,
    }


def _serialize_health_metric(
    row: DailyHealthMetric,
    profile: UserProfile | None = None,
    bmr: int | None = None,
) -> dict[str, Any]:
    est_active: int | None = None
    est_total: int | None = None
    burn_source = "none"
    if profile is not None:
        resolved_bmr = bmr if bmr is not None else calculate_calorie_targets(profile).bmr
        est_active, est_total, burn_source = estimate_daily_burn(
            row,
            weight_kg=profile.weight_kg,
            height_cm=profile.height_cm,
            bmr=resolved_bmr,
        )
    return {
        "metric_date": row.metric_date,
        "steps": row.steps,
        "avg_heart_rate": row.avg_heart_rate,
        "min_heart_rate": row.min_heart_rate,
        "max_heart_rate": row.max_heart_rate,
        "resting_heart_rate": row.resting_heart_rate,
        "watch_calories_burned": row.calories_burned,
        "estimated_active_calories": est_active,
        "estimated_total_calories": est_total,
        "burn_estimate_source": burn_source,
        "source": row.source,
        "synced_at": _utc_iso(row.synced_at),
    }


def _serialize_google_health_status(db: Session, user_id: int) -> dict[str, Any]:
    conn = db.get(GoogleHealthConnection, user_id)
    return {
        "configured": is_google_health_configured(),
        "connected": conn is not None,
        "needs_reauth": needs_reauth(conn),
        "has_device_scope": has_device_scope(conn),
        "watch_device_name": conn.watch_device_name if conn else None,
        "watch_last_synced_at": _utc_iso(conn.watch_last_synced_at) if conn else None,
        "watch_battery_level": conn.watch_battery_level if conn else None,
        "last_synced_at": _utc_iso(conn.last_synced_at) if conn else None,
        "last_sync_error": conn.last_sync_error if conn else None,
    }


def _get_accessible_exercise(db: Session, user_id: int, exercise_id: int) -> Exercise:
    ex = db.scalars(
        select(Exercise).where(
            Exercise.id == int(exercise_id),
            or_(Exercise.user_id.is_(None), Exercise.user_id == user_id),
        )
    ).first()
    if ex is None:
        raise ValueError(f"Exercise {exercise_id} not found")
    return ex


# ---------------------------------------------------------------------------
# Synchronous domain handlers (invoked through _run_db by MCP tools)
# ---------------------------------------------------------------------------


def _get_dashboard_sync(db: Session, user: User, date_str: str = "") -> dict[str, Any]:
    target_date = _parse_iso_date(date_str)
    target_iso = target_date.isoformat()
    profile = _get_or_init_profile(db, user)
    profile_data = _serialize_profile(profile)
    daily_meals = _build_daily_meals(db, user.id, target_iso, profile)

    week_monday = monday_of_week(target_date)
    weekly = _build_weekly_schedule(db, user.id, week_monday)
    today_schedule = weekly["days"][target_date.weekday()]

    start_day = target_date - timedelta(days=6)
    dates = [start_day + timedelta(days=i) for i in range(7)]
    date_isos = [d.isoformat() for d in dates]

    meals_7d = list(
        db.scalars(
            select(MealLog).where(
                MealLog.user_id == user.id,
                MealLog.meal_date.in_(date_isos),
                MealLog.status == "logged",
            )
        ).all()
    )
    meals_by_date: dict[str, int] = {}
    for m in meals_7d:
        meals_by_date[m.meal_date] = meals_by_date.get(m.meal_date, 0) + m.calories

    cheat_dates_7d = set(
        db.scalars(
            select(CheatDay.cheat_date).where(
                CheatDay.user_id == user.id,
                CheatDay.cheat_date.in_(date_isos),
            )
        ).all()
    )

    week_starts = list({monday_of_week(d).isoformat() for d in dates})
    workouts_7d = list(
        db.scalars(
            select(ScheduledWorkout).where(
                ScheduledWorkout.user_id == user.id,
                ScheduledWorkout.week_start.in_(week_starts),
            )
        ).all()
    )
    workout_by_date: dict[str, tuple[int, int, int]] = {}
    for w in workouts_7d:
        w_date = (date.fromisoformat(w.week_start) + timedelta(days=w.day_of_week)).isoformat()
        cal, comp, tot = workout_by_date.get(w_date, (0, 0, 0))
        workout_by_date[w_date] = (
            cal + (w.estimated_calories if w.completed else 0),
            comp + (1 if w.completed else 0),
            tot + 1,
        )

    daily_target = profile_data["targets"]["daily_calorie_target"]
    history_7d = []
    for d_iso in date_isos:
        burned, comp, tot = workout_by_date.get(d_iso, (0, 0, 0))
        is_cheat = d_iso in cheat_dates_7d
        calories_in = daily_target if is_cheat else meals_by_date.get(d_iso, 0)
        history_7d.append(
            {
                "date": d_iso,
                "calories_in": calories_in,
                "calories_burned": burned,
                "calorie_target": daily_target,
                "workouts_completed": comp,
                "workouts_total": tot,
                "is_cheat_day": is_cheat,
            }
        )

    metrics_7d = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(
                DailyHealthMetric.user_id == user.id,
                DailyHealthMetric.metric_date.in_(date_isos),
            )
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    bmr = profile_data["targets"]["bmr"]
    metrics_by_date = {
        m.metric_date: _serialize_health_metric(m, profile=profile, bmr=bmr)
        for m in metrics_7d
    }

    return {
        "date": target_iso,
        "today": date.today().isoformat(),
        "week_start": weekly["week_start"],
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "display_name": user.display_name,
        },
        "profile": profile_data,
        "daily_meals": daily_meals,
        "today_schedule": today_schedule,
        "weekly_summary": {
            "total_planned_minutes": weekly["total_planned_minutes"],
            "total_planned_calories": weekly["total_planned_calories"],
            "completed_calories": weekly["completed_calories"],
            "completed_workouts": weekly["completed_workouts"],
            "total_workouts": weekly["total_workouts"],
        },
        "history_7d": history_7d,
        "google_health": _serialize_google_health_status(db, user.id),
        "today_health": metrics_by_date.get(target_iso),
        "health_metrics_7d": [
            metrics_by_date.get(d_iso, {"metric_date": d_iso, "source": "none"})
            for d_iso in date_isos
        ],
    }


def _get_profile_sync(db: Session, user: User) -> dict[str, Any]:
    return _serialize_profile(_get_or_init_profile(db, user))


def _update_profile_sync(
    db: Session,
    user: User,
    *,
    name: str | None = None,
    sex: str | None = None,
    age: int | None = None,
    height_cm: float | None = None,
    weight_kg: float | None = None,
    weight_lb: float | None = None,
    goal_weight_kg: float | None = None,
    goal_weight_lb: float | None = None,
    activity_level: str | None = None,
    weekly_loss_kg: float | None = None,
    fitness_level: str | None = None,
    available_equipment: list[str] | None = None,
    unit_system: str | None = None,
    custom_calorie_target: int | None = None,
    clear_custom_calorie_target: bool = False,
    step_goal: int | None = None,
) -> dict[str, Any]:
    profile = _get_or_init_profile(db, user)

    if name is not None:
        cleaned = name.strip()
        if not cleaned or len(cleaned) > 80:
            raise ValueError("name must be between 1 and 80 characters")
        profile.name = cleaned
    if sex is not None:
        if sex not in VALID_SEXES:
            raise ValueError(f"sex must be one of: {', '.join(sorted(VALID_SEXES))}")
        profile.sex = sex
    if age is not None:
        age_val = int(age)
        if not (13 <= age_val <= 110):
            raise ValueError("age must be between 13 and 110")
        profile.age = age_val
    if height_cm is not None:
        h = float(height_cm)
        if not (100.0 <= h <= 250.0):
            raise ValueError("height_cm must be between 100 and 250")
        profile.height_cm = h

    resolved_weight_kg = weight_kg
    if resolved_weight_kg is None and weight_lb is not None:
        resolved_weight_kg = _lb_to_kg(weight_lb)
    if resolved_weight_kg is not None:
        w = float(resolved_weight_kg)
        if not (30.0 <= w <= 300.0):
            raise ValueError("weight must be between 30 and 300 kg (66–661 lb)")
        profile.weight_kg = w

    resolved_goal_kg = goal_weight_kg
    if resolved_goal_kg is None and goal_weight_lb is not None:
        resolved_goal_kg = _lb_to_kg(goal_weight_lb)
    if resolved_goal_kg is not None:
        gw = float(resolved_goal_kg)
        if not (30.0 <= gw <= 300.0):
            raise ValueError("goal weight must be between 30 and 300 kg (66–661 lb)")
        profile.goal_weight_kg = gw

    if activity_level is not None:
        if activity_level not in VALID_ACTIVITY_LEVELS:
            raise ValueError(
                f"activity_level must be one of: {', '.join(sorted(VALID_ACTIVITY_LEVELS))}"
            )
        profile.activity_level = activity_level
    if weekly_loss_kg is not None:
        wl = float(weekly_loss_kg)
        if not (0.0 <= wl <= 1.25):
            raise ValueError("weekly_loss_kg must be between 0.0 and 1.25")
        profile.weekly_loss_kg = wl
    if fitness_level is not None:
        if fitness_level not in VALID_FITNESS_LEVELS:
            raise ValueError(
                f"fitness_level must be one of: {', '.join(sorted(VALID_FITNESS_LEVELS))}"
            )
        profile.fitness_level = fitness_level
    if available_equipment is not None:
        cleaned_eq = [str(e).strip() for e in available_equipment if str(e).strip()]
        equipment = list(dict.fromkeys(["bodyweight", *cleaned_eq]))
        profile.available_equipment_json = json.dumps(equipment)
    if unit_system is not None:
        if unit_system not in VALID_UNIT_SYSTEMS:
            raise ValueError("unit_system must be 'imperial' or 'metric'")
        profile.unit_system = unit_system
    if clear_custom_calorie_target:
        profile.custom_calorie_target = None
    elif custom_calorie_target is not None:
        cal = int(custom_calorie_target)
        if not (1000 <= cal <= 6000):
            raise ValueError("custom_calorie_target must be between 1000 and 6000")
        profile.custom_calorie_target = cal
    if step_goal is not None:
        sg = int(step_goal)
        if not (1000 <= sg <= 50000):
            raise ValueError("step_goal must be between 1000 and 50000")
        profile.step_goal = sg

    profile.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(profile)
    return _serialize_profile(profile)


def _list_weight_entries_sync(db: Session, user: User, limit: int = 30) -> dict[str, Any]:
    clamped = max(1, min(int(limit or 30), 365))
    profile = _get_or_init_profile(db, user)
    rows = list(
        db.scalars(
            select(WeightEntry)
            .where(WeightEntry.user_id == user.id)
            .order_by(desc(WeightEntry.recorded_date), desc(WeightEntry.id))
            .limit(clamped)
        ).all()
    )
    rows.reverse()
    entries = [
        {
            "id": r.id,
            "recorded_date": r.recorded_date,
            "weight_kg": r.weight_kg,
            "weight_lb": _kg_to_lb(r.weight_kg),
            "note": r.note,
        }
        for r in rows
    ]
    return {
        "unit_system": profile.unit_system,
        "current_weight_kg": profile.weight_kg,
        "current_weight_lb": _kg_to_lb(profile.weight_kg),
        "goal_weight_kg": profile.goal_weight_kg,
        "goal_weight_lb": _kg_to_lb(profile.goal_weight_kg),
        "entries": entries,
    }


def _log_weight_sync(
    db: Session,
    user: User,
    *,
    weight_kg: float | None = None,
    weight_lb: float | None = None,
    recorded_date: str = "",
    note: str = "",
) -> dict[str, Any]:
    if weight_kg is None and weight_lb is None:
        raise ValueError("Provide either weight_kg or weight_lb")
    resolved_kg = float(weight_kg) if weight_kg is not None else _lb_to_kg(float(weight_lb))
    if not (30.0 <= resolved_kg <= 300.0):
        raise ValueError("Weight must be between 30 and 300 kg (66–661 lb)")

    target_date = _parse_iso_date(recorded_date).isoformat()
    cleaned_note = (note or "").strip()[:240] or None

    entry = db.scalars(
        select(WeightEntry)
        .where(
            WeightEntry.user_id == user.id,
            WeightEntry.recorded_date == target_date,
        )
        .order_by(desc(WeightEntry.id))
        .limit(1)
    ).first()
    if entry is not None:
        entry.weight_kg = resolved_kg
        if note:
            entry.note = cleaned_note
    else:
        entry = WeightEntry(
            user_id=user.id,
            recorded_date=target_date,
            weight_kg=resolved_kg,
            note=cleaned_note,
        )
        db.add(entry)
    db.flush()

    latest = db.scalars(
        select(WeightEntry)
        .where(WeightEntry.user_id == user.id)
        .order_by(desc(WeightEntry.recorded_date), desc(WeightEntry.id))
        .limit(1)
    ).first()
    profile = _get_or_init_profile(db, user)
    if latest is not None:
        profile.weight_kg = latest.weight_kg
        profile.updated_at = datetime.now(UTC)

    db.commit()
    db.refresh(entry)
    return {
        "id": entry.id,
        "recorded_date": entry.recorded_date,
        "weight_kg": entry.weight_kg,
        "weight_lb": _kg_to_lb(entry.weight_kg),
        "note": entry.note,
        "profile_weight_kg": profile.weight_kg,
        "profile_weight_lb": _kg_to_lb(profile.weight_kg),
    }


def _get_daily_meals_sync(db: Session, user: User, date_str: str = "") -> dict[str, Any]:
    target = _parse_iso_date(date_str).isoformat()
    profile = _get_or_init_profile(db, user)
    return _build_daily_meals(db, user.id, target, profile)


def _log_meal_sync(
    db: Session,
    user: User,
    *,
    name: str,
    calories: int,
    meal_type: str = "lunch",
    meal_date: str = "",
    protein_g: float = 0.0,
    carbs_g: float = 0.0,
    fat_g: float = 0.0,
    portion_notes: str = "",
    items: list[dict[str, Any]] | None = None,
    status: str = "logged",
) -> dict[str, Any]:
    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise ValueError("Meal name is required")
    if len(cleaned_name) > 160:
        cleaned_name = cleaned_name[:160]

    cal_val = int(calories)
    if not (0 <= cal_val <= 10000):
        raise ValueError("calories must be between 0 and 10000")

    m_type = (meal_type or "lunch").strip().lower()
    if m_type not in VALID_MEAL_TYPES:
        raise ValueError(f"meal_type must be one of: {', '.join(sorted(VALID_MEAL_TYPES))}")

    m_status = (status or "logged").strip().lower()
    if m_status not in VALID_MEAL_STATUSES:
        raise ValueError("status must be 'logged' or 'pending'")

    target_date = _parse_iso_date(meal_date).isoformat()
    validated_items = [
        FoodItemEstimate.model_validate(item).model_dump() for item in (items or [])
    ]

    meal = MealLog(
        user_id=user.id,
        meal_date=target_date,
        meal_type=m_type,
        name=cleaned_name,
        calories=cal_val,
        protein_g=max(0.0, min(1000.0, float(protein_g))),
        carbs_g=max(0.0, min(1500.0, float(carbs_g))),
        fat_g=max(0.0, min(1000.0, float(fat_g))),
        confidence=None,
        portion_notes=(portion_notes or "").strip() or None,
        items_json=json.dumps(validated_items),
        photo_filename=None,
        source="manual",
        status=m_status,
    )
    db.add(meal)
    db.commit()
    db.refresh(meal)

    profile = _get_or_init_profile(db, user)
    daily = _build_daily_meals(db, user.id, target_date, profile)
    return {
        "meal": _serialize_meal(meal),
        "daily_summary": {
            "date": daily["date"],
            "calorie_target": daily["calorie_target"],
            "total_calories": daily["total_calories"],
            "remaining_calories": daily["remaining_calories"],
            "total_protein_g": daily["total_protein_g"],
            "total_carbs_g": daily["total_carbs_g"],
            "total_fat_g": daily["total_fat_g"],
            "is_cheat_day": daily["is_cheat_day"],
        },
    }


def _estimate_meal_from_text_sync(
    db: Session,
    user: User,
    *,
    description: str,
    meal_type: str = "lunch",
    meal_date: str = "",
    save_meal: bool = False,
    save_as_pending: bool = False,
) -> dict[str, Any]:
    m_type = (meal_type or "lunch").strip().lower()
    if m_type not in VALID_MEAL_TYPES:
        raise ValueError(f"meal_type must be one of: {', '.join(sorted(VALID_MEAL_TYPES))}")
    target_date = _parse_iso_date(meal_date).isoformat()

    estimate = analyze_food_text(description, meal_type=m_type)
    payload: dict[str, Any] = {
        "estimate": estimate.model_dump(),
        "saved_meal": None,
    }

    if save_meal or save_as_pending:
        status = "pending" if save_as_pending else "logged"
        meal = MealLog(
            user_id=user.id,
            meal_date=target_date,
            meal_type=m_type,
            name=(estimate.meal_name or "AI Estimated Meal")[:160],
            calories=max(0, min(10000, estimate.estimated_calories)),
            protein_g=max(0.0, estimate.protein_g),
            carbs_g=max(0.0, estimate.carbs_g),
            fat_g=max(0.0, estimate.fat_g),
            confidence=estimate.confidence,
            portion_notes=estimate.portion_notes,
            items_json=json.dumps([item.model_dump() for item in estimate.items]),
            photo_filename=None,
            source="text",
            status=status,
        )
        db.add(meal)
        db.commit()
        db.refresh(meal)
        payload["saved_meal"] = _serialize_meal(meal)

    return payload


def _update_meal_sync(
    db: Session,
    user: User,
    *,
    meal_id: int,
    name: str | None = None,
    calories: int | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    meal_type: str | None = None,
    meal_date: str | None = None,
    portion_notes: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    meal = db.scalars(
        select(MealLog).where(MealLog.id == int(meal_id), MealLog.user_id == user.id)
    ).first()
    if meal is None:
        raise ValueError(f"Meal {meal_id} not found")

    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Meal name cannot be empty")
        meal.name = cleaned[:160]
    if calories is not None:
        cal = int(calories)
        if not (0 <= cal <= 10000):
            raise ValueError("calories must be between 0 and 10000")
        meal.calories = cal
    if protein_g is not None:
        meal.protein_g = max(0.0, min(1000.0, float(protein_g)))
    if carbs_g is not None:
        meal.carbs_g = max(0.0, min(1500.0, float(carbs_g)))
    if fat_g is not None:
        meal.fat_g = max(0.0, min(1000.0, float(fat_g)))
    if meal_type is not None:
        m_type = meal_type.strip().lower()
        if m_type not in VALID_MEAL_TYPES:
            raise ValueError(f"meal_type must be one of: {', '.join(sorted(VALID_MEAL_TYPES))}")
        meal.meal_type = m_type
    if meal_date is not None:
        meal.meal_date = _parse_iso_date(meal_date).isoformat()
    if portion_notes is not None:
        meal.portion_notes = portion_notes.strip() or None
    if status is not None:
        m_status = status.strip().lower()
        if m_status not in VALID_MEAL_STATUSES:
            raise ValueError("status must be 'logged' or 'pending'")
        meal.status = m_status

    db.commit()
    db.refresh(meal)
    return _serialize_meal(meal)


def _delete_meal_sync(db: Session, user: User, meal_id: int) -> dict[str, Any]:
    meal = db.scalars(
        select(MealLog).where(MealLog.id == int(meal_id), MealLog.user_id == user.id)
    ).first()
    if meal is None:
        raise ValueError(f"Meal {meal_id} not found")

    if meal.photo_filename:
        other_ref = db.scalars(
            select(MealLog.id).where(
                MealLog.id != meal.id, MealLog.photo_filename == meal.photo_filename
            )
        ).first()
        if other_ref is None:
            photo_path = settings.uploads_dir / meal.photo_filename
            if photo_path.is_file():
                photo_path.unlink(missing_ok=True)

    db.delete(meal)
    db.commit()
    return {"deleted": True, "meal_id": int(meal_id)}


def _set_cheat_day_sync(
    db: Session, user: User, *, is_cheat_day: bool, date_str: str = ""
) -> dict[str, Any]:
    target = _parse_iso_date(date_str).isoformat()
    existing = db.get(CheatDay, (user.id, target))
    if is_cheat_day:
        if existing is None:
            db.add(CheatDay(user_id=user.id, cheat_date=target))
            db.commit()
    else:
        if existing is not None:
            db.delete(existing)
            db.commit()
    profile = _get_or_init_profile(db, user)
    return _build_daily_meals(db, user.id, target, profile)


def _get_weekly_schedule_sync(
    db: Session, user: User, week_start: str = ""
) -> dict[str, Any]:
    monday = _resolve_week_monday(week_start)
    return _build_weekly_schedule(db, user.id, monday)


def _get_day_preferences_sync(db: Session, user: User) -> dict[str, Any]:
    _get_or_init_profile(db, user)
    rows = list(
        db.scalars(
            select(DayPreference)
            .where(DayPreference.user_id == user.id)
            .order_by(DayPreference.day_of_week)
        ).all()
    )
    return {
        "days": [
            {
                "day_of_week": r.day_of_week,
                "day_name": DAY_NAMES[r.day_of_week],
                "intensity": r.intensity,
                "preferred_focus": r.preferred_focus,
            }
            for r in rows
        ]
    }


def _update_day_preferences_sync(
    db: Session, user: User, days: list[dict[str, Any]]
) -> dict[str, Any]:
    if not days:
        raise ValueError("days list cannot be empty")
    _get_or_init_profile(db, user)
    for item in days:
        if "day_of_week" not in item or "intensity" not in item:
            raise ValueError("Each day item requires 'day_of_week' (0-6) and 'intensity'")
        dow = int(item["day_of_week"])
        if not (0 <= dow <= 6):
            raise ValueError("day_of_week must be between 0 (Monday) and 6 (Sunday)")
        intensity = str(item["intensity"]).strip().lower()
        if intensity not in VALID_INTENSITIES:
            raise ValueError(
                f"intensity must be one of: {', '.join(sorted(VALID_INTENSITIES))}"
            )
        focus = str(item.get("preferred_focus", "balanced") or "balanced").strip().lower()
        if focus not in VALID_FOCUSES:
            raise ValueError(
                f"preferred_focus must be one of: {', '.join(sorted(VALID_FOCUSES))}"
            )

        pref = db.get(DayPreference, (user.id, dow))
        if pref is None:
            pref = DayPreference(user_id=user.id, day_of_week=dow)
            db.add(pref)
        pref.intensity = intensity
        pref.preferred_focus = focus

    db.commit()
    return _get_day_preferences_sync(db, user)


def _generate_weekly_schedule_sync(
    db: Session, user: User, week_start: str = ""
) -> dict[str, Any]:
    _get_or_init_profile(db, user)
    monday = _resolve_week_monday(week_start)
    generate_weekly_schedule(db, user.id, monday.isoformat())
    return _build_weekly_schedule(db, user.id, monday)


def _add_scheduled_workout_sync(
    db: Session,
    user: User,
    *,
    exercise_id: int,
    day_of_week: int,
    week_start: str = "",
    sets: int | None = None,
    amount: int | None = None,
    unit_label: str = "",
) -> dict[str, Any]:
    dow = int(day_of_week)
    if not (0 <= dow <= 6):
        raise ValueError("day_of_week must be between 0 (Monday) and 6 (Sunday)")

    ex = _get_accessible_exercise(db, user.id, exercise_id)
    profile = _get_or_init_profile(db, user)
    monday = _resolve_week_monday(week_start).isoformat()

    resolved_sets = int(sets) if sets is not None else ex.base_sets
    resolved_amount = int(amount) if amount is not None else ex.base_amount
    if not (1 <= resolved_sets <= 12):
        raise ValueError("sets must be between 1 and 12")
    if not (1 <= resolved_amount <= 300):
        raise ValueError("amount must be between 1 and 300")

    unit = (unit_label or "").strip() or ex.unit_label
    existing_count = len(
        db.scalars(
            select(ScheduledWorkout.id).where(
                ScheduledWorkout.user_id == user.id,
                ScheduledWorkout.week_start == monday,
                ScheduledWorkout.day_of_week == dow,
            )
        ).all()
    )
    est_min, est_cal = estimate_exercise_duration_and_burn(
        ex, resolved_sets, resolved_amount, profile.weight_kg
    )
    entry = ScheduledWorkout(
        user_id=user.id,
        week_start=monday,
        day_of_week=dow,
        exercise_id=ex.id,
        sets=resolved_sets,
        amount=resolved_amount,
        unit_label=unit,
        estimated_minutes=est_min,
        estimated_calories=est_cal,
        sort_order=existing_count,
        completed=False,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    entry.exercise = ex
    pref_map = _user_exercise_pref_map(db, user.id)
    return _serialize_scheduled(entry, pref_map=pref_map)


def _update_scheduled_workout_sync(
    db: Session,
    user: User,
    *,
    entry_id: int,
    completed: bool | None = None,
    sets: int | None = None,
    amount: int | None = None,
) -> dict[str, Any]:
    entry = db.scalars(
        select(ScheduledWorkout)
        .options(joinedload(ScheduledWorkout.exercise))
        .where(
            ScheduledWorkout.id == int(entry_id),
            ScheduledWorkout.user_id == user.id,
        )
    ).first()
    if entry is None:
        raise ValueError(f"Scheduled workout {entry_id} not found")

    profile = _get_or_init_profile(db, user)
    if sets is not None:
        s = int(sets)
        if not (1 <= s <= 12):
            raise ValueError("sets must be between 1 and 12")
        entry.sets = s
    if amount is not None:
        a = int(amount)
        if not (1 <= a <= 300):
            raise ValueError("amount must be between 1 and 300")
        entry.amount = a
    if sets is not None or amount is not None:
        est_min, est_cal = estimate_exercise_duration_and_burn(
            entry.exercise, entry.sets, entry.amount, profile.weight_kg
        )
        entry.estimated_minutes = est_min
        entry.estimated_calories = est_cal
    if completed is not None:
        entry.completed = bool(completed)
        entry.completed_at = datetime.now(UTC) if entry.completed else None

    db.commit()
    db.refresh(entry)
    pref_map = _user_exercise_pref_map(db, user.id)
    return _serialize_scheduled(entry, pref_map=pref_map)


def _remove_scheduled_workout_sync(
    db: Session, user: User, entry_id: int
) -> dict[str, Any]:
    entry = db.scalars(
        select(ScheduledWorkout).where(
            ScheduledWorkout.id == int(entry_id),
            ScheduledWorkout.user_id == user.id,
        )
    ).first()
    if entry is None:
        raise ValueError(f"Scheduled workout {entry_id} not found")
    db.delete(entry)
    db.commit()
    return {"removed": True, "entry_id": int(entry_id)}


def _list_exercises_sync(
    db: Session,
    user: User,
    *,
    query: str = "",
    category: str = "",
    equipment: str = "",
    selected_only: bool = False,
) -> dict[str, Any]:
    profile = _get_or_init_profile(db, user)
    pref_map = _user_exercise_pref_map(db, user.id)

    stmt = (
        select(Exercise)
        .where(or_(Exercise.user_id.is_(None), Exercise.user_id == user.id))
        .order_by(Exercise.category.asc(), Exercise.name.asc())
    )
    if category.strip():
        stmt = stmt.where(Exercise.category == category.strip().lower())
    if equipment.strip():
        stmt = stmt.where(Exercise.equipment == equipment.strip().lower())

    rows = list(db.scalars(stmt).all())
    tokens = [tok.lower() for tok in (query or "").strip().split() if tok]
    results: list[dict[str, Any]] = []
    for ex in rows:
        item = _serialize_exercise(ex, profile.weight_kg, pref=pref_map.get(ex.id))
        if selected_only and not item["is_selected"]:
            continue
        if tokens:
            haystack = " ".join(
                [
                    item["name"],
                    item["category"],
                    item["muscle_group"],
                    item["equipment"],
                    item["instructions"],
                ]
            ).lower()
            if not all(tok in haystack for tok in tokens):
                continue
        results.append(item)

    return {"count": len(results), "exercises": results}


def _create_custom_exercise_sync(
    db: Session,
    user: User,
    *,
    name: str,
    category: str = "strength",
    muscle_group: str = "full_body",
    equipment: str = "bodyweight",
    difficulty: str = "beginner",
    prescription_type: str = "reps",
    base_sets: int = 3,
    base_amount: int = 12,
    unit_label: str = "reps",
    met_value: float = 5.0,
    instructions: str = "",
    video_url: str = "",
    is_selected: bool = True,
) -> dict[str, Any]:
    cleaned_name = (name or "").strip()
    if len(cleaned_name) < 2 or len(cleaned_name) > 120:
        raise ValueError("Exercise name must be between 2 and 120 characters")
    cat = (category or "strength").strip().lower()
    if cat not in VALID_CATEGORIES:
        raise ValueError(f"category must be one of: {', '.join(sorted(VALID_CATEGORIES))}")
    diff = (difficulty or "beginner").strip().lower()
    if diff not in VALID_FITNESS_LEVELS:
        raise ValueError(f"difficulty must be one of: {', '.join(sorted(VALID_FITNESS_LEVELS))}")
    ptype = (prescription_type or "reps").strip().lower()
    if ptype not in VALID_PRESCRIPTION_TYPES:
        raise ValueError(
            f"prescription_type must be one of: {', '.join(sorted(VALID_PRESCRIPTION_TYPES))}"
        )
    sets_val = int(base_sets)
    amount_val = int(base_amount)
    met_val = float(met_value)
    if not (1 <= sets_val <= 10):
        raise ValueError("base_sets must be between 1 and 10")
    if not (1 <= amount_val <= 300):
        raise ValueError("base_amount must be between 1 and 300")
    if not (1.5 <= met_val <= 16.0):
        raise ValueError("met_value must be between 1.5 and 16.0")

    cleaned_video: str | None = None
    if video_url and video_url.strip():
        v = video_url.strip()
        if not (v.startswith("https://") or v.startswith("http://")):
            raise ValueError("video_url must start with http:// or https://")
        cleaned_video = v[:500]

    profile = _get_or_init_profile(db, user)
    base_slug = re.sub(r"[^a-z0-9]+", "-", cleaned_name.lower()).strip("-") or "custom"
    slug = f"u{user.id}-custom-{base_slug}"
    suffix = 1
    while db.scalars(select(Exercise.id).where(Exercise.slug == slug)).first() is not None:
        suffix += 1
        slug = f"u{user.id}-custom-{base_slug}-{suffix}"

    ex = Exercise(
        user_id=user.id,
        slug=slug,
        name=cleaned_name,
        category=cat,
        muscle_group=(muscle_group or "full_body").strip().lower()[:32],
        equipment=(equipment or "bodyweight").strip().lower()[:32],
        difficulty=diff,
        prescription_type=ptype,
        base_sets=sets_val,
        base_amount=amount_val,
        unit_label=(unit_label or ptype).strip()[:16],
        met_value=met_val,
        instructions=(instructions or "").strip()[:500],
        video_url=cleaned_video,
        is_selected=bool(is_selected),
        is_custom=True,
    )
    db.add(ex)
    db.flush()
    pref = UserExercisePreference(
        user_id=user.id,
        exercise_id=ex.id,
        is_selected=bool(is_selected),
        video_url=cleaned_video,
    )
    db.add(pref)
    db.commit()
    db.refresh(ex)
    return _serialize_exercise(ex, profile.weight_kg, pref=pref)


def _toggle_exercise_selection_sync(
    db: Session,
    user: User,
    *,
    exercise_id: int,
    selected: bool | None = None,
) -> dict[str, Any]:
    ex = _get_accessible_exercise(db, user.id, exercise_id)
    pref = db.get(UserExercisePreference, (user.id, ex.id))
    current = pref.is_selected if pref is not None else ex.is_selected
    target_val = (not current) if selected is None else bool(selected)

    if pref is None:
        pref = UserExercisePreference(
            user_id=user.id,
            exercise_id=ex.id,
            is_selected=target_val,
            video_url=ex.video_url,
        )
        db.add(pref)
    else:
        pref.is_selected = target_val

    if ex.user_id == user.id:
        ex.is_selected = target_val

    db.commit()
    db.refresh(pref)
    profile = _get_or_init_profile(db, user)
    return _serialize_exercise(ex, profile.weight_kg, pref=pref)


def _get_health_metrics_sync(db: Session, user: User, days: int = 14) -> dict[str, Any]:
    clamped_days = max(1, min(int(days or 14), 90))
    start_iso = (date.today() - timedelta(days=clamped_days - 1)).isoformat()
    profile = _get_or_init_profile(db, user)
    bmr = calculate_calorie_targets(profile).bmr
    rows = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(
                DailyHealthMetric.user_id == user.id,
                DailyHealthMetric.metric_date >= start_iso,
            )
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    return {
        "days": clamped_days,
        "step_goal": profile.step_goal or 8000,
        "google_health": _serialize_google_health_status(db, user.id),
        "metrics": [_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows],
    }


def _sync_google_health_sync(db: Session, user: User, days: int = 7) -> dict[str, Any]:
    clamped_days = max(1, min(int(days or 7), 14))
    rows = sync_google_health(db, user.id, days=clamped_days)
    profile = _get_or_init_profile(db, user)
    bmr = calculate_calorie_targets(profile).bmr
    return {
        "synced_days": len(rows),
        "google_health": _serialize_google_health_status(db, user.id),
        "metrics": [_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows],
    }


def _log_health_metrics_sync(
    db: Session,
    user: User,
    *,
    metric_date: str = "",
    steps: int | None = None,
    avg_heart_rate: int | None = None,
    min_heart_rate: int | None = None,
    max_heart_rate: int | None = None,
    resting_heart_rate: int | None = None,
    calories_burned: int | None = None,
) -> dict[str, Any]:
    target_date = _parse_iso_date(metric_date).isoformat()
    if all(
        v is None
        for v in (
            steps,
            avg_heart_rate,
            min_heart_rate,
            max_heart_rate,
            resting_heart_rate,
            calories_burned,
        )
    ):
        raise ValueError("Provide at least one metric field to log")

    row = db.get(DailyHealthMetric, (user.id, target_date))
    if row is None:
        row = DailyHealthMetric(
            user_id=user.id,
            metric_date=target_date,
            source="manual",
        )
        db.add(row)

    if steps is not None:
        s = int(steps)
        if not (0 <= s <= 200000):
            raise ValueError("steps must be between 0 and 200000")
        row.steps = s
    if avg_heart_rate is not None:
        hr = int(avg_heart_rate)
        if not (25 <= hr <= 240):
            raise ValueError("avg_heart_rate must be between 25 and 240")
        row.avg_heart_rate = hr
    if min_heart_rate is not None:
        hr = int(min_heart_rate)
        if not (25 <= hr <= 240):
            raise ValueError("min_heart_rate must be between 25 and 240")
        row.min_heart_rate = hr
    if max_heart_rate is not None:
        hr = int(max_heart_rate)
        if not (25 <= hr <= 240):
            raise ValueError("max_heart_rate must be between 25 and 240")
        row.max_heart_rate = hr
    if resting_heart_rate is not None:
        hr = int(resting_heart_rate)
        if not (25 <= hr <= 200):
            raise ValueError("resting_heart_rate must be between 25 and 200")
        row.resting_heart_rate = hr
    if calories_burned is not None:
        cal = int(calories_burned)
        if not (0 <= cal <= 25000):
            raise ValueError("calories_burned must be between 0 and 25000")
        row.calories_burned = cal

    row.source = "manual"
    row.synced_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    profile = _get_or_init_profile(db, user)
    return _serialize_health_metric(row, profile=profile)


# ---------------------------------------------------------------------------
# MCPServer definition & tool registration
# ---------------------------------------------------------------------------


def create_crunch_mcp_server() -> MCPServer:
    """Create and configure the Crunch MCPServer with calorie, weight, workout, and health tools."""
    server = MCPServer(
        name="Crunch",
        title="Crunch Calorie & Fitness Assistant",
        description=(
            "Interact with your personal Crunch calorie diary, macro targets, weight check-ins, "
            "weekly workout schedule, exercise library, and Google Health watch metrics."
        ),
        instructions=CRUNCH_MCP_INSTRUCTIONS,
    )

    @server.tool()
    async def get_dashboard(date: str = "") -> dict[str, Any]:
        """Get a complete Crunch snapshot for a date (YYYY-MM-DD, defaults to today): daily calorie target, logged & remaining calories, macros, today's scheduled workouts, 7-day history, and watch/Google Health metrics."""
        return await _run_db(_get_dashboard_sync, date)

    @server.tool()
    async def get_profile() -> dict[str, Any]:
        """Get the user's physique profile, unit preference (imperial/metric), available equipment, step goal, and calculated calorie & macro targets (BMR, TDEE, deficit, BMI, weeks to goal)."""
        return await _run_db(_get_profile_sync)

    @server.tool()
    async def update_profile(
        name: str | None = None,
        sex: str | None = None,
        age: int | None = None,
        height_cm: float | None = None,
        weight_kg: float | None = None,
        weight_lb: float | None = None,
        goal_weight_kg: float | None = None,
        goal_weight_lb: float | None = None,
        activity_level: str | None = None,
        weekly_loss_kg: float | None = None,
        fitness_level: str | None = None,
        available_equipment: list[str] | None = None,
        unit_system: str | None = None,
        custom_calorie_target: int | None = None,
        clear_custom_calorie_target: bool = False,
        step_goal: int | None = None,
    ) -> dict[str, Any]:
        """Update specific fields of the user's Crunch profile. Only non-null fields are modified. Accepts weight_lb or weight_kg and goal_weight_lb or goal_weight_kg."""
        return await _run_db(
            _update_profile_sync,
            name=name,
            sex=sex,
            age=age,
            height_cm=height_cm,
            weight_kg=weight_kg,
            weight_lb=weight_lb,
            goal_weight_kg=goal_weight_kg,
            goal_weight_lb=goal_weight_lb,
            activity_level=activity_level,
            weekly_loss_kg=weekly_loss_kg,
            fitness_level=fitness_level,
            available_equipment=available_equipment,
            unit_system=unit_system,
            custom_calorie_target=custom_calorie_target,
            clear_custom_calorie_target=clear_custom_calorie_target,
            step_goal=step_goal,
        )

    @server.tool()
    async def list_weight_entries(limit: int = 30) -> dict[str, Any]:
        """List recent weight check-ins in chronological order (including both kg and lb values) along with current and goal weight."""
        return await _run_db(_list_weight_entries_sync, limit)

    @server.tool()
    async def log_weight(
        weight_kg: float | None = None,
        weight_lb: float | None = None,
        recorded_date: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Log or update a body-weight check-in for recorded_date (YYYY-MM-DD, defaults to today). Pass either weight_lb or weight_kg; automatically updates profile weight when it is the latest date."""
        return await _run_db(
            _log_weight_sync,
            weight_kg=weight_kg,
            weight_lb=weight_lb,
            recorded_date=recorded_date,
            note=note,
        )

    @server.tool()
    async def get_daily_meals(date: str = "") -> dict[str, Any]:
        """Get all logged meals and pending AI drafts for a calendar date (YYYY-MM-DD, defaults to today), plus calorie target, remaining calories, macro totals, and cheat-day status."""
        return await _run_db(_get_daily_meals_sync, date)

    @server.tool()
    async def log_meal(
        name: str,
        calories: int,
        meal_type: str = "lunch",
        meal_date: str = "",
        protein_g: float = 0.0,
        carbs_g: float = 0.0,
        fat_g: float = 0.0,
        portion_notes: str = "",
        items: list[dict[str, Any]] | None = None,
        status: str = "logged",
    ) -> dict[str, Any]:
        """Log a meal in Crunch for meal_date (YYYY-MM-DD, defaults to today). meal_type is breakfast, lunch, dinner, or snack. Returns the created meal and updated daily calorie summary."""
        return await _run_db(
            _log_meal_sync,
            name=name,
            calories=calories,
            meal_type=meal_type,
            meal_date=meal_date,
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            portion_notes=portion_notes,
            items=items,
            status=status,
        )

    @server.tool()
    async def estimate_meal_from_text(
        description: str,
        meal_type: str = "lunch",
        meal_date: str = "",
        save_meal: bool = False,
        save_as_pending: bool = False,
    ) -> dict[str, Any]:
        """Use Crunch's built-in AI nutrition estimator to break down a text food description into calories, macros, and itemized portions. Optionally save it directly (save_meal=True) or as a pending review draft (save_as_pending=True)."""
        return await _run_db(
            _estimate_meal_from_text_sync,
            description=description,
            meal_type=meal_type,
            meal_date=meal_date,
            save_meal=save_meal,
            save_as_pending=save_as_pending,
        )

    @server.tool()
    async def update_meal(
        meal_id: int,
        name: str | None = None,
        calories: int | None = None,
        protein_g: float | None = None,
        carbs_g: float | None = None,
        fat_g: float | None = None,
        meal_type: str | None = None,
        meal_date: str | None = None,
        portion_notes: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Update specific fields of an existing Crunch meal entry by meal_id, or approve a pending meal by setting status='logged'."""
        return await _run_db(
            _update_meal_sync,
            meal_id=meal_id,
            name=name,
            calories=calories,
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            meal_type=meal_type,
            meal_date=meal_date,
            portion_notes=portion_notes,
            status=status,
        )

    @server.tool()
    async def delete_meal(meal_id: int) -> dict[str, Any]:
        """Delete a meal log entry from Crunch by meal_id."""
        return await _run_db(_delete_meal_sync, meal_id)

    @server.tool()
    async def set_cheat_day(is_cheat_day: bool, date: str = "") -> dict[str, Any]:
        """Mark or unmark a calendar date (YYYY-MM-DD, defaults to today) as a cheat day."""
        return await _run_db(_set_cheat_day_sync, is_cheat_day=is_cheat_day, date_str=date)

    @server.tool()
    async def get_weekly_schedule(week_start: str = "") -> dict[str, Any]:
        """Get the Monday–Sunday weekly workout schedule (defaults to current week, or pass any YYYY-MM-DD date within the target week) with prescriptions, estimated burn, and completion status."""
        return await _run_db(_get_weekly_schedule_sync, week_start)

    @server.tool()
    async def get_day_preferences() -> dict[str, Any]:
        """Get the user's Monday–Sunday (0=Monday..6=Sunday) workout intensity and focus preferences."""
        return await _run_db(_get_day_preferences_sync)

    @server.tool()
    async def update_day_preferences(days: list[dict[str, Any]]) -> dict[str, Any]:
        """Update workout intensity ('rest', 'light', 'moderate', 'heavy') and preferred_focus ('balanced', 'cardio', 'strength', 'hiit', 'core', 'mobility') for one or more days (day_of_week 0=Monday..6=Sunday)."""
        return await _run_db(_update_day_preferences_sync, days)

    @server.tool()
    async def generate_weekly_schedule(week_start: str = "") -> dict[str, Any]:
        """Generate (or regenerate) a Monday–Sunday weekly workout schedule for the week containing week_start (defaults to current week) using the user's profile, selected exercises, and day preferences."""
        return await _run_db(_generate_weekly_schedule_sync, week_start)

    @server.tool()
    async def add_scheduled_workout(
        exercise_id: int,
        day_of_week: int,
        week_start: str = "",
        sets: int | None = None,
        amount: int | None = None,
        unit_label: str = "",
    ) -> dict[str, Any]:
        """Add an exercise to a specific day (day_of_week 0=Monday..6=Sunday) in the weekly schedule (defaults to current week). Omit sets/amount to use the exercise's default prescription."""
        return await _run_db(
            _add_scheduled_workout_sync,
            exercise_id=exercise_id,
            day_of_week=day_of_week,
            week_start=week_start,
            sets=sets,
            amount=amount,
            unit_label=unit_label,
        )

    @server.tool()
    async def update_scheduled_workout(
        entry_id: int,
        completed: bool | None = None,
        sets: int | None = None,
        amount: int | None = None,
    ) -> dict[str, Any]:
        """Check off or uncheck a scheduled workout entry and/or adjust its sets or reps/seconds/minutes."""
        return await _run_db(
            _update_scheduled_workout_sync,
            entry_id=entry_id,
            completed=completed,
            sets=sets,
            amount=amount,
        )

    @server.tool()
    async def remove_scheduled_workout(entry_id: int) -> dict[str, Any]:
        """Remove a single scheduled workout entry by entry_id."""
        return await _run_db(_remove_scheduled_workout_sync, entry_id)

    @server.tool()
    async def list_exercises(
        query: str = "",
        category: str = "",
        equipment: str = "",
        selected_only: bool = False,
    ) -> dict[str, Any]:
        """Search and filter Crunch's built-in and custom exercise catalog by keyword, category ('cardio', 'strength', 'core', 'hiit', 'mobility'), equipment, or selection state."""
        return await _run_db(
            _list_exercises_sync,
            query=query,
            category=category,
            equipment=equipment,
            selected_only=selected_only,
        )

    @server.tool()
    async def create_custom_exercise(
        name: str,
        category: str = "strength",
        muscle_group: str = "full_body",
        equipment: str = "bodyweight",
        difficulty: str = "beginner",
        prescription_type: str = "reps",
        base_sets: int = 3,
        base_amount: int = 12,
        unit_label: str = "reps",
        met_value: float = 5.0,
        instructions: str = "",
        video_url: str = "",
        is_selected: bool = True,
    ) -> dict[str, Any]:
        """Create a custom exercise in the user's Crunch exercise library."""
        return await _run_db(
            _create_custom_exercise_sync,
            name=name,
            category=category,
            muscle_group=muscle_group,
            equipment=equipment,
            difficulty=difficulty,
            prescription_type=prescription_type,
            base_sets=base_sets,
            base_amount=base_amount,
            unit_label=unit_label,
            met_value=met_value,
            instructions=instructions,
            video_url=video_url,
            is_selected=is_selected,
        )

    @server.tool()
    async def toggle_exercise_selection(
        exercise_id: int, selected: bool | None = None
    ) -> dict[str, Any]:
        """Enable or disable an exercise in the user's weekly schedule generator pool (toggles current state if selected is omitted)."""
        return await _run_db(
            _toggle_exercise_selection_sync,
            exercise_id=exercise_id,
            selected=selected,
        )

    @server.tool()
    async def get_health_metrics(days: int = 14) -> dict[str, Any]:
        """Get daily watch/manual health metrics (steps, avg/min/max/resting heart rate, calories burned) for the past days (1–90) along with Google Health connection status."""
        return await _run_db(_get_health_metrics_sync, days)

    @server.tool()
    async def sync_google_health(days: int = 7) -> dict[str, Any]:
        """Trigger an on-demand sync from Google Health (Pixel Watch / Fitbit) for the past days (1–14) if connected."""
        return await _run_db(_sync_google_health_sync, days)

    @server.tool()
    async def log_health_metrics(
        metric_date: str = "",
        steps: int | None = None,
        avg_heart_rate: int | None = None,
        min_heart_rate: int | None = None,
        max_heart_rate: int | None = None,
        resting_heart_rate: int | None = None,
        calories_burned: int | None = None,
    ) -> dict[str, Any]:
        """Manually log or update daily steps, heart rate, or calories burned for metric_date (YYYY-MM-DD, defaults to today)."""
        return await _run_db(
            _log_health_metrics_sync,
            metric_date=metric_date,
            steps=steps,
            avg_heart_rate=avg_heart_rate,
            min_heart_rate=min_heart_rate,
            max_heart_rate=max_heart_rate,
            resting_heart_rate=resting_heart_rate,
            calories_burned=calories_burned,
        )

    return server


def build_mcp_http_app(
    *,
    allowed_hosts: list[str] | None = None,
    cf_verifier: CloudflareAccessVerifier | None = None,
    cf_team_domain: str | None = None,
    cf_audience: str | None = None,
) -> tuple[Any, Any]:
    """Build the stateless StreamableHTTP ASGI app wrapped with Cloudflare Access JWT verification.

    Returns ``(wrapped_mcp_asgi_app, raw_starlette_mcp_app)`` so the host FastAPI lifespan
    can enter ``raw_starlette_mcp_app.router.lifespan_context(raw_starlette_mcp_app)``.
    """
    mcp_server = create_crunch_mcp_server()
    raw_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=build_transport_security_settings(allowed_hosts),
    )
    wrapped = CloudflareAccessMCPMiddleware(
        raw_app,
        verifier=cf_verifier,
        team_domain=cf_team_domain,
        audience=cf_audience,
    )
    return wrapped, raw_app
