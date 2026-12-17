from dataclasses import dataclass


@dataclass
class SsoLoginCommand:
    code: str
    code_verifier: str
    """The PKCE verifier of the browser that started the login."""
    nonce: str
    """The nonce of that browser, which the ID token must carry."""
