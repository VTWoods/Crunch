from __future__ import annotations

import base64
import io
import uuid
from pathlib import Path

from fastapi import HTTPException
from google import genai
from PIL import Image, ImageOps

from ..config import settings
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
