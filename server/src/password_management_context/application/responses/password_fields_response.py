from collections.abc import Mapping
from dataclasses import dataclass

from password_management_context.domain.value_objects import PasswordField


@dataclass(frozen=True)
class PasswordFieldsResponse:
    """The fields one read asked for, and only those.

    A field asked for and empty on the password maps to None. A field missing
    from `values` was not asked for.
    """

    values: Mapping[PasswordField, str | None]
