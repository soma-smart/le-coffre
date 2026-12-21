import time

import jwt
import pytest

from identity_access_management_context.adapters.secondary import OAuth2SsoGateway
from identity_access_management_context.domain.exceptions import InvalidSsoCodeException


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


class _In:
    """A time claim, resolved when the token is built so that a slow run cannot shift it."""

    def __init__(self, seconds: int):
        self.seconds = seconds


_VALID = {"sub": "ann", "aud": "vault", "nonce": "n-1", "exp": _In(300)}
_ABSENT = object()


def _token(**overrides) -> dict:
    claims = {**_VALID, **overrides}
    now = int(time.time())
    claims = {
        name: now + value.seconds if isinstance(value, _In) else value
        for name, value in claims.items()
        if value is not _ABSENT
    }
    return {"id_token": jwt.encode(claims, "signing-key-of-the-provider-32-bytes", algorithm="HS256")}


@pytest.mark.parametrize(
    "overrides",
    [{}, {"aud": ["other", "vault"]}, {"aud": ["other", "vault"], "azp": "vault"}, {"nbf": _In(0)}],
    ids=["one audience", "several audiences", "authorized for this client", "valid from now"],
)
def test_an_id_token_for_this_client_and_this_nonce_gives_its_subject(overrides):
    assert OAuth2SsoGateway._check_id_token(_token(**overrides), "vault", "n-1") == "ann"


def test_a_response_without_id_token_is_refused():
    with pytest.raises(InvalidSsoCodeException):
        OAuth2SsoGateway._check_id_token({}, "vault", "n-1")


@pytest.mark.parametrize(
    "overrides",
    [
        {"nonce": _ABSENT},
        {"nonce": "n-2"},
        {"aud": "other"},
        {"aud": ["other"]},
        {"aud": _ABSENT},
        {"aud": ["other", "vault"], "azp": "other"},
        {"exp": _In(-120)},
        {"exp": _ABSENT},
        {"nbf": _In(600)},
        {"sub": _ABSENT},
        {"sub": ""},
    ],
    ids=[
        "no nonce",
        "another nonce",
        "another client",
        "other clients",
        "no audience",
        "authorized for another client",
        "expired",
        "no expiry",
        "not valid yet",
        "no subject",
        "empty subject",
    ],
)
def test_an_id_token_for_another_client_or_login_is_refused(overrides):
    with pytest.raises(InvalidSsoCodeException):
        OAuth2SsoGateway._check_id_token(_token(**overrides), "vault", "n-1")
