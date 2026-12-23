"""Tests for Crunch's embedded MCP tools, StreamableHTTP ASGI integration, and multi-user isolation."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

# Ensure an isolated temp DB when running this file standalone
if "DATABASE_URL" not in os.environ:
    _TMP_DIR = tempfile.mkdtemp(prefix="crunch_mcp_test_")
    os.environ["CRUNCH_DATA_DIR"] = _TMP_DIR
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR) / 'test.db'}"
    os.environ["GEMINI_API_KEY"] = "test-key"

from app.main import app  # noqa: E402
from app.schemas import FoodItemEstimate, FoodPhotoEstimate  # noqa: E402
from app.services.mcp_auth import CloudflareAccessVerifier  # noqa: E402
from app.services.mcp_server import build_mcp_http_app  # noqa: E402


def _extract_tool_json(call_response: dict) -> dict:
    """Decode structured/text tool output from a JSON-RPC tools/call response."""
    result = call_response["result"]
    assert not result.get("isError"), f"Unexpected MCP tool error: {result}"
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    text = result["content"][0]["text"]
    return json.loads(text)


def _rpc(client: TestClient, method: str, params: dict, *, headers: dict, req_id: int = 1, path: str = "/mcp"):
    return client.post(
        path,
        headers=headers,
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
    )


def test_app_mcp_endpoint_works_alongside_fastapi_routes() -> None:
    mcp_headers = {
        "Host": "localhost",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Remote-Email": "mcp-local@example.com",
        "Remote-Name": "Local Athlete",
    }

    with TestClient(app) as client:
        # FastAPI /api/health works and advertises mcp_enabled
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["mcp_enabled"] is True

        # Unlisted Host header is rejected by DNS-rebinding protection (421)
        rejected = _rpc(
            client,
            "tools/list",
            {},
            headers={k: v for k, v in mcp_headers.items() if k != "Host"},
        )
        assert rejected.status_code == 421

        # MCP initialize works on both /mcp and /mcp/
        init_resp = _rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
            headers=mcp_headers,
            path="/mcp/",
        )
        assert init_resp.status_code == 200
        assert init_resp.json()["result"]["serverInfo"]["name"] == "Crunch"

        # tools/list exposes all 24 Crunch tools
        list_resp = _rpc(client, "tools/list", {}, headers=mcp_headers, req_id=2)
        assert list_resp.status_code == 200
        tool_names = {t["name"] for t in list_resp.json()["result"]["tools"]}
        assert len(tool_names) == 24
        assert {
            "get_dashboard",
            "get_profile",
            "update_profile",
            "list_weight_entries",
            "log_weight",
            "get_daily_meals",
            "log_meal",
            "estimate_meal_from_text",
            "update_meal",
            "delete_meal",
            "set_cheat_day",
            "get_weekly_schedule",
            "get_day_preferences",
            "update_day_preferences",
            "generate_weekly_schedule",
            "add_scheduled_workout",
            "update_scheduled_workout",
            "remove_scheduled_workout",
            "list_exercises",
            "create_custom_exercise",
            "toggle_exercise_selection",
            "get_health_metrics",
            "sync_google_health",
            "log_health_metrics",
        } == tool_names


def test_mcp_cf_access_auth_multi_user_isolation_and_workflows() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    verifier = CloudflareAccessVerifier(
        team_domain="example-team.cloudflareaccess.com",
        audience="crunch-mcp-aud",
        jwks_client=SimpleNamespace(
            get_signing_key_from_jwt=lambda _tok: SimpleNamespace(key=public_key)
        ),
    )

    def _mint(email: str, name: str) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "aud": ["crunch-mcp-aud"],
                "iss": "https://example-team.cloudflareaccess.com",
                "email": email,
                "name": name,
                "exp": now + 300,
            },
            private_key,
            algorithm="RS256",
        )

    # Ensure tables & built-in exercises are initialized via FastAPI lifespan first
    with TestClient(app):
        pass

    mcp_app, _raw = build_mcp_http_app(
        allowed_hosts=["crunch-mcp.example.com"],
        cf_verifier=verifier,
    )

    base_headers = {
        "Host": "crunch-mcp.example.com",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    alice_headers = {
        **base_headers,
        "Cf-Access-Jwt-Assertion": _mint("mcp-alice@example.com", "Alice"),
    }
    bob_headers = {
        **base_headers,
        "Cf-Access-Jwt-Assertion": _mint("mcp-bob@example.com", "Bob"),
    }

    with TestClient(mcp_app) as client:
        # Unauthenticated request is rejected with 401
        unauth = _rpc(client, "tools/list", {}, headers=base_headers)
        assert unauth.status_code == 401

        # Disallowed Host header is rejected with 421 (DNS rebinding protection)
        bad_host = _rpc(
            client,
            "tools/list",
            {},
            headers={**alice_headers, "Host": "evil.example.org"},
        )
        assert bad_host.status_code == 421

        # Alice updates her profile (using pounds!) and logs a weight check-in
        prof_resp = _rpc(
            client,
            "tools/call",
            {
                "name": "update_profile",
                "arguments": {
                    "name": "Alice",
                    "sex": "female",
                    "age": 31,
                    "height_cm": 168.0,
                    "weight_lb": 154.0,
                    "goal_weight_lb": 140.0,
                    "step_goal": 10000,
                },
            },
            headers=alice_headers,
        )
        assert prof_resp.status_code == 200
        prof = _extract_tool_json(prof_resp.json())
        assert prof["name"] == "Alice"
        assert prof["step_goal"] == 10000
        assert abs(prof["weight_lb"] - 154.0) < 0.2

        w_resp = _rpc(
            client,
            "tools/call",
            {
                "name": "log_weight",
                "arguments": {
                    "weight_lb": 152.5,
                    "recorded_date": "2026-12-23",
                    "note": "morning",
                },
            },
            headers=alice_headers,
        )
        w_data = _extract_tool_json(w_resp.json())
        assert abs(w_data["weight_lb"] - 152.5) < 0.2
        assert w_data["recorded_date"] == "2026-12-23"

        # Alice logs a meal, edits it, marks cheat day, then unmarks it
        meal_resp = _rpc(
            client,
            "tools/call",
            {
                "name": "log_meal",
                "arguments": {
                    "name": "Turkey Avocado Wrap",
                    "calories": 520,
                    "meal_type": "lunch",
                    "meal_date": "2026-12-23",
                    "protein_g": 34.0,
                    "carbs_g": 42.0,
                    "fat_g": 22.0,
                },
            },
            headers=alice_headers,
        )
        meal_out = _extract_tool_json(meal_resp.json())
        meal_id = meal_out["meal"]["id"]
        assert meal_out["daily_summary"]["total_calories"] == 520

        upd_meal = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "update_meal",
                    "arguments": {"meal_id": meal_id, "calories": 560},
                },
                headers=alice_headers,
            ).json()
        )
        assert upd_meal["calories"] == 560

        cheat_on = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "set_cheat_day",
                    "arguments": {"is_cheat_day": True, "date": "2026-12-23"},
                },
                headers=alice_headers,
            ).json()
        )
        assert cheat_on["is_cheat_day"] is True
        assert cheat_on["remaining_calories"] == 0

        cheat_off = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "set_cheat_day",
                    "arguments": {"is_cheat_day": False, "date": "2026-12-23"},
                },
                headers=alice_headers,
            ).json()
        )
        assert cheat_off["is_cheat_day"] is False
        assert cheat_off["total_calories"] == 560

        # Alice uses AI text estimator (mocked Gemini) and saves directly
        mock_est = FoodPhotoEstimate(
            meal_name="Greek Yogurt Parfait",
            estimated_calories=290,
            protein_g=20.0,
            carbs_g=36.0,
            fat_g=6.0,
            confidence="high",
            portion_notes="1 cup nonfat Greek yogurt with berries and 2 tbsp granola.",
            items=[
                FoodItemEstimate(
                    name="Greek yogurt",
                    portion="1 cup",
                    calories=130,
                    protein_g=18.0,
                    carbs_g=8.0,
                    fat_g=0.0,
                )
            ],
        )
        mock_interaction = MagicMock()
        mock_interaction.output_text = mock_est.model_dump_json()
        with patch("app.services.food_vision.genai.Client") as mock_client_cls:
            mock_client_cls.return_value.interactions.create.return_value = mock_interaction
            est_out = _extract_tool_json(
                _rpc(
                    client,
                    "tools/call",
                    {
                        "name": "estimate_meal_from_text",
                        "arguments": {
                            "description": "Greek yogurt with berries and granola",
                            "meal_type": "snack",
                            "meal_date": "2026-12-23",
                            "save_meal": True,
                        },
                    },
                    headers=alice_headers,
                ).json()
            )
        assert est_out["saved_meal"]["calories"] == 290

        # Alice updates day preferences, generates schedule, checks off a workout, adds & removes one
        _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "update_day_preferences",
                    "arguments": {
                        "days": [
                            {"day_of_week": 0, "intensity": "moderate", "preferred_focus": "strength"},
                            {"day_of_week": 1, "intensity": "rest", "preferred_focus": "mobility"},
                        ]
                    },
                },
                headers=alice_headers,
            ).json()
        )
        sched = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "generate_weekly_schedule",
                    "arguments": {"week_start": "2026-12-23"},
                },
                headers=alice_headers,
            ).json()
        )
        assert sched["week_start"] == "2026-12-21"
        monday_workouts = sched["days"][0]["workouts"]
        assert len(monday_workouts) > 0

        first_w = monday_workouts[0]
        done_w = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "update_scheduled_workout",
                    "arguments": {"entry_id": first_w["id"], "completed": True},
                },
                headers=alice_headers,
            ).json()
        )
        assert done_w["completed"] is True

        # Alice searches exercises, creates a custom exercise, adds it to Tuesday, and removes it
        ex_list = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {"name": "list_exercises", "arguments": {"query": "plank"}},
                headers=alice_headers,
            ).json()
        )
        assert ex_list["count"] >= 1

        custom_ex = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "create_custom_exercise",
                    "arguments": {
                        "name": "Farmer Carry",
                        "category": "strength",
                        "equipment": "dumbbells",
                        "prescription_type": "seconds",
                        "base_sets": 3,
                        "base_amount": 45,
                        "unit_label": "sec",
                    },
                },
                headers=alice_headers,
            ).json()
        )
        assert custom_ex["is_custom"] is True

        added_w = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "add_scheduled_workout",
                    "arguments": {
                        "exercise_id": custom_ex["id"],
                        "day_of_week": 1,
                        "week_start": "2026-12-21",
                    },
                },
                headers=alice_headers,
            ).json()
        )
        assert added_w["exercise_name"] == "Farmer Carry"

        removed_w = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "remove_scheduled_workout",
                    "arguments": {"entry_id": added_w["id"]},
                },
                headers=alice_headers,
            ).json()
        )
        assert removed_w["removed"] is True

        # Alice logs manual health metrics and fetches dashboard
        hm = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "log_health_metrics",
                    "arguments": {
                        "metric_date": "2026-12-23",
                        "steps": 11200,
                        "resting_heart_rate": 57,
                    },
                },
                headers=alice_headers,
            ).json()
        )
        assert hm["steps"] == 11200

        dash = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {"name": "get_dashboard", "arguments": {"date": "2026-12-23"}},
                headers=alice_headers,
            ).json()
        )
        assert dash["user"]["email"] == "mcp-alice@example.com"
        assert dash["daily_meals"]["total_calories"] == 850  # 560 + 290
        assert dash["today_health"]["steps"] == 11200

        # Multi-user isolation: Bob's CF Access JWT maps to an isolated account
        bob_dash = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {"name": "get_dashboard", "arguments": {"date": "2026-12-23"}},
                headers=bob_headers,
            ).json()
        )
        assert bob_dash["user"]["email"] == "mcp-bob@example.com"
        assert bob_dash["daily_meals"]["total_calories"] == 0
        assert bob_dash["today_health"] is None

        # Bob cannot delete Alice's meal
        bob_del = _rpc(
            client,
            "tools/call",
            {"name": "delete_meal", "arguments": {"meal_id": meal_id}},
            headers=bob_headers,
        ).json()
        assert bob_del["result"].get("isError") is True

        # Alice CAN delete her own meal
        alice_del = _extract_tool_json(
            _rpc(
                client,
                "tools/call",
                {"name": "delete_meal", "arguments": {"meal_id": meal_id}},
                headers=alice_headers,
            ).json()
        )
        assert alice_del["deleted"] is True
