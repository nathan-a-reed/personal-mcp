import asyncio
from typing import Protocol

import jwt
from mcp.server.auth.provider import AccessToken

from mcp_server.settings import Settings


class SigningKeys(Protocol):
    """Finds the public key that signed a token, by the token's `kid` header."""

    def key_for(self, token: str) -> jwt.PyJWK: ...


class JwksSigningKeys:
    """The user pool's published keys, cached for the life of the Lambda environment."""

    def __init__(self, jwks_url: str) -> None:
        self._client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600, timeout=5)

    def key_for(self, token: str) -> jwt.PyJWK:
        return self._client.get_signing_key_from_jwt(token)


class CognitoTokenVerifier:
    """Accepts only Cognito access tokens issued to this server's app client.

    Cognito access tokens have no `aud` claim, so `client_id` and the required
    scope stand in for the audience. The server's auth settings enforce the
    scope; this verifier reports the token's scopes for that check.
    """

    def __init__(self, settings: Settings, keys: SigningKeys) -> None:
        self._settings = settings
        self._keys = keys

    async def verify_token(self, token: str) -> AccessToken | None:
        # Fetching keys can block on the network on a cold start.
        return await asyncio.to_thread(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        try:
            key = self._keys.key_for(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self._settings.issuer,
                options={
                    "require": ["exp", "iat", "iss", "sub", "client_id", "token_use"],
                    "verify_aud": False,
                },
            )
        except jwt.PyJWTError:
            return None

        # `token_use` is a Cognito claim name, not a secret.
        is_access_token = claims["token_use"] == "access"  # noqa: S105
        if not is_access_token or claims["client_id"] != self._settings.client_id:
            return None

        return AccessToken(
            token=token,
            client_id=str(claims["client_id"]),
            scopes=str(claims.get("scope", "")).split(),
            expires_at=int(claims["exp"]),
            subject=str(claims["sub"]),
            claims={"iss": claims["iss"]},
        )
