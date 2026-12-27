from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote_plus

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session, joinedload

from .config import settings
from .database import Base, SessionLocal, engine, get_db
from .models import (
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
from .schemas import (
    AnalyzePhotoResponse,
    AnalyzeTextRequest,
    CheatDayUpdate,
    CurrentUserResponse,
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
from .services.auth import get_current_user
from .services.exercise_catalog import ensure_user_initialized, seed_exercise_catalog
from .services.food_vision import (
    analyze_food_photo,
    analyze_food_text,
    cleanup_expired_meal_photos,
)
from .services.google_health import (
    GOOGLE_HEALTH_SCOPES,
    build_auth_url,
    consume_oauth_state,
    estimate_daily_burn,
    exchange_code_for_tokens,
    has_device_scope,
    is_google_health_configured,
    needs_reauth,
    save_connection_tokens,
    sync_google_health,
)
from .services.mcp_server import build_mcp_http_app
from .services.migrations import run_sqlite_migrations
from .services.nutrition import calculate_calorie_targets
from .services.scheduler import (
    DAY_NAMES,
    estimate_exercise_duration_and_burn,
    format_prescription,
    generate_weekly_schedule,
    monday_of_week,
)

logger = logging.getLogger("crunch")


def _parse_iso_date(value: str | None, fallback: date | None = None) -> date:
    if not value:
        return fallback or date.today()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid ISO date: {value}") from exc


def _normalize_video_url(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise HTTPException(
            status_code=400, detail="Video URL must start with http:// or https://."
        )
    return cleaned


def _youtube_url(name: str, video_url: str | None) -> str:
    if video_url and (video_url.startswith("https://") or video_url.startswith("http://")):
        return video_url
    query = quote_plus(f"how to do {name} proper form")
    return f"https://www.youtube.com/results?search_query={query}"


def _serialize_user(user: User, auth_source: str) -> CurrentUserResponse:
    return CurrentUserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        auth_source="caddy_oauth" if auth_source == "caddy_oauth" else "local",
        logout_url=settings.auth_logout_url,
    )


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
    status = meal.status if meal.status in ("logged", "pending") else "logged"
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
        status=status,  # type: ignore[arg-type]
    )


def _user_exercise_pref_map(
    db: Session, user_id: int
) -> dict[int, UserExercisePreference]:
    rows = db.scalars(
        select(UserExercisePreference).where(UserExercisePreference.user_id == user_id)
    ).all()
    return {r.exercise_id: r for r in rows}


def _serialize_exercise(
    ex: Exercise,
    weight_kg: float,
    pref: UserExercisePreference | None = None,
) -> ExerciseResponse:
    _, est_cal = estimate_exercise_duration_and_burn(
        ex, ex.base_sets, ex.base_amount, weight_kg
    )
    is_selected = pref.is_selected if pref is not None else ex.is_selected
    effective_video = pref.video_url if pref is not None else ex.video_url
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
        video_url=effective_video,
        youtube_url=_youtube_url(ex.name, effective_video),
        is_selected=is_selected,
        is_custom=ex.is_custom,
        estimated_calories_per_session=est_cal,
    )


def _serialize_scheduled(
    entry: ScheduledWorkout,
    pref_map: dict[int, UserExercisePreference] | None = None,
) -> ScheduledWorkoutResponse:
    ex = entry.exercise
    pref = pref_map.get(ex.id) if pref_map else None
    effective_video = pref.video_url if pref is not None else ex.video_url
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
        video_url=effective_video,
        youtube_url=_youtube_url(ex.name, effective_video),
        sets=entry.sets,
        amount=entry.amount,
        unit_label=entry.unit_label,
        prescription_text=format_prescription(entry.sets, entry.amount, entry.unit_label),
        estimated_minutes=entry.estimated_minutes,
        estimated_calories=entry.estimated_calories,
        sort_order=entry.sort_order,
        completed=entry.completed,
    )


def _get_or_init_profile(db: Session, user: User) -> UserProfile:
    profile = db.get(UserProfile, user.id)
    if profile is None:
        profile = ensure_user_initialized(db, user.id, default_name=user.display_name)
    return profile


def _build_daily_meals(
    db: Session, user_id: int, target_date: str, profile: UserProfile
) -> DailyMealsResponse:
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
    total_pro = round(sum(m.protein_g for m in meals), 1)
    total_carb = round(sum(m.carbs_g for m in meals), 1)
    total_fat = round(sum(m.fat_g for m in meals), 1)
    return DailyMealsResponse(
        date=target_date,
        calorie_target=targets.daily_calorie_target,
        total_calories=total_cal,
        logged_calories=logged_cal,
        remaining_calories=targets.daily_calorie_target - total_cal,
        is_cheat_day=is_cheat_day,
        total_protein_g=total_pro,
        total_carbs_g=total_carb,
        total_fat_g=total_fat,
        meals=[_serialize_meal(m) for m in meals],
        pending_meals=[_serialize_meal(m) for m in pending_meals],
    )


def _build_weekly_schedule(
    db: Session, user_id: int, week_start_date: date
) -> WeeklyScheduleResponse:
    monday = monday_of_week(week_start_date)
    week_start_str = monday.isoformat()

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
                workouts=[_serialize_scheduled(e, pref_map=pref_map) for e in day_entries],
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


def _resolve_google_redirect_uri(request: Request) -> str:
    if settings.google_health_redirect_uri:
        return settings.google_health_redirect_uri
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    )
    return f"{proto}://{host}/api/google-health/callback"


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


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
        synced_at=_utc_iso(row.synced_at),
    )


def _build_google_health_status(
    db: Session, user_id: int, request: Request
) -> GoogleHealthStatusResponse:
    conn = db.get(GoogleHealthConnection, user_id)
    scopes = [s for s in (conn.scopes.split() if conn and conn.scopes else GOOGLE_HEALTH_SCOPES)]
    return GoogleHealthStatusResponse(
        configured=is_google_health_configured(),
        connected=conn is not None,
        needs_reauth=needs_reauth(conn),
        redirect_uri=_resolve_google_redirect_uri(request),
        scopes=scopes,
        has_device_scope=has_device_scope(conn),
        watch_device_name=conn.watch_device_name if conn else None,
        watch_last_synced_at=_utc_iso(conn.watch_last_synced_at) if conn else None,
        watch_battery_level=conn.watch_battery_level if conn else None,
        last_synced_at=_utc_iso(conn.last_synced_at) if conn else None,
        last_sync_error=conn.last_sync_error if conn else None,
    )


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


def _run_scheduled_google_health_sync(interval_min: int) -> int:
    if not is_google_health_configured():
        return 0
    synced_users = 0
    with SessionLocal() as db:
        connections = list(db.scalars(select(GoogleHealthConnection)).all())
        now = datetime.now(UTC)
        for conn in connections:
            if needs_reauth(conn):
                continue
            last = conn.last_synced_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            stale = (
                last is None
                or (now - last) >= timedelta(minutes=max(1, interval_min - 1))
            )
            if not stale:
                continue
            try:
                sync_google_health(db, conn.user_id, days=2)
                synced_users += 1
            except HTTPException as exc:
                if exc.status_code == 401:
                    logger.warning(
                        "Scheduled Google Health sync paused for user_id=%s: %s",
                        conn.user_id,
                        exc.detail,
                    )
                else:
                    logger.exception(
                        "Scheduled Google Health sync failed for user_id=%s", conn.user_id
                    )
            except Exception:
                logger.exception(
                    "Scheduled Google Health sync failed for user_id=%s", conn.user_id
                )
    return synced_users


async def _google_health_sync_loop() -> None:
    """Automatically sync connected Google Health watch accounts on a fixed interval (default: hourly)."""
    interval_min = settings.google_health_sync_interval_minutes
    if interval_min <= 0:
        return

    await asyncio.sleep(5)
    while True:
        try:
            count = await asyncio.to_thread(_run_scheduled_google_health_sync, interval_min)
            if count:
                logger.info("Auto-synced Google Health watch data for %d user(s).", count)
        except Exception:
            logger.exception("Error during scheduled Google Health sync loop.")

        await asyncio.sleep(interval_min * 60)


_mcp_holder: dict[str, Any] = {"app": None}


class MCPRouteMiddleware:
    """Dispatch /mcp and /mcp/ directly to the embedded StreamableHTTP MCP server."""

    def __init__(self, asgi_app: Any) -> None:
        self.app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path in ("/mcp", "/mcp/"):
                active_mcp = _mcp_holder.get("app")
                if active_mcp is not None:
                    if path == "/mcp/":
                        scope = dict(scope)
                        scope["path"] = "/mcp"
                        if scope.get("raw_path") == b"/mcp/":
                            scope["raw_path"] = b"/mcp"
                    await active_mcp(scope, receive, send)
                    return
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    run_sqlite_migrations(engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed_exercise_catalog(db)
        removed = cleanup_expired_meal_photos(db)
        if removed:
            logger.info("Startup cleanup removed %d expired meal photo(s).", removed)

    mcp_asgi, mcp_raw = build_mcp_http_app()
    _mcp_holder["app"] = mcp_asgi
    async with mcp_raw.router.lifespan_context(mcp_raw):
        cleanup_task = asyncio.create_task(_photo_cleanup_loop())
        health_sync_task = asyncio.create_task(_google_health_sync_loop())
        try:
            yield
        finally:
            _mcp_holder["app"] = None
            for task in (cleanup_task, health_sync_task):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


app = FastAPI(
    title="Crunch — Calorie & Exercise PWA",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(MCPRouteMiddleware)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "gemini_configured": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
        "google_health_configured": is_google_health_configured(),
        "auth_mode": settings.auth_mode,
        "mcp_enabled": True,
    }


@app.get("/api/me", response_model=CurrentUserResponse)
def get_me(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> CurrentUserResponse:
    return _serialize_user(current_user, getattr(request.state, "auth_source", "local"))


# ---------------- Dashboard ----------------
@app.get("/api/dashboard", response_model=DashboardResponse)
def get_dashboard(
    request: Request,
    date_str: str | None = Query(default=None, alias="date"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    target_date = _parse_iso_date(date_str)
    target_iso = target_date.isoformat()
    profile = _get_or_init_profile(db, current_user)
    profile_resp = _serialize_profile(profile)
    daily_meals = _build_daily_meals(db, current_user.id, target_iso, profile)

    week_monday = monday_of_week(target_date)
    weekly = _build_weekly_schedule(db, current_user.id, week_monday)
    today_schedule = weekly.days[target_date.weekday()]

    history: list[HistoryDay] = []
    start_day = target_date - timedelta(days=6)
    dates = [(start_day + timedelta(days=i)) for i in range(7)]
    date_isos = [d.isoformat() for d in dates]

    meals_7d = list(
        db.scalars(
            select(MealLog).where(
                MealLog.user_id == current_user.id,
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
                CheatDay.user_id == current_user.id,
                CheatDay.cheat_date.in_(date_isos),
            )
        ).all()
    )

    week_starts = list({monday_of_week(d).isoformat() for d in dates})
    workouts_7d = list(
        db.scalars(
            select(ScheduledWorkout).where(
                ScheduledWorkout.user_id == current_user.id,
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

    for d_iso in date_isos:
        burned, comp, tot = workout_by_date.get(d_iso, (0, 0, 0))
        is_cheat = d_iso in cheat_dates_7d
        calories_in = (
            profile_resp.targets.daily_calorie_target
            if is_cheat
            else meals_by_date.get(d_iso, 0)
        )
        history.append(
            HistoryDay(
                date=d_iso,
                calories_in=calories_in,
                calories_burned=burned,
                calorie_target=profile_resp.targets.daily_calorie_target,
                workouts_completed=comp,
                workouts_total=tot,
                is_cheat_day=is_cheat,
            )
        )

    metrics_7d = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(
                DailyHealthMetric.user_id == current_user.id,
                DailyHealthMetric.metric_date.in_(date_isos),
            )
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    metrics_by_date = {
        m.metric_date: _serialize_health_metric(m, profile=profile, bmr=profile_resp.targets.bmr)
        for m in metrics_7d
    }
    today_health = metrics_by_date.get(target_iso)
    google_health_status = _build_google_health_status(db, current_user.id, request)

    return DashboardResponse(
        today=target_iso,
        week_start=weekly.week_start,
        current_user=_serialize_user(
            current_user, getattr(request.state, "auth_source", "local")
        ),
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
def get_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    return _serialize_profile(_get_or_init_profile(db, current_user))


@app.put("/api/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    profile = _get_or_init_profile(db, current_user)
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WeightEntryResponse]:
    rows = list(
        db.scalars(
            select(WeightEntry)
            .where(WeightEntry.user_id == current_user.id)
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
def add_weight_entry(
    payload: WeightEntryCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WeightEntryResponse:
    entry = db.scalars(
        select(WeightEntry)
        .where(
            WeightEntry.user_id == current_user.id,
            WeightEntry.recorded_date == payload.recorded_date,
        )
        .order_by(desc(WeightEntry.id))
        .limit(1)
    ).first()
    if entry is not None:
        entry.weight_kg = payload.weight_kg
        entry.note = payload.note
    else:
        entry = WeightEntry(
            user_id=current_user.id,
            recorded_date=payload.recorded_date,
            weight_kg=payload.weight_kg,
            note=payload.note,
        )
        db.add(entry)
    db.flush()

    latest = db.scalars(
        select(WeightEntry)
        .where(WeightEntry.user_id == current_user.id)
        .order_by(desc(WeightEntry.recorded_date), desc(WeightEntry.id))
        .limit(1)
    ).first()
    profile = _get_or_init_profile(db, current_user)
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
def delete_weight_entry(
    entry_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    entry = db.scalars(
        select(WeightEntry).where(
            WeightEntry.id == entry_id, WeightEntry.user_id == current_user.id
        )
    ).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Weight entry not found.")
    db.delete(entry)
    db.commit()
    return {"deleted": entry_id}


# ---------------- Meals & Food Photo AI ----------------
VALID_MEAL_TYPES = {"breakfast", "lunch", "dinner", "snack"}


def _normalize_meal_type(raw: str) -> str:
    return raw if raw in VALID_MEAL_TYPES else "lunch"


def _save_pending_estimate(
    user_id: int,
    meal_date: str,
    meal_type: str,
    source: str,
    estimate: AnalyzePhotoResponse,
) -> AnalyzePhotoResponse:
    with SessionLocal() as bg_db:
        pending = MealLog(
            user_id=user_id,
            meal_date=meal_date,
            meal_type=_normalize_meal_type(meal_type),
            name=estimate.meal_name[:160] or "AI Estimated Meal",
            calories=max(0, min(10000, estimate.estimated_calories)),
            protein_g=max(0.0, estimate.protein_g),
            carbs_g=max(0.0, estimate.carbs_g),
            fat_g=max(0.0, estimate.fat_g),
            confidence=estimate.confidence,
            portion_notes=estimate.portion_notes,
            items_json=json.dumps([item.model_dump() for item in estimate.items]),
            photo_filename=estimate.photo_filename,
            source=source,
            status="pending",
        )
        bg_db.add(pending)
        bg_db.commit()
        bg_db.refresh(pending)
        pending_id = pending.id
    return estimate.model_copy(update={"pending_meal_id": pending_id})


def _analyze_and_store_pending_photo(
    raw: bytes,
    user_id: int,
    meal_date: str,
    meal_type: str,
    note: str | None,
) -> AnalyzePhotoResponse:
    normalized_type = _normalize_meal_type(meal_type)
    estimate = analyze_food_photo(raw, meal_type=normalized_type, user_note=note)
    return _save_pending_estimate(
        user_id=user_id,
        meal_date=meal_date,
        meal_type=normalized_type,
        source="photo",
        estimate=estimate,
    )


def _analyze_and_store_pending_text(
    description: str,
    user_id: int,
    meal_date: str,
    meal_type: str,
) -> AnalyzePhotoResponse:
    normalized_type = _normalize_meal_type(meal_type)
    estimate = analyze_food_text(description, meal_type=normalized_type)
    return _save_pending_estimate(
        user_id=user_id,
        meal_date=meal_date,
        meal_type=normalized_type,
        source="text",
        estimate=estimate,
    )


@app.post("/api/meals/analyze-photo", response_model=AnalyzePhotoResponse)
async def analyze_meal_photo_endpoint(
    photo: UploadFile = File(...),
    meal_type: str = Form(default="lunch"),
    note: str | None = Form(default=None),
    meal_date: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
) -> AnalyzePhotoResponse:
    target_date = _parse_iso_date(meal_date).isoformat()
    raw = await photo.read()
    # Shield the worker so closing the browser tab mid-analysis still saves the pending result
    return await asyncio.shield(
        asyncio.to_thread(
            _analyze_and_store_pending_photo,
            raw,
            current_user.id,
            target_date,
            meal_type,
            note,
        )
    )


@app.post("/api/meals/analyze-text", response_model=AnalyzePhotoResponse)
async def analyze_meal_text_endpoint(
    payload: AnalyzeTextRequest,
    current_user: User = Depends(get_current_user),
) -> AnalyzePhotoResponse:
    target_date = _parse_iso_date(payload.meal_date).isoformat()
    # Shield the worker so closing the browser tab mid-analysis still saves the pending result
    return await asyncio.shield(
        asyncio.to_thread(
            _analyze_and_store_pending_text,
            payload.description,
            current_user.id,
            target_date,
            payload.meal_type,
        )
    )


@app.get("/api/meals", response_model=DailyMealsResponse)
def get_daily_meals(
    date_str: str | None = Query(default=None, alias="date"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DailyMealsResponse:
    target = _parse_iso_date(date_str).isoformat()
    profile = _get_or_init_profile(db, current_user)
    return _build_daily_meals(db, current_user.id, target, profile)


@app.put("/api/meals/cheat-day", response_model=DailyMealsResponse)
def set_cheat_day(
    payload: CheatDayUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DailyMealsResponse:
    target = _parse_iso_date(payload.date).isoformat()
    existing = db.get(CheatDay, (current_user.id, target))
    if payload.is_cheat_day:
        if existing is None:
            db.add(CheatDay(user_id=current_user.id, cheat_date=target))
            db.commit()
    else:
        if existing is not None:
            db.delete(existing)
            db.commit()
    profile = _get_or_init_profile(db, current_user)
    return _build_daily_meals(db, current_user.id, target, profile)


@app.post("/api/meals", response_model=MealResponse)
def create_meal(
    payload: MealCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MealResponse:
    meal = MealLog(
        user_id=current_user.id,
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
        status=payload.status,
    )
    db.add(meal)
    db.commit()
    db.refresh(meal)
    return _serialize_meal(meal)


@app.patch("/api/meals/{meal_id}", response_model=MealResponse)
def update_meal(
    meal_id: int,
    payload: MealUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MealResponse:
    meal = db.scalars(
        select(MealLog).where(MealLog.id == meal_id, MealLog.user_id == current_user.id)
    ).first()
    if meal is None:
        raise HTTPException(status_code=404, detail="Meal not found.")
    updates = payload.model_dump(exclude_unset=True)
    if "meal_date" in updates and updates["meal_date"] is not None:
        updates["meal_date"] = _parse_iso_date(updates["meal_date"]).isoformat()
    if "items" in updates:
        items_val = updates.pop("items")
        if items_val is not None:
            meal.items_json = json.dumps(items_val)
    for field, value in updates.items():
        setattr(meal, field, value)
    db.commit()
    db.refresh(meal)
    return _serialize_meal(meal)


@app.delete("/api/meals/{meal_id}")
def delete_meal(
    meal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    meal = db.scalars(
        select(MealLog).where(MealLog.id == meal_id, MealLog.user_id == current_user.id)
    ).first()
    if meal is None:
        raise HTTPException(status_code=404, detail="Meal not found.")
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
    return {"deleted": meal_id}


# ---------------- Exercises ----------------
def _get_accessible_exercise(db: Session, user_id: int, exercise_id: int) -> Exercise:
    ex = db.scalars(
        select(Exercise).where(
            Exercise.id == exercise_id,
            or_(Exercise.user_id.is_(None), Exercise.user_id == user_id),
        )
    ).first()
    if ex is None:
        raise HTTPException(status_code=404, detail="Exercise not found.")
    return ex


@app.get("/api/exercises", response_model=list[ExerciseResponse])
def list_exercises(
    equipment: str | None = None,
    category: str | None = None,
    selected_only: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExerciseResponse]:
    profile = _get_or_init_profile(db, current_user)
    pref_map = _user_exercise_pref_map(db, current_user.id)

    stmt = (
        select(Exercise)
        .where(or_(Exercise.user_id.is_(None), Exercise.user_id == current_user.id))
        .order_by(Exercise.category.asc(), Exercise.name.asc())
    )
    if equipment:
        stmt = stmt.where(Exercise.equipment == equipment)
    if category:
        stmt = stmt.where(Exercise.category == category)

    rows = list(db.scalars(stmt).all())
    serialized = [
        _serialize_exercise(ex, profile.weight_kg, pref=pref_map.get(ex.id))
        for ex in rows
    ]
    if selected_only:
        serialized = [e for e in serialized if e.is_selected]
    return serialized


@app.post("/api/exercises", response_model=ExerciseResponse)
def create_custom_exercise(
    payload: ExerciseCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExerciseResponse:
    profile = _get_or_init_profile(db, current_user)
    base_slug = re.sub(r"[^a-z0-9]+", "-", payload.name.lower()).strip("-") or "custom"
    slug = f"u{current_user.id}-custom-{base_slug}"
    suffix = 1
    while db.scalars(select(Exercise.id).where(Exercise.slug == slug)).first() is not None:
        suffix += 1
        slug = f"u{current_user.id}-custom-{base_slug}-{suffix}"

    video_url = _normalize_video_url(payload.video_url)
    ex = Exercise(
        user_id=current_user.id,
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
        video_url=video_url,
        is_selected=payload.is_selected,
        is_custom=True,
    )
    db.add(ex)
    db.flush()
    pref = UserExercisePreference(
        user_id=current_user.id,
        exercise_id=ex.id,
        is_selected=payload.is_selected,
        video_url=video_url,
    )
    db.add(pref)
    db.commit()
    db.refresh(ex)
    return _serialize_exercise(ex, profile.weight_kg, pref=pref)


@app.patch("/api/exercises/{exercise_id}", response_model=ExerciseResponse)
def update_exercise(
    exercise_id: int,
    payload: ExerciseUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExerciseResponse:
    ex = _get_accessible_exercise(db, current_user.id, exercise_id)
    video_url = _normalize_video_url(payload.video_url)

    pref = db.get(UserExercisePreference, (current_user.id, ex.id))
    if pref is None:
        pref = UserExercisePreference(
            user_id=current_user.id,
            exercise_id=ex.id,
            is_selected=ex.is_selected,
            video_url=video_url,
        )
        db.add(pref)
    else:
        pref.video_url = video_url

    if ex.user_id == current_user.id:
        ex.video_url = video_url

    db.commit()
    db.refresh(pref)
    profile = _get_or_init_profile(db, current_user)
    return _serialize_exercise(ex, profile.weight_kg, pref=pref)


@app.patch("/api/exercises/{exercise_id}/toggle", response_model=ExerciseResponse)
def toggle_exercise_selection(
    exercise_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExerciseResponse:
    ex = _get_accessible_exercise(db, current_user.id, exercise_id)
    pref = db.get(UserExercisePreference, (current_user.id, ex.id))
    if pref is None:
        pref = UserExercisePreference(
            user_id=current_user.id,
            exercise_id=ex.id,
            is_selected=not ex.is_selected,
            video_url=ex.video_url,
        )
        db.add(pref)
    else:
        pref.is_selected = not pref.is_selected

    if ex.user_id == current_user.id:
        ex.is_selected = pref.is_selected

    db.commit()
    db.refresh(pref)
    profile = _get_or_init_profile(db, current_user)
    return _serialize_exercise(ex, profile.weight_kg, pref=pref)


@app.put("/api/exercises/selection")
def set_exercise_selection(
    payload: ExerciseToggleBatch,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    selected_set = set(payload.selected_ids)
    exercises = list(
        db.scalars(
            select(Exercise).where(
                or_(Exercise.user_id.is_(None), Exercise.user_id == current_user.id)
            )
        ).all()
    )
    for ex in exercises:
        pref = db.get(UserExercisePreference, (current_user.id, ex.id))
        if pref is None:
            db.add(
                UserExercisePreference(
                    user_id=current_user.id,
                    exercise_id=ex.id,
                    is_selected=ex.id in selected_set,
                    video_url=ex.video_url,
                )
            )
        else:
            pref.is_selected = ex.id in selected_set
    db.commit()
    return {"selected_count": len(selected_set)}


@app.delete("/api/exercises/{exercise_id}")
def delete_custom_exercise(
    exercise_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    ex = _get_accessible_exercise(db, current_user.id, exercise_id)
    if not ex.is_custom or ex.user_id != current_user.id:
        raise HTTPException(
            status_code=400,
            detail="Built-in exercises cannot be deleted; unselect them instead.",
        )
    db.delete(ex)
    db.commit()
    return {"deleted": exercise_id}


# ---------------- Day Preferences & Weekly Schedule ----------------
@app.get("/api/schedule/preferences", response_model=list[DayPreferenceItem])
def get_day_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DayPreferenceItem]:
    rows = list(
        db.scalars(
            select(DayPreference)
            .where(DayPreference.user_id == current_user.id)
            .order_by(DayPreference.day_of_week)
        ).all()
    )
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
    payload: DayPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DayPreferenceItem]:
    for item in payload.days:
        pref = db.get(DayPreference, (current_user.id, item.day_of_week))
        if pref is None:
            pref = DayPreference(user_id=current_user.id, day_of_week=item.day_of_week)
            db.add(pref)
        pref.intensity = item.intensity
        pref.preferred_focus = item.preferred_focus
    db.commit()
    return get_day_preferences(current_user=current_user, db=db)


@app.get("/api/schedule", response_model=WeeklyScheduleResponse)
def get_weekly_schedule(
    week_start: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WeeklyScheduleResponse:
    base_date = _parse_iso_date(week_start) if week_start else date.today()
    return _build_weekly_schedule(db, current_user.id, base_date)


@app.post("/api/schedule/generate", response_model=WeeklyScheduleResponse)
def generate_schedule_endpoint(
    payload: GenerateScheduleRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WeeklyScheduleResponse:
    monday = monday_of_week(_parse_iso_date(payload.week_start))
    generate_weekly_schedule(db, current_user.id, monday.isoformat())
    return _build_weekly_schedule(db, current_user.id, monday)


@app.post("/api/schedule/entries", response_model=ScheduledWorkoutResponse)
def add_scheduled_workout(
    payload: ScheduledWorkoutCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduledWorkoutResponse:
    ex = _get_accessible_exercise(db, current_user.id, payload.exercise_id)
    profile = _get_or_init_profile(db, current_user)
    monday = monday_of_week(_parse_iso_date(payload.week_start)).isoformat()

    existing_count = len(
        db.scalars(
            select(ScheduledWorkout.id).where(
                ScheduledWorkout.user_id == current_user.id,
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
        user_id=current_user.id,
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
    pref_map = _user_exercise_pref_map(db, current_user.id)
    return _serialize_scheduled(entry, pref_map=pref_map)


@app.patch("/api/schedule/entries/{entry_id}", response_model=ScheduledWorkoutResponse)
def update_scheduled_workout(
    entry_id: int,
    payload: ScheduledWorkoutUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScheduledWorkoutResponse:
    entry = db.scalars(
        select(ScheduledWorkout)
        .options(joinedload(ScheduledWorkout.exercise))
        .where(
            ScheduledWorkout.id == entry_id,
            ScheduledWorkout.user_id == current_user.id,
        )
    ).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Scheduled workout not found.")

    profile = _get_or_init_profile(db, current_user)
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
    pref_map = _user_exercise_pref_map(db, current_user.id)
    return _serialize_scheduled(entry, pref_map=pref_map)


@app.delete("/api/schedule/entries/{entry_id}")
def delete_scheduled_workout(
    entry_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    entry = db.scalars(
        select(ScheduledWorkout).where(
            ScheduledWorkout.id == entry_id,
            ScheduledWorkout.user_id == current_user.id,
        )
    ).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Scheduled workout not found.")
    db.delete(entry)
    db.commit()
    return {"deleted": entry_id}


# ---------------- Google Health & Daily Metrics ----------------
@app.get("/api/google-health/status", response_model=GoogleHealthStatusResponse)
def google_health_status(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GoogleHealthStatusResponse:
    return _build_google_health_status(db, current_user.id, request)


@app.get("/api/google-health/auth-url", response_model=GoogleHealthAuthUrlResponse)
def google_health_auth_url(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> GoogleHealthAuthUrlResponse:
    redirect_uri = _resolve_google_redirect_uri(request)
    auth_url, _state = build_auth_url(redirect_uri, current_user.id)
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

    consumed = consume_oauth_state(state)
    if consumed is None:
        return RedirectResponse(url="/?google_health=error&reason=invalid_or_expired_state")
    redirect_uri, user_id = consumed

    try:
        token_data = exchange_code_for_tokens(code, redirect_uri)
        save_connection_tokens(db, user_id, token_data)
        try:
            sync_google_health(db, user_id, days=7)
        except HTTPException:
            pass
    except HTTPException as exc:
        return RedirectResponse(
            url=f"/?google_health=error&reason={quote_plus(str(exc.detail)[:180])}"
        )

    return RedirectResponse(url="/?google_health=connected")


@app.post("/api/google-health/sync", response_model=GoogleHealthSyncResponse)
def google_health_sync_endpoint(
    days: int = Query(default=7, ge=1, le=14),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GoogleHealthSyncResponse:
    rows = sync_google_health(db, current_user.id, days=days)
    conn = db.get(GoogleHealthConnection, current_user.id)
    profile = _get_or_init_profile(db, current_user)
    bmr = calculate_calorie_targets(profile).bmr
    return GoogleHealthSyncResponse(
        synced_days=len(rows),
        last_synced_at=_utc_iso(conn.last_synced_at) if conn else None,
        watch_device_name=conn.watch_device_name if conn else None,
        watch_last_synced_at=_utc_iso(conn.watch_last_synced_at) if conn else None,
        watch_battery_level=conn.watch_battery_level if conn else None,
        last_sync_error=conn.last_sync_error if conn else None,
        metrics=[_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows],
    )


@app.delete("/api/google-health/disconnect")
def google_health_disconnect(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    conn = db.get(GoogleHealthConnection, current_user.id)
    if conn is not None:
        db.delete(conn)
        db.commit()
    return {"disconnected": True}


@app.get("/api/health-metrics", response_model=list[DailyHealthMetricResponse])
def list_health_metrics(
    days: int = Query(default=14, ge=1, le=90),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DailyHealthMetricResponse]:
    start_iso = (date.today() - timedelta(days=days - 1)).isoformat()
    profile = _get_or_init_profile(db, current_user)
    bmr = calculate_calorie_targets(profile).bmr
    rows = list(
        db.scalars(
            select(DailyHealthMetric)
            .where(
                DailyHealthMetric.user_id == current_user.id,
                DailyHealthMetric.metric_date >= start_iso,
            )
            .order_by(DailyHealthMetric.metric_date.asc())
        ).all()
    )
    return [_serialize_health_metric(r, profile=profile, bmr=bmr) for r in rows]


@app.put("/api/health-metrics", response_model=DailyHealthMetricResponse)
def upsert_health_metric(
    payload: DailyHealthMetricUpsert,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DailyHealthMetricResponse:
    row = db.get(DailyHealthMetric, (current_user.id, payload.metric_date))
    if row is None:
        row = DailyHealthMetric(
            user_id=current_user.id,
            metric_date=payload.metric_date,
            source="manual",
        )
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
    profile = _get_or_init_profile(db, current_user)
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
