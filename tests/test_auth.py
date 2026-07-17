import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key

from healthbridge.config import Settings
from healthbridge.services.auth import JwtValidator, scope_allows


def test_smart_scope_matching_supports_resource_and_action_wildcards() -> None:
    assert scope_allows("patient/*.read", "patient/Observation.read")
    assert scope_allows("patient/Observation.*", "patient/Observation.read")
    assert scope_allows("patient/*.*", "patient/Patient.write")
    assert not scope_allows("patient/Observation.read", "patient/Patient.read")
    assert not scope_allows("user/*.read", "patient/Observation.read")


@pytest.mark.asyncio
async def test_validates_an_rsa_token_with_issuer_audience_and_scope() -> None:
    private_key = generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = "healthbridge-test-key"
    settings = Settings(
        jwt_issuer="https://issuer.example.test",
        jwt_audience="healthbridge-api",
        oidc_discovery_url="https://issuer.example.test/.well-known/openid-configuration",
    )
    validator = JwtValidator(settings)
    validator._jwks = {"keys": [public_jwk]}
    validator._expires_at = float("inf")
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "demo-client",
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": now,
            "exp": now + 60,
            "scope": "patient/*.read",
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "healthbridge-test-key"},
    )
    principal = await validator.validate(token)
    assert principal.subject == "demo-client"
    assert "patient/*.read" in principal.scopes
