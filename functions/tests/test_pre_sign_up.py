import copy
import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from aws_lambda_powertools.utilities.parameters.exceptions import GetParameterError

from pre_sign_up.allowlist import SsmAllowlist
from pre_sign_up.handler import handle, logger
from pre_sign_up.service import AddressNotAllowedError, SignUpUnavailableError

PRE_SIGN_UP_EVENT = Path(__file__).parent / "fixtures" / "events" / "pre_sign_up.json"
PARAMETER_NAME = "/example/sign-up-allowlist"


class FakeParameters:
    """An SSM parameter store holding at most the allowlist parameter."""

    def __init__(self, value: str | None) -> None:
        self._value = value

    def get(self, name: str, max_age: int | None = None) -> str | bytes | dict[str, object] | None:
        if name != PARAMETER_NAME or self._value is None:
            raise GetParameterError("ParameterNotFound")
        return self._value


def allowlist(value: str | None) -> SsmAllowlist:
    return SsmAllowlist(PARAMETER_NAME, FakeParameters(value))


def sign_up_event(email: str | None, trigger_source: str = "PreSignUp_SignUp") -> dict[str, Any]:
    event: dict[str, Any] = json.loads(PRE_SIGN_UP_EVENT.read_text())
    event["triggerSource"] = trigger_source
    if email is None:
        del event["request"]["userAttributes"]["email"]
    else:
        event["request"]["userAttributes"]["email"] = email
    return event


def test_allows_an_address_on_the_allowlist() -> None:
    event = sign_up_event("allowed@example.com")
    expected = copy.deepcopy(event)

    assert handle(event, allowlist("other@example.com, allowed@example.com")) == expected


def test_matches_addresses_regardless_of_case_and_surrounding_spaces() -> None:
    event = sign_up_event("  Allowed@Example.COM ")

    assert handle(event, allowlist(" ALLOWED@example.com ")) is event


def test_rejects_an_address_not_on_the_allowlist() -> None:
    with pytest.raises(AddressNotAllowedError, match="not allowed to sign up"):
        handle(sign_up_event("stranger@example.com"), allowlist("allowed@example.com"))


def test_rejects_a_sign_up_without_an_email_address() -> None:
    with pytest.raises(AddressNotAllowedError):
        handle(sign_up_event(None), allowlist("allowed@example.com"))


def test_rejects_every_sign_up_when_the_allowlist_is_missing() -> None:
    with pytest.raises(SignUpUnavailableError, match="not available"):
        handle(sign_up_event("allowed@example.com"), allowlist(None))


def test_rejects_every_sign_up_when_the_allowlist_is_empty() -> None:
    with pytest.raises(AddressNotAllowedError):
        handle(sign_up_event("allowed@example.com"), allowlist(" , "))


def test_lets_an_administrator_create_any_account() -> None:
    event = sign_up_event("stranger@example.com", trigger_source="PreSignUp_AdminCreateUser")

    assert handle(event, allowlist(None)) is event


def test_rejects_sign_ups_through_an_external_provider_not_on_the_allowlist() -> None:
    event = sign_up_event("stranger@example.com", trigger_source="PreSignUp_ExternalProvider")

    with pytest.raises(AddressNotAllowedError):
        handle(event, allowlist("allowed@example.com"))


@pytest.fixture
def log_output() -> Iterator[io.StringIO]:
    """Everything the handler logs, formatted as Lambda would write it."""
    output = io.StringIO()
    capture = logging.StreamHandler(output)
    capture.setFormatter(logger.registered_formatter)
    stdlib_logger = logging.getLogger(logger.service)
    stdlib_logger.addHandler(capture)
    yield output
    stdlib_logger.removeHandler(capture)


def test_never_logs_the_email_address(log_output: io.StringIO) -> None:
    with pytest.raises(AddressNotAllowedError):
        handle(sign_up_event("stranger@example.com"), allowlist("allowed@example.com"))
    handle(sign_up_event("allowed@example.com"), allowlist("allowed@example.com"))

    logged = log_output.getvalue()
    assert "Sign-up allowed" in logged
    assert "example.com" not in logged
