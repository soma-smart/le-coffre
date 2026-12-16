import os
import secrets
import warnings


def get_database_url():
    return os.environ.get("DATABASE_URL", "sqlite:///local_db.sqlite")


def get_app_base_url() -> str:
    """External base URL of the application, used for SSO callbacks and for
    building absolute links back into the app (e.g. in emails). Required — a
    localhost fallback would silently ship broken links and SSO redirects."""
    base_url = os.environ.get("APP_BASE_URL")
    if not base_url:
        raise ValueError(
            "APP_BASE_URL is required. Set it to your application's public URL (e.g. https://le-coffre.yourdomain.com)."
        )
    return base_url.rstrip("/")


def get_jwt_secret_key() -> str:
    """
    Get JWT secret key from environment variable.

    SECURITY: In production, this MUST be set via environment variable.
    The default is only for development and will raise a warning.
    """
    secret = os.environ.get("JWT_SECRET_KEY")

    if not secret:
        # Development fallback - generate a random secret for this session
        # This means tokens won't work across server restarts in dev
        warnings.warn(
            "JWT_SECRET_KEY not set! Using random session key. Set JWT_SECRET_KEY environment variable in production!",
            stacklevel=2,
        )
        secret = secrets.token_urlsafe(32)

    if len(secret) < 32:
        raise ValueError("JWT_SECRET_KEY must be at least 32 characters long")

    return secret


def get_jwt_algorithm() -> str:
    """Get JWT algorithm. Default is HS256."""
    return os.environ.get("JWT_ALGORITHM", "HS256")


def get_jwt_access_token_expiration_seconds() -> int:
    """Get JWT access token expiration time in seconds. Default is 300 seconds (5 minutes)."""
    return int(os.environ.get("JWT_ACCESS_TOKEN_EXPIRATION_MINUTES", "5")) * 60


def get_jwt_refresh_token_expiration_seconds() -> int:
    """Get JWT refresh token expiration time in seconds. Default is 14400 seconds (4 hours)."""
    return int(os.environ.get("JWT_REFRESH_TOKEN_EXPIRATION_HOURS", "4")) * 3600


def get_session_max_lifetime_seconds() -> int:
    """Get the absolute session lifetime in seconds. Default is 14400 seconds (4 hours).

    Unlike the refresh token expiration (a sliding window renewed on each
    rotation), this caps the total age of a session: once exceeded, refresh is
    refused and the user must log in again, no matter how active they were.
    """
    return int(os.environ.get("SESSION_MAX_LIFETIME_HOURS", "4")) * 3600


def _positive_int(name: str, default: str) -> int:
    """Read an integer setting that only makes sense above zero.

    Read in the lifespan, so a bad value stops the application at startup with
    the variable named, rather than surfacing later as every token being born
    expired or every pairing timing out before the approval page has loaded.
    """
    raw = os.environ.get(name, default)
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}") from error
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value}")
    return value


def _non_negative_int(name: str, default: str) -> int:
    """Read an integer setting where 0 turns something off."""
    raw = os.environ.get(name, default)
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a non-negative integer, got {raw!r}") from error
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value}")
    return value


def get_extension_token_lifetime_seconds() -> int:
    """Absolute lifetime of a browser-extension token. Default 30 days.

    Absolute, with no sliding renewal: a sliding window means a stolen token
    never expires as long as the thief keeps using it. Re-pairing is the
    recovery path, which is cheap because it reuses the normal web login.
    """
    return _positive_int("EXTENSION_TOKEN_LIFETIME_DAYS", "30") * 86400


def get_extension_token_inactivity_seconds() -> int:
    """How long an extension token may go unused before it stops working. Default 14 days.

    The absolute lifetime bounds a token that is in use; this bounds one that
    is not. A browser profile that has not opened the extension in two weeks
    is a laptop in a drawer, a colleague who left, or a machine that was
    reinstalled, and none of them should still hold a read grant on the vault
    for the rest of the month. Re-pairing is the recovery path.

    Set it to the token lifetime or above to disable the effect.
    """
    return _positive_int("EXTENSION_TOKEN_INACTIVITY_DAYS", "14") * 86400


def get_extension_pairing_lifetime_seconds() -> int:
    """How long an unapproved pairing request stays redeemable. Default 10 minutes.

    Short on purpose: the window only has to cover "click connect, log in on the
    website, click approve". Five minutes was too short in practice, because
    that middle step can be a full SSO round trip with a second factor, and a
    request that dies mid-login costs the user the whole flow. Both screens
    count the deadline down so nobody has to guess how long is left.
    """
    return _positive_int("EXTENSION_PAIRING_LIFETIME_SECONDS", "600")


def get_extension_pairing_poll_interval_seconds() -> int:
    """Interval the extension is told to wait between exchange attempts.

    Returned to the client rather than assumed, so the polling rate can be
    tuned against the pairing rate-limit bucket without shipping a new
    extension build.
    """
    return _positive_int("EXTENSION_PAIRING_POLL_INTERVAL_SECONDS", "5")


def get_extension_last_used_coarsening_seconds() -> int:
    """Minimum gap between two `last_used_at` writes for the same token, extension or service account.

    The column only feeds a "last used" label, on the connected-devices screen
    and on a service account, so writing on every request would be pure write
    amplification. A service account's own date is written only when its
    token's is, so it is coarsened the same way.
    """
    return int(os.environ.get("EXTENSION_LAST_USED_COARSENING_SECONDS", "300"))


def is_production() -> bool:
    """Check if running in production environment."""
    return os.environ.get("ENVIRONMENT", "development") == "production"


def get_cookie_secure_setting() -> bool:
    """
    Get cookie secure setting based on environment.
    In production, cookies should only be sent over HTTPS (secure=True).
    In development/testing, allow HTTP (secure=False).
    """
    return is_production()


# ── Rate Limiting ────────────────────────────────────────────────


def get_rate_limit_enabled() -> bool:
    """Whether rate limiting is enabled. Default is True."""
    return os.environ.get("RATE_LIMIT_ENABLED", "true").lower() == "true"


def get_rate_limit_user_max_requests() -> int:
    """Max requests per window for authenticated callers (per-user bucket). Default 300."""
    return int(os.environ.get("RATE_LIMIT_USER_MAX_REQUESTS", "300"))


def get_rate_limit_unauth_max_requests() -> int:
    """Max requests per window for unauthenticated callers (per-IP bucket). Default 30."""
    return int(os.environ.get("RATE_LIMIT_UNAUTH_MAX_REQUESTS", "30"))


def get_rate_limit_auth_max_requests() -> int:
    """Max requests per window on /api/auth/login (per-IP auth-route floor). Default 100."""
    return int(os.environ.get("RATE_LIMIT_AUTH_MAX_REQUESTS", "100"))


def get_rate_limit_vault_max_requests() -> int:
    """Max requests per window on vault-mutation endpoints (per-IP vault floor). Default 30.

    Covers the unauthenticated unlock flow (``/vault/unlock``),
    ``/vault/setup`` and ``/vault/validate-setup``. A per-IP floor blunts flooding without
    hindering the legitimate low-volume unlock ceremony.
    """
    return int(os.environ.get("RATE_LIMIT_VAULT_MAX_REQUESTS", "30"))


def get_rate_limit_vault_sensitive_max_requests() -> int:
    """Max destructive vault operations allowed per sensitive window, GLOBALLY. Default 1.

    Applies a single shared bucket (all callers, all IPs) to the vault-overwriting ``/vault/setup``.
    Combined with the window below this enforces "at most once per minute" so an anonymous
    attacker cannot loop it to re-initialize a setup in progress.
    """
    return int(os.environ.get("RATE_LIMIT_VAULT_SENSITIVE_MAX_REQUESTS", "1"))


def get_rate_limit_vault_sensitive_window_seconds() -> int:
    """Window for the global destructive-vault-operation throttle. Default 60 (1 minute)."""
    return int(os.environ.get("RATE_LIMIT_VAULT_SENSITIVE_WINDOW_SECONDS", "60"))


def get_rate_limit_one_time_link_max_requests() -> int:
    """Max one-time link redemptions per window, per IP. Default 10.

    ``/one-time-links/consume`` is anonymous, so without a floor of its own it
    would fall into the shared unauthenticated per-IP bucket and compete with the
    recipient's ordinary browsing. A dedicated floor keeps redemption working for
    several recipients behind one NAT while still bounding abuse. The 256-bit
    token is not enumerable, so this is about limiting noise, not guessing.
    """
    return int(os.environ.get("RATE_LIMIT_ONE_TIME_LINK_MAX_REQUESTS", "10"))


def get_rate_limit_extension_pairing_max_requests() -> int:
    """Max pairing calls per window, per IP. Default 30.

    The pairing endpoints are anonymous, so without a floor of their own they
    would fall into the shared unauthenticated per-IP bucket and compete with
    everything else behind the same NAT. An honest extension polls the exchange
    every EXTENSION_PAIRING_POLL_INTERVAL_SECONDS for at most the pairing
    lifetime, which at the defaults is 12 calls a minute for ten minutes: well
    inside 30 per minute.
    """
    return int(os.environ.get("RATE_LIMIT_EXTENSION_PAIRING_MAX_REQUESTS", "30"))


def get_rate_limit_bearer_miss_max_requests() -> int:
    """Failed extension-token lookups allowed per window, per IP. Default 30.

    Not a request budget. The rate-limit middleware has to read the database to
    learn which bucket an extension belongs to, and that read happens before any
    bucket is consulted, on a request whose credential may be worthless. This
    counter is charged only when the lookup finds nothing, so a paired extension
    never spends it however busy it is, while a caller sending made-up tokens
    exhausts it in a handful of requests and stops reaching the database.

    Raise it only if legitimate extensions behind one address are losing their
    per-user bucket, which would mean their tokens are genuinely being rejected.
    """
    return int(os.environ.get("RATE_LIMIT_BEARER_MISS_MAX_REQUESTS", "30"))


def get_expired_share_retention_seconds() -> int:
    """How long an expired share stays visible before being purged. Default 7 days.

    Expiry is enforced when access is read, so a lapsed share grants nothing the
    moment its deadline passes. The row is kept a while longer purely so its
    owner sees that the access ran out and can extend it in one click instead of
    rebuilding it from memory.
    """
    return int(os.environ.get("EXPIRED_SHARE_RETENTION_SECONDS", str(7 * 24 * 60 * 60)))


def get_rate_limit_window_seconds() -> int:
    """Sliding window duration in seconds. Default 60 (1 minute)."""
    return int(os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "60"))


def get_rate_limit_trusted_proxies() -> str:
    """Comma-separated TCP peer IPs or CIDR ranges whose X-Forwarded-For header is trusted.

    Default: loopback only (``127.0.0.1,::1``), which covers nginx on the same
    host. A proxy in another container or pod (the bundled docker-compose, a
    K8s ingress) must be listed. Parsed by ``security.client_ip.TrustedProxies``.
    """
    return os.environ.get("RATE_LIMIT_TRUSTED_PROXIES", "127.0.0.1,::1")


def get_rate_limit_trusted_proxy_hops() -> int:
    """Number of trusted proxy hops between the client and the backend. Default 1."""
    return int(os.environ.get("RATE_LIMIT_TRUSTED_PROXY_HOPS", "1"))


def get_sso_allow_private_networks() -> bool:
    """Allow SSO endpoints to target http/private/internal addresses.

    Default ``false`` (secure-by-default): SSO URLs must be https and must not
    resolve to private/loopback/link-local addresses, preventing SSRF against
    internal services and cloud metadata endpoints. Set to ``true`` only for
    local development or the localhost-bound OIDC mock used in tests.
    """
    return os.environ.get("SSO_ALLOW_PRIVATE_NETWORKS", "false").lower() == "true"


# ── Login Lockout ────────────────────────────────────────────────


def get_login_max_failed_attempts() -> int:
    """Consecutive failed login attempts before an account is locked. Default 5."""
    return int(os.environ.get("LOGIN_MAX_FAILED_ATTEMPTS", "5"))


def get_login_lockout_seconds() -> int:
    """Duration in seconds an account stays locked after hitting the failure threshold. Default 300."""
    return int(os.environ.get("LOGIN_LOCKOUT_SECONDS", "300"))


def get_login_email_slowdown_threshold() -> int:
    """Failed attempts on one email, across all addresses, before its attempts are slowed down.

    Past it, each further attempt waits twice as long as the previous one, from
    1 s up to LOGIN_LOCKOUT_SECONDS. 0 disables the slowdown. Default 20.
    """
    return int(os.environ.get("LOGIN_EMAIL_SLOWDOWN_THRESHOLD", "20"))


# ── Email (SMTP) ────────────────────────────────────────────────


def get_smtp_host() -> str:
    """SMTP relay hostname. Required — email delivery must actually work, so
    there is no fallback that would silently point at a relay that isn't there."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        raise ValueError("SMTP_HOST is required. Set it to your SMTP relay's hostname.")
    return host


def get_smtp_port() -> int:
    """SMTP relay port. Required — no default, since the correct port depends
    entirely on the relay and TLS mode (25/587/465 all being standard)."""
    port = os.environ.get("SMTP_PORT")
    if not port:
        raise ValueError("SMTP_PORT is required. Set it to your SMTP relay's port.")
    return int(port)


def get_smtp_from_address() -> str:
    """From address used for all outgoing emails. Required."""
    from_address = os.environ.get("SMTP_FROM_ADDRESS")
    if not from_address:
        raise ValueError("SMTP_FROM_ADDRESS is required. Set it to the address outgoing emails should come from.")
    return from_address


def get_smtp_username() -> str | None:
    """SMTP auth username. Unset means the relay does not require authentication."""
    return os.environ.get("SMTP_USERNAME") or None


def get_smtp_password() -> str | None:
    """SMTP auth password. Unset means the relay does not require authentication."""
    return os.environ.get("SMTP_PASSWORD") or None


def get_smtp_tls_mode() -> str:
    """SMTP TLS mode: "none", "implicit" (SMTPS, typically port 465, whole
    connection wrapped in TLS from the start), or "starttls" (opportunistic upgrade
    after connecting in plaintext, typically port 587). Required — no default,
    so a deployment can't end up unencrypted by omission."""
    tls_mode = os.environ.get("SMTP_TLS_MODE")
    if not tls_mode:
        raise ValueError('SMTP_TLS_MODE is required. Set it to "none", "implicit", or "starttls".')
    return tls_mode.lower()


# ── Service Accounts ─────────────────────────────────────────────


def get_max_active_service_accounts_per_group() -> int:
    """How many service accounts may be active at once in one group. Default 10."""
    return int(os.environ.get("MAX_ACTIVE_SERVICE_ACCOUNTS_PER_GROUP", "10"))


def get_service_account_token_inactivity_seconds() -> int:
    """How long a service account's token may go unused before it stops working. Default 180 days.

    0 turns the limit off. Read on every authentication, so a change applies to
    tokens already issued. Rotating the token gives an expired account a
    working one again.
    """
    return _non_negative_int("SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS", "180") * 86400
