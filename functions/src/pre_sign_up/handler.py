import os
from collections.abc import Callable
from typing import Any

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.parameters import SSMProvider
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.config import Config

from pre_sign_up.allowlist import SsmAllowlist
from pre_sign_up.service import AddressNotAllowedError, SignUpUnavailableError, check_sign_up

logger = Logger(service="personal-mcp")

# Cognito waits at most five seconds for the trigger, so SSM calls must fail fast.
_ssm = boto3.client(
    "ssm",
    config=Config(
        connect_timeout=1, read_timeout=2, retries={"mode": "standard", "max_attempts": 2}
    ),
)
_allowlist = SsmAllowlist(os.environ["ALLOWLIST_PARAMETER"], SSMProvider(boto3_client=_ssm))

# Cognito trigger events and responses are free-form JSON objects.
CognitoEvent = dict[str, Any]

# Accounts an administrator creates are trusted; the allowlist limits self sign-up.
ADMIN_CREATE_USER = "PreSignUp_AdminCreateUser"


def handle(event: CognitoEvent, read_allowlist: Callable[[], frozenset[str]]) -> CognitoEvent:
    """Return the event to allow the sign-up; raise to reject it.

    Cognito shows the exception message to the person signing up.
    """
    trigger_source = event.get("triggerSource")
    if trigger_source == ADMIN_CREATE_USER:
        return event
    email = event.get("request", {}).get("userAttributes", {}).get("email")
    # The address is personal data, so only the outcome is logged.
    try:
        check_sign_up(email if isinstance(email, str) else None, read_allowlist)
    except AddressNotAllowedError:
        logger.warning("Sign-up rejected: address not on the allowlist")
        raise
    except SignUpUnavailableError:
        logger.exception("Sign-up rejected: the allowlist is unavailable")
        raise
    logger.info("Sign-up allowed")
    return event


@logger.inject_lambda_context(clear_state=True)
def lambda_handler(event: CognitoEvent, context: LambdaContext) -> CognitoEvent:
    return handle(event, _allowlist)
