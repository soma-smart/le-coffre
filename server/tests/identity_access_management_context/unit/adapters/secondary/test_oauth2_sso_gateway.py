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


_VALID = {"sub": "ann", "aud": "vault", "nonce": "n-1", "exp": "in five minutes"}
_ABSENT = object()


def _token(**overrides) -> dict:
    claims = {**_VALID, **overrides}
    if claims.get("exp") == "in five minutes":
        claims["exp"] = int(time.time()) + 300
    claims = {name: value for name, value in claims.items() if value is not _ABSENT}
    return {"id_token": jwt.encode(claims, "signing-key-of-the-provider-32-bytes", algorithm="HS256")}


@pytest.mark.parametrize(
    "overrides",
    [{}, {"aud": ["other", "vault"]}, {"aud": ["other", "vault"], "azp": "vault"}],
    ids=["one audience", "several audiences", "authorized for this client"],
)
def test_an_id_token_for_this_client_and_this_nonce_gives_its_subject(overrides):
    assert OAuth2SsoGateway._check_id_token(_token(**overrides), "vault", "n-1") == "ann"


@pytest.mark.parametrize(
    "token",
    [
        {},
        _token(nonce=_ABSENT),
        _token(nonce="n-2"),
        _token(aud="other"),
        _token(aud=["other"]),
        _token(aud=_ABSENT),
        _token(aud=["other", "vault"], azp="other"),
        _token(exp=int(time.time()) - 120),
        _token(exp=_ABSENT),
        _token(sub=_ABSENT),
    ],
    ids=[
        "no ID token",
        "no nonce",
        "another nonce",
        "another client",
        "other clients",
        "no audience",
        "authorized for another client",
        "expired",
        "no expiry",
        "no subject",
    ],
)
def test_an_id_token_for_another_client_or_login_is_refused(token):
    with pytest.raises(InvalidSsoCodeException):
        OAuth2SsoGateway._check_id_token(token, "vault", "n-1")
