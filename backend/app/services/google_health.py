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

GOOGLE_HEALTH_SCOPES = [
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
]

# Short-lived in-memory CSRF state store (state -> (expires_at, redirect_uri))
_PENDING_STATES: dict[str, tuple[datetime, str]] = {}


def is_google_health_configured() -> bool:
    return bool(settings.google_health_client_id and settings.google_health_client_secret)


def create_oauth_state(redirect_uri: str) -> str:
    now = datetime.now(UTC)
    expired = [k for k, (exp, _) in _PENDING_STATES.items() if exp < now]
    for k in expired:
        _PENDING_STATES.pop(k, None)

    state = secrets.token_urlsafe(24)
    _PENDING_STATES[state] = (now + timedelta(minutes=15), redirect_uri)
    return state


def consume_oauth_state(state: str) -> str | None:
    entry = _PENDING_STATES.pop(state, None)
    if entry is None:
        return None
    expires_at, redirect_uri = entry
    if expires_at < datetime.now(UTC):
        return None
    return redirect_uri


def build_auth_url(redirect_uri: str) -> tuple[str, str]:
    if not is_google_health_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Google Health OAuth is not configured on the server. "
                "Set GOOGLE_HEALTH_CLIENT_ID and GOOGLE_HEALTH_CLIENT_SECRET in .env."
            ),
        )
    state = create_oauth_state(redirect_uri)
    params = {
        "client_id": settings.google_health_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_HEALTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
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
        raise HTTPException(
            status_code=502,
            detail=f"Google OAuth token refresh failed ({res.status_code}): {res.text[:300]}",
        )
    return res.json()


def save_connection_tokens(db: Session, token_data: dict[str, Any]) -> GoogleHealthConnection:
    conn = db.get(GoogleHealthConnection, 1)
    expires_in = int(token_data.get("expires_in", 3600))
    expires_at = datetime.now(UTC) + timedelta(seconds=max(60, expires_in - 60))

    if conn is None:
        conn = GoogleHealthConnection(
            id=1,
            access_token=token_data["access_token"],
            refresh_token=token_data.get("refresh_token"),
            token_expires_at=expires_at,
            scopes=token_data.get("scope", " ".join(GOOGLE_HEALTH_SCOPES)),
            connected_at=datetime.now(UTC),
            last_sync_error=None,
        )
        db.add(conn)
    else:
        conn.access_token = token_data["access_token"]
        if token_data.get("refresh_token"):
            conn.refresh_token = token_data["refresh_token"]
        conn.token_expires_at = expires_at
        if token_data.get("scope"):
            conn.scopes = token_data["scope"]
        conn.last_sync_error = None

    db.commit()
    db.refresh(conn)
    return conn


def _ensure_valid_access_token(db: Session, conn: GoogleHealthConnection) -> str:
    now = datetime.now(UTC)
    exp = conn.token_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)

    if exp is not None and exp > now + timedelta(seconds=30):
        return conn.access_token

    if not conn.refresh_token:
        raise HTTPException(
            status_code=401,
            detail="Google Health access token expired and no refresh token is stored. Please reconnect.",
        )

    token_data = refresh_access_token(conn.refresh_token)
    save_connection_tokens(db, token_data)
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


def _extract_date_str(point: dict[str, Any]) -> str | None:
    # Handle CivilTimeInterval range.start = {"date": {"year", "month", "day"}} or flat date dict
    rng = point.get("range") or point.get("interval") or {}
    rhr = point.get("dailyRestingHeartRate") if isinstance(point.get("dailyRestingHeartRate"), dict) else {}
    start = rng.get("start") or point.get("date") or rhr.get("date")
    if isinstance(start, dict):
        date_part = start.get("date") if isinstance(start.get("date"), dict) else start
        if all(k in date_part for k in ("year", "month", "day")):
            return (
                f"{int(date_part['year']):04d}-"
                f"{int(date_part['month']):02d}-"
                f"{int(date_part['day']):02d}"
            )

    for candidate in (
        rng.get("startTime"),
        point.get("startTime"),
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
    points = payload.get("dailyRollUpDataPoints") or payload.get("dataPoints") or []
    for pt in points:
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        steps_obj = pt.get("steps") or pt.get("stepsRollupValue") or {}
        count = _to_int(
            steps_obj.get("countSum")
            if isinstance(steps_obj, dict) and "countSum" in steps_obj
            else (
                steps_obj.get("count")
                if isinstance(steps_obj, dict)
                else None
            )
        )
        if count is not None:
            results[d_str] = count
    return results


def _parse_heart_rate_rollup(payload: dict[str, Any]) -> dict[str, dict[str, int | None]]:
    results: dict[str, dict[str, int | None]] = {}
    points = payload.get("dailyRollUpDataPoints") or payload.get("dataPoints") or []
    for pt in points:
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        hr_obj = pt.get("heartRate") or pt.get("heartRateRollupValue") or {}
        if not isinstance(hr_obj, dict):
            continue
        avg_bpm = _to_int(hr_obj.get("averageBpm") or hr_obj.get("beatsPerMinuteAvg"))
        min_bpm = _to_int(hr_obj.get("minBpm") or hr_obj.get("beatsPerMinuteMin"))
        max_bpm = _to_int(hr_obj.get("maxBpm") or hr_obj.get("beatsPerMinuteMax"))
        if avg_bpm is not None or min_bpm is not None or max_bpm is not None:
            results[d_str] = {
                "avg_heart_rate": avg_bpm,
                "min_heart_rate": min_bpm,
                "max_heart_rate": max_bpm,
            }
    return results


def _parse_resting_heart_rate(payload: dict[str, Any]) -> dict[str, int]:
    results: dict[str, int] = {}
    points = payload.get("dataPoints") or payload.get("dailyRollUpDataPoints") or []
    for pt in points:
        d_str = _extract_date_str(pt)
        if not d_str:
            continue
        rhr_obj = pt.get("dailyRestingHeartRate") or pt.get("restingHeartRate") or {}
        if isinstance(rhr_obj, dict):
            bpm = _to_int(rhr_obj.get("beatsPerMinute") or rhr_obj.get("bpm"))
            if bpm is not None:
                results[d_str] = bpm
    return results


def sync_google_health(db: Session, days: int = 7) -> list[DailyHealthMetric]:
    """Fetch recent daily steps and heart rate from Google Health API v4 and upsert locally."""
    conn = db.get(GoogleHealthConnection, 1)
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
    warnings: list[str] = []

    try:
        with httpx.Client(timeout=20.0) as client:
            # 1. Steps dailyRollUp
            steps_res = client.post(
                f"{HEALTH_API_BASE}/users/me/dataTypes/steps/dataPoints:dailyRollUp",
                headers=headers,
                json=rollup_body,
            )
            if steps_res.status_code == 200:
                steps_by_date = _parse_steps_rollup(steps_res.json())
            elif steps_res.status_code == 403:
                warnings.append("Steps permission not granted.")
            else:
                warnings.append(f"Steps API returned {steps_res.status_code}: {steps_res.text[:160]}")

            # 2. Heart rate dailyRollUp
            hr_res = client.post(
                f"{HEALTH_API_BASE}/users/me/dataTypes/heart-rate/dataPoints:dailyRollUp",
                headers=headers,
                json=rollup_body,
            )
            if hr_res.status_code == 200:
                hr_by_date = _parse_heart_rate_rollup(hr_res.json())
            elif hr_res.status_code == 403:
                warnings.append("Heart rate permission not granted.")
            else:
                warnings.append(f"Heart rate API returned {hr_res.status_code}: {hr_res.text[:160]}")

            # 3. Daily resting heart rate (best-effort)
            rhr_res = client.get(
                f"{HEALTH_API_BASE}/users/me/dataTypes/daily-resting-heart-rate/dataPoints",
                headers=headers,
                params={"pageSize": clamped_days},
            )
            if rhr_res.status_code == 200:
                rhr_by_date = _parse_resting_heart_rate(rhr_res.json())
    except httpx.HTTPError as exc:
        conn.last_sync_error = f"Network error syncing Google Health: {exc}"
        db.commit()
        raise HTTPException(status_code=502, detail=conn.last_sync_error) from exc

    all_dates = sorted(set(steps_by_date) | set(hr_by_date) | set(rhr_by_date))
    now = datetime.now(UTC)
    upserted: list[DailyHealthMetric] = []

    for d_str in all_dates:
        row = db.get(DailyHealthMetric, d_str)
        if row is None:
            row = DailyHealthMetric(metric_date=d_str, source="google_health")
            db.add(row)
        if d_str in steps_by_date:
            row.steps = steps_by_date[d_str]
        if d_str in hr_by_date:
            row.avg_heart_rate = hr_by_date[d_str]["avg_heart_rate"]
            row.min_heart_rate = hr_by_date[d_str]["min_heart_rate"]
            row.max_heart_rate = hr_by_date[d_str]["max_heart_rate"]
        if d_str in rhr_by_date:
            row.resting_heart_rate = rhr_by_date[d_str]
        row.source = "google_health"
        row.synced_at = now
        upserted.append(row)

    conn.last_synced_at = now
    conn.last_sync_error = "; ".join(warnings) if warnings else None
    db.commit()

    if warnings and not all_dates:
        raise HTTPException(status_code=502, detail=conn.last_sync_error)

    return upserted
