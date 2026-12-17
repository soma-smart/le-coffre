from dataclasses import dataclass


@dataclass
class GetSsoAuthorizeUrlCommand:
    state: str
    code_verifier: str
    nonce: str
