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


def test_food_text_analysis(client: TestClient) -> None:
    mock_estimate = FoodPhotoEstimate(
        meal_name="Eggs & Buttered Sourdough Toast",
        estimated_calories=410,
        protein_g=21.0,
        carbs_g=34.0,
        fat_g=20.0,
        confidence="high",
        portion_notes="2 large eggs scrambled with 1 tsp butter and 2 slices sourdough toast.",
        items=[
            FoodItemEstimate(
                name="Scrambled eggs",
                portion="2 large",
                calories=180,
                protein_g=13.0,
                carbs_g=2.0,
                fat_g=13.0,
            ),
            FoodItemEstimate(
                name="Sourdough toast with butter",
                portion="2 slices",
                calories=230,
                protein_g=8.0,
                carbs_g=32.0,
                fat_g=7.0,
            ),
        ],
    )

    mock_interaction = MagicMock()
    mock_interaction.output_text = mock_estimate.model_dump_json()

    with patch("app.services.food_vision.genai.Client") as mock_client_cls:
        mock_client_cls.return_value.interactions.create.return_value = mock_interaction
        res = client.post(
            "/api/meals/analyze-text",
            json={
                "description": "2 scrambled eggs and 2 slices of sourdough toast with butter",
                "meal_type": "breakfast",
            },
        )

    assert res.status_code == 200
    est = res.json()
    assert est["meal_name"] == "Eggs & Buttered Sourdough Toast"
    assert est["estimated_calories"] == 410
    assert est["photo_url"] is None
    assert len(est["items"]) == 2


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


def test_google_health_oauth_and_sync(client: TestClient) -> None:
    from app.config import settings
    from app.services import google_health as gh_mod

    orig_id = settings.google_health_client_id
    orig_secret = settings.google_health_client_secret
    settings.google_health_client_id = "test-client-id"
    settings.google_health_client_secret = "test-client-secret"

    try:
        status = client.get("/api/google-health/status").json()
        assert status["configured"] is True
        assert status["connected"] is False

        auth_res = client.get("/api/google-health/auth-url")
        assert auth_res.status_code == 200
        auth_url = auth_res.json()["auth_url"]
        assert "accounts.google.com/o/oauth2/v2/auth" in auth_url
        assert "googlehealth.activity_and_fitness.readonly" in auth_url

        # Extract state from auth_url and simulate OAuth callback + sync
        state = auth_url.split("state=")[1].split("&")[0]
        fake_tokens = {
            "access_token": "ya29.fake-access",
            "refresh_token": "1//fake-refresh",
            "expires_in": 3600,
            "scope": " ".join(gh_mod.GOOGLE_HEALTH_SCOPES),
        }

        class _FakeResponse:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body
                self.text = str(body)

            def json(self) -> dict:
                return self._body

        class _FakeHttpxClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url: str, **kwargs):
                if "oauth2.googleapis.com/token" in url:
                    return _FakeResponse(200, fake_tokens)
                body = kwargs.get("json") or {}
                assert "date" in body["range"]["start"]
                assert "year" in body["range"]["start"]["date"]
                if "/steps/dataPoints:dailyRollUp" in url:
                    return _FakeResponse(
                        200,
                        {
                            "rollupDataPoints": [
                                {
                                    "civilStartTime": {
                                        "date": {"year": 2026, "month": 12, "day": 15}
                                    },
                                    "steps": {"countSum": "9432"},
                                }
                            ]
                        },
                    )
                if "/heart-rate/dataPoints:dailyRollUp" in url:
                    return _FakeResponse(
                        200,
                        {
                            "rollupDataPoints": [
                                {
                                    "civilStartTime": {
                                        "date": {"year": 2026, "month": 12, "day": 15}
                                    },
                                    "heartRate": {"averageBpm": 72, "minBpm": 54, "maxBpm": 146},
                                }
                            ]
                        },
                    )
                if "/total-calories/dataPoints:dailyRollUp" in url:
                    return _FakeResponse(
                        200,
                        {
                            "rollupDataPoints": [
                                {
                                    "civilStartTime": {
                                        "date": {"year": 2026, "month": 12, "day": 15}
                                    },
                                    "totalCalories": {"kcalSum": 2480.4},
                                }
                            ]
                        },
                    )
                return _FakeResponse(404, {})

            def get(self, url: str, **kwargs):
                if "/daily-resting-heart-rate/dataPoints" in url:
                    return _FakeResponse(
                        200,
                        {
                            "dataPoints": [
                                {
                                    "date": {"year": 2026, "month": 12, "day": 15},
                                    "dailyRestingHeartRate": {"beatsPerMinute": 58},
                                }
                            ]
                        },
                    )
                return _FakeResponse(404, {})

        with patch("app.services.google_health.httpx.Client", _FakeHttpxClient):
            cb = client.get(
                "/api/google-health/callback",
                params={"code": "fake-code", "state": state},
                follow_redirects=False,
            )
            assert cb.status_code == 307
            assert cb.headers["location"] == "/?google_health=connected"

        dash = client.get("/api/dashboard", params={"date": "2026-12-15"}).json()
        assert dash["google_health"]["connected"] is True
        assert dash["today_health"]["steps"] == 9432
        assert dash["today_health"]["avg_heart_rate"] == 72
        assert dash["today_health"]["min_heart_rate"] == 54
        assert dash["today_health"]["max_heart_rate"] == 146
        assert dash["today_health"]["resting_heart_rate"] == 58
        assert dash["today_health"]["watch_calories_burned"] == 2480
        assert dash["today_health"]["estimated_total_calories"] == 2480
        assert dash["today_health"]["estimated_active_calories"] > 0
        assert dash["today_health"]["burn_estimate_source"] == "watch_total"

        disc = client.delete("/api/google-health/disconnect")
        assert disc.status_code == 200
        assert client.get("/api/google-health/status").json()["connected"] is False
    finally:
        settings.google_health_client_id = orig_id
        settings.google_health_client_secret = orig_secret


def test_meal_photo_cleanup_after_7_days(client: TestClient) -> None:
    import time
    from datetime import UTC, date, datetime, timedelta

    from app.config import settings
    from app.database import SessionLocal
    from app.models import MealLog
    from app.services.food_vision import cleanup_expired_meal_photos

    old_file = settings.uploads_dir / "meal_old_test.jpg"
    fresh_file = settings.uploads_dir / "meal_fresh_test.jpg"
    orphan_file = settings.uploads_dir / "meal_orphan_test.jpg"
    for p in (old_file, fresh_file, orphan_file):
        p.write_bytes(b"fake-jpeg")

    nine_days_ago = time.time() - (9 * 86400)
    two_days_ago = time.time() - (2 * 86400)
    os.utime(old_file, (nine_days_ago, nine_days_ago))
    os.utime(orphan_file, (two_days_ago, two_days_ago))

    with SessionLocal() as db:
        old_meal = MealLog(
            meal_date=(date.today() - timedelta(days=9)).isoformat(),
            meal_type="lunch",
            name="Old Bowl",
            calories=500,
            photo_filename=old_file.name,
            source="photo",
            created_at=datetime.now(UTC) - timedelta(days=9),
        )
        fresh_meal = MealLog(
            meal_date=date.today().isoformat(),
            meal_type="dinner",
            name="Fresh Salad",
            calories=350,
            photo_filename=fresh_file.name,
            source="photo",
            created_at=datetime.now(UTC),
        )
        db.add_all([old_meal, fresh_meal])
        db.commit()
        old_id = old_meal.id
        fresh_id = fresh_meal.id

        removed = cleanup_expired_meal_photos(db, retention_days=7)
        assert removed == 2

        db.expire_all()
        assert not old_file.exists()
        assert not orphan_file.exists()
        assert fresh_file.exists()

        # Meal history stays intact; only expired photo reference is cleared
        old_refreshed = db.get(MealLog, old_id)
        fresh_refreshed = db.get(MealLog, fresh_id)
        assert old_refreshed is not None
        assert old_refreshed.calories == 500
        assert old_refreshed.photo_filename is None
        assert fresh_refreshed is not None
        assert fresh_refreshed.photo_filename == fresh_file.name


def test_caddy_oauth_multi_user_isolation_and_strict_mode(client: TestClient) -> None:
    from app.config import settings

    alice_headers = {
        "Remote-Email": "alice@example.com",
        "Remote-User": "alice",
        "Remote-Name": "Alice",
    }
    bob_headers = {
        "Remote-Email": "bob@example.com",
        "Remote-User": "bob",
        "Remote-Name": "Bob",
    }

    # First OAuth sign-in (Alice) claims legacy user id=1 and preserves existing profile data
    me_alice = client.get("/api/me", headers=alice_headers)
    assert me_alice.status_code == 200
    assert me_alice.json()["email"] == "alice@example.com"
    assert me_alice.json()["auth_source"] == "caddy_oauth"

    # Alice sets a distinct goal weight and logs a meal
    client.put(
        "/api/profile",
        headers=alice_headers,
        json={
            "name": "Alice",
            "sex": "female",
            "age": 30,
            "height_cm": 165.0,
            "weight_kg": 70.0,
            "goal_weight_kg": 62.0,
            "activity_level": "light",
            "weekly_loss_kg": 0.5,
            "fitness_level": "beginner",
            "available_equipment": ["bodyweight"],
            "unit_system": "imperial",
            "custom_calorie_target": None,
            "step_goal": 9000,
        },
    )
    alice_meal = client.post(
        "/api/meals",
        headers=alice_headers,
        json={
            "meal_date": "2026-12-16",
            "meal_type": "breakfast",
            "name": "Alice Oatmeal",
            "calories": 320,
            "source": "manual",
        },
    ).json()

    # Bob signs in through Caddy OAuth -> gets an isolated account
    me_bob = client.get("/api/me", headers=bob_headers)
    assert me_bob.status_code == 200
    assert me_bob.json()["id"] != me_alice.json()["id"]
    assert me_bob.json()["email"] == "bob@example.com"

    # Bob has his own target weight, cannot see Alice's meal, and cannot delete Alice's meal
    bob_prof = client.get("/api/profile", headers=bob_headers).json()
    assert bob_prof["goal_weight_kg"] != 62.0

    bob_meals = client.get("/api/meals", params={"date": "2026-12-16"}, headers=bob_headers).json()
    assert bob_meals["total_calories"] == 0

    del_attempt = client.delete(f"/api/meals/{alice_meal['id']}", headers=bob_headers)
    assert del_attempt.status_code == 404

    # Strict proxy_required mode blocks unauthenticated API calls with 401
    orig_mode = settings.auth_mode
    settings.auth_mode = "proxy_required"
    try:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/profile").status_code == 401
        assert client.get("/api/profile", headers=bob_headers).status_code == 200
    finally:
        settings.auth_mode = orig_mode


def test_legacy_single_user_sqlite_migration() -> None:
    import sqlite3
    from sqlalchemy import create_engine, text
    from app.services.migrations import run_sqlite_migrations

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "legacy.db"
        raw = sqlite3.connect(db_path)
        raw.executescript(
            """
            CREATE TABLE user_profile (
                id INTEGER PRIMARY KEY,
                name VARCHAR(80),
                sex VARCHAR(16),
                age INTEGER,
                height_cm FLOAT,
                weight_kg FLOAT,
                goal_weight_kg FLOAT,
                activity_level VARCHAR(24),
                weekly_loss_kg FLOAT,
                fitness_level VARCHAR(24),
                available_equipment_json TEXT,
                unit_system VARCHAR(16),
                custom_calorie_target INTEGER,
                step_goal INTEGER,
                updated_at DATETIME
            );
            INSERT INTO user_profile VALUES (
                1, 'Matt', 'male', 32, 175.3, 127.0, 95.0, 'light', 0.5,
                'beginner', '["bodyweight"]', 'imperial', NULL, 8000, '2026-12-15T12:00:00'
            );
            CREATE TABLE weight_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_date VARCHAR(10),
                weight_kg FLOAT,
                note VARCHAR(240),
                created_at DATETIME
            );
            INSERT INTO weight_entries (recorded_date, weight_kg, note, created_at)
            VALUES ('2026-12-15', 127.0, 'start', '2026-12-15T12:00:00');
            CREATE TABLE day_preferences (
                day_of_week INTEGER PRIMARY KEY,
                intensity VARCHAR(16),
                preferred_focus VARCHAR(24)
            );
            INSERT INTO day_preferences VALUES (0, 'heavy', 'strength');
            CREATE TABLE daily_health_metrics (
                metric_date VARCHAR(10) PRIMARY KEY,
                steps INTEGER,
                avg_heart_rate INTEGER,
                min_heart_rate INTEGER,
                max_heart_rate INTEGER,
                resting_heart_rate INTEGER,
                calories_burned INTEGER,
                source VARCHAR(24),
                synced_at DATETIME
            );
            INSERT INTO daily_health_metrics VALUES (
                '2026-12-15', 5176, 90, 66, 132, 76, 2150, 'google_health', '2026-12-15T12:00:00'
            );
            """
        )
        raw.commit()
        raw.close()

        eng = create_engine(f"sqlite:///{db_path}")
        run_sqlite_migrations(eng)
        # Running a second time must remain idempotent
        run_sqlite_migrations(eng)

        with eng.connect() as conn:
            prof = conn.execute(
                text("SELECT user_id, name, goal_weight_kg FROM user_profile")
            ).fetchone()
            assert prof == (1, "Matt", 95.0)
            w = conn.execute(text("SELECT user_id, weight_kg FROM weight_entries")).fetchone()
            assert w == (1, 127.0)
            dp = conn.execute(
                text("SELECT user_id, day_of_week, intensity FROM day_preferences")
            ).fetchone()
            assert dp == (1, 0, "heavy")
            hm = conn.execute(
                text("SELECT user_id, metric_date, steps, calories_burned FROM daily_health_metrics")
            ).fetchone()
            assert hm == (1, "2026-12-15", 5176, 2150)
        eng.dispose()





