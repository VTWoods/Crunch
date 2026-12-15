from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

# Configure isolated temporary database before importing app
_TMP_DIR = tempfile.mkdtemp(prefix="crunch_test_")
os.environ["CRUNCH_DATA_DIR"] = _TMP_DIR
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR) / 'test.db'}"
os.environ["GEMINI_API_KEY"] = "test-key"

from app.main import app  # noqa: E402
from app.schemas import FoodItemEstimate, FoodPhotoEstimate  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def test_health(client: TestClient) -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["gemini_configured"] is True


def test_profile_physique_and_calorie_target(client: TestClient) -> None:
    res = client.put(
        "/api/profile",
        json={
            "name": "Alex",
            "sex": "male",
            "age": 34,
            "height_cm": 180.0,
            "weight_kg": 90.0,
            "goal_weight_kg": 80.0,
            "activity_level": "moderate",
            "weekly_loss_kg": 0.5,
            "fitness_level": "intermediate",
            "available_equipment": ["bodyweight", "dumbbells"],
            "unit_system": "imperial",
            "custom_calorie_target": None,
        },
    )
    assert res.status_code == 200
    data = res.json()
    # Mifflin-St Jeor male: 10*90 + 6.25*180 - 5*34 + 5 = 900 + 1125 - 170 + 5 = 1860
    assert data["targets"]["bmr"] == 1860
    assert data["targets"]["tdee"] == round(1860 * 1.55)
    assert data["targets"]["daily_deficit"] == 550
    assert data["targets"]["daily_calorie_target"] == round(1860 * 1.55) - 550
    assert data["targets"]["estimated_weeks_to_goal"] == 20.0


def test_meals_crud_and_photo_analysis(client: TestClient) -> None:
    # Create a tiny valid JPEG in memory
    img = Image.new("RGB", (64, 64), color=(180, 90, 60))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)

    mock_estimate = FoodPhotoEstimate(
        meal_name="Grilled Salmon & Quinoa Bowl",
        estimated_calories=540,
        protein_g=42.0,
        carbs_g=46.0,
        fat_g=19.0,
        confidence="high",
        portion_notes="Estimated 6 oz salmon fillet with 1 cup cooked quinoa.",
        items=[
            FoodItemEstimate(
                name="Grilled salmon fillet",
                portion="6 oz",
                calories=320,
                protein_g=34.0,
                carbs_g=0.0,
                fat_g=16.0,
            ),
            FoodItemEstimate(
                name="Cooked quinoa",
                portion="1 cup",
                calories=220,
                protein_g=8.0,
                carbs_g=46.0,
                fat_g=3.0,
            ),
        ],
    )

    mock_interaction = MagicMock()
    mock_interaction.output_text = mock_estimate.model_dump_json()

    with patch("app.services.food_vision.genai.Client") as mock_client_cls:
        mock_client_cls.return_value.interactions.create.return_value = mock_interaction
        res = client.post(
            "/api/meals/analyze-photo",
            files={"photo": ("lunch.jpg", buf.getvalue(), "image/jpeg")},
            data={"meal_type": "lunch", "note": "no dressing"},
        )

    assert res.status_code == 200
    est = res.json()
    assert est["meal_name"] == "Grilled Salmon & Quinoa Bowl"
    assert est["estimated_calories"] == 540
    assert est["photo_filename"].startswith("meal_")

    # Log the meal
    log_res = client.post(
        "/api/meals",
        json={
            "meal_date": "2026-12-15",
            "meal_type": "lunch",
            "name": est["meal_name"],
            "calories": est["estimated_calories"],
            "protein_g": est["protein_g"],
            "carbs_g": est["carbs_g"],
            "fat_g": est["fat_g"],
            "confidence": est["confidence"],
            "portion_notes": est["portion_notes"],
            "items": est["items"],
            "photo_filename": est["photo_filename"],
            "source": "photo",
        },
    )
    assert log_res.status_code == 200
    meal_id = log_res.json()["id"]

    daily = client.get("/api/meals", params={"date": "2026-12-15"}).json()
    assert daily["total_calories"] == 540
    assert len(daily["meals"]) == 1

    # Delete the meal
    del_res = client.delete(f"/api/meals/{meal_id}")
    assert del_res.status_code == 200


def test_day_preferences_and_weekly_schedule_generation(client: TestClient) -> None:
    # Configure Mon=heavy, Tue=rest, Wed=light, Thu=rest, Fri=heavy, Sat=moderate, Sun=rest
    pref_res = client.put(
        "/api/schedule/preferences",
        json={
            "days": [
                {"day_of_week": 0, "intensity": "heavy", "preferred_focus": "balanced"},
                {"day_of_week": 1, "intensity": "rest", "preferred_focus": "mobility"},
                {"day_of_week": 2, "intensity": "light", "preferred_focus": "cardio"},
                {"day_of_week": 3, "intensity": "rest", "preferred_focus": "mobility"},
                {"day_of_week": 4, "intensity": "heavy", "preferred_focus": "strength"},
                {"day_of_week": 5, "intensity": "moderate", "preferred_focus": "hiit"},
                {"day_of_week": 6, "intensity": "rest", "preferred_focus": "mobility"},
            ]
        },
    )
    assert pref_res.status_code == 200

    gen_res = client.post("/api/schedule/generate", json={"week_start": "2026-12-14"})
    assert gen_res.status_code == 200
    sched = gen_res.json()

    # Rest days have 0 exercises; heavy days have more exercises than light days
    assert len(sched["days"][1]["workouts"]) == 0
    assert len(sched["days"][3]["workouts"]) == 0
    assert len(sched["days"][6]["workouts"]) == 0
    assert len(sched["days"][0]["workouts"]) > len(sched["days"][2]["workouts"]) > 0

    # Mark first Monday workout completed
    first_entry = sched["days"][0]["workouts"][0]
    assert first_entry["prescription_text"]
    patch_res = client.patch(
        f"/api/schedule/entries/{first_entry['id']}",
        json={"completed": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["completed"] is True


def test_weight_logging_upsert_and_profile_sync(client: TestClient) -> None:
    r1 = client.post(
        "/api/weight",
        json={"recorded_date": "2026-12-10", "weight_kg": 89.5, "note": "start"},
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/api/weight",
        json={"recorded_date": "2026-12-15", "weight_kg": 88.2, "note": "morning"},
    )
    assert r2.status_code == 200
    # Backfilling an older date should not overwrite the latest profile weight
    r3 = client.post(
        "/api/weight",
        json={"recorded_date": "2026-12-12", "weight_kg": 89.0},
    )
    assert r3.status_code == 200
    # Re-logging the same date updates that date's entry instead of creating a duplicate
    r4 = client.post(
        "/api/weight",
        json={"recorded_date": "2026-12-15", "weight_kg": 88.0, "note": "updated"},
    )
    assert r4.status_code == 200

    entries = client.get("/api/weight").json()
    dates = [e["recorded_date"] for e in entries]
    assert dates == ["2026-12-10", "2026-12-12", "2026-12-15"]
    assert entries[-1]["weight_kg"] == 88.0

    profile = client.get("/api/profile").json()
    assert profile["weight_kg"] == 88.0


def test_exercise_youtube_links(client: TestClient) -> None:
    exercises = client.get("/api/exercises").json()
    jj = next(e for e in exercises if e["slug"] == "jumping-jacks")
    assert jj["video_url"] is None
    assert "youtube.com/results?search_query=" in jj["youtube_url"]
    assert "Jumping+Jacks" in jj["youtube_url"]

    custom_url = "https://www.youtube.com/watch?v=c4DAnQ6DtF8"
    updated = client.patch(
        f"/api/exercises/{jj['id']}", json={"video_url": custom_url}
    )
    assert updated.status_code == 200
    assert updated.json()["video_url"] == custom_url
    assert updated.json()["youtube_url"] == custom_url

    # Clearing custom URL restores automatic tutorial search URL
    cleared = client.patch(f"/api/exercises/{jj['id']}", json={"video_url": ""})
    assert cleared.status_code == 200
    assert cleared.json()["video_url"] is None
    assert "youtube.com/results?search_query=" in cleared.json()["youtube_url"]


