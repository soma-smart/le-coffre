from dataclasses import dataclass
from datetime import datetime


@dataclass
class ExtensionPairingDetailsResponse:
    """What the approval page shows the user before they decide.

    Everything here except `device_name` is vouched for by the server.
    `device_name` is self-reported by the extension, so the page must label it
    as untrusted rather than present it as fact.
    """

    user_code: str
    device_name: str
    created_at: datetime
    #: When this *request* stops being approvable, minutes away. Not the
    #: lifetime of the credential it would create.
    expires_at: datetime
    #: The same deadline as a duration, measured by the server's clock. The
    #: page counts this down rather than subtracting expires_at from its own
    #: clock: a client clock a minute fast would disable Approve a minute
    #: before the server stops accepting it, and one a minute slow would show
    #: a live button that then fails.
    seconds_left: int
    #: How long the credential itself would last. The approval page states this
    #: one: it is what the user is actually consenting to.
    access_lifetime_seconds: int
    #: How long it would last once approved with the other-address confirmation.
    other_address_access_lifetime_seconds: int
    created_from_ip: str | None
    #: Whether the request was started from the address the page is viewed from.
    from_viewer_address: bool
    is_resolved: bool
