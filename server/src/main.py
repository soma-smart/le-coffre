import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError as SQLAlchemyOperationalError
from sqlalchemy.orm import sessionmaker
from sqlmodel import Session, create_engine
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_delay,
    wait_exponential_jitter,
)

from alembic import command
from config import (
    get_app_base_url,
    get_database_url,
    get_jwt_access_token_expiration_seconds,
    get_jwt_algorithm,
    get_jwt_refresh_token_expiration_seconds,
    get_jwt_secret_key,
    get_login_email_slowdown_threshold,
    get_login_lockout_seconds,
    get_login_max_failed_attempts,
    get_rate_limit_auth_max_requests,
    get_rate_limit_bearer_miss_max_requests,
    get_rate_limit_enabled,
    get_rate_limit_extension_pairing_max_requests,
    get_rate_limit_one_time_link_max_requests,
    get_rate_limit_trusted_proxies,
    get_rate_limit_trusted_proxy_hops,
    get_rate_limit_unauth_max_requests,
    get_rate_limit_user_max_requests,
    get_rate_limit_vault_max_requests,
    get_rate_limit_vault_sensitive_max_requests,
    get_rate_limit_vault_sensitive_window_seconds,
    get_rate_limit_window_seconds,
    get_service_account_token_inactivity_seconds,
    get_smtp_from_address,
    get_smtp_host,
    get_smtp_password,
    get_smtp_port,
    get_smtp_tls_mode,
    get_smtp_username,
    get_sso_allow_private_networks,
)
from identity_access_management_context.adapters.primary.fastapi.routes import (
    get_admin_management_router,
    get_authentication_router,
    get_extension_router,
    get_group_management_router,
    get_service_account_router,
    get_user_management_router,
)
from identity_access_management_context.adapters.primary.private_api import (
    GroupOwnershipInfoApi,
    UserContactInfoApi,
)
from identity_access_management_context.adapters.secondary import (
    BcryptHashingGateway,
    InMemoryLoginLockoutGateway,
    JwtTokenGateway,
    OAuth2SsoGateway,
    PrivateApiSsoEncryptionGateway,
    SsoUrlValidator,
)
from identity_access_management_context.domain.events import (
    ExtensionPairedEvent,
    LoginAttemptsSlowedEvent,
    OwnerAddedToGroupEvent,
    ServiceAccountIssuerLeftGroupEvent,
    UserDeletedEvent,
)
from monitoring import setup_logging, setup_monitoring
from notification_context.adapters.primary.events import (
    ExtensionPairedEventSubscriber,
    GroupOwnerPromotedEventSubscriber,
    LoginAttemptsSlowedEventSubscriber,
    ServiceAccountIssuerLeftEventSubscriber,
    UserDeletedEventSubscriber,
    VaultStateChangedEventSubscriber,
)
from notification_context.adapters.primary.fastapi.routes import get_notification_router
from notification_context.adapters.secondary import (
    PrivateApiGroupOwnershipGateway,
    PrivateApiRecipientGateway,
    PrivateApiUserContactGateway,
)
from notification_context.application.use_cases import (
    NotifyExtensionPairedUseCase,
    NotifyGroupOwnerPromotedUseCase,
    NotifyLoginAttemptsSlowedUseCase,
    NotifyServiceAccountIssuerLeftUseCase,
)
from password_management_context.adapters.primary.fastapi.routes import (
    get_password_management_router,
)
from password_management_context.adapters.secondary import (
    PrivateApiPasswordEncryptionGateway,
)
from security import (
    BearerReadOnlyMiddleware,
    CsrfMiddleware,
    CsrfTokenManager,
    InMemoryRateLimiter,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    apply_security_headers,
    csrf_router,
)
from security.client_ip import TrustedProxies
from shared_kernel.adapters.primary.cookie_revocation import replay_cookie_revocations
from shared_kernel.adapters.primary.request_id_middleware import (
    RequestIdFilter,
    RequestIdMiddleware,
)
from shared_kernel.adapters.secondary import (
    InMemoryDomainEventPublisher,
    SmtpEmailGateway,
    SmtpTlsMode,
    UtcTimeGateway,
)
from vault_management_context.adapters.primary.fastapi.routes import (
    get_vault_management_router,
)
from vault_management_context.adapters.primary.private_api import EncryptionApi
from vault_management_context.adapters.secondary import (
    AesEncryptionGateway,
    CryptoShamirGateway,
    InMemoryShareRepository,
    InMemoryVaultSessionGateway,
    SqlVaultEventRepository,
    SqlVaultRepository,
)
from vault_management_context.application.use_cases import (
    DecryptUseCase,
    EncryptUseCase,
    RecordVaultLockedOnStartupUseCase,
)
from vault_management_context.domain.events import VaultLockedEvent, VaultUnlockedEvent

setup_logging()
logging.getLogger().addFilter(RequestIdFilter())

logger = logging.getLogger(__name__)

# Bound on draining each notification executor at shutdown: see
# _shutdown_notification_executor().
NOTIFICATION_SHUTDOWN_TIMEOUT_SECONDS = 15


def run_migrations() -> None:
    """Run Alembic migrations with exponential backoff retry on transient DB errors."""
    alembic_ini_path = Path(__file__).parent.parent / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini_path))
    database_url = get_database_url().replace("%", "%%")
    alembic_cfg.set_main_option("sqlalchemy.url", database_url)
    _run_migrations_with_retry(alembic_cfg)


@retry(
    wait=wait_exponential_jitter(initial=2, max=60),
    retry=retry_if_exception_type(SQLAlchemyOperationalError),
    stop=stop_after_delay(600),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def _run_migrations_with_retry(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")


def _build_engine(database_url: str):
    """Build SQLAlchemy engine with appropriate settings for the database type."""
    # A failing statement would otherwise carry its bound values in its message,
    # and so into every log line and trace span that records it: the token hash
    # of each bearer lookup, for one.
    kwargs: dict = {"pool_pre_ping": True, "hide_parameters": True}
    if database_url.startswith("postgresql"):
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 10
        kwargs["connect_args"] = {"connect_timeout": 10}
        kwargs["pool_timeout"] = 5
    return create_engine(database_url, **kwargs)


def _record_vault_locked_on_startup(session_maker, event_publisher) -> None:
    """A start always leaves the vault locked (its key only lives in memory): record it once."""
    try:
        with session_maker() as session:
            RecordVaultLockedOnStartupUseCase(
                SqlVaultRepository(session), event_publisher, SqlVaultEventRepository(session)
            ).execute()
    except Exception:  # noqa: BLE001 - bookkeeping for notifications/audit: must never keep the app from starting
        logger.error("Failed to record the vault lock caused by this server start", exc_info=True)


async def _shutdown_notification_executor(executor: ThreadPoolExecutor, timeout_seconds: float) -> None:
    """Drains queued notification emails, bounded.

    Each email is one SmtpEmailGateway.send() with its own 10s connection timeout;
    an unreachable SMTP relay at shutdown time would otherwise make an unbounded
    queue of pending notifications block wait=True for that long, delaying — and,
    on a SIGKILL from an orchestrator's grace period, losing — the OTel flush that
    must run right after this. Anything still queued past the deadline is
    cancelled; a send already in flight keeps running in its worker thread but is
    no longer waited on.
    """
    try:
        await asyncio.wait_for(asyncio.to_thread(executor.shutdown, wait=True), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        logger.warning(
            "Notification executor did not drain within %ss: SMTP relay likely "
            "unreachable. Cancelling queued notifications so shutdown can proceed.",
            timeout_seconds,
        )
        executor.shutdown(wait=False, cancel_futures=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ready = False
    app.state.migration_failed = False

    # Read on every authentication, cookie ones included: a bad value must stop the startup instead.
    get_service_account_token_inactivity_seconds()

    engine = _build_engine(get_database_url())

    # Create session maker for creating sessions per request
    SessionLocal = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    app.state.session_maker = SessionLocal

    # Stateless gateways that don't need a session
    shamir_gateway = CryptoShamirGateway()
    encryption_gateway = AesEncryptionGateway()
    vault_session_gateway = InMemoryVaultSessionGateway()
    share_repository = InMemoryShareRepository()

    app.state.shamir_gateway = shamir_gateway
    app.state.encryption_gateway = encryption_gateway
    app.state.vault_session_gateway = vault_session_gateway
    app.state.share_repository = share_repository

    # Encryption use cases and API (stateless)
    encrypt_use_case = EncryptUseCase(encryption_gateway, vault_session_gateway)
    decrypt_use_case = DecryptUseCase(encryption_gateway, vault_session_gateway)
    encryption_api = EncryptionApi(encrypt_use_case, decrypt_use_case)
    password_encryption_gateway = PrivateApiPasswordEncryptionGateway(encryption_api)

    app.state.password_encryption_gateway = password_encryption_gateway

    # IAM dependencies (stateless)
    app.state.time_provider = UtcTimeGateway()
    # IAM uses SSO encryption gateway (same underlying API)
    sso_encryption_gateway = PrivateApiSsoEncryptionGateway(encryption_api)
    app.state.sso_encryption_gateway = sso_encryption_gateway

    password_hashing_gateway = BcryptHashingGateway()
    app.state.password_hashing_gateway = password_hashing_gateway

    token_gateway = JwtTokenGateway(
        secret_key=get_jwt_secret_key(),
        algorithm=get_jwt_algorithm(),
        access_token_expiration_seconds=get_jwt_access_token_expiration_seconds(),
        refresh_token_expiration_seconds=get_jwt_refresh_token_expiration_seconds(),
    )
    app.state.token_gateway = token_gateway

    # CSRF token manager (tokens valid for entire session)
    csrf_token_manager = CsrfTokenManager()
    app.state.csrf_token_manager = csrf_token_manager

    # SSO Gateway (stateless)
    base_url = get_app_base_url()
    sso_gateway = OAuth2SsoGateway(
        redirect_uri=f"{base_url}/sso/callback",
        scope="openid email profile",
        provider="oauth2",
        url_validator=SsoUrlValidator(allow_private_networks=get_sso_allow_private_networks()),
    )
    app.state.sso_gateway = sso_gateway

    # Domain event publisher (stateless)
    domain_event_publisher = InMemoryDomainEventPublisher()
    app.state.domain_event_publisher = domain_event_publisher

    # Email gateway (stateless)
    email_gateway = SmtpEmailGateway(
        host=get_smtp_host(),
        port=get_smtp_port(),
        from_address=get_smtp_from_address(),
        username=get_smtp_username(),
        password=get_smtp_password(),
        tls_mode=SmtpTlsMode(get_smtp_tls_mode()),
    )
    app.state.email_gateway = email_gateway

    # Notification: group-owner-promotion email (reactive, subscribes to OwnerAddedToGroupEvent)
    group_ownership_info_api = GroupOwnershipInfoApi(session_maker=SessionLocal)
    group_ownership_gateway = PrivateApiGroupOwnershipGateway(group_ownership_info_api)
    notify_owner_promoted_use_case = NotifyGroupOwnerPromotedUseCase(
        group_ownership_gateway, email_gateway, app_base_url=base_url
    )
    owner_promoted_subscriber = GroupOwnerPromotedEventSubscriber(notify_owner_promoted_use_case)
    domain_event_publisher.subscribe(OwnerAddedToGroupEvent, owner_promoted_subscriber.handle)

    # Emails sent off the request thread, one at a time and in order.
    # Notification: a browser extension was paired (reactive, subscribes to
    # ExtensionPairedEvent). The net under the approval page: whoever approved
    # a pairing they did not start hears about it within minutes.
    user_contact_gateway = PrivateApiUserContactGateway(UserContactInfoApi(session_maker=SessionLocal))
    notify_extension_paired_use_case = NotifyExtensionPairedUseCase(
        user_contact_gateway, email_gateway, app_base_url=base_url
    )
    extension_paired_subscriber = ExtensionPairedEventSubscriber(notify_extension_paired_use_case)
    domain_event_publisher.subscribe(ExtensionPairedEvent, extension_paired_subscriber.handle)

    # Notification: someone left a group holding service account tokens they issued
    # (subscribes to ServiceAccountIssuerLeftGroupEvent). Tells the remaining owners what to renew.
    notify_issuer_left_use_case = NotifyServiceAccountIssuerLeftUseCase(
        PrivateApiRecipientGateway(UserContactInfoApi(session_maker=SessionLocal)), email_gateway, app_base_url=base_url
    )
    # Its own executor: one email batch per group, sent off the departure request.
    group_notification_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="group-notifications")
    issuer_left_subscriber = ServiceAccountIssuerLeftEventSubscriber(
        notify_issuer_left_use_case, executor=group_notification_executor
    )
    domain_event_publisher.subscribe(ServiceAccountIssuerLeftGroupEvent, issuer_left_subscriber.handle)

    # Notification: failed sign-ins on one email reached the slowdown threshold
    # (subscribes to LoginAttemptsSlowedEvent, once per episode).
    notify_login_attempts_slowed_use_case = NotifyLoginAttemptsSlowedUseCase(
        user_contact_gateway, email_gateway, app_base_url=base_url
    )
    # Its own executor: a burst of these must not hold up the vault emails below.
    login_notification_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="login-notifications")
    login_attempts_slowed_subscriber = LoginAttemptsSlowedEventSubscriber(
        notify_login_attempts_slowed_use_case, executor=login_notification_executor
    )
    domain_event_publisher.subscribe(LoginAttemptsSlowedEvent, login_attempts_slowed_subscriber.handle)

    # Notification: drop a deleted user's notification preferences (subscribes to UserDeletedEvent)
    user_deleted_subscriber = UserDeletedEventSubscriber(session_maker=SessionLocal)
    domain_event_publisher.subscribe(UserDeletedEvent, user_deleted_subscriber.handle)

    # Notification: vault lock / unlock emails to opted-in users (reactive, subscribes
    # to VaultLockedEvent / VaultUnlockedEvent). Sent off the request thread, in order.
    vault_notification_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vault-notifications")
    vault_state_subscriber = VaultStateChangedEventSubscriber(
        session_maker=SessionLocal,
        recipient_gateway=PrivateApiRecipientGateway(UserContactInfoApi(session_maker=SessionLocal)),
        email_gateway=email_gateway,
        app_base_url=base_url,
        executor=vault_notification_executor,
    )
    domain_event_publisher.subscribe(VaultLockedEvent, vault_state_subscriber.handle_locked)
    domain_event_publisher.subscribe(VaultUnlockedEvent, vault_state_subscriber.handle_unlocked)

    # Rate limiter (in-memory sliding window)
    rate_limiter = InMemoryRateLimiter()
    app.state.rate_limiter = rate_limiter
    app.state.rate_limit_user_max_requests = get_rate_limit_user_max_requests()
    app.state.rate_limit_unauth_max_requests = get_rate_limit_unauth_max_requests()
    app.state.rate_limit_auth_max_requests = get_rate_limit_auth_max_requests()
    app.state.rate_limit_vault_max_requests = get_rate_limit_vault_max_requests()
    app.state.rate_limit_vault_sensitive_max_requests = get_rate_limit_vault_sensitive_max_requests()
    app.state.rate_limit_vault_sensitive_window_seconds = get_rate_limit_vault_sensitive_window_seconds()
    app.state.rate_limit_one_time_link_max_requests = get_rate_limit_one_time_link_max_requests()
    app.state.rate_limit_extension_pairing_max_requests = get_rate_limit_extension_pairing_max_requests()
    app.state.rate_limit_bearer_miss_max_requests = get_rate_limit_bearer_miss_max_requests()
    app.state.rate_limit_window_seconds = get_rate_limit_window_seconds()
    app.state.rate_limit_trusted_proxies = TrustedProxies.parse(get_rate_limit_trusted_proxies())
    app.state.rate_limit_trusted_proxy_hops = get_rate_limit_trusted_proxy_hops()

    # Login throttling (lock per email and address, slowdown per email; in-memory)
    login_lockout_gateway = InMemoryLoginLockoutGateway(
        max_failures=get_login_max_failed_attempts(),
        lockout_seconds=get_login_lockout_seconds(),
        email_slowdown_threshold=get_login_email_slowdown_threshold(),
    )
    app.state.login_lockout_gateway = login_lockout_gateway

    db_url = get_database_url()
    db_type = "postgresql" if db_url.startswith("postgresql") else "sqlite"

    async def _run_migrations_in_background():
        try:
            logger.info("Starting database migrations...")
            await asyncio.to_thread(run_migrations)
            await asyncio.to_thread(_record_vault_locked_on_startup, SessionLocal, domain_event_publisher)
            app.state.ready = True
            logger.info("Database migrations completed — application is ready")
        except asyncio.CancelledError:
            logger.warning("Migration task cancelled during shutdown — migration was in progress")
            raise
        except Exception:
            app.state.migration_failed = True
            logger.critical(
                "Database migrations failed — liveness probe will fail to trigger a restart",
                exc_info=True,
            )

    app.state.migration_task = asyncio.create_task(_run_migrations_in_background())
    logger.info("Application started — db=%s base_url=%s", db_type, base_url)
    yield
    app.state.migration_task.cancel()
    try:
        await asyncio.wait_for(app.state.migration_task, timeout=5.0)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    # Let queued notifications go out rather than drop them, but bounded:
    # see _shutdown_notification_executor().
    await asyncio.gather(
        _shutdown_notification_executor(vault_notification_executor, NOTIFICATION_SHUTDOWN_TIMEOUT_SECONDS),
        _shutdown_notification_executor(login_notification_executor, NOTIFICATION_SHUTDOWN_TIMEOUT_SECONDS),
        _shutdown_notification_executor(group_notification_executor, NOTIFICATION_SHUTDOWN_TIMEOUT_SECONDS),
    )
    logger.info("Application shutting down")
    # Flush and shut down OTel providers to avoid losing buffered spans/metrics/logs
    if _otel_providers is not None:
        tracer_provider, meter_provider, logger_provider = _otel_providers
        await asyncio.to_thread(tracer_provider.force_flush)
        await asyncio.to_thread(tracer_provider.shutdown)
        await asyncio.to_thread(meter_provider.force_flush)
        await asyncio.to_thread(meter_provider.shutdown)
        await asyncio.to_thread(logger_provider.force_flush)
        await asyncio.to_thread(logger_provider.shutdown)


# Create the main app with lifespan
# root_path="/api" ensures OpenAPI docs are served at /api/openapi.json
app = FastAPI(lifespan=lifespan, root_path="/api")


# Add CSRF protection middleware
app.add_middleware(CsrfMiddleware)
app.add_middleware(BearerReadOnlyMiddleware)
app.add_middleware(RequestIdMiddleware)

# Add rate limiting middleware (runs before CSRF since middlewares execute in reverse order)
if get_rate_limit_enabled():
    app.add_middleware(RateLimitMiddleware)
_otel_providers = setup_monitoring(app)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled exception on %s %s", request.method, request.url.path, exc_info=exc)
    return apply_security_headers(
        request,
        replay_cookie_revocations(request, JSONResponse(status_code=500, content={"detail": "Internal server error"})),
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    if exc.status_code >= 500:
        logger.error(
            "HTTP %d on %s %s: %s",
            exc.status_code,
            request.method,
            request.url.path,
            exc.detail,
        )
    return replay_cookie_revocations(
        request,
        JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        ),
    )


def _is_health_probe(path: str) -> bool:
    """Liveness/readiness probes must stay reachable while the app is starting up."""
    normalized = path.rstrip("/")
    return normalized.endswith("/health") or normalized.endswith("/health/ready")


@app.middleware("http")
async def readiness_gate(request: Request, call_next):
    """Return 503 until background migrations finish, instead of leaking raw DB errors.

    Database-backed routes would otherwise hit tables that do not exist yet during
    the startup window and surface a 500 with a raw ``no such table`` message. The
    health probes are exempt so liveness/readiness keep reporting the real state.
    """
    if not _is_health_probe(request.url.path) and not getattr(request.app.state, "ready", False):
        if getattr(request.app.state, "migration_failed", False):
            return JSONResponse(status_code=503, content={"detail": "Service unavailable: database migrations failed"})
        return JSONResponse(status_code=503, content={"detail": "Service starting: database migrations in progress"})
    return await call_next(request)


# Added last, so it wraps every other middleware: their early answers carry the headers too.
app.add_middleware(SecurityHeadersMiddleware)


# Liveness probe: process is alive and event loop is responsive.
# Fails only if migrations have fatally failed, to trigger a Kubernetes restart.
# Note: With root_path="/api", this will be accessible at /api/health
@app.get("/health")
async def health_check(request: Request):
    if getattr(request.app.state, "migration_failed", False):
        raise HTTPException(status_code=503, detail="Migrations failed")
    return {"status": "healthy"}


# Readiness probe: process is ready to serve traffic (migrations done + DB reachable)
# Note: With root_path="/api", this will be accessible at /api/health/ready
@app.get("/health/ready")
async def readiness_check(request: Request):
    if not getattr(request.app.state, "ready", False):
        raise HTTPException(status_code=503, detail="Migrations in progress")
    try:
        session_maker = request.app.state.session_maker

        def _db_check():
            with session_maker() as session:
                session.exec(text("SELECT 1"))

        await asyncio.wait_for(asyncio.to_thread(_db_check), timeout=5.0)
        return {"status": "ready"}
    except asyncio.TimeoutError:
        logger.error("Readiness probe DB check timed out")
        raise HTTPException(status_code=503, detail="Database check timed out") from None
    except SQLAlchemyOperationalError:
        logger.error("Readiness probe DB check failed", exc_info=True)
        raise HTTPException(status_code=503, detail="Database unreachable") from None
    except Exception:
        logger.error("Readiness probe DB check failed", exc_info=True)
        raise HTTPException(status_code=503, detail="Database unreachable") from None


# Include API routers without additional prefix
# root_path="/api" already makes all routes accessible under /api
app.include_router(csrf_router)
app.include_router(get_vault_management_router())
app.include_router(get_password_management_router())
app.include_router(get_user_management_router())
app.include_router(get_authentication_router())
app.include_router(get_group_management_router())
app.include_router(get_service_account_router())
app.include_router(get_admin_management_router())
app.include_router(get_extension_router())
app.include_router(get_notification_router())
