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


def _token(**claims) -> dict:
    return {"id_token": jwt.encode(claims, "signing-key-of-the-provider-32-bytes", algorithm="HS256")}


@pytest.mark.parametrize("audience", ["vault", ["other", "vault"]])
def test_an_id_token_for_this_client_and_this_nonce_is_accepted(audience):
    OAuth2SsoGateway._check_id_token(_token(aud=audience, nonce="n-1"), "vault", "n-1")


@pytest.mark.parametrize(
    "token",
    [
        {},
        _token(aud="vault"),
        _token(aud="vault", nonce="n-2"),
        _token(aud="other", nonce="n-1"),
        _token(aud=["other"], nonce="n-1"),
        _token(nonce="n-1"),
    ],
    ids=["no ID token", "no nonce", "another nonce", "another client", "other clients", "no audience"],
)
def test_an_id_token_for_another_client_or_login_is_refused(token):
    with pytest.raises(InvalidSsoCodeException):
        OAuth2SsoGateway._check_id_token(token, "vault", "n-1")
