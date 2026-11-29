import copy
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from mcp_server.settings import Settings

# The handler module reads its settings at import, as Lambda does on a cold start.
os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("USER_POOL_ID", "us-east-1_EXAMPLE")
os.environ.setdefault("USER_POOL_CLIENT_ID", "example-client-id")
os.environ.setdefault("REQUIRED_SCOPE", "personal-mcp/mcp")
os.environ.setdefault("MEMORY_TABLE_NAME", "example-memory-table")
os.environ.setdefault("MEMORY_BUCKET_NAME", "example-memory-bucket")
os.environ.setdefault("ALLOWLIST_PARAMETER", "/example/sign-up-allowlist")

FIXTURES = Path(__file__).parent / "fixtures"

SETTINGS = Settings(
    issuer="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_EXAMPLE",
    client_id="example-client-id",
    required_scope="personal-mcp/mcp",
    memory_table_name="example-memory-table",
    memory_bucket_name="example-memory-bucket",
)
USER_ID = "8f0b7c1e-2a3d-4e5f-9a6b-7c8d9e0f1a2b"
KEY_ID = "test-key"

TokenFactory = Callable[..., str]


class FakeSigningKeys:
    """Serves one public key, like a user pool's key set with a single key."""

    def __init__(self, private_key: rsa.RSAPrivateKey) -> None:
        jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
        self._key = jwt.PyJWK({**jwk, "kid": KEY_ID, "alg": "RS256", "use": "sig"})

    def key_for(self, token: str) -> jwt.PyJWK:
        if jwt.get_unverified_header(token).get("kid") != KEY_ID:
            raise jwt.PyJWKClientError("Unknown signing key")
        return self._key


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def signing_keys(signing_key: rsa.RSAPrivateKey) -> FakeSigningKeys:
    return FakeSigningKeys(signing_key)


@pytest.fixture
def make_token(signing_key: rsa.RSAPrivateKey) -> TokenFactory:
    """Signs a Cognito-shaped access token; keyword arguments override or remove claims."""

    def factory(key: rsa.RSAPrivateKey | None = None, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": USER_ID,
            "iss": SETTINGS.issuer,
            "client_id": SETTINGS.client_id,
            "token_use": "access",
            "scope": SETTINGS.required_scope,
            "iat": now,
            "exp": now + 3600,
        }
        claims.update(overrides)
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, key or signing_key, algorithm="RS256", headers={"kid": KEY_ID})

    return factory


@pytest.fixture
def http_event() -> Callable[..., dict[str, Any]]:
    """An API Gateway HTTP API event, adjusted for the request under test."""
    base = json.loads((FIXTURES / "events" / "http_api_request.json").read_text())

    def factory(
        method: str = "POST",
        path: str = "/mcp",
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        event: dict[str, Any] = copy.deepcopy(base)
        event["rawPath"] = path
        event["requestContext"]["http"].update({"method": method, "path": path})
        event["headers"].update(headers or {})
        event["body"] = json.dumps(body) if body is not None else None
        return event

    return factory
