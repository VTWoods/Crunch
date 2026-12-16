from __future__ import annotations

import base64
import io
import os
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from google import genai
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import MealLog
from ..schemas import AnalyzePhotoResponse, FoodPhotoEstimate

MAX_IMAGE_EDGE = 1600
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def optimize_and_store_image(raw_bytes: bytes, uploads_dir: Path) -> tuple[bytes, str]:
    """Normalize EXIF rotation, downscale for fast AI vision, save JPEG, and return bytes + filename."""
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 15 MB limit.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")

            if max(img.size) > MAX_IMAGE_EDGE:
                img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=84, optimize=True)
            jpeg_bytes = buf.getvalue()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Could not decode image. Please upload a valid JPEG, PNG, or WebP photo.",
        ) from exc

    filename = f"meal_{uuid.uuid4().hex[:14]}.jpg"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    (uploads_dir / filename).write_bytes(jpeg_bytes)
    return jpeg_bytes, filename


def analyze_food_photo(
    raw_bytes: bytes,
    meal_type: str = "lunch",
    user_note: str | None = None,
) -> AnalyzePhotoResponse:
    """Estimate calories and macronutrients from a food photo using Gemini Interactions API."""
    if not settings.gemini_api_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "GEMINI_API_KEY is not configured on the server. "
                "Set GEMINI_API_KEY in your environment to enable food photo calorie estimation."
            ),
        )

    jpeg_bytes, filename = optimize_and_store_image(raw_bytes, settings.uploads_dir)
    b64_image = base64.b64encode(jpeg_bytes).decode("utf-8")

    note_block = f"\nAdditional context from user: {user_note.strip()}" if user_note and user_note.strip() else ""
    prompt = (
        "You are a precise registered dietitian analyzing a photo of a meal the user is about to eat.\n"
        f"Meal slot: {meal_type}.{note_block}\n\n"
        "Instructions:\n"
        "1. Identify every distinct visible food item, side, sauce, dressing, or beverage.\n"
        "2. Estimate realistic portion sizes using visual cues (plate diameter, utensils, bowls, food density).\n"
        "3. Account for typical cooking oils, butter, dressings, or sauces when visibly present.\n"
        "4. Ensure total estimated_calories and total macros closely match the sum of the itemized list.\n"
        "5. If the photo does not appear to contain food, return estimated_calories=0, confidence='low', "
        "an empty items list, and explain what you see in portion_notes.\n"
    )

    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        interaction = client.interactions.create(
            model=settings.gemini_model,
            input=[
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "data": b64_image,
                    "mime_type": "image/jpeg",
                },
            ],
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": FoodPhotoEstimate.model_json_schema(),
            },
            store=False,
        )
        raw_text = interaction.output_text
        if not raw_text:
            raise ValueError("Empty response from Gemini model.")
        estimate = FoodPhotoEstimate.model_validate_json(raw_text)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Gemini food analysis failed: {exc}",
        ) from exc

    return AnalyzePhotoResponse(
        **estimate.model_dump(),
        photo_filename=filename,
        photo_url=f"/uploads/{filename}",
    )


def analyze_food_text(
    description: str,
    meal_type: str = "lunch",
) -> AnalyzePhotoResponse:
    """Estimate calories and macronutrients from a free-text meal description using Gemini."""
    if not settings.gemini_api_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "GEMINI_API_KEY is not configured on the server. "
                "Set GEMINI_API_KEY in your environment to enable AI food estimation."
            ),
        )

    cleaned = description.strip()
    if len(cleaned) < 2:
        raise HTTPException(status_code=400, detail="Please enter a food description to estimate.")

    prompt = (
        "You are a precise registered dietitian estimating calories and macronutrients from a "
        "user's text description of a meal they ate or are about to eat.\n"
        f"Meal slot: {meal_type}.\n"
        f"Food description: {cleaned}\n\n"
        "Instructions:\n"
        "1. Break the description into each distinct food item, side, topping, sauce, oil, or drink.\n"
        "2. Use exact quantities when given; when omitted, assume standard USDA / restaurant serving sizes "
        "and state those assumptions clearly in portion_notes.\n"
        "3. Ensure total estimated_calories and total macros closely match the sum of the itemized list.\n"
        "4. Give a concise, clean meal_name summarizing the entry.\n"
        "5. If the text does not describe food or drink, return estimated_calories=0, confidence='low', "
        "an empty items list, and explain why in portion_notes.\n"
    )

    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        interaction = client.interactions.create(
            model=settings.gemini_model,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": FoodPhotoEstimate.model_json_schema(),
            },
            store=False,
        )
        raw_text = interaction.output_text
        if not raw_text:
            raise ValueError("Empty response from Gemini model.")
        estimate = FoodPhotoEstimate.model_validate_json(raw_text)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Gemini food text analysis failed: {exc}",
        ) from exc

    return AnalyzePhotoResponse(
        **estimate.model_dump(),
        photo_filename=None,
        photo_url=None,
    )


def cleanup_expired_meal_photos(
    db: Session,
    uploads_dir: Path | None = None,
    retention_days: int | None = None,
) -> int:
    """Delete food photos older than retention_days while keeping logged meal records intact."""
    days = settings.photo_retention_days if retention_days is None else retention_days
    if days <= 0:
        return 0

    target_dir = uploads_dir or settings.uploads_dir
    if not target_dir.is_dir():
        return 0

    now_utc = datetime.now(UTC)
    cutoff_dt = now_utc - timedelta(days=days)
    cutoff_date_iso = (date.today() - timedelta(days=days)).isoformat()
    cutoff_mtime = time.time() - (days * 86400)
    orphan_cutoff_mtime = time.time() - 86400  # 24h for discarded/unlogged previews

    deleted_count = 0
    meals_with_photos = list(
        db.scalars(select(MealLog).where(MealLog.photo_filename.is_not(None))).all()
    )
    referenced_active: set[str] = set()

    for meal in meals_with_photos:
        fname = meal.photo_filename
        if not fname:
            continue
        created = meal.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)

        file_path = target_dir / fname
        is_expired = (
            (created is not None and created < cutoff_dt)
            or (meal.meal_date < cutoff_date_iso)
            or (file_path.is_file() and file_path.stat().st_mtime < cutoff_mtime)
        )

        if is_expired:
            if file_path.is_file():
                try:
                    file_path.unlink()
                    deleted_count += 1
                except OSError:
                    pass
            meal.photo_filename = None
        else:
            referenced_active.add(fname)

    # Sweep expired files or old unlogged/discarded uploads
    for entry in target_dir.iterdir():
        if not entry.is_file() or not entry.name.startswith("meal_"):
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue

        if mtime < cutoff_mtime or (
            entry.name not in referenced_active and mtime < orphan_cutoff_mtime
        ):
            try:
                entry.unlink()
                deleted_count += 1
            except OSError:
                pass

    db.commit()
    return deleted_count

