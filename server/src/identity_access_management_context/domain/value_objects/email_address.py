from dataclasses import dataclass


@dataclass(frozen=True)
class EmailAddress:
    """An email as the application stores, looks up and compares it.

    One person, one email: `Bob@Example.com ` and `bob@example.com` are the same
    address, so the whole address is kept trimmed and in lower case. Its format
    is not checked: providers sign users in with addresses of their own shape.
    """

    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", self.value.strip().lower())
