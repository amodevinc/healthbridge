from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from healthbridge.config import Settings

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    scopes: frozenset[str]
    claims: dict[str, Any]


class JwtValidator:
    """OIDC-discovery backed validator with a short-lived JWKS cache."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._jwks: dict[str, Any] | None = None
        self._expires_at = 0.0

    async def _keys(self) -> dict[str, Any]:
        if self._jwks is not None and time.monotonic() < self._expires_at:
            return self._jwks
        async with httpx.AsyncClient(timeout=5.0) as client:
            discovery_response = await client.get(self.settings.oidc_discovery_url)
            discovery = discovery_response.raise_for_status().json()
            keys = (await client.get(discovery["jwks_uri"])).raise_for_status().json()
        self._jwks = keys
        self._expires_at = time.monotonic() + self.settings.jwks_cache_seconds
        return keys

    async def validate(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
            algorithm = header.get("alg")
            if algorithm not in {"RS256", "RS384", "RS512"}:
                raise ValueError("Only RSA signing algorithms are accepted")
            key_data = next(
                key for key in (await self._keys())["keys"] if key["kid"] == header["kid"]
            )
            public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(key_data))
            claims = jwt.decode(
                token,
                public_key,
                algorithms=[algorithm],
                audience=self.settings.jwt_audience,
                issuer=self.settings.jwt_issuer,
                options={"require": ["exp", "iat", "sub"]},
            )
        except (KeyError, StopIteration, ValueError, jwt.PyJWTError, httpx.HTTPError) as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid access token",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

        scopes = set(str(claims.get("scope", "")).split())
        # Local OIDC service-account clients use a dedicated claim because
        # Keycloak owns and rewrites its standard `scope` claim.
        scopes.update(str(claims.get("healthbridge_scope", "")).split())
        scopes.update(claims.get("realm_access", {}).get("roles", []))
        for client in claims.get("resource_access", {}).values():
            scopes.update(client.get("roles", []))
        return Principal(subject=str(claims["sub"]), scopes=frozenset(scopes), claims=claims)


async def current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> Principal:
    settings: Settings = request.app.state.settings
    if settings.auth_disabled:
        return Principal(subject="local-development", scopes=frozenset({"patient/*.*"}), claims={})
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await request.app.state.jwt_validator.validate(credentials.credentials)


def scope_allows(granted: str, required: str) -> bool:
    """Compare SMART-style resource scopes, including resource/action wildcards."""

    if granted == required or granted in {"*", "patient/*.*"}:
        return True
    try:
        granted_context, granted_permission = granted.split("/", 1)
        required_context, required_permission = required.split("/", 1)
        granted_resource, granted_action = granted_permission.split(".", 1)
        required_resource, required_action = required_permission.split(".", 1)
    except ValueError:
        return False
    return (
        granted_context == required_context
        and granted_resource in {"*", required_resource}
        and granted_action in {"*", required_action}
    )


def require_scope(required: str):
    async def guard(
        request: Request,
        credentials: Annotated[
            HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
        ] = None,
    ) -> Principal:
        principal = await current_principal(request, credentials)
        if not any(scope_allows(scope, required) for scope in principal.scopes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required scope: {required}",
            )
        return principal

    return guard
