import pytest

from identity_access_management_context.adapters.secondary import OAuth2SsoGateway


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, True), ("true", True), ("TRUE", True), (False, False), ("false", False), ("yes", False), (None, False)],
)
def test_a_verification_sent_as_text_or_null_is_understood(value, expected):
    """A null claim is not an absent one: only an absent claim leaves the decision to the discovery document."""
    user_info = {"email": "ann@example.com", "email_verified": value}

    assert OAuth2SsoGateway._extract_email_verified(user_info) is expected


@pytest.mark.parametrize("fallback", ["mail", "userPrincipalName"])
def test_the_verification_does_not_vouch_for_a_fallback_address(fallback):
    user_info = {fallback: "ann@example.com", "email_verified": True}

    assert OAuth2SsoGateway._extract_email_verified(user_info) is None
