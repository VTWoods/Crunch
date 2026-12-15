from __future__ import annotations

from ..models import UserProfile
from ..schemas import CalorieTargets

ACTIVITY_MULTIPLIERS: dict[str, float] = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "very_active": 1.9,
}

SAFE_MIN_CALORIES: dict[str, int] = {
    "female": 1200,
    "male": 1500,
    "other": 1350,
}


def calculate_calorie_targets(profile: UserProfile) -> CalorieTargets:
    """Compute BMR, TDEE, safe calorie deficit, macros, and BMI using Mifflin-St Jeor."""
    weight_kg = max(30.0, float(profile.weight_kg))
    height_cm = max(100.0, float(profile.height_cm))
    age = max(13, int(profile.age))
    sex = profile.sex if profile.sex in SAFE_MIN_CALORIES else "other"

    if sex == "male":
        bmr_raw = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age + 5.0
    elif sex == "female":
        bmr_raw = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age - 161.0
    else:
        bmr_raw = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age - 78.0

    bmr = round(bmr_raw)
    multiplier = ACTIVITY_MULTIPLIERS.get(profile.activity_level, 1.375)
    tdee = round(bmr_raw * multiplier)

    # 1 kg body fat ~ 7700 kcal -> daily deficit = weekly_loss_kg * 1100
    weekly_loss_kg = max(0.0, float(profile.weekly_loss_kg))
    raw_deficit = round(weekly_loss_kg * 1100.0)

    safe_floor = SAFE_MIN_CALORIES[sex]
    computed_target = tdee - raw_deficit
    safe_floor_applied = False

    if profile.custom_calorie_target is not None:
        daily_target = int(profile.custom_calorie_target)
        actual_deficit = max(0, tdee - daily_target)
    else:
        if computed_target < safe_floor:
            daily_target = safe_floor
            safe_floor_applied = True
        else:
            daily_target = computed_target
        actual_deficit = max(0, tdee - daily_target)

    # Weight-loss macro split: preserve lean mass with protein ~1.6g/kg of goal weight
    # bounded to 25-38% of total calories, 27% fat, remainder carbs.
    ref_weight = min(weight_kg, max(45.0, float(profile.goal_weight_kg)))
    protein_g = round(ref_weight * 1.65)
    min_protein = round((daily_target * 0.25) / 4.0)
    max_protein = round((daily_target * 0.38) / 4.0)
    protein_g = max(min_protein, min(max_protein, protein_g))

    fat_g = round((daily_target * 0.27) / 9.0)
    remaining_kcal = max(0, daily_target - (protein_g * 4) - (fat_g * 9))
    carbs_g = round(remaining_kcal / 4.0)

    # Estimated timeline to reach goal weight
    weight_to_lose = max(0.0, weight_kg - float(profile.goal_weight_kg))
    estimated_weeks: float | None = None
    if weight_to_lose > 0.1 and actual_deficit > 50:
        effective_weekly_loss = (actual_deficit * 7.0) / 7700.0
        estimated_weeks = round(weight_to_lose / effective_weekly_loss, 1)

    height_m = height_cm / 100.0
    bmi = round(weight_kg / (height_m * height_m), 1)

    return CalorieTargets(
        bmr=bmr,
        tdee=tdee,
        daily_deficit=actual_deficit,
        daily_calorie_target=daily_target,
        safe_floor_applied=safe_floor_applied,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        estimated_weeks_to_goal=estimated_weeks,
        bmi=bmi,
    )
