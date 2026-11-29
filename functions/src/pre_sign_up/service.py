from collections.abc import Callable


class SignUpRejectedError(Exception):
    """The sign-up is not allowed. The message is shown to the person signing up."""


class AddressNotAllowedError(SignUpRejectedError):
    def __init__(self) -> None:
        super().__init__("This email address is not allowed to sign up.")


class SignUpUnavailableError(SignUpRejectedError):
    """The allowlist could not be read, so no address can be checked."""

    def __init__(self) -> None:
        super().__init__("Sign-up is not available right now.")


class AllowlistUnavailableError(Exception):
    """The allowlist could not be read."""


def parse_allowlist(value: str) -> frozenset[str]:
    """Comma-separated addresses, compared without case or surrounding spaces."""
    return frozenset(address.strip().casefold() for address in value.split(",") if address.strip())


def check_sign_up(email: str | None, read_allowlist: Callable[[], frozenset[str]]) -> None:
    """Allow a sign-up only for an address on the allowlist.

    A missing or unreadable allowlist rejects every sign-up, so a deployment
    mistake can never open sign-up to anyone.
    """
    if not email or not email.strip():
        raise AddressNotAllowedError
    try:
        allowlist = read_allowlist()
    except AllowlistUnavailableError as error:
        raise SignUpUnavailableError from error
    if email.strip().casefold() not in allowlist:
        raise AddressNotAllowedError
