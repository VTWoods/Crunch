from __future__ import annotations

import json
import math
from datetime import date, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from ..models import (
    DayPreference,
    Exercise,
    ScheduledWorkout,
    UserExercisePreference,
    UserProfile,
)

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

FITNESS_SCALE = {
    "beginner": 0.85,
    "intermediate": 1.0,
    "advanced": 1.25,
}

INTENSITY_CONFIG = {
    "rest": {"count": 0, "volume_mult": 0.0, "target_minutes": 0},
    "light": {"count": 3, "volume_mult": 0.85, "target_minutes": 18},
    "moderate": {"count": 5, "volume_mult": 1.0, "target_minutes": 34},
    "heavy": {"count": 7, "volume_mult": 1.2, "target_minutes": 50},
}


def monday_of_week(d: date) -> date:
    return d - timedelta(days=d.weekday())


def format_prescription(sets: int, amount: int, unit_label: str) -> str:
    if unit_label == "min" and sets == 1:
        return f"{amount} min"
    if sets == 1:
        return f"{amount} {unit_label}"
    return f"{sets} × {amount} {unit_label}"


def estimate_exercise_duration_and_burn(
    exercise: Exercise,
    sets: int,
    amount: int,
    weight_kg: float,
) -> tuple[int, int]:
    """Compute realistic total active+rest minutes and MET-based calorie burn."""
    if exercise.prescription_type == "minutes":
        active_min = float(sets * amount)
        total_min = active_min
    elif exercise.prescription_type == "seconds":
        active_min = (sets * amount) / 60.0
        rest_min = max(0, sets - 1) * 0.5
        total_min = active_min + rest_min
    else:
        # reps: ~3 seconds per rep plus 45s rest between sets
        active_min = (sets * amount * 3.0) / 60.0
        rest_min = max(0, sets - 1) * 0.75
        total_min = active_min + rest_min

    # Effective MET during active+short-rest intervals
    effective_minutes = max(2.0, total_min)
    active_fraction = active_min / effective_minutes if effective_minutes > 0 else 0.7
    blended_met = (exercise.met_value * active_fraction) + (2.0 * (1.0 - active_fraction))
    calories = round(blended_met * max(35.0, weight_kg) * (effective_minutes / 60.0))
    return max(2, round(total_min)), max(8, calories)


def scale_prescription(
    exercise: Exercise,
    fitness_level: str,
    intensity: str,
) -> tuple[int, int]:
    """Scale sets and reps/seconds/minutes cleanly for the user's fitness level and day intensity."""
    fit = FITNESS_SCALE.get(fitness_level, 1.0)
    vol = INTENSITY_CONFIG.get(intensity, INTENSITY_CONFIG["moderate"])["volume_mult"]
    factor = fit * vol

    if exercise.prescription_type == "minutes":
        sets = 1
        raw = exercise.base_amount * factor
        # Round to nearest 5 minutes for neat prescriptions
        amount = max(5, int(round(raw / 5.0) * 5))
        return sets, amount

    if exercise.prescription_type == "seconds":
        sets = exercise.base_sets
        if intensity == "heavy" and fitness_level != "beginner":
            sets = min(5, sets + 1)
        elif intensity == "light":
            sets = max(2, sets - 1)
        raw = exercise.base_amount * factor
        amount = max(15, int(round(raw / 5.0) * 5))
        return sets, amount

    # reps
    sets = exercise.base_sets
    if intensity == "heavy":
        sets = min(5, sets + 1)
    elif intensity == "light":
        sets = max(2, sets - 1)

    raw = exercise.base_amount * factor
    if raw >= 20:
        amount = max(10, int(round(raw / 5.0) * 5))
    elif raw >= 10:
        amount = max(8, int(round(raw / 2.0) * 2))
    else:
        amount = max(5, int(math.ceil(raw)))

    return sets, amount


def _pick_exercises_for_day(
    pool: list[Exercise],
    count: int,
    focus: str,
    intensity: str,
    prev_strength_group: str | None,
    usage_counts: dict[int, int],
) -> tuple[list[Exercise], str | None]:
    """Pick a balanced, non-repetitive sequence of exercises for a single day."""
    if count <= 0 or not pool:
        return [], prev_strength_group

    # Build desired category slots based on focus & intensity
    if focus == "cardio":
        desired_slots = ["cardio", "hiit", "core", "mobility", "cardio", "hiit", "mobility"]
    elif focus == "strength":
        desired_slots = ["strength", "strength", "strength", "core", "strength", "mobility", "hiit"]
    elif focus == "hiit":
        desired_slots = ["hiit", "hiit", "core", "strength", "hiit", "cardio", "mobility"]
    elif focus == "core":
        desired_slots = ["core", "core", "strength", "hiit", "core", "mobility", "cardio"]
    elif focus == "mobility":
        desired_slots = ["mobility", "core", "cardio", "mobility", "strength", "core", "mobility"]
    else:  # balanced for weight loss
        if intensity == "light":
            desired_slots = ["cardio", "core", "mobility"]
        elif intensity == "heavy":
            desired_slots = ["hiit", "strength", "strength", "strength", "core", "cardio", "mobility"]
        else:
            desired_slots = ["hiit", "strength", "strength", "core", "cardio"]

    target_slots = desired_slots[:count]

    chosen: list[Exercise] = []
    chosen_ids: set[int] = set()
    preferred_muscle = "lower" if prev_strength_group == "upper" else "upper"
    day_strength_groups: list[str] = []

    for slot_cat in target_slots:
        candidates = [e for e in pool if e.id not in chosen_ids]
        if not candidates:
            break

        def score_exercise(ex: Exercise) -> tuple[int, int, int, int]:
            # Lower tuple = better fit
            cat_match = 0 if ex.category == slot_cat else (
                1 if (slot_cat in ("hiit", "cardio") and ex.category in ("hiit", "cardio")) else 2
            )
            muscle_penalty = 0
            if slot_cat == "strength":
                if ex.muscle_group == preferred_muscle:
                    muscle_penalty = 0
                elif ex.muscle_group == "full_body":
                    muscle_penalty = 1
                else:
                    muscle_penalty = 2
            # Avoid putting two long continuous cardio sessions on the same day
            long_cardio_penalty = (
                3
                if ex.prescription_type == "minutes"
                and ex.category == "cardio"
                and any(c.prescription_type == "minutes" and c.category == "cardio" for c in chosen)
                else 0
            )
            return (cat_match, long_cardio_penalty, usage_counts.get(ex.id, 0), muscle_penalty)

        candidates.sort(key=score_exercise)
        pick = candidates[0]
        chosen.append(pick)
        chosen_ids.add(pick.id)
        usage_counts[pick.id] = usage_counts.get(pick.id, 0) + 1
        if pick.category == "strength" and pick.muscle_group in ("upper", "lower"):
            day_strength_groups.append(pick.muscle_group)
            preferred_muscle = "lower" if pick.muscle_group == "upper" else "upper"

    # Order logically: hiit/warmup -> strength -> core -> cardio -> mobility cooldown
    order_priority = {"hiit": 0, "strength": 1, "core": 2, "cardio": 3, "mobility": 4}
    chosen.sort(key=lambda e: order_priority.get(e.category, 2))

    last_group = day_strength_groups[-1] if day_strength_groups else prev_strength_group
    return chosen, last_group


def generate_weekly_schedule(
    db: Session, user_id: int, week_start: str
) -> list[ScheduledWorkout]:
    """Generate and persist a full 7-day workout schedule for user_id and week_start (Monday)."""
    profile = db.get(UserProfile, user_id)
    if profile is None:
        profile = UserProfile(user_id=user_id)
        db.add(profile)
        db.flush()

    try:
        available_equipment = set(json.loads(profile.available_equipment_json or '["bodyweight"]'))
    except json.JSONDecodeError:
        available_equipment = {"bodyweight"}
    available_equipment.add("bodyweight")

    prefs = {
        p.day_of_week: p
        for p in db.scalars(
            select(DayPreference)
            .where(DayPreference.user_id == user_id)
            .order_by(DayPreference.day_of_week)
        ).all()
    }

    # Pull built-in + this user's custom exercises and apply this user's selection preferences
    all_exercises = list(
        db.scalars(
            select(Exercise)
            .where(or_(Exercise.user_id.is_(None), Exercise.user_id == user_id))
            .order_by(Exercise.id)
        ).all()
    )
    user_ex_prefs = {
        p.exercise_id: p.is_selected
        for p in db.scalars(
            select(UserExercisePreference).where(UserExercisePreference.user_id == user_id)
        ).all()
    }
    selected_pool = [
        e for e in all_exercises if user_ex_prefs.get(e.id, e.is_selected)
    ]
    if not selected_pool:
        selected_pool = [e for e in all_exercises if e.equipment in available_equipment]
    if not selected_pool:
        selected_pool = all_exercises

    # Replace existing schedule for this user + week_start
    db.execute(
        delete(ScheduledWorkout).where(
            ScheduledWorkout.user_id == user_id,
            ScheduledWorkout.week_start == week_start,
        )
    )

    created: list[ScheduledWorkout] = []
    usage_counts: dict[int, int] = {}
    prev_strength_group: str | None = None

    for dow in range(7):
        pref = prefs.get(dow)
        intensity = pref.intensity if pref else "rest"
        focus = pref.preferred_focus if pref else "balanced"

        cfg = INTENSITY_CONFIG.get(intensity, INTENSITY_CONFIG["moderate"])
        day_exercises, prev_strength_group = _pick_exercises_for_day(
            pool=selected_pool,
            count=cfg["count"],
            focus=focus,
            intensity=intensity,
            prev_strength_group=prev_strength_group,
            usage_counts=usage_counts,
        )

        for idx, ex in enumerate(day_exercises):
            sets, amount = scale_prescription(ex, profile.fitness_level, intensity)
            est_min, est_cal = estimate_exercise_duration_and_burn(
                ex, sets, amount, profile.weight_kg
            )
            entry = ScheduledWorkout(
                user_id=user_id,
                week_start=week_start,
                day_of_week=dow,
                exercise_id=ex.id,
                sets=sets,
                amount=amount,
                unit_label=ex.unit_label,
                estimated_minutes=est_min,
                estimated_calories=est_cal,
                sort_order=idx,
                completed=False,
            )
            db.add(entry)
            created.append(entry)

    db.commit()
    for entry in created:
        db.refresh(entry)
    return created
