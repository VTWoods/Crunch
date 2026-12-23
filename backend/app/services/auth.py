from __future__ import annotations

import threading
from datetime import UTC, date, datetime

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import ScheduledWorkout, User
from .exercise_catalog import ensure_user_initialized
from .scheduler import generate_weekly_schedule, monday_of_week

LEGACY_EXTERNAL_KEY = "legacy-primary"
_USER_PROVISION_LOCK = threading.Lock()


def _first_header(request: Request, names: tuple[str, ...]) -> str | None:
    for name in names:
        val = request.headers.get(name)
        if val and val.strip():
            return val.strip()
    return None


def extract_proxy_identity(request: Request) -> tuple[str, str, str | None, str] | None:
    """Extract (external_key, username, email, display_name) from Caddy/Tinyauth OAuth headers."""
    email = _first_header(
        request, ("remote-email", "x-forwarded-email", "x-auth-request-email")
    )
    username = _first_header(
        request,
        ("remote-user", "x-forwarded-user", "x-auth-request-user", "x-webauth-user"),
    )
    display_name = _first_header(request, ("remote-name", "x-forwarded-preferred-username"))

    if not email and not username:
        return None

    normalized_email = email.lower() if email else None
    resolved_username = username or (normalized_email.split("@", 1)[0] if normalized_email else "athlete")
    external_key = normalized_email or resolved_username.lower()
    resolved_name = display_name or resolved_username
    return external_key, resolved_username, normalized_email, resolved_name


def _initialize_new_user_state(db: Session, user: User) -> None:
    ensure_user_initialized(db, user.id, default_name=user.display_name)
    current_week = monday_of_week(date.today()).isoformat()
    existing = db.scalars(
        select(ScheduledWorkout.id)
        .where(
            ScheduledWorkout.user_id == user.id,
            ScheduledWorkout.week_start == current_week,
        )
        .limit(1)
    ).first()
    if existing is None:
        generate_weekly_schedule(db, user.id, current_week)


def resolve_or_create_user_by_identity(
    db: Session,
    identity: tuple[str, str, str | None, str] | None,
    *,
    auth_source: str = "caddy_oauth",
    require_identity: bool | None = None,
) -> tuple[User, str]:
    """Return (User, auth_source) from an extracted identity tuple or local fallback."""
    now = datetime.now(UTC)

    if identity is not None:
        external_key, username, email, display_name = identity
        # Fast path: existing user already provisioned
        user = db.scalars(select(User).where(User.external_key == external_key)).first()
        if user is not None:
            changed = False
            if user.username != username:
                user.username = username
                changed = True
            if email and user.email != email:
                user.email = email
                changed = True
            if display_name and user.display_name != display_name:
                user.display_name = display_name
                changed = True
            if changed:
                user.last_seen_at = now
                db.commit()
                db.refresh(user)
            return user, auth_source

        # Serialized provisioning path so concurrent initial page requests never race
        with _USER_PROVISION_LOCK:
            db.expire_all()
            user = db.scalars(select(User).where(User.external_key == external_key)).first()
            if user is None:
                total_users = db.scalar(select(func.count(User.id))) or 0
                legacy_user = (
                    db.scalars(select(User).where(User.external_key == LEGACY_EXTERNAL_KEY)).first()
                    if total_users == 1
                    else None
                )
                if legacy_user is not None:
                    legacy_user.external_key = external_key
                    legacy_user.username = username
                    legacy_user.email = email
                    legacy_user.display_name = display_name
                    legacy_user.last_seen_at = now
                    db.commit()
                    db.refresh(legacy_user)
                    user = legacy_user
                else:
                    user = User(
                        external_key=external_key,
                        username=username,
                        email=email,
                        display_name=display_name,
                        created_at=now,
                        last_seen_at=now,
                    )
                    db.add(user)
                    db.commit()
                    db.refresh(user)
            _initialize_new_user_state(db, user)
            return user, auth_source

    strict = (settings.auth_mode == "proxy_required") if require_identity is None else require_identity
    if strict:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in through Caddy OAuth (Tinyauth).",
        )

    # Local / proxy_optional mode: fall back to the primary local account
    with _USER_PROVISION_LOCK:
        user = db.scalars(select(User).order_by(User.id.asc()).limit(1)).first()
        if user is None:
            user = User(
                external_key=LEGACY_EXTERNAL_KEY,
                username="athlete",
                email=None,
                display_name="Athlete",
                created_at=now,
                last_seen_at=now,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        _initialize_new_user_state(db, user)
        return user, "local"


def resolve_or_create_user(request: Request, db: Session) -> tuple[User, str]:
    """Return (User, auth_source) where auth_source is 'caddy_oauth' or 'local'."""
    identity = extract_proxy_identity(request)
    return resolve_or_create_user_by_identity(db, identity, auth_source="caddy_oauth")


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user, auth_source = resolve_or_create_user(request, db)
    request.state.auth_source = auth_source
    return user
