from dataclasses import dataclass


@dataclass
class NotifyLoginAttemptsSlowedCommand:
    email: str
