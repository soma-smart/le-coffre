from dataclasses import dataclass


@dataclass
class AdminLoginCommand:
    email: str
    password: str
    # Resolved by the route from the trusted proxy chain; keys the per-address lock.
    client_ip: str = "unknown"
