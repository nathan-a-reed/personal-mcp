from typing import Protocol

from aws_lambda_powertools.utilities.parameters.exceptions import GetParameterError

from pre_sign_up.service import AllowlistUnavailableError, parse_allowlist


class ParameterReader(Protocol):
    """The part of Powertools' `SSMProvider` the allowlist uses."""

    def get(self, name: str, max_age: int | None = None) -> str | bytes | dict[str, object] | None:
        """Read a parameter, caching it for `max_age` seconds."""
        ...


class SsmAllowlist:
    """The allowlist stored in one SSM parameter."""

    # Removing an address takes effect within this many seconds of the parameter changing.
    CACHE_SECONDS = 60

    def __init__(self, parameter_name: str, parameters: ParameterReader) -> None:
        self._parameter_name = parameter_name
        self._parameters = parameters

    def __call__(self) -> frozenset[str]:
        try:
            value = self._parameters.get(self._parameter_name, max_age=self.CACHE_SECONDS)
        except GetParameterError as error:
            raise AllowlistUnavailableError(str(error)) from error
        if not isinstance(value, str):
            raise AllowlistUnavailableError("The allowlist parameter is not a string.")
        return parse_allowlist(value)
