"""Unit tests for Crunch MCP Cloudflare Access JWT verification & transport security."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from app.config import settings
from app.services.mcp_auth import (
    CloudflareAccessAuthError,
    CloudflareAccessMCPMiddleware,
    CloudflareAccessVerifier,
    build_transport_security_settings,
    get_current_mcp_identity,
)


def _generate_rsa_pair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


class _StubJWKSClient:
    def __init__(self, public_key):
        self._public_key = public_key

    def get_signing_key_from_jwt(self, token: str):
        return SimpleNamespace(key=self._public_key)


def _mint_jwt(private_key, **overrides) -> str:
    now = int(time.time())
    payload = {
        "aud": ["test-aud-tag"],
        "iss": "https://example-team.cloudflareaccess.com",
        "sub": "user-123",
        "email": "athlete@example.com",
        "name": "Athlete One",
        "iat": now - 10,
        "exp": now + 300,
    }
    payload.update(overrides)
    return jwt.encode(payload, private_key, algorithm="RS256")


def test_verifier_accepts_valid_jwt_and_rejects_invalid() -> None:
    priv, pub = _generate_rsa_pair()
    verifier = CloudflareAccessVerifier(
        team_domain="https://example-team.cloudflareaccess.com/",
        audience="test-aud-tag",
        jwks_client=_StubJWKSClient(pub),
    )

    claims = verifier.verify(_mint_jwt(priv))
    assert claims["email"] == "athlete@example.com"
    assert verifier.team_domain == "example-team.cloudflareaccess.com"
    assert verifier.certs_url == "https://example-team.cloudflareaccess.com/cdn-cgi/access/certs"

    # Wrong audience
    try:
        verifier.verify(_mint_jwt(priv, aud=["other-aud"]))
        raise AssertionError("Expected CloudflareAccessAuthError for wrong audience")
    except CloudflareAccessAuthError:
        pass

    # Wrong issuer
    try:
        verifier.verify(_mint_jwt(priv, iss="https://evil.cloudflareaccess.com"))
        raise AssertionError("Expected CloudflareAccessAuthError for wrong issuer")
    except CloudflareAccessAuthError:
        pass

    # Expired token
    try:
        verifier.verify(_mint_jwt(priv, exp=int(time.time()) - 120))
        raise AssertionError("Expected CloudflareAccessAuthError for expired token")
    except CloudflareAccessAuthError:
        pass

    # Wrong signature
    other_priv, _ = _generate_rsa_pair()
    try:
        verifier.verify(_mint_jwt(other_priv))
        raise AssertionError("Expected CloudflareAccessAuthError for wrong signature")
    except CloudflareAccessAuthError:
        pass


def test_middleware_enforces_cf_jwt_and_binds_identity() -> None:
    priv, pub = _generate_rsa_pair()
    verifier = CloudflareAccessVerifier(
        team_domain="example-team.cloudflareaccess.com",
        audience="test-aud-tag",
        jwks_client=_StubJWKSClient(pub),
    )

    async def _echo_app(scope, receive, send):
        ident = get_current_mcp_identity()
        claims = (scope.get("state") or {}).get("cf_access_claims") or {}
        resp = JSONResponse(
            {
                "ok": True,
                "email": ident.email if ident else None,
                "auth_source": ident.auth_source if ident else None,
                "claim_email": claims.get("email"),
            }
        )
        await resp(scope, receive, send)

    app = CloudflareAccessMCPMiddleware(_echo_app, verifier=verifier)
    client = TestClient(app)

    # Missing header -> 401
    missing = client.post("/mcp")
    assert missing.status_code == 401
    assert "Cf-Access-Jwt-Assertion" in missing.json()["error"]

    # Malformed token -> 401
    bad = client.post("/mcp", headers={"Cf-Access-Jwt-Assertion": "not-a-jwt"})
    assert bad.status_code == 401

    # Valid token missing email claim -> 401
    no_email = _mint_jwt(priv, email="")
    missing_email_resp = client.post("/mcp", headers={"Cf-Access-Jwt-Assertion": no_email})
    assert missing_email_resp.status_code == 401

    # Valid token -> 200 with identity bound
    ok = client.post("/mcp", headers={"Cf-Access-Jwt-Assertion": _mint_jwt(priv)})
    assert ok.status_code == 200
    assert ok.json() == {
        "ok": True,
        "email": "athlete@example.com",
        "auth_source": "cf_access",
        "claim_email": "athlete@example.com",
    }

    # ContextVar is cleanly reset after request
    assert get_current_mcp_identity() is None


def test_middleware_passthrough_and_fail_closed_when_half_configured() -> None:
    async def _echo_app(scope, receive, send):
        ident = get_current_mcp_identity()
        resp = JSONResponse(
            {
                "auth_source": ident.auth_source if ident else None,
                "email": ident.email if ident else None,
            }
        )
        await resp(scope, receive, send)

    orig_domain = settings.mcp_cf_access_team_domain
    orig_aud = settings.mcp_cf_access_aud
    try:
        # Unconfigured -> passes through with local or proxy header identity
        settings.mcp_cf_access_team_domain = ""
        settings.mcp_cf_access_aud = ""
        client = TestClient(CloudflareAccessMCPMiddleware(_echo_app))
        local_resp = client.post("/mcp")
        assert local_resp.status_code == 200
        assert local_resp.json()["auth_source"] == "local"

        proxy_resp = client.post("/mcp", headers={"Remote-Email": "proxy@example.com"})
        assert proxy_resp.status_code == 200
        assert proxy_resp.json() == {
            "auth_source": "proxy_headers",
            "email": "proxy@example.com",
        }

        # Half-configured -> fails closed with 503
        settings.mcp_cf_access_team_domain = "example-team.cloudflareaccess.com"
        settings.mcp_cf_access_aud = ""
        with patch("app.services.mcp_auth.logger.error"):
            half_resp = client.post("/mcp")
        assert half_resp.status_code == 503
    finally:
        settings.mcp_cf_access_team_domain = orig_domain
        settings.mcp_cf_access_aud = orig_aud


def test_transport_security_host_allowlist() -> None:
    sec = build_transport_security_settings(
        ["crunch-mcp.example.com", "https://crunch.example.com/"]
    )
    assert sec.enable_dns_rebinding_protection is True
    assert sec.validate_host is True
    assert sec.validate_origin is False
    assert "crunch-mcp.example.com" in sec.allowed_hosts
    assert "crunch-mcp.example.com:*" in sec.allowed_hosts
    assert "crunch.example.com" in sec.allowed_hosts
    assert "localhost:*" in sec.allowed_hosts
