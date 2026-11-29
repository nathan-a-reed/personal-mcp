import asyncio
import time

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp.server.auth.provider import AccessToken

from mcp_server.token_verifier import CognitoTokenVerifier

from .conftest import SETTINGS, USER_ID, FakeSigningKeys, TokenFactory


@pytest.fixture
def verifier(signing_keys: FakeSigningKeys) -> CognitoTokenVerifier:
    return CognitoTokenVerifier(SETTINGS, signing_keys)


def verify(verifier: CognitoTokenVerifier, token: str) -> AccessToken | None:
    return asyncio.run(verifier.verify_token(token))


def test_accepts_an_access_token_issued_to_the_app_client(
    verifier: CognitoTokenVerifier, make_token: TokenFactory
) -> None:
    access = verify(verifier, make_token())

    assert access is not None
    assert access.subject == USER_ID
    assert access.client_id == SETTINGS.client_id
    assert access.scopes == [SETTINGS.required_scope]


def test_rejects_an_expired_token(verifier: CognitoTokenVerifier, make_token: TokenFactory) -> None:
    now = int(time.time())

    assert verify(verifier, make_token(iat=now - 7200, exp=now - 3600)) is None


def test_rejects_a_token_signed_by_another_key(
    verifier: CognitoTokenVerifier, make_token: TokenFactory
) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    assert verify(verifier, make_token(key=other_key)) is None


def test_rejects_a_token_from_another_user_pool(
    verifier: CognitoTokenVerifier, make_token: TokenFactory
) -> None:
    token = make_token(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHER")

    assert verify(verifier, token) is None


def test_rejects_a_token_issued_to_another_app_client(
    verifier: CognitoTokenVerifier, make_token: TokenFactory
) -> None:
    assert verify(verifier, make_token(client_id="another-client")) is None


def test_rejects_an_id_token(verifier: CognitoTokenVerifier, make_token: TokenFactory) -> None:
    assert verify(verifier, make_token(token_use="id")) is None


def test_rejects_a_token_without_a_subject(
    verifier: CognitoTokenVerifier, make_token: TokenFactory
) -> None:
    assert verify(verifier, make_token(sub=None)) is None


def test_rejects_a_value_that_is_not_a_jwt(verifier: CognitoTokenVerifier) -> None:
    assert verify(verifier, "not-a-token") is None
