from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..config import settings
from ..models import DailyHealthMetric, GoogleHealthConnection

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
HEALTH_API_BASE = "https://health.googleapis.com/v4"

GOOGLE_HEALTH_ACTIVITY_SCOPE = (
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly"
)
GOOGLE_HEALTH_METRICS_SCOPE = (
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly"
)
GOOGLE_HEALTH_SETTINGS_SCOPE = (
    "https://www.googleapis.com/auth/googlehealth.settings.readonly"
)

GOOGLE_HEALTH_SCOPES = [
    GOOGLE_HEALTH_ACTIVITY_SCOPE,
    GOOGLE_HEALTH_METRICS_SCOPE,
    GOOGLE_HEALTH_SETTINGS_SCOPE,
]

REAUTH_REQUIRED_DETAIL = (
    "Google Health authorization expired or was revoked. "
    "Please reconnect Google Health to resume watch syncing."
)

# Short-lived in-memory CSRF state store (state -> (expires_at, redirect_uri, user_id))
_PENDING_STATES: dict[str, tuple[datetime, str, int]] = {}


class GoogleHealthReauthRequiredError(Exception):
    """Raised when Google rejects the stored OAuth grant (e.g. invalid_grant)."""


def is_google_health_configured() -> bool:
    return bool(settings.google_health_client_id and settings.google_health_client_secret)


def has_device_scope(conn: GoogleHealthConnection | None) -> bool:
    if conn is None or not conn.scopes:
        return False
    return GOOGLE_HEALTH_SETTINGS_SCOPE in conn.scopes.split()


def needs_reauth(conn: GoogleHealthConnection | None) -> bool:
    if conn is None:
        return False
    if conn.refresh_token:
        return False
    if not conn.access_token:
        return True
    exp = conn.token_expires_at
    if exp is None:
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    return exp <= datetime.now(UTC) + timedelta(seconds=30)


def create_oauth_state(redirect_uri: str, user_id: int) -> str:
    now = datetime.now(UTC)
    expired = [k for k, (exp, _, _) in _PENDING_STATES.items() if exp < now]
    for k in expired:
        _PENDING_STATES.pop(k, None)

    state = secrets.token_urlsafe(24)
    _PENDING_STATES[state] = (now + timedelta(minutes=15), redirect_uri, user_id)
    return state


def consume_oauth_state(state: str) -> tuple[str, int] | None:
    entry = _PENDING_STATES.pop(state, None)
    if entry is None:
        return None
    expires_at, redirect_uri, user_id = entry
    if expires_at < datetime.now(UTC):
        return None
    return redirect_uri, user_id


def build_auth_url(redirect_uri: str, user_id: int) -> tuple[str, str]:
    if not is_google_health_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Google Health OAuth is not configured on the server. "
                "Set GOOGLE_HEALTH_CLIENT_ID and GOOGLE_HEALTH_CLIENT_SECRET in .env."
            ),
        )
    state = create_oauth_state(redirect_uri, user_id)
    params = {
        "client_id": settings.google_health_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_HEALTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        # Google Health API rejects tokens that include non-Health OAuth scopes
        # (DISALLOWED_OAUTH_SCOPES), so never merge previously granted scopes from
        # other OAuth clients sharing the same Google Cloud project.
        "include_granted_scopes": "false",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}", state


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict[str, Any]:
    with httpx.Client(timeout=20.0) as client:
        res = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_health_client_id,
                "client_secret": settings.google_health_client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    if res.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"Google OAuth token exchange failed ({res.status_code}): {res.text[:300]}",
        )
    return res.json()


def _extract_google_api_error_message(res: Any) -> str:
    try:
        payload = res.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                msg = err.get("message")
                status = err.get("status")
                detail_parts: list[str] = []
                details = err.get("details")
                if isinstance(details, list):
                    for item in details:
                        if not isinstance(item, dict):
                            continue
                        reason = item.get("reason")
                        meta = item.get("metadata")
                        if reason:
                            detail_parts.append(str(reason))
                        if isinstance(meta, dict) and meta:
                            meta_str = ", ".join(f"{k}={v}" for k, v in meta.items())
                            detail_parts.append(f"({meta_str})")
                base = f"{status}: {msg}" if (msg and status) else (str(msg) if msg else "")
                if detail_parts:
                    extra = " ".join(detail_parts)
                    return f"{base} [{extra}]" if base else extra
                if base:
                    return base
            elif isinstance(err, str):
                desc = payload.get("error_description")
                return f"{err}: {desc}" if desc else err
    except Exception:
        pass
    return str(getattr(res, "text", "") or "").strip()[:240]


def _format_google_403_warning(
    label: str, res: Any, required_scope: str, granted_scopes: set[str]
) -> str:
    api_msg = _extract_google_api_error_message(res)
    lower_msg = api_msg.lower()
    if (
        (granted_scopes and required_scope not in granted_scopes)
        or "insufficient authentication scopes" in lower_msg
        or "access_token_scope_insufficient" in lower_msg
    ):
        return (
            f"{label} permission not granted — click Reconnect and check all permissions "
            f"(Select all) on the Google consent screen."
        )
    if "disallowed oauth scope" in lower_msg or "disallowed_oauth_scopes" in lower_msg:
        non_health = sorted(
            s for s in granted_scopes if not s.startswith("https://www.googleapis.com/auth/googlehealth.")
        )
        if non_health:
            return (
                f"{label} blocked (403): token contains non-Health scope(s) "
                f"({', '.join(non_health)}). Click Reconnect to request Health-only scopes."
            )
    if api_msg:
        return f"{label} permission denied (403): {api_msg}"
    return f"{label} permission not granted."


def _is_invalid_grant_response(res: Any) -> bool:
    try:
        payload = res.json()
        if isinstance(payload, dict) and str(payload.get("error", "")).lower() == "invalid_grant":
            return True
    except Exception:
        pass
    return "invalid_grant" in str(getattr(res, "text", "") or "").lower()


def _mark_reauth_required(db: Session, conn: GoogleHealthConnection) -> None:
    conn.access_token = ""
    conn.refresh_token = None
    conn.token_expires_at = None
    conn.last_sync_error = REAUTH_REQUIRED_DETAIL
    db.commit()


def refresh_access_token(refresh_token: str) -> dict[str, Any]:
    with httpx.Client(timeout=20.0) as client:
        res = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "refresh_token": refresh_token,
                "client_id": settings.google_health_client_id,
                "client_secret": settings.google_health_client_secret,
                "grant_type": "refresh_token",
            },
        )
    if res.status_code != 200:
        if _is_invalid_grant_response(res):
            raise GoogleHealthReauthRequiredError(REAUTH_REQUIRED_DETAIL)
        raise HTTPException(
            status_code=502,
            detail=f"Google OAuth token refresh failed ({res.status_code}): {res.text[:300]}",
        )
    return res.json()


def save_connection_tokens(
    db: Session, user_id: int, token_data: dict[str, Any]
) -> GoogleHealthConnection:
    conn = db.get(GoogleHealthConnection, user_id)
    expires_in = int(token_data.get("expires_in", 3600))
    expires_at = datetime.now(UTC) + timedelta(seconds=max(60, expires_in - 60))

    if conn is None:
        conn = GoogleHealthConnection(
            user_id=user_id,
            access_token=token_data["access_token"],
            refresh_token=token_data.get("refresh_token"),
            token_expires_at=expires_at,
            scopes=str(token_data["scope"] or "") if "scope" in token_data else " ".join(GOOGLE_HEALTH_SCOPES),
            connected_at=datetime.now(UTC),
            last_sync_error=None,
        )
        db.add(conn)
    else:
        conn.access_token = token_data["access_token"]
        if token_data.get("refresh_token"):
            conn.refresh_token = token_data["refresh_token"]
        conn.token_expires_at = expires_at
        if "scope" in token_data:
            conn.scopes = str(token_data["scope"] or "")
        conn.last_sync_error = None

    db.commit()
    db.refresh(conn)
    return conn


def _ensure_valid_access_token(
    db: Session, conn: GoogleHealthConnection, *, force_refresh: bool = False
) -> str:
    now = datetime.now(UTC)
    exp = conn.token_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)

    if (
        not force_refresh
        and conn.access_token
        and exp is not None
        and exp > now + timedelta(seconds=30)
    ):
        return conn.access_token

    if not conn.refresh_token:
        _mark_reauth_required(db, conn)
        raise HTTPException(status_code=401, detail=REAUTH_REQUIRED_DETAIL)

    try:
        token_data = refresh_access_token(conn.refresh_token)
    except GoogleHealthReauthRequiredError as exc:
        _mark_reauth_required(db, conn)
        raise HTTPException(status_code=401, detail=REAUTH_REQUIRED_DETAIL) from exc
    except httpx.HTTPError as exc:
        conn.last_sync_error = f"Network error refreshing Google Health token: {exc}"
        db.commit()
        raise HTTPException(status_code=502, detail=conn.last_sync_error) from exc
    except HTTPException as exc:
        conn.last_sync_error = str(exc.detail)
        db.commit()
        raise

    save_connection_tokens(db, conn.user_id, token_data)
    return conn.access_token


def _civil_date_obj(d: date) -> dict[str, Any]:
    return {
        "date": {
            "year": d.year,
            "month": d.month,
            "day": d.day,
        },
        "time": {
            "hours": 0,
            "minutes": 0,
            "seconds": 0,
            "nanos": 0,
        },
    }


def _extract_points(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("rollupDataPoints", "dailyRollUps", "dailyRollUpDataPoints", "dataPoints"):
        pts = payload.get(key)
        if isinstance(pts, list):
            return pts
    return []


def _extract_date_str(point: dict[str, Any]) -> str | None:
    # Handle civilStartTime, start, range.start, interval.start, date, and nested date dicts
    rng = point.get("range") or point.get("interval") or {}
    rhr = (
        point.get("dailyRestingHeartRate")
        if isinstance(point.get("dailyRestingHeartRate"), dict)
        else {}
    )
    candidates = [
        point.get("civilStartTime"),
        point.get("start"),
        rng.get("start") if isinstance(rng, dict) else None,
        point.get("date"),
        rhr.get("date"),
    ]
    for start in candidates:
        if isinstance(start, dict):
            date_part = start.get("date") if isinstance(start.get("date"), dict) else start
            if all(k in date_part for k in ("year", "month", "day")):
                return (
                    f"{int(date_part['year']):04d}-"
                    f"{int(date_part['month']):02d}-"
                    f"{int(date_part['day']):02d}"
                )

    for candidate in (
        point.get("startTime"),
        rng.get("startTime") if isinstance(rng, dict) else None,
        point.get("civilDate"),
        point.get("date"),
    ):
        if isinstance(candidate, str) and len(candidate) >= 10:
            return candidate[:10]
    return None


def _to_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def _parse_steps_rollup(payload: dict[str, Any]) -> dict[str, int]:
    results: dict[str, int] = {}
    for pt in _extract_points(payload):
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        steps_obj = pt.get("steps") or pt.get("stepsRollupValue") or {}
        if not isinstance(steps_obj, dict):
            continue
        raw = steps_obj.get("countSum")
        if raw is None:
            raw = steps_obj.get("count")
        count = _to_int(raw)
        if count is not None:
            results[d_str] = count
    return results


def _parse_heart_rate_rollup(payload: dict[str, Any]) -> dict[str, dict[str, int | None]]:
    results: dict[str, dict[str, int | None]] = {}
    for pt in _extract_points(payload):
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        hr_obj = pt.get("heartRate") or pt.get("heartRateRollupValue") or {}
        if not isinstance(hr_obj, dict):
            continue
        avg_bpm = _to_int(
            hr_obj.get("averageBpm")
            or hr_obj.get("avgBpm")
            or hr_obj.get("beatsPerMinuteAvg")
            or hr_obj.get("beatsPerMinuteAverage")
        )
        min_bpm = _to_int(
            hr_obj.get("minBpm")
            or hr_obj.get("beatsPerMinuteMin")
            or hr_obj.get("beatsPerMinuteMinimum")
        )
        max_bpm = _to_int(
            hr_obj.get("maxBpm")
            or hr_obj.get("beatsPerMinuteMax")
            or hr_obj.get("beatsPerMinuteMaximum")
        )
        if avg_bpm is not None or min_bpm is not None or max_bpm is not None:
            results[d_str] = {
                "avg_heart_rate": avg_bpm,
                "min_heart_rate": min_bpm,
                "max_heart_rate": max_bpm,
            }
    return results


def _parse_total_calories_rollup(payload: dict[str, Any]) -> dict[str, int]:
    results: dict[str, int] = {}
    for pt in _extract_points(payload):
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        cal_obj = pt.get("totalCalories") or pt.get("totalCaloriesRollupValue") or {}
        if not isinstance(cal_obj, dict):
            continue
        kcal = _to_int(
            cal_obj.get("kcalSum")
            if "kcalSum" in cal_obj
            else (cal_obj.get("caloriesSum") or cal_obj.get("kcal") or cal_obj.get("value"))
        )
        if kcal is not None:
            results[d_str] = kcal
    return results


def _parse_resting_heart_rate(payload: dict[str, Any]) -> dict[str, int]:
    results: dict[str, int] = {}
    for pt in _extract_points(payload):
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        rhr_obj = pt.get("dailyRestingHeartRate") or pt.get("restingHeartRate") or {}
        if isinstance(rhr_obj, dict):
            bpm = _to_int(rhr_obj.get("beatsPerMinute") or rhr_obj.get("bpm"))
            if bpm is not None:
                results[d_str] = bpm
    return results


def estimate_daily_burn(
    metric: DailyHealthMetric,
    weight_kg: float,
    height_cm: float,
    bmr: int,
    now_local: datetime | None = None,
) -> tuple[int | None, int | None, str]:
    """Return (estimated_active_calories, estimated_total_calories, source) from watch data."""
    now_dt = now_local or datetime.now()
    today_iso = now_dt.date().isoformat()
    if metric.metric_date == today_iso:
        elapsed_hours = max(0.5, now_dt.hour + (now_dt.minute / 60.0))
        elapsed_bmr = round(bmr * (elapsed_hours / 24.0))
    else:
        elapsed_bmr = bmr

    # 1. Best source: direct total-calories from Google Health / watch (includes BMR + HR/activity)
    if metric.calories_burned is not None and metric.calories_burned > 0:
        active = max(0, metric.calories_burned - elapsed_bmr)
        return active, metric.calories_burned, "watch_total"

    # 2. Fallback: estimate active calories from watch steps + heart rate + user physique
    if metric.steps is not None and metric.steps > 0:
        # Stride length ~ 0.415 * height; walking net cost ~ 0.72 kcal / kg / km
        stride_km = (max(120.0, height_cm) * 0.415) / 100000.0
        active_kcal = metric.steps * stride_km * max(35.0, weight_kg) * 0.72

        # Apply modest HR elevation adjustment when watch reports avg HR above resting HR
        if (
            metric.avg_heart_rate is not None
            and metric.resting_heart_rate is not None
            and metric.avg_heart_rate > metric.resting_heart_rate + 8
        ):
            hr_delta = metric.avg_heart_rate - metric.resting_heart_rate
            hr_boost = min(1.25, 1.0 + max(0.0, (hr_delta - 8) * 0.008))
            active_kcal *= hr_boost

        active_int = round(active_kcal)
        return active_int, elapsed_bmr + active_int, "steps_and_hr"

    # 3. If only resting/average HR exists for today, still show elapsed basal estimate if HR exists
    if metric.avg_heart_rate is not None or metric.resting_heart_rate is not None:
        return 0, elapsed_bmr, "basal_only"

    return None, None, "none"


def _parse_rfc3339_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_paired_devices(
    payload: dict[str, Any],
) -> tuple[str | None, datetime | None, int | None]:
    """Return (device_name, latest_watch_sync_utc, battery_level) from pairedDevices response."""
    devices = payload.get("pairedDevices")
    if not isinstance(devices, list):
        return None, None, None

    best_name: str | None = None
    best_sync: datetime | None = None
    best_battery: int | None = None

    for dev in devices:
        if not isinstance(dev, dict):
            continue
        sync_dt = _parse_rfc3339_utc(dev.get("lastSyncTime"))
        name_raw = (
            dev.get("deviceVersion")
            or dev.get("displayName")
            or dev.get("model")
            or dev.get("deviceType")
        )
        name = str(name_raw).strip() if name_raw else None
        battery = _to_int(dev.get("batteryLevel"))
        if battery is not None and not (0 <= battery <= 100):
            battery = None

        if sync_dt is not None and (best_sync is None or sync_dt > best_sync):
            best_sync = sync_dt
            best_name = name
            best_battery = battery
        elif best_sync is None and best_name is None and name is not None:
            best_name = name
            best_battery = battery

    return best_name, best_sync, best_battery


def sync_google_health(
    db: Session, user_id: int, days: int = 7
) -> list[DailyHealthMetric]:
    """Fetch recent daily steps, heart rate, and paired device sync time from Google Health API v4."""
    conn = db.get(GoogleHealthConnection, user_id)
    if conn is None:
        raise HTTPException(status_code=400, detail="Google Health is not connected.")

    access_token = _ensure_valid_access_token(db, conn)
    clamped_days = max(1, min(14, days))
    today = date.today()
    start_day = today - timedelta(days=clamped_days - 1)
    end_day_exclusive = today + timedelta(days=1)

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    rollup_body = {
        "range": {
            "start": _civil_date_obj(start_day),
            "end": _civil_date_obj(end_day_exclusive),
        },
        "windowSizeDays": 1,
        "pageSize": clamped_days,
    }

    steps_by_date: dict[str, int] = {}
    hr_by_date: dict[str, dict[str, int | None]] = {}
    rhr_by_date: dict[str, int] = {}
    calories_by_date: dict[str, int] = {}
    warnings: list[str] = []
    watch_device_name: str | None = None
    watch_last_synced_at: datetime | None = None
    watch_battery_level: int | None = None

    try:
        with httpx.Client(timeout=20.0) as client:
            # 1. Steps dailyRollUp
            steps_res = client.post(
                f"{HEALTH_API_BASE}/users/me/dataTypes/steps/dataPoints:dailyRollUp",
                headers=headers,
                json=rollup_body,
            )
            if steps_res.status_code == 401:
                access_token = _ensure_valid_access_token(db, conn, force_refresh=True)
                headers["Authorization"] = f"Bearer {access_token}"
                steps_res = client.post(
                    f"{HEALTH_API_BASE}/users/me/dataTypes/steps/dataPoints:dailyRollUp",
                    headers=headers,
                    json=rollup_body,
                )
                if steps_res.status_code == 401:
                    _mark_reauth_required(db, conn)
                    raise HTTPException(status_code=401, detail=REAUTH_REQUIRED_DETAIL)

            granted_scopes = set((conn.scopes or "").split())

            if steps_res.status_code == 200:
                steps_by_date = _parse_steps_rollup(steps_res.json())
            elif steps_res.status_code == 403:
                warnings.append(
                    _format_google_403_warning(
                        "Steps", steps_res, GOOGLE_HEALTH_ACTIVITY_SCOPE, granted_scopes
                    )
                )
            else:
                warnings.append(f"Steps API returned {steps_res.status_code}: {steps_res.text[:160]}")

            # 2. Heart rate dailyRollUp
            hr_res = client.post(
                f"{HEALTH_API_BASE}/users/me/dataTypes/heart-rate/dataPoints:dailyRollUp",
                headers=headers,
                json=rollup_body,
            )
            if hr_res.status_code == 401:
                _mark_reauth_required(db, conn)
                raise HTTPException(status_code=401, detail=REAUTH_REQUIRED_DETAIL)
            if hr_res.status_code == 200:
                hr_by_date = _parse_heart_rate_rollup(hr_res.json())
            elif hr_res.status_code == 403:
                warnings.append(
                    _format_google_403_warning(
                        "Heart rate", hr_res, GOOGLE_HEALTH_METRICS_SCOPE, granted_scopes
                    )
                )
            else:
                warnings.append(f"Heart rate API returned {hr_res.status_code}: {hr_res.text[:160]}")

            # 3. Total calories dailyRollUp (best-effort)
            cal_res = client.post(
                f"{HEALTH_API_BASE}/users/me/dataTypes/total-calories/dataPoints:dailyRollUp",
                headers=headers,
                json=rollup_body,
            )
            if cal_res.status_code == 200:
                calories_by_date = _parse_total_calories_rollup(cal_res.json())

            # 4. Daily resting heart rate (best-effort)
            rhr_res = client.get(
                f"{HEALTH_API_BASE}/users/me/dataTypes/daily-resting-heart-rate/dataPoints",
                headers=headers,
                params={"pageSize": clamped_days},
            )
            if rhr_res.status_code == 200:
                rhr_by_date = _parse_resting_heart_rate(rhr_res.json())

            # 5. Paired watch / tracker metadata (best-effort; requires settings.readonly scope)
            dev_res = client.get(
                f"{HEALTH_API_BASE}/users/me/pairedDevices",
                headers=headers,
            )
            if dev_res.status_code == 200:
                (
                    watch_device_name,
                    watch_last_synced_at,
                    watch_battery_level,
                ) = _parse_paired_devices(dev_res.json())
    except httpx.HTTPError as exc:
        conn.last_sync_error = f"Network error syncing Google Health: {exc}"
        db.commit()
        raise HTTPException(status_code=502, detail=conn.last_sync_error) from exc

    all_dates = sorted(
        set(steps_by_date) | set(hr_by_date) | set(rhr_by_date) | set(calories_by_date)
    )
    now = datetime.now(UTC)
    upserted: list[DailyHealthMetric] = []

    for d_str in all_dates:
        row = db.get(DailyHealthMetric, (user_id, d_str))
        if row is None:
            row = DailyHealthMetric(
                user_id=user_id, metric_date=d_str, source="google_health"
            )
            db.add(row)
        if d_str in steps_by_date:
            row.steps = steps_by_date[d_str]
        if d_str in hr_by_date:
            row.avg_heart_rate = hr_by_date[d_str]["avg_heart_rate"]
            row.min_heart_rate = hr_by_date[d_str]["min_heart_rate"]
            row.max_heart_rate = hr_by_date[d_str]["max_heart_rate"]
        if d_str in rhr_by_date:
            row.resting_heart_rate = rhr_by_date[d_str]
        if d_str in calories_by_date:
            row.calories_burned = calories_by_date[d_str]
        row.source = "google_health"
        row.synced_at = now
        upserted.append(row)

    if watch_device_name is not None:
        conn.watch_device_name = watch_device_name
    if watch_last_synced_at is not None:
        conn.watch_last_synced_at = watch_last_synced_at
    if watch_battery_level is not None:
        conn.watch_battery_level = watch_battery_level

    conn.last_synced_at = now
    conn.last_sync_error = "; ".join(warnings) if warnings else None
    db.commit()

    if warnings and not all_dates:
        raise HTTPException(status_code=502, detail=conn.last_sync_error)

    return upserted
