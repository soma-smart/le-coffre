from enum import StrEnum


class OneTimeLinkRevocationReason(StrEnum):
    """Why the system revoked a link on its own.

    A revocation someone asked for carries no reason: they know why. These are
    the ones that would otherwise surprise the link's creator.
    """

    SECRET_CHANGED = "secret_changed"  # noqa: S105  (a reason code, not a credential)
    CREATOR_LOST_ACCESS = "creator_lost_access"
