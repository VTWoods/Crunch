"""Authentication, identity context, and transport security helpers for Crunch's embedded MCP server."""

from __future__ import annotations

import contextvars
import json
import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import anyio
import jwt
from mcp.server.transport_security import TransportSecuritySettings

from ..config import settings

logger = logging.getLogger("crunch.mcp.auth")


@dataclass(frozen=True)
class MCPRequestIdentity:
    """Resolved per-request caller identity passed from ASGI middleware into MCP tool handlers."""

    auth_source: str  # "cf_access", "proxy_headers", or "local"
    email: str | None = None
    username: str | None = None
    display_name: str | None = None
    claims: dict[str, Any] = field(default_factory=dict)


_current_mcp_identity: contextvars.ContextVar[MCPRequestIdentity | None] = (
    contextvars.ContextVar("crunch_mcp_identity", default=None)
)


def get_current_mcp_identity() -> MCPRequestIdentity | None:
    """Return the active MCPRequestIdentity for the current async request context."""
    return _current_mcp_identity.get()


def set_current_mcp_identity(
    identity: MCPRequestIdentity | None,
) -> contextvars.Token[MCPRequestIdentity | None]:
    """Bind an MCPRequestIdentity to the current execution context."""
    return _current_mcp_identity.set(identity)


def reset_current_mcp_identity(
    token: contextvars.Token[MCPRequestIdentity | None],
) -> None:
    """Restore the previous MCPRequestIdentity context."""
    _current_mcp_identity.reset(token)


class CloudflareAccessAuthError(Exception):
    """Raised when a Cloudflare Access JWT is missing, malformed, or invalid."""


class CloudflareAccessVerifier:
    """Verifies RS256 Cloudflare Access JWTs (Cf-Access-Jwt-Assertion) via JWKS."""

    def __init__(
        self,
        team_domain: str,
        audience: str,
        *,
        jwks_client: Any | None = None,
        leeway_seconds: int = 30,
    ) -> None:
        cleaned_domain = (
            (team_domain or "")
            .strip()
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )
        cleaned_aud = (audience or "").strip()
        if not cleaned_domain or not cleaned_aud:
            raise ValueError(
                "Both team_domain and audience are required for CloudflareAccessVerifier"
            )

        self.team_domain = cleaned_domain
        self.audience = cleaned_aud
        self.issuer = f"https://{cleaned_domain}"
        self.certs_url = f"{self.issuer}/cdn-cgi/access/certs"
        self.leeway_seconds = leeway_seconds
        self._jwks_client = jwks_client or jwt.PyJWKClient(
            self.certs_url,
            cache_keys=True,
            lifespan=3600,
        )

    def verify(self, token: str) -> dict[str, Any]:
        raw = (token or "").strip()
        if not raw:
            raise CloudflareAccessAuthError("missing Cloudflare Access JWT")

        try:
            signing_key = self._jwks_client.get_signing_key_from_jwt(raw)
            claims = jwt.decode(
                raw,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway_seconds,
                options={"require": ["exp", "aud", "iss"]},
            )
        except jwt.PyJWTError as exc:
            raise CloudflareAccessAuthError(f"invalid Cloudflare Access JWT: {exc}") from exc
        except Exception as exc:
            raise CloudflareAccessAuthError(
                f"failed to verify Cloudflare Access JWT: {exc}"
            ) from exc

        if not isinstance(claims, dict):
            raise CloudflareAccessAuthError("unexpected JWT payload")
        return claims


def build_transport_security_settings(
    allowed_hosts: list[str] | None = None,
) -> TransportSecuritySettings:
    """Build MCP DNS-rebinding protection settings allowing localhost + configured hosts."""
    hosts: list[str] = [
        "127.0.0.1",
        "127.0.0.1:*",
        "localhost",
        "localhost:*",
        "[::1]",
        "[::1]:*",
    ]

    configured = (
        allowed_hosts
        if allowed_hosts is not None
        else list(getattr(settings, "mcp_allowed_hosts", []))
    )
    for raw in configured:
        cleaned = (raw or "").strip()
        if not cleaned:
            continue
        if "://" in cleaned:
            parsed = urlparse(cleaned)
            cleaned = parsed.netloc or parsed.path
        cleaned = cleaned.rstrip("/")
        if not cleaned:
            continue
        if cleaned not in hosts:
            hosts.append(cleaned)
        if ":" not in cleaned and f"{cleaned}:*" not in hosts:
            hosts.append(f"{cleaned}:*")

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        validate_host=True,
        # Cloud MCP clients (such as Gemini) authenticate via Cloudflare Access OAuth/JWT
        # rather than same-origin browser cookies, and may omit or vary Origin headers.
        validate_origin=False,
    )


def _get_header(scope: dict[str, Any], name: bytes) -> str:
    target = name.lower()
    for raw_key, raw_val in scope.get("headers") or ():
        if raw_key.lower() == target:
            return raw_val.decode("latin-1").strip()
    return ""


def _first_scope_header(scope: dict[str, Any], names: tuple[bytes, ...]) -> str | None:
    for name in names:
        val = _get_header(scope, name)
        if val:
            return val
    return None


async def _send_json_error(send: Any, status: int, message: str) -> None:
    body = json.dumps({"error": message}).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class CloudflareAccessMCPMiddleware:
    """ASGI middleware enforcing Cloudflare Access JWT verification on /mcp and binding user identity."""

    def __init__(
        self,
        app: Any,
        *,
        verifier: CloudflareAccessVerifier | None = None,
        team_domain: str | None = None,
        audience: str | None = None,
    ) -> None:
        self.app = app
        self._explicit_verifier = verifier
        self._team_domain_override = team_domain
        self._audience_override = audience
        self._cached_verifier_key: tuple[str, str] | None = None
        self._cached_verifier: CloudflareAccessVerifier | None = None

    def _resolve_verifier(self) -> tuple[CloudflareAccessVerifier | None, str | None]:
        if self._explicit_verifier is not None:
            return self._explicit_verifier, None

        team_domain = (
            self._team_domain_override
            if self._team_domain_override is not None
            else str(getattr(settings, "mcp_cf_access_team_domain", "") or "")
        ).strip()
        audience = (
            self._audience_override
            if self._audience_override is not None
            else str(getattr(settings, "mcp_cf_access_aud", "") or "")
        ).strip()

        if not team_domain and not audience:
            return None, None
        if not team_domain or not audience:
            return (
                None,
                "MCP Cloudflare Access auth is misconfigured (set both MCP_CF_ACCESS_TEAM_DOMAIN and MCP_CF_ACCESS_AUD)",
            )

        key = (team_domain, audience)
        if self._cached_verifier is None or self._cached_verifier_key != key:
            self._cached_verifier = CloudflareAccessVerifier(team_domain, audience)
            self._cached_verifier_key = key
        return self._cached_verifier, None

    def _identity_from_proxy_headers(self, scope: dict[str, Any]) -> MCPRequestIdentity:
        email = _first_scope_header(
            scope, (b"remote-email", b"x-forwarded-email", b"x-auth-request-email")
        )
        username = _first_scope_header(
            scope,
            (
                b"remote-user",
                b"x-forwarded-user",
                b"x-auth-request-user",
                b"x-webauth-user",
            ),
        )
        display_name = _first_scope_header(
            scope, (b"remote-name", b"x-forwarded-preferred-username")
        )
        if email or username:
            normalized_email = email.lower() if email else None
            resolved_username = username or (
                normalized_email.split("@", 1)[0] if normalized_email else None
            )
            return MCPRequestIdentity(
                auth_source="proxy_headers",
                email=normalized_email,
                username=resolved_username,
                display_name=display_name or resolved_username,
            )

        default_email = getattr(settings, "mcp_default_user_email", None)
        return MCPRequestIdentity(
            auth_source="local",
            email=default_email,
            username=default_email.split("@", 1)[0] if default_email else None,
            display_name=None,
        )

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        verifier, config_error = self._resolve_verifier()
        if config_error:
            logger.error(config_error)
            await _send_json_error(send, 503, "MCP authentication is misconfigured")
            return

        if verifier is not None:
            token = _get_header(scope, b"cf-access-jwt-assertion")
            if not token:
                await _send_json_error(
                    send, 401, "Missing Cf-Access-Jwt-Assertion header"
                )
                return
            try:
                claims = await anyio.to_thread.run_sync(verifier.verify, token)
            except CloudflareAccessAuthError as exc:
                logger.warning("Rejected MCP request: %s", exc)
                await _send_json_error(send, 401, "Unauthorized")
                return

            raw_email = str(claims.get("email") or "").strip().lower() or None
            if not raw_email:
                raw_email = getattr(settings, "mcp_default_user_email", None)
            if not raw_email:
                logger.warning("Rejected MCP request: Cloudflare Access JWT missing email claim")
                await _send_json_error(
                    send, 401, "Cloudflare Access JWT is missing an email claim"
                )
                return

            raw_name = str(claims.get("name") or "").strip() or None
            username = raw_email.split("@", 1)[0]
            identity = MCPRequestIdentity(
                auth_source="cf_access",
                email=raw_email,
                username=username,
                display_name=raw_name or username,
                claims=claims,
            )

            scope = dict(scope)
            state = dict(scope.get("state") or {})
            state["cf_access_claims"] = claims
            scope["state"] = state
        else:
            identity = self._identity_from_proxy_headers(scope)

        ctx_token = set_current_mcp_identity(identity)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_current_mcp_identity(ctx_token)
