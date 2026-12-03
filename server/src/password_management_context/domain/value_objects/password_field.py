from enum import StrEnum


class PasswordField(StrEnum):
    """What a reader may ask of one password.

    An allowlist: a field the entity gains later is not readable until it is
    added here.
    """

    PASSWORD = "password"  # noqa: S105
    LOGIN = "login"
    NAME = "name"
    URL = "url"
