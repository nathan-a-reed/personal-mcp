import logging
import os
from typing import Any, cast

import boto3
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.config import Config
from mangum import Mangum
from mangum.types import LambdaContext as MangumContext
from mcp.server.auth.provider import TokenVerifier

from mcp_server.memory.body_store import S3BodyStore
from mcp_server.memory.repository import DynamoDbMemoryRepository
from mcp_server.memory.service import MemoryService
from mcp_server.observability import logger, metrics
from mcp_server.server import build_app
from mcp_server.settings import Settings
from mcp_server.token_verifier import CognitoTokenVerifier, JwksSigningKeys

# Mangum logs each lifespan step at INFO; only its warnings are useful.
logging.getLogger("mangum").setLevel(logging.WARNING)
# The SDK logs a rejected tool call's message at INFO, and memory messages can name the
# user's folders. Crashes are still logged, at ERROR.
logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.WARNING)

_settings = Settings.from_environment(os.environ)
_verifier = CognitoTokenVerifier(_settings, JwksSigningKeys(_settings.jwks_url))
# Well inside the function's 15-second timeout, with retries for throttling.
_aws_config = Config(
    connect_timeout=2, read_timeout=5, retries={"mode": "standard", "max_attempts": 3}
)
_memory = MemoryService(
    DynamoDbMemoryRepository(
        boto3.client("dynamodb", config=_aws_config), _settings.memory_table_name
    ),
    S3BodyStore(boto3.client("s3", config=_aws_config), _settings.memory_bucket_name),
)

# Lambda events and responses are free-form JSON objects.
LambdaEvent = dict[str, Any]
LambdaResponse = dict[str, Any]


def handle(
    event: LambdaEvent,
    context: LambdaContext,
    settings: Settings,
    verifier: TokenVerifier,
    memory: MemoryService,
) -> LambdaResponse:
    """Serve one API Gateway HTTP API request.

    The SDK's session manager can start only once, so each invocation builds a
    fresh app. The server is stateless, so nothing is lost between requests.
    """
    domain_name = event.get("requestContext", {}).get("domainName")
    if not isinstance(domain_name, str) or not domain_name:
        raise ValueError("The event has no requestContext.domainName; is it from API Gateway?")
    app = build_app(domain_name, settings, verifier, memory)
    # Both types describe the same Lambda context object; Mangum reads only a few fields.
    response: LambdaResponse = Mangum(app, lifespan="auto")(event, cast(MangumContext, context))
    return response


@logger.inject_lambda_context(correlation_id_path="requestContext.requestId", clear_state=True)
@metrics.log_metrics
def lambda_handler(event: LambdaEvent, context: LambdaContext) -> LambdaResponse:
    return handle(event, context, _settings, _verifier, _memory)
