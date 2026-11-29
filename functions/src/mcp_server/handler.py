import logging
import os
from typing import Any, cast

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext
from mangum import Mangum
from mangum.types import LambdaContext as MangumContext
from mcp.server.auth.provider import TokenVerifier

from mcp_server.server import build_app
from mcp_server.settings import Settings
from mcp_server.token_verifier import CognitoTokenVerifier, JwksSigningKeys

logger = Logger(service="personal-mcp")
# Mangum logs each lifespan step at INFO; only its warnings are useful.
logging.getLogger("mangum").setLevel(logging.WARNING)

_settings = Settings.from_environment(os.environ)
_verifier = CognitoTokenVerifier(_settings, JwksSigningKeys(_settings.jwks_url))

# Lambda events and responses are free-form JSON objects.
LambdaEvent = dict[str, Any]
LambdaResponse = dict[str, Any]


def handle(
    event: LambdaEvent, context: LambdaContext, settings: Settings, verifier: TokenVerifier
) -> LambdaResponse:
    """Serve one API Gateway HTTP API request.

    The SDK's session manager can start only once, so each invocation builds a
    fresh app. The server is stateless, so nothing is lost between requests.
    """
    domain_name = event.get("requestContext", {}).get("domainName")
    if not isinstance(domain_name, str) or not domain_name:
        raise ValueError("The event has no requestContext.domainName; is it from API Gateway?")
    app = build_app(domain_name, settings, verifier)
    # Both types describe the same Lambda context object; Mangum reads only a few fields.
    response: LambdaResponse = Mangum(app, lifespan="auto")(event, cast(MangumContext, context))
    return response


@logger.inject_lambda_context(correlation_id_path="requestContext.requestId", clear_state=True)
def lambda_handler(event: LambdaEvent, context: LambdaContext) -> LambdaResponse:
    return handle(event, context, _settings, _verifier)
