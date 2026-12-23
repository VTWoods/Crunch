from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Engine, text


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:n"), {"n": name}
    ).fetchone()
    return row is not None


def _table_cols(conn, name: str) -> set[str]:
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({name})")).fetchall()}


def _ensure_legacy_user(conn) -> None:
    if not _table_exists(conn, "users"):
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    external_key VARCHAR(255) NOT NULL UNIQUE,
                    username VARCHAR(120) NOT NULL DEFAULT 'athlete',
                    email VARCHAR(255),
                    display_name VARCHAR(120) NOT NULL DEFAULT 'Athlete',
                    created_at DATETIME NOT NULL,
                    last_seen_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_external_key ON users (external_key)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_email ON users (email)"))

    existing = conn.execute(text("SELECT id FROM users WHERE id = 1")).fetchone()
    if existing is None:
        now = datetime.now(UTC).isoformat()
        conn.execute(
            text(
                """
                INSERT INTO users (id, external_key, username, email, display_name, created_at, last_seen_at)
                VALUES (1, 'legacy-primary', 'athlete', NULL, 'Athlete', :now, :now)
                """
            ),
            {"now": now},
        )


def run_sqlite_migrations(engine: Engine) -> None:
    """Safely upgrade legacy single-user Crunch SQLite databases to multi-user without data loss."""
    if not str(engine.url).startswith("sqlite"):
        return

    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))

        has_legacy_profile = _table_exists(conn, "user_profile") and (
            "user_id" not in _table_cols(conn, "user_profile")
        )
        has_any_existing_data = any(
            _table_exists(conn, t)
            for t in ("user_profile", "weight_entries", "meal_logs", "scheduled_workouts")
        )
        if has_legacy_profile or has_any_existing_data:
            _ensure_legacy_user(conn)

        # 1. user_profile: id -> user_id (+ step_goal if missing)
        if _table_exists(conn, "user_profile"):
            cols = _table_cols(conn, "user_profile")
            if "step_goal" not in cols:
                conn.execute(
                    text("ALTER TABLE user_profile ADD COLUMN step_goal INTEGER DEFAULT 8000")
                )
                cols.add("step_goal")
            if "user_id" not in cols:
                conn.execute(
                    text(
                        """
                        CREATE TABLE user_profile_new (
                            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                            name VARCHAR(80) NOT NULL DEFAULT 'Athlete',
                            sex VARCHAR(16) NOT NULL DEFAULT 'male',
                            age INTEGER NOT NULL DEFAULT 32,
                            height_cm FLOAT NOT NULL DEFAULT 175.0,
                            weight_kg FLOAT NOT NULL DEFAULT 85.0,
                            goal_weight_kg FLOAT NOT NULL DEFAULT 77.0,
                            activity_level VARCHAR(24) NOT NULL DEFAULT 'light',
                            weekly_loss_kg FLOAT NOT NULL DEFAULT 0.5,
                            fitness_level VARCHAR(24) NOT NULL DEFAULT 'beginner',
                            available_equipment_json TEXT NOT NULL DEFAULT '["bodyweight", "dumbbells", "resistance_bands"]',
                            unit_system VARCHAR(16) NOT NULL DEFAULT 'imperial',
                            custom_calorie_target INTEGER,
                            step_goal INTEGER NOT NULL DEFAULT 8000,
                            updated_at DATETIME NOT NULL
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO user_profile_new (
                            user_id, name, sex, age, height_cm, weight_kg, goal_weight_kg,
                            activity_level, weekly_loss_kg, fitness_level, available_equipment_json,
                            unit_system, custom_calorie_target, step_goal, updated_at
                        )
                        SELECT
                            id, name, sex, age, height_cm, weight_kg, goal_weight_kg,
                            activity_level, weekly_loss_kg, fitness_level, available_equipment_json,
                            unit_system, custom_calorie_target, COALESCE(step_goal, 8000), updated_at
                        FROM user_profile
                        """
                    )
                )
                conn.execute(text("DROP TABLE user_profile"))
                conn.execute(text("ALTER TABLE user_profile_new RENAME TO user_profile"))

        # 2. weight_entries: add user_id
        if _table_exists(conn, "weight_entries"):
            cols = _table_cols(conn, "weight_entries")
            if "user_id" not in cols:
                conn.execute(
                    text("ALTER TABLE weight_entries ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_weight_entries_user_id ON weight_entries (user_id)"
                    )
                )

        # 3. meal_logs: add user_id & status
        if _table_exists(conn, "meal_logs"):
            cols = _table_cols(conn, "meal_logs")
            if "user_id" not in cols:
                conn.execute(
                    text("ALTER TABLE meal_logs ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
                )
                conn.execute(
                    text("CREATE INDEX IF NOT EXISTS ix_meal_logs_user_id ON meal_logs (user_id)")
                )
            if "status" not in cols:
                conn.execute(
                    text("ALTER TABLE meal_logs ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'logged'")
                )
                conn.execute(
                    text("CREATE INDEX IF NOT EXISTS ix_meal_logs_status ON meal_logs (status)")
                )

        # 4. exercises: add video_url & user_id, copy existing selections into user_exercise_preferences
        if _table_exists(conn, "exercises"):
            cols = _table_cols(conn, "exercises")
            if "video_url" not in cols:
                conn.execute(text("ALTER TABLE exercises ADD COLUMN video_url VARCHAR(500)"))
            if "user_id" not in cols:
                conn.execute(text("ALTER TABLE exercises ADD COLUMN user_id INTEGER"))
                conn.execute(text("UPDATE exercises SET user_id = 1 WHERE is_custom = 1"))
                conn.execute(
                    text("CREATE INDEX IF NOT EXISTS ix_exercises_user_id ON exercises (user_id)")
                )
                if not _table_exists(conn, "user_exercise_preferences"):
                    conn.execute(
                        text(
                            """
                            CREATE TABLE user_exercise_preferences (
                                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                                exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
                                is_selected BOOLEAN NOT NULL DEFAULT 1,
                                video_url VARCHAR(500),
                                PRIMARY KEY (user_id, exercise_id)
                            )
                            """
                        )
                    )
                conn.execute(
                    text(
                        """
                        INSERT OR IGNORE INTO user_exercise_preferences (user_id, exercise_id, is_selected, video_url)
                        SELECT 1, id, is_selected, video_url FROM exercises
                        """
                    )
                )

        # 5. day_preferences: rebuild with composite PK (user_id, day_of_week)
        if _table_exists(conn, "day_preferences"):
            cols = _table_cols(conn, "day_preferences")
            if "user_id" not in cols:
                conn.execute(
                    text(
                        """
                        CREATE TABLE day_preferences_new (
                            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            day_of_week INTEGER NOT NULL,
                            intensity VARCHAR(16) NOT NULL DEFAULT 'moderate',
                            preferred_focus VARCHAR(24) NOT NULL DEFAULT 'balanced',
                            PRIMARY KEY (user_id, day_of_week)
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO day_preferences_new (user_id, day_of_week, intensity, preferred_focus)
                        SELECT 1, day_of_week, intensity, preferred_focus FROM day_preferences
                        """
                    )
                )
                conn.execute(text("DROP TABLE day_preferences"))
                conn.execute(text("ALTER TABLE day_preferences_new RENAME TO day_preferences"))

        # 6. scheduled_workouts: add user_id
        if _table_exists(conn, "scheduled_workouts"):
            cols = _table_cols(conn, "scheduled_workouts")
            if "user_id" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE scheduled_workouts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1"
                    )
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_scheduled_workouts_user_id ON scheduled_workouts (user_id)"
                    )
                )

        # 7. google_health_connection: id -> user_id + paired device metadata columns
        if _table_exists(conn, "google_health_connection"):
            cols = _table_cols(conn, "google_health_connection")
            if "user_id" not in cols:
                conn.execute(
                    text(
                        """
                        CREATE TABLE google_health_connection_new (
                            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                            access_token TEXT NOT NULL,
                            refresh_token TEXT,
                            token_expires_at DATETIME,
                            scopes TEXT NOT NULL DEFAULT '',
                            watch_device_name VARCHAR(120),
                            watch_last_synced_at DATETIME,
                            watch_battery_level INTEGER,
                            connected_at DATETIME NOT NULL,
                            last_synced_at DATETIME,
                            last_sync_error TEXT
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO google_health_connection_new (
                            user_id, access_token, refresh_token, token_expires_at,
                            scopes, connected_at, last_synced_at, last_sync_error
                        )
                        SELECT
                            id, access_token, refresh_token, token_expires_at,
                            scopes, connected_at, last_synced_at, last_sync_error
                        FROM google_health_connection
                        """
                    )
                )
                conn.execute(text("DROP TABLE google_health_connection"))
                conn.execute(
                    text(
                        "ALTER TABLE google_health_connection_new RENAME TO google_health_connection"
                    )
                )
                cols = _table_cols(conn, "google_health_connection")

            if "watch_device_name" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE google_health_connection ADD COLUMN watch_device_name VARCHAR(120)"
                    )
                )
            if "watch_last_synced_at" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE google_health_connection ADD COLUMN watch_last_synced_at DATETIME"
                    )
                )
            if "watch_battery_level" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE google_health_connection ADD COLUMN watch_battery_level INTEGER"
                    )
                )

        # 8. daily_health_metrics: add calories_burned & rebuild with composite PK (user_id, metric_date)
        if _table_exists(conn, "daily_health_metrics"):
            cols = _table_cols(conn, "daily_health_metrics")
            if "calories_burned" not in cols:
                conn.execute(
                    text("ALTER TABLE daily_health_metrics ADD COLUMN calories_burned INTEGER")
                )
            if "user_id" not in cols:
                conn.execute(
                    text(
                        """
                        CREATE TABLE daily_health_metrics_new (
                            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            metric_date VARCHAR(10) NOT NULL,
                            steps INTEGER,
                            avg_heart_rate INTEGER,
                            min_heart_rate INTEGER,
                            max_heart_rate INTEGER,
                            resting_heart_rate INTEGER,
                            calories_burned INTEGER,
                            source VARCHAR(24) NOT NULL DEFAULT 'google_health',
                            synced_at DATETIME NOT NULL,
                            PRIMARY KEY (user_id, metric_date)
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO daily_health_metrics_new (
                            user_id, metric_date, steps, avg_heart_rate, min_heart_rate,
                            max_heart_rate, resting_heart_rate, calories_burned, source, synced_at
                        )
                        SELECT
                            1, metric_date, steps, avg_heart_rate, min_heart_rate,
                            max_heart_rate, resting_heart_rate, calories_burned, source, synced_at
                        FROM daily_health_metrics
                        """
                    )
                )
                conn.execute(text("DROP TABLE daily_health_metrics"))
                conn.execute(
                    text("ALTER TABLE daily_health_metrics_new RENAME TO daily_health_metrics")
                )

        conn.execute(text("PRAGMA foreign_keys=ON"))
