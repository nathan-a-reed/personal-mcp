import json
from collections.abc import Callable
from typing import Any

import pytest

from mcp_server.handler import handle
from mcp_server.token_verifier import CognitoTokenVerifier

from .conftest import SETTINGS, USER_ID, FakeSigningKeys, TokenFactory

DOMAIN = "abc123.execute-api.us-east-1.amazonaws.com"
RESOURCE_URL = f"https://{DOMAIN}/mcp"
METADATA_URL = f"https://{DOMAIN}/.well-known/oauth-protected-resource/mcp"

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
CALL_WHOAMI = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "whoami", "arguments": {}},
}

EventFactory = Callable[..., dict[str, Any]]


@pytest.fixture
def invoke(signing_keys: FakeSigningKeys) -> Callable[[dict[str, Any]], dict[str, Any]]:
    verifier = CognitoTokenVerifier(SETTINGS, signing_keys)
    return lambda event: handle(event, None, SETTINGS, verifier)  # type: ignore[arg-type]


def bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}", "mcp-protocol-version": "2025-11-25"}


def test_challenges_a_request_without_a_token_with_the_metadata_url(
    invoke: Callable[[dict[str, Any]], dict[str, Any]], http_event: EventFactory
) -> None:
    response = invoke(http_event(body=INITIALIZE))

    assert response["statusCode"] == 401
    assert f'resource_metadata="{METADATA_URL}"' in response["headers"]["www-authenticate"]


def test_rejects_a_token_from_another_user_pool(
    invoke: Callable[[dict[str, Any]], dict[str, Any]],
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    token = make_token(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHER")

    response = invoke(http_event(body=INITIALIZE, headers=bearer(token)))

    assert response["statusCode"] == 401


def test_refuses_a_token_without_the_mcp_scope(
    invoke: Callable[[dict[str, Any]], dict[str, Any]],
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    response = invoke(http_event(body=INITIALIZE, headers=bearer(make_token(scope="openid"))))

    assert response["statusCode"] == 403
    assert 'error="insufficient_scope"' in response["headers"]["www-authenticate"]


def test_publishes_protected_resource_metadata_for_this_domain(
    invoke: Callable[[dict[str, Any]], dict[str, Any]], http_event: EventFactory
) -> None:
    response = invoke(http_event(method="GET", path="/.well-known/oauth-protected-resource/mcp"))

    assert response["statusCode"] == 200
    metadata = json.loads(response["body"])
    assert metadata["resource"] == RESOURCE_URL
    assert metadata["authorization_servers"] == [SETTINGS.issuer]
    assert metadata["scopes_supported"] == [SETTINGS.required_scope]


def test_whoami_returns_the_user_id_from_the_token(
    invoke: Callable[[dict[str, Any]], dict[str, Any]],
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    response = invoke(http_event(body=CALL_WHOAMI, headers=bearer(make_token())))

    assert response["statusCode"] == 200
    result = json.loads(response["body"])["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == {"result": USER_ID}


def test_refuses_requests_addressed_to_another_host(
    invoke: Callable[[dict[str, Any]], dict[str, Any]],
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    headers = {**bearer(make_token()), "host": "attacker.example"}

    response = invoke(http_event(body=INITIALIZE, headers=headers))

    assert response["statusCode"] == 421


def test_fails_fast_on_an_event_that_is_not_from_api_gateway(
    invoke: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    with pytest.raises(ValueError, match="domainName"):
        invoke({"rawPath": "/mcp"})
