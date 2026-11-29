from collections.abc import Mapping
from dataclasses import dataclass


class ConfigurationError(Exception):
    """A required environment variable is missing or empty."""


@dataclass(frozen=True)
class Settings:
    """Who issues the tokens this server accepts, what they must grant, and where memory is kept."""

    issuer: str
    client_id: str
    required_scope: str
    memory_table_name: str
    memory_bucket_name: str

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/.well-known/jwks.json"

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> Settings:
        def require(name: str) -> str:
            value = environ.get(name, "").strip()
            if not value:
                raise ConfigurationError(f"{name} must be set.")
            return value

        region = require("AWS_REGION")
        user_pool_id = require("USER_POOL_ID")
        return cls(
            issuer=f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}",
            client_id=require("USER_POOL_CLIENT_ID"),
            required_scope=require("REQUIRED_SCOPE"),
            memory_table_name=require("MEMORY_TABLE_NAME"),
            memory_bucket_name=require("MEMORY_BUCKET_NAME"),
        )
