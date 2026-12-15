from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote_plus

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, select, text
from sqlalchemy.orm import Session, joinedload

from .config import settings
from .database import Base, SessionLocal, engine, get_db
from .models import (
    DailyHealthMetric,
    DayPreference,
    Exercise,
    GoogleHealthConnection,
    MealLog,
    ScheduledWorkout,
    UserProfile,
    WeightEntry,
)
from .schemas import (
    AnalyzePhotoResponse,
    DailyHealthMetricResponse,
    DailyHealthMetricUpsert,
    DailyMealsResponse,
    DashboardResponse,
    DayPreferenceItem,
    DayPreferencesUpdate,
    DayScheduleResponse,
    ExerciseCreate,
    ExerciseResponse,
    ExerciseToggleBatch,
    ExerciseUpdate,
    FoodItemEstimate,
    GenerateScheduleRequest,
    GoogleHealthAuthUrlResponse,
    GoogleHealthStatusResponse,
    GoogleHealthSyncResponse,
    HistoryDay,
    MealCreate,
    MealResponse,
    MealUpdate,
    ProfileResponse,
    ProfileUpdate,
    ScheduledWorkoutCreate,
    ScheduledWorkoutResponse,
    ScheduledWorkoutUpdate,
    WeeklyScheduleResponse,
    WeightEntryCreate,
    WeightEntryResponse,
)
from .services.exercise_catalog import seed_initial_data
from .services.food_vision import analyze_food_photo, cleanup_expired_meal_photos
from .services.google_health import (
    GOOGLE_HEALTH_SCOPES,
    build_auth_url,
    consume_oauth_state,
    estimate_daily_burn,
    exchange_code_for_tokens,
    is_google_health_configured,
    save_connection_tokens,
    sync_google_health,
)
from .services.nutrition import calculate_calorie_targets
from .services.scheduler import (
    DAY_NAMES,
    estimate_exercise_duration_and_burn,
    format_prescription,
    generate_weekly_schedule,
    monday_of_week,
)


def _today_str() -> str:
    return date.today().isoformat()


def _parse_iso_date(value: str | None, fallback: date | None = None) -> date:
    if not value:
        return fallback or date.today()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid ISO date: {value}") from exc


def _serialize_profile(profile: UserProfile) -> ProfileResponse:
    try:
        equipment = json.loads(profile.available_equipment_json or '["bodyweight"]')
    except json.JSONDecodeError:
        equipment = ["bodyweight"]
    targets = calculate_calorie_targets(profile)
    return ProfileResponse(
        name=profile.name,
        sex=profile.sex,  # type: ignore[arg-type]
        age=profile.age,
        height_cm=profile.height_cm,
        weight_kg=profile.weight_kg,
        goal_weight_kg=profile.goal_weight_kg,
        activity_level=profile.activity_level,  # type: ignore[arg-type]
        weekly_loss_kg=profile.weekly_loss_kg,
        fitness_level=profile.fitness_level,  # type: ignore[arg-type]
        available_equipment=equipment,
        unit_system=profile.unit_system,  # type: ignore[arg-type]
        custom_calorie_target=profile.custom_calorie_target,
        step_goal=profile.step_goal or 8000,
        targets=targets,
    )


def _serialize_meal(meal: MealLog) -> MealResponse:
    try:
        raw_items = json.loads(meal.items_json or "[]")
        items = [FoodItemEstimate.model_validate(item) for item in raw_items]
    except Exception:
        items = []
    return MealResponse(
        id=meal.id,
        meal_date=meal.meal_date,
        meal_type=meal.meal_type,  # type: ignore[arg-type]
        name=meal.name,
        calories=meal.calories,
        protein_g=round(meal.protein_g, 1),
        carbs_g=round(meal.carbs_g, 1),
        fat_g=round(meal.fat_g, 1),
        confidence=meal.confidence,
        portion_notes=meal.portion_notes,
        items=items,
        photo_url=f"/uploads/{meal.photo_filename}" if meal.photo_filename else None,
        source=meal.source,
    )


def _normalize_video_url(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise HTTPException(
            status_code=400, detail="Video URL must start with http:// or https://."
        )
    return cleaned


def _youtube_url_for_exercise(ex: Exercise) -> str:
    if ex.video_url and (
        ex.video_url.startswith("https://") or ex.video_url.startswith("http://")
    ):
        return ex.video_url
    query = quote_plus(f"how to do {ex.name} proper form")
    return f"https://www.youtube.com/results?search_query={query}"


def _serialize_exercise(ex: Exercise, weight_kg: float) -> ExerciseResponse:
    _, est_cal = estimate_exercise_duration_and_burn(
        ex, ex.base_sets, ex.base_amount, weight_kg
    )
    return ExerciseResponse(
        id=ex.id,
        slug=ex.slug,
        name=ex.name,
        category=ex.category,
        muscle_group=ex.muscle_group,
        equipment=ex.equipment,
        difficulty=ex.difficulty,
        prescription_type=ex.prescription_type,
        base_sets=ex.base_sets,
        base_amount=ex.base_amount,
        unit_label=ex.unit_label,
        met_value=ex.met_value,
        instructions=ex.instructions,
        video_url=ex.video_url,
        youtube_url=_youtube_url_for_exercise(ex),
        is_selected=ex.is_selected,
        is_custom=ex.is_custom,
        estimated_calories_per_session=est_cal,
    )


def _serialize_scheduled(entry: ScheduledWorkout) -> ScheduledWorkoutResponse:
    ex = entry.exercise
    return ScheduledWorkoutResponse(
        id=entry.id,
        week_start=entry.week_start,
        day_of_week=entry.day_of_week,
        exercise_id=entry.exercise_id,
        exercise_name=ex.name,
        category=ex.category,
        muscle_group=ex.muscle_group,
        equipment=ex.equipment,
        instructions=ex.instructions,
        video_url=ex.video_url,
        youtube_url=_youtube_url_for_exercise(ex),
        sets=entry.sets,
        amount=entry.amount,
        unit_label=entry.unit_label,
        prescription_text=format_prescription(entry.sets, entry.amount, entry.unit_label),
        estimated_minutes=entry.estimated_minutes,
        estimated_calories=entry.estimated_calories,
        sort_order=entry.sort_order,
        completed=entry.completed,
    )


def _get_or_init_profile(db: Session) -> UserProfile:
    profile = db.get(UserProfile, 1)
    if profile is None:
        seed_initial_data(db)
        profile = db.get(UserProfile, 1)
    assert profile is not None
    return profile


def _build_daily_meals(db: Session, target_date: str, profile: UserProfile) -> DailyMealsResponse:
    targets = calculate_calorie_targets(profile)
    meals = list(
        db.scalars(
            select(MealLog)
            .where(MealLog.meal_date == target_date)
            .order_by(MealLog.created_at.asc(), MealLog.id.asc())
        ).all()
    )
    total_cal = sum(m.calories for m in meals)
    total_pro = round(sum(m.protein_g for m in meals), 1)
    total_carb = round(sum(m.carbs_g for m in meals), 1)
    total_fat = round(sum(m.fat_g for m in meals), 1)
    return DailyMealsResponse(
        date=target_date,
        calorie_target=targets.daily_calorie_target,
        total_calories=total_cal,
        remaining_calories=targets.daily_calorie_target - total_cal,
        total_protein_g=total_pro,
        total_carbs_g=total_carb,
        total_fat_g=total_fat,
        meals=[_serialize_meal(m) for m in meals],
    )


def _build_weekly_schedule(db: Session, week_start_date: date) -> WeeklyScheduleResponse:
    monday = monday_of_week(week_start_date)
    week_start_str = monday.isoformat()

    prefs = {
        p.day_of_week: p
        for p in db.scalars(select(DayPreference).order_by(DayPreference.day_of_week)).all()
    }
    entries = list(
        db.scalars(
            select(ScheduledWorkout)
            .options(joinedload(ScheduledWorkout.exercise))
            .where(ScheduledWorkout.week_start == week_start_str)
            .order_by(ScheduledWorkout.day_of_week.asc(), ScheduledWorkout.sort_order.asc(), ScheduledWorkout.id.asc())
        ).all()
    )

    by_day: dict[int, list[ScheduledWorkout]] = {i: [] for i in range(7)}
    for entry in entries:
        by_day.setdefault(entry.day_of_week, []).append(entry)

    days: list[DayScheduleResponse] = []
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
            DayScheduleResponse(
                day_of_week=dow,
                day_name=DAY_NAMES[dow],
                date=day_date,
                intensity=intensity,  # type: ignore[arg-type]
                preferred_focus=focus,  # type: ignore[arg-type]
                total_minutes=d_min,
                total_calories=d_cal,
                completed_calories=d_comp_cal,
                completed_count=d_comp,
                total_count=len(day_entries),
                workouts=[_serialize_scheduled(e) for e in day_entries],
            )
        )

    return WeeklyScheduleResponse(
        week_start=week_start_str,
        total_planned_minutes=total_min,
        total_planned_calories=total_cal,
        completed_calories=completed_cal,
        completed_workouts=completed_count,
        total_workouts=total_count,
        days=days,
    )


def _ensure_schema_migrations() -> None:
    """Apply lightweight additive column migrations for existing SQLite databases."""
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.begin() as conn:
        ex_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(exercises)")).fetchall()}
        if "video_url" not in ex_cols:
            conn.execute(text("ALTER TABLE exercises ADD COLUMN video_url VARCHAR(500)"))

        prof_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(user_profile)")).fetchall()
        }
        if "step_goal" not in prof_cols:
            conn.execute(text("ALTER TABLE user_profile ADD COLUMN step_goal INTEGER DEFAULT 8000"))

        hm_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(daily_health_metrics)")).fetchall()
        }
        if hm_cols and "calories_burned" not in hm_cols:
            conn.execute(text("ALTER TABLE daily_health_metrics ADD COLUMN calories_burned INTEGER"))


def _resolve_google_redirect_uri(request: Request) -> str:
    if settings.google_health_redirect_uri:
        return settings.google_health_redirect_uri
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}/api/google-health/callback"


def _serialize_health_metric(
    row: DailyHealthMetric,
    profile: UserProfile | None = None,
    bmr: int | None = None,
) -> DailyHealthMetricResponse:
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
    return DailyHealthMetricResponse(
        metric_date=row.metric_date,
        steps=row.steps,
        avg_heart_rate=row.avg_heart_rate,
        min_heart_rate=row.min_heart_rate,
        max_heart_rate=row.max_heart_rate,
        resting_heart_rate=row.resting_heart_rate,
        watch_calories_burned=row.calories_burned,
        estimated_active_calories=est_active,
        estimated_total_calories=est_total,
        burn_estimate_source=burn_source,
        source=row.source,
        synced_at=row.synced_at.isoformat() if row.synced_at else None,
    )


def _build_google_health_status(db: Session, request: Request) -> GoogleHealthStatusResponse:
    conn = db.get(GoogleHealthConnection, 1)
    scopes = [s for s in (conn.scopes.split() if conn and conn.scopes else GOOGLE_HEALTH_SCOPES)]
    return GoogleHealthStatusResponse(
        configured=is_google_health_configured(),
        connected=conn is not None,
        redirect_uri=_resolve_google_redirect_uri(request),
        scopes=scopes,
        last_synced_at=conn.last_synced_at.isoformat() if conn and conn.last_synced_at else None,
        last_sync_error=conn.last_sync_error if conn else None,
    )


logger = logging.getLogger("crunch")


async def _photo_cleanup_loop() -> None:
    """Periodically prune expired food photos every 6 hours."""
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            with SessionLocal() as db:
                removed = cleanup_expired_meal_photos(db)
                if removed:
                    logger.info("Cleaned up %d expired meal photo(s).", removed)
        except Exception:
            logger.exception("Error during scheduled meal photo cleanup.")


def _run_scheduled_google_health_sync(interval_min: int) -> int | None:
    if not is_google_health_configured():
        return None
    with SessionLocal() as db:
        conn = db.get(GoogleHealthConnection, 1)
        if conn is None:
            return None
        last = conn.last_synced_at
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        stale = (
            last is None
            or (datetime.now(UTC) - last) >= timedelta(minutes=max(1, interval_min - 1))
        )
        if not stale:
            return None
        rows = sync_google_health(db, days=2)
        return len(rows)


async def _google_health_sync_loop() -> None:
    """Automatically sync connected Google Health watch data on a fixed interval (default: hourly)."""
    interval_min = settings.google_health_sync_interval_minutes
    if interval_min <= 0:
        return

    # Brief startup delay, then sync immediately if connected and stale
    await asyncio.sleep(5)
    while True:
        try:
            synced = await asyncio.to_thread(_run_scheduled_google_health_sync, interval_min)
            if synced is not None:
                logger.info("Auto-synced Google Health watch data (%d day(s)).", synced)
        except Exception:
            logger.exception("Error during scheduled Google Health sync.")

        await asyncio.sleep(interval_min * 60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _ensure_schema_migrations()
    with SessionLocal() as db:
        seed_initial_data(db)
        # Auto-generate an initial schedule for the current week if empty
        current_week = monday_of_week(date.today()).isoformat()
        existing = db.scalars(
            select(ScheduledWorkout.id).where(ScheduledWorkout.week_start == current_week).limit(1)
        ).first()
        if existing is None:
            generate_weekly_schedule(db, current_week)
        removed = cleanup_expired_meal_photos(db)
        if removed:
            logger.info("Startup cleanup removed %d expired meal photo(s).", removed)

    cleanup_task = asyncio.create_task(_photo_cleanup_loop())
    health_sync_task = asyncio.create_task(_google_health_sync_loop())
    try:
        yield
    finally:
        for task in (cleanup_task, health_sync_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="Crunch — Calorie & Exercise PWA",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "gemini_configured": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
        "google_health_configured": is_google_health_configured(),
    }


# ---------------- Dashboard ----------------
@app.get("/api/dashboard", response_model=DashboardResponse)
def get_dashboard(
    request: Request,
    date_str: str | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    target_date = _parse_iso_date(date_str)
    target_iso = target_date.isoformat()
    profile = _get_or_init_profile(db)
    profile_resp = _serialize_profile(profile)
    daily_meals = _build_daily_meals(db, target_iso, profile)

    week_monday = monday_of_week(target_date)
    weekly = _build_weekly_schedule(db, week_monday)
    today_schedule = weekly.days[target_date.weekday()]

    # Build 7-day history ending on target_date
    history: list[HistoryDay] = []
    start_day = target_date - timedelta(days=6)
    dates = [(start_day + timedelta(days=i)) for i in range(7)]
    date_isos = [d.isoformat() for d in dates]

    meals_7d = list(
        db.scalars(select(MealLog).where(MealLog.meal_date.in_(date_isos))).all()
    )
    meals_by_date: dict[str, int] = {}
    for m in meals_7d:
        meals_by_date[m.meal_date] = meals_by_date.get(m.meal_date, 0) + m.calories

    # Collect workouts across relevant weeks
    week_starts = list({monday_of_week(d).isoformat() for d in dates})
    workouts_7d = list(
        db.scalars(
            select(ScheduledWorkout).where(ScheduledWorkout.week_start.in_(week_starts))
        ).all()
    )
    workout_by_date: dict[str, tuple[int, int, int]] = {}  # cal_burned, completed, total
    for w in workouts_7d:
        w_date = (date.fromisoformat(w.week_start) + timedelta(days=w.day_of_week)).isoformat()
        cal, comp, tot = workout_by_date.get(w_date, (0, 0, 0))
        workout_by_date[w_date] = (
            cal + (w.estimated_calories if w.completed else 0),
            comp + (1 if w.completed else 0),
            tot + 1,
        )

    for d_iso in date_isos:
        burned, comp, tot = workout_by_date.get(d_iso, (0, 0, 0))
        history.append(
            HistoryDay(
                date=d_iso,
                calories_in=meals_by_date.get(d_iso, 0),
                calories_burned=burned,
                calorie_target=profile_resp.targets.daily_calorie_target,
                workouts_completed=comp,
                workouts_total=tot,
            )
        )

    metrics_7d = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(DailyHealthMetric.metric_date.in_(date_isos))
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    metrics_by_date = {
        m.metric_date: _serialize_health_metric(m, profile=profile, bmr=profile_resp.targets.bmr)
        for m in metrics_7d
    }
    today_health = metrics_by_date.get(target_iso)
    google_health_status = _build_google_health_status(db, request)

    return DashboardResponse(
        today=target_iso,
        week_start=weekly.week_start,
        profile=profile_resp,
        daily_meals=daily_meals,
        today_schedule=today_schedule,
        weekly_summary={
            "total_planned_minutes": weekly.total_planned_minutes,
            "total_planned_calories": weekly.total_planned_calories,
            "completed_calories": weekly.completed_calories,
            "completed_workouts": weekly.completed_workouts,
            "total_workouts": weekly.total_workouts,
        },
        history_7d=history,
        gemini_configured=bool(settings.gemini_api_key),
        google_health=google_health_status,
        today_health=today_health,
        health_metrics_7d=[
            metrics_by_date.get(
                d_iso,
                DailyHealthMetricResponse(metric_date=d_iso, source="none"),
            )
            for d_iso in date_isos
        ],
    )


# ---------------- Profile & Weight ----------------
@app.get("/api/profile", response_model=ProfileResponse)
def get_profile(db: Session = Depends(get_db)) -> ProfileResponse:
    return _serialize_profile(_get_or_init_profile(db))


@app.put("/api/profile", response_model=ProfileResponse)
def update_profile(payload: ProfileUpdate, db: Session = Depends(get_db)) -> ProfileResponse:
    profile = _get_or_init_profile(db)
    profile.name = payload.name
    profile.sex = payload.sex
    profile.age = payload.age
    profile.height_cm = payload.height_cm
    profile.weight_kg = payload.weight_kg
    profile.goal_weight_kg = payload.goal_weight_kg
    profile.activity_level = payload.activity_level
    profile.weekly_loss_kg = payload.weekly_loss_kg
    profile.fitness_level = payload.fitness_level
    equipment = list(dict.fromkeys(["bodyweight", *payload.available_equipment]))
    profile.available_equipment_json = json.dumps(equipment)
    profile.unit_system = payload.unit_system
    profile.custom_calorie_target = payload.custom_calorie_target
    profile.step_goal = payload.step_goal
    profile.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(profile)
    return _serialize_profile(profile)


@app.get("/api/weight", response_model=list[WeightEntryResponse])
def list_weight_entries(
    limit: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> list[WeightEntryResponse]:
    rows = list(
        db.scalars(
            select(WeightEntry)
            .order_by(desc(WeightEntry.recorded_date), desc(WeightEntry.id))
            .limit(limit)
        ).all()
    )
    rows.reverse()
    return [
        WeightEntryResponse(
            id=r.id,
            recorded_date=r.recorded_date,
            weight_kg=r.weight_kg,
            note=r.note,
        )
        for r in rows
    ]


@app.post("/api/weight", response_model=WeightEntryResponse)
def add_weight_entry(payload: WeightEntryCreate, db: Session = Depends(get_db)) -> WeightEntryResponse:
    # Upsert by recorded_date so re-logging today updates cleanly instead of duplicating points
    entry = db.scalars(
        select(WeightEntry)
        .where(WeightEntry.recorded_date == payload.recorded_date)
        .order_by(desc(WeightEntry.id))
        .limit(1)
    ).first()
    if entry is not None:
        entry.weight_kg = payload.weight_kg
        entry.note = payload.note
    else:
        entry = WeightEntry(
            recorded_date=payload.recorded_date,
            weight_kg=payload.weight_kg,
            note=payload.note,
        )
        db.add(entry)
    db.flush()

    # Keep profile current weight synced with the most recent weigh-in by date
    latest = db.scalars(
        select(WeightEntry)
        .order_by(desc(WeightEntry.recorded_date), desc(WeightEntry.id))
        .limit(1)
    ).first()
    profile = _get_or_init_profile(db)
    if latest is not None:
        profile.weight_kg = latest.weight_kg
        profile.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(entry)
    return WeightEntryResponse(
        id=entry.id,
        recorded_date=entry.recorded_date,
        weight_kg=entry.weight_kg,
        note=entry.note,
    )


@app.delete("/api/weight/{entry_id}")
def delete_weight_entry(entry_id: int, db: Session = Depends(get_db)) -> dict:
    entry = db.get(WeightEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Weight entry not found.")
    db.delete(entry)
    db.commit()
    return {"deleted": entry_id}


# ---------------- Meals & Food Photo AI ----------------
@app.post("/api/meals/analyze-photo", response_model=AnalyzePhotoResponse)
async def analyze_meal_photo_endpoint(
    photo: UploadFile = File(...),
    meal_type: str = Form(default="lunch"),
    note: str | None = Form(default=None),
) -> AnalyzePhotoResponse:
    raw = await photo.read()
    return analyze_food_photo(raw, meal_type=meal_type, user_note=note)


@app.get("/api/meals", response_model=DailyMealsResponse)
def get_daily_meals(
    date_str: str | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
) -> DailyMealsResponse:
    target = _parse_iso_date(date_str).isoformat()
    profile = _get_or_init_profile(db)
    return _build_daily_meals(db, target, profile)


@app.post("/api/meals", response_model=MealResponse)
def create_meal(payload: MealCreate, db: Session = Depends(get_db)) -> MealResponse:
    meal = MealLog(
        meal_date=payload.meal_date,
        meal_type=payload.meal_type,
        name=payload.name,
        calories=payload.calories,
        protein_g=payload.protein_g,
        carbs_g=payload.carbs_g,
        fat_g=payload.fat_g,
        confidence=payload.confidence,
        portion_notes=payload.portion_notes,
        items_json=json.dumps([item.model_dump() for item in payload.items]),
        photo_filename=payload.photo_filename,
        source=payload.source,
    )
    db.add(meal)
    db.commit()
    db.refresh(meal)
    return _serialize_meal(meal)


@app.patch("/api/meals/{meal_id}", response_model=MealResponse)
def update_meal(meal_id: int, payload: MealUpdate, db: Session = Depends(get_db)) -> MealResponse:
    meal = db.get(MealLog, meal_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="Meal not found.")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(meal, field, value)
    db.commit()
    db.refresh(meal)
    return _serialize_meal(meal)


@app.delete("/api/meals/{meal_id}")
def delete_meal(meal_id: int, db: Session = Depends(get_db)) -> dict:
    meal = db.get(MealLog, meal_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="Meal not found.")
    if meal.photo_filename:
        photo_path = settings.uploads_dir / meal.photo_filename
        if photo_path.is_file():
            photo_path.unlink(missing_ok=True)
    db.delete(meal)
    db.commit()
    return {"deleted": meal_id}


# ---------------- Exercises ----------------
@app.get("/api/exercises", response_model=list[ExerciseResponse])
def list_exercises(
    equipment: str | None = None,
    category: str | None = None,
    selected_only: bool = False,
    db: Session = Depends(get_db),
) -> list[ExerciseResponse]:
    profile = _get_or_init_profile(db)
    stmt = select(Exercise).order_by(Exercise.category.asc(), Exercise.name.asc())
    if equipment:
        stmt = stmt.where(Exercise.equipment == equipment)
    if category:
        stmt = stmt.where(Exercise.category == category)
    if selected_only:
        stmt = stmt.where(Exercise.is_selected.is_(True))
    rows = list(db.scalars(stmt).all())
    return [_serialize_exercise(ex, profile.weight_kg) for ex in rows]


@app.post("/api/exercises", response_model=ExerciseResponse)
def create_custom_exercise(
    payload: ExerciseCreate, db: Session = Depends(get_db)
) -> ExerciseResponse:
    profile = _get_or_init_profile(db)
    base_slug = re.sub(r"[^a-z0-9]+", "-", payload.name.lower()).strip("-") or "custom"
    slug = f"custom-{base_slug}"
    suffix = 1
    while db.scalars(select(Exercise.id).where(Exercise.slug == slug)).first() is not None:
        suffix += 1
        slug = f"custom-{base_slug}-{suffix}"

    ex = Exercise(
        slug=slug,
        name=payload.name,
        category=payload.category,
        muscle_group=payload.muscle_group,
        equipment=payload.equipment,
        difficulty=payload.difficulty,
        prescription_type=payload.prescription_type,
        base_sets=payload.base_sets,
        base_amount=payload.base_amount,
        unit_label=payload.unit_label,
        met_value=payload.met_value,
        instructions=payload.instructions,
        video_url=_normalize_video_url(payload.video_url),
        is_selected=payload.is_selected,
        is_custom=True,
    )
    db.add(ex)
    db.commit()
    db.refresh(ex)
    return _serialize_exercise(ex, profile.weight_kg)


@app.patch("/api/exercises/{exercise_id}", response_model=ExerciseResponse)
def update_exercise(
    exercise_id: int, payload: ExerciseUpdate, db: Session = Depends(get_db)
) -> ExerciseResponse:
    ex = db.get(Exercise, exercise_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Exercise not found.")
    ex.video_url = _normalize_video_url(payload.video_url)
    db.commit()
    db.refresh(ex)
    profile = _get_or_init_profile(db)
    return _serialize_exercise(ex, profile.weight_kg)


@app.patch("/api/exercises/{exercise_id}/toggle", response_model=ExerciseResponse)
def toggle_exercise_selection(exercise_id: int, db: Session = Depends(get_db)) -> ExerciseResponse:
    ex = db.get(Exercise, exercise_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Exercise not found.")
    ex.is_selected = not ex.is_selected
    db.commit()
    db.refresh(ex)
    profile = _get_or_init_profile(db)
    return _serialize_exercise(ex, profile.weight_kg)


@app.put("/api/exercises/selection")
def set_exercise_selection(
    payload: ExerciseToggleBatch, db: Session = Depends(get_db)
) -> dict:
    selected_set = set(payload.selected_ids)
    exercises = list(db.scalars(select(Exercise)).all())
    for ex in exercises:
        ex.is_selected = ex.id in selected_set
    db.commit()
    return {"selected_count": len(selected_set)}


@app.delete("/api/exercises/{exercise_id}")
def delete_custom_exercise(exercise_id: int, db: Session = Depends(get_db)) -> dict:
    ex = db.get(Exercise, exercise_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Exercise not found.")
    if not ex.is_custom:
        raise HTTPException(status_code=400, detail="Built-in exercises cannot be deleted; unselect them instead.")
    db.delete(ex)
    db.commit()
    return {"deleted": exercise_id}


# ---------------- Day Preferences & Weekly Schedule ----------------
@app.get("/api/schedule/preferences", response_model=list[DayPreferenceItem])
def get_day_preferences(db: Session = Depends(get_db)) -> list[DayPreferenceItem]:
    rows = list(db.scalars(select(DayPreference).order_by(DayPreference.day_of_week)).all())
    return [
        DayPreferenceItem(
            day_of_week=r.day_of_week,
            intensity=r.intensity,  # type: ignore[arg-type]
            preferred_focus=r.preferred_focus,  # type: ignore[arg-type]
        )
        for r in rows
    ]


@app.put("/api/schedule/preferences", response_model=list[DayPreferenceItem])
def update_day_preferences(
    payload: DayPreferencesUpdate, db: Session = Depends(get_db)
) -> list[DayPreferenceItem]:
    for item in payload.days:
        pref = db.get(DayPreference, item.day_of_week)
        if pref is None:
            pref = DayPreference(day_of_week=item.day_of_week)
            db.add(pref)
        pref.intensity = item.intensity
        pref.preferred_focus = item.preferred_focus
    db.commit()
    return get_day_preferences(db)


@app.get("/api/schedule", response_model=WeeklyScheduleResponse)
def get_weekly_schedule(
    week_start: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> WeeklyScheduleResponse:
    base_date = _parse_iso_date(week_start) if week_start else date.today()
    return _build_weekly_schedule(db, base_date)


@app.post("/api/schedule/generate", response_model=WeeklyScheduleResponse)
def generate_schedule_endpoint(
    payload: GenerateScheduleRequest, db: Session = Depends(get_db)
) -> WeeklyScheduleResponse:
    monday = monday_of_week(_parse_iso_date(payload.week_start))
    generate_weekly_schedule(db, monday.isoformat())
    return _build_weekly_schedule(db, monday)


@app.post("/api/schedule/entries", response_model=ScheduledWorkoutResponse)
def add_scheduled_workout(
    payload: ScheduledWorkoutCreate, db: Session = Depends(get_db)
) -> ScheduledWorkoutResponse:
    ex = db.get(Exercise, payload.exercise_id)
    if ex is None:
        raise HTTPException(status_code=404, detail="Exercise not found.")
    profile = _get_or_init_profile(db)
    monday = monday_of_week(_parse_iso_date(payload.week_start)).isoformat()

    existing_count = len(
        db.scalars(
            select(ScheduledWorkout.id).where(
                ScheduledWorkout.week_start == monday,
                ScheduledWorkout.day_of_week == payload.day_of_week,
            )
        ).all()
    )
    unit = payload.unit_label or ex.unit_label
    est_min, est_cal = estimate_exercise_duration_and_burn(
        ex, payload.sets, payload.amount, profile.weight_kg
    )
    entry = ScheduledWorkout(
        week_start=monday,
        day_of_week=payload.day_of_week,
        exercise_id=ex.id,
        sets=payload.sets,
        amount=payload.amount,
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
    return _serialize_scheduled(entry)


@app.patch("/api/schedule/entries/{entry_id}", response_model=ScheduledWorkoutResponse)
def update_scheduled_workout(
    entry_id: int, payload: ScheduledWorkoutUpdate, db: Session = Depends(get_db)
) -> ScheduledWorkoutResponse:
    entry = db.scalars(
        select(ScheduledWorkout)
        .options(joinedload(ScheduledWorkout.exercise))
        .where(ScheduledWorkout.id == entry_id)
    ).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Scheduled workout not found.")

    profile = _get_or_init_profile(db)
    if payload.sets is not None:
        entry.sets = payload.sets
    if payload.amount is not None:
        entry.amount = payload.amount
    if payload.sets is not None or payload.amount is not None:
        est_min, est_cal = estimate_exercise_duration_and_burn(
            entry.exercise, entry.sets, entry.amount, profile.weight_kg
        )
        entry.estimated_minutes = est_min
        entry.estimated_calories = est_cal
    if payload.completed is not None:
        entry.completed = payload.completed
        entry.completed_at = datetime.now(UTC) if payload.completed else None

    db.commit()
    db.refresh(entry)
    return _serialize_scheduled(entry)


@app.delete("/api/schedule/entries/{entry_id}")
def delete_scheduled_workout(entry_id: int, db: Session = Depends(get_db)) -> dict:
    entry = db.get(ScheduledWorkout, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Scheduled workout not found.")
    db.delete(entry)
    db.commit()
    return {"deleted": entry_id}


# ---------------- Google Health & Daily Metrics ----------------
@app.get("/api/google-health/status", response_model=GoogleHealthStatusResponse)
def google_health_status(
    request: Request, db: Session = Depends(get_db)
) -> GoogleHealthStatusResponse:
    return _build_google_health_status(db, request)


@app.get("/api/google-health/auth-url", response_model=GoogleHealthAuthUrlResponse)
def google_health_auth_url(request: Request) -> GoogleHealthAuthUrlResponse:
    redirect_uri = _resolve_google_redirect_uri(request)
    auth_url, _state = build_auth_url(redirect_uri)
    return GoogleHealthAuthUrlResponse(auth_url=auth_url, redirect_uri=redirect_uri)


@app.get("/api/google-health/callback")
def google_health_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    if error:
        return RedirectResponse(url=f"/?google_health=error&reason={quote_plus(error)}")
    if not code or not state:
        return RedirectResponse(url="/?google_health=error&reason=missing_code_or_state")

    redirect_uri = consume_oauth_state(state)
    if redirect_uri is None:
        return RedirectResponse(url="/?google_health=error&reason=invalid_or_expired_state")

    try:
        token_data = exchange_code_for_tokens(code, redirect_uri)
        save_connection_tokens(db, token_data)
        try:
            sync_google_health(db, days=7)
        except HTTPException:
            # Connection is saved even if the initial sync returns a partial/empty warning
            pass
    except HTTPException as exc:
        return RedirectResponse(
            url=f"/?google_health=error&reason={quote_plus(str(exc.detail)[:180])}"
        )

    return RedirectResponse(url="/?google_health=connected")


@app.post("/api/google-health/sync", response_model=GoogleHealthSyncResponse)
def google_health_sync_endpoint(
    days: int = Query(default=7, ge=1, le=14),
    db: Session = Depends(get_db),
) -> GoogleHealthSyncResponse:
    rows = sync_google_health(db, days=days)
    conn = db.get(GoogleHealthConnection, 1)
    profile = _get_or_init_profile(db)
    bmr = calculate_calorie_targets(profile).bmr
    return GoogleHealthSyncResponse(
        synced_days=len(rows),
        last_synced_at=conn.last_synced_at.isoformat() if conn and conn.last_synced_at else None,
        last_sync_error=conn.last_sync_error if conn else None,
        metrics=[_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows],
    )


@app.delete("/api/google-health/disconnect")
def google_health_disconnect(db: Session = Depends(get_db)) -> dict:
    conn = db.get(GoogleHealthConnection, 1)
    if conn is not None:
        db.delete(conn)
        db.commit()
    return {"disconnected": True}


@app.get("/api/health-metrics", response_model=list[DailyHealthMetricResponse])
def list_health_metrics(
    days: int = Query(default=14, ge=1, le=90),
    db: Session = Depends(get_db),
) -> list[DailyHealthMetricResponse]:
    start_iso = (date.today() - timedelta(days=days - 1)).isoformat()
    profile = _get_or_init_profile(db)
    bmr = calculate_calorie_targets(profile).bmr
    rows = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(DailyHealthMetric.metric_date >= start_iso)
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    return [_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows]


@app.put("/api/health-metrics", response_model=DailyHealthMetricResponse)
def upsert_health_metric(
    payload: DailyHealthMetricUpsert, db: Session = Depends(get_db)
) -> DailyHealthMetricResponse:
    row = db.get(DailyHealthMetric, payload.metric_date)
    if row is None:
        row = DailyHealthMetric(metric_date=payload.metric_date, source="manual")
        db.add(row)
    if payload.steps is not None:
        row.steps = payload.steps
    if payload.avg_heart_rate is not None:
        row.avg_heart_rate = payload.avg_heart_rate
    if payload.min_heart_rate is not None:
        row.min_heart_rate = payload.min_heart_rate
    if payload.max_heart_rate is not None:
        row.max_heart_rate = payload.max_heart_rate
    if payload.resting_heart_rate is not None:
        row.resting_heart_rate = payload.resting_heart_rate
    if payload.calories_burned is not None:
        row.calories_burned = payload.calories_burned
    row.source = "manual"
    row.synced_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    profile = _get_or_init_profile(db)
    return _serialize_health_metric(row, profile=profile)


# ---------------- Static Uploads & Frontend SPA ----------------
app.mount(
    "/uploads",
    StaticFiles(directory=str(settings.uploads_dir), check_dir=False),
    name="uploads",
)

if settings.frontend_dist_dir.is_dir():
    assets_dir = settings.frontend_dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        candidate = (settings.frontend_dist_dir / full_path).resolve()
        dist_root = settings.frontend_dist_dir.resolve()
        if (
            full_path
            and candidate.is_file()
            and str(candidate).startswith(str(dist_root))
        ):
            return FileResponse(candidate)
        index_html = dist_root / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        raise HTTPException(status_code=404, detail="Frontend build not found.")
