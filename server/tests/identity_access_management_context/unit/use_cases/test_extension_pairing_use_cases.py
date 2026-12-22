"""The pairing flow: register, approve or deny, exchange.

The security-critical assertions live here rather than against the value
objects directly, following the repository convention: these rules are all
reachable through a use case, so pinning them at the source would be
duplication.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from identity_access_management_context.application.commands import (
    ApproveExtensionPairingCommand,
    DenyExtensionPairingCommand,
    ExchangeExtensionPairingCommand,
    GetExtensionPairingCommand,
    StartExtensionPairingCommand,
)
from identity_access_management_context.application.responses import (
    ExchangedExtensionTokenResponse,
    PendingExtensionPairingResponse,
)
from identity_access_management_context.application.use_cases import (
    ApproveExtensionPairingUseCase,
    DenyExtensionPairingUseCase,
    ExchangeExtensionPairingUseCase,
    GetExtensionPairingUseCase,
    StartExtensionPairingUseCase,
)
from identity_access_management_context.domain.entities import (
    MAX_ACTIVE_TOKENS_PER_USER,
    User,
)
from identity_access_management_context.domain.exceptions import (
    ExtensionPairingAlreadyResolvedError,
    ExtensionPairingApprovalWithdrawnError,
    ExtensionPairingDeniedError,
    ExtensionPairingExpiredError,
    ExtensionPairingFromAnotherAddressError,
    ExtensionPairingNotFoundError,
    InvalidPkceVerifierError,
    TooManyActiveExtensionTokensError,
    UnsupportedPkceMethodError,
)
from identity_access_management_context.domain.value_objects import PkceVerifier
from shared_kernel.domain.entities import ValidatedUser

NOW = datetime(2026, 8, 26, 12, 0, 0, tzinfo=UTC)
PAIRING_LIFETIME = 300
TOKEN_LIFETIME = 30 * 86400
TOKEN_INACTIVITY = 14 * 86400
POLL_INTERVAL = 5
PAIRING_IP = "203.0.113.5"
OTHER_IP = "198.51.100.7"


@pytest.fixture
def user():
    return ValidatedUser(user_id=uuid4(), email="alice@example.com", display_name="Alice", roles=["user"])


@pytest.fixture
def registered_user(user, user_repository):
    user_repository.save(
        User(
            id=user.user_id,
            username=user.email,
            email=user.email,
            name=user.display_name,
            roles=["user"],
        )
    )
    return user


@pytest.fixture
def start_use_case(extension_pairing_repository, time_provider):
    time_provider.set_current_time(NOW)
    return StartExtensionPairingUseCase(
        extension_pairing_repository=extension_pairing_repository,
        time_provider=time_provider,
        pairing_lifetime_seconds=PAIRING_LIFETIME,
        poll_interval_seconds=POLL_INTERVAL,
    )


@pytest.fixture
def get_use_case(extension_pairing_repository, time_provider):
    return GetExtensionPairingUseCase(
        extension_pairing_repository=extension_pairing_repository,
        time_provider=time_provider,
        token_lifetime_seconds=TOKEN_LIFETIME,
    )


@pytest.fixture
def approve_use_case(
    extension_pairing_repository,
    token_credential_record_repository,
    event_publisher,
    admin_event_repository,
    time_provider,
):
    return ApproveExtensionPairingUseCase(
        extension_pairing_repository=extension_pairing_repository,
        token_credential_record_repository=token_credential_record_repository,
        event_publisher=event_publisher,
        admin_event_repository=admin_event_repository,
        time_provider=time_provider,
    )


@pytest.fixture
def deny_use_case(extension_pairing_repository, event_publisher, admin_event_repository, time_provider):
    return DenyExtensionPairingUseCase(
        extension_pairing_repository=extension_pairing_repository,
        event_publisher=event_publisher,
        admin_event_repository=admin_event_repository,
        time_provider=time_provider,
    )


@pytest.fixture
def exchange_use_case(
    extension_pairing_repository,
    token_credential_record_repository,
    user_repository,
    event_publisher,
    admin_event_repository,
    time_provider,
):
    return ExchangeExtensionPairingUseCase(
        extension_pairing_repository=extension_pairing_repository,
        token_credential_record_repository=token_credential_record_repository,
        user_repository=user_repository,
        event_publisher=event_publisher,
        admin_event_repository=admin_event_repository,
        time_provider=time_provider,
        token_lifetime_seconds=TOKEN_LIFETIME,
        token_inactivity_seconds=TOKEN_INACTIVITY,
        poll_interval_seconds=POLL_INTERVAL,
    )


def _start(start_use_case, verifier: PkceVerifier, device_name="Chrome on macOS"):
    return start_use_case.execute(
        StartExtensionPairingCommand(
            code_challenge=verifier.challenge().value,
            code_challenge_method="S256",
            device_name=device_name,
            created_from_ip=PAIRING_IP,
            created_from_comparable_ip=PAIRING_IP,
        )
    )


class TestStart:
    def test_should_return_a_user_code_and_expiry_when_starting_a_pairing(self, start_use_case):
        started = _start(start_use_case, PkceVerifier.generate())

        assert started.user_code
        assert started.expires_at == NOW + timedelta(seconds=PAIRING_LIFETIME)
        assert started.poll_interval_seconds == POLL_INTERVAL

    def test_should_reject_when_the_challenge_method_is_not_s256(self, start_use_case):
        # `plain` would make the challenge equal to the verifier, so anyone who
        # saw the request could redeem the pairing. Refusing it explicitly
        # rather than defaulting means a client cannot negotiate it away.
        with pytest.raises(UnsupportedPkceMethodError):
            start_use_case.execute(
                StartExtensionPairingCommand(
                    code_challenge="whatever",
                    code_challenge_method="plain",
                    device_name="Chrome",
                )
            )

    @pytest.mark.parametrize(
        "challenge",
        [
            "",
            "too-short",
            "A" * 44,  # one character too many to be an unpadded SHA-256
            "A" * 42 + "=",  # padded, which base64url without padding never is
            "A" * 42 + "+",  # standard base64 alphabet, not url-safe
        ],
    )
    def test_should_reject_when_the_challenge_cannot_be_a_sha256_digest(self, start_use_case, challenge):
        # Such a pairing could never be redeemed, since no verifier hashes to
        # it; refusing it up front is also what keeps the anonymous endpoint
        # from storing arbitrary strings.
        with pytest.raises(InvalidPkceVerifierError):
            start_use_case.execute(
                StartExtensionPairingCommand(
                    code_challenge=challenge,
                    code_challenge_method="S256",
                    device_name="Chrome",
                    created_from_ip=None,
                )
            )

    def test_should_return_different_codes_when_starting_two_pairings(self, start_use_case):
        first = _start(start_use_case, PkceVerifier.generate())
        second = _start(start_use_case, PkceVerifier.generate())

        assert first.user_code != second.user_code

    def test_should_strip_and_truncate_when_the_device_name_is_hostile(
        self, start_use_case, extension_pairing_repository
    ):
        # Self-reported, and rendered on the approval page. Control characters
        # would let a caller forge line breaks there and in log lines.
        _start(start_use_case, PkceVerifier.generate(), device_name="Evil\nName\r\twith control chars" + "x" * 200)

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert "\n" not in stored.device_name
        assert "\r" not in stored.device_name
        assert len(stored.device_name) <= 60

    def test_should_use_a_placeholder_when_the_device_name_is_empty(self, start_use_case, extension_pairing_repository):
        _start(start_use_case, PkceVerifier.generate(), device_name="   ")

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.device_name == "Unnamed device"


class TestApprovalPage:
    def test_should_return_the_server_vouched_facts_when_loading_the_approval_page(
        self, start_use_case, get_use_case, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        details = get_use_case.execute(
            GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=PAIRING_IP)
        )

        assert details.user_code == started.user_code
        assert details.device_name == "Chrome on macOS"
        # The requesting IP is what gives away a remote attacker who started
        # the pairing, so the page needs it.
        assert details.created_from_ip == "203.0.113.5"
        assert details.is_resolved is False
        # Two different clocks, and the approval page states this one. Handing
        # it `expires_at` instead told the user they were authorising five
        # minutes of access when the credential lasts thirty days.
        assert details.expires_at == NOW + timedelta(seconds=PAIRING_LIFETIME)
        assert details.access_lifetime_seconds == TOKEN_LIFETIME

    def test_should_measure_the_time_left_by_the_server_clock(self, start_use_case, get_use_case, time_provider, user):
        # The page counts this down instead of comparing expires_at with its
        # own clock, which may be minutes off either way.
        started = _start(start_use_case, PkceVerifier.generate())
        time_provider.set_current_time(NOW + timedelta(seconds=100))

        result = get_use_case.execute(
            GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=PAIRING_IP)
        )

        assert result.seconds_left == PAIRING_LIFETIME - 100

    def test_should_report_missing_when_the_pairing_has_expired(
        self, start_use_case, get_use_case, time_provider, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        time_provider.set_current_time(NOW + timedelta(seconds=PAIRING_LIFETIME + 1))

        with pytest.raises(ExtensionPairingNotFoundError):
            get_use_case.execute(
                GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=PAIRING_IP)
            )

    def test_should_report_missing_when_the_code_is_malformed(self, get_use_case, user):
        # Same outcome as a code that simply does not exist, so well-formedness
        # cannot be used as a probe.
        with pytest.raises(ExtensionPairingNotFoundError):
            get_use_case.execute(
                GetExtensionPairingCommand(user_code="not-a-code", requesting_user=user, viewer_ip=PAIRING_IP)
            )

    def test_should_report_missing_when_the_code_is_unknown(self, get_use_case, user):
        with pytest.raises(ExtensionPairingNotFoundError):
            get_use_case.execute(
                GetExtensionPairingCommand(user_code="ABCD-EFGH", requesting_user=user, viewer_ip=PAIRING_IP)
            )


class TestApprove:
    def test_should_bind_the_pairing_to_the_user_when_approving(
        self, start_use_case, approve_use_case, extension_pairing_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.approved_by_user_id == user.user_id
        assert stored.approved_at == NOW

    def test_should_mint_no_credential_when_approving(
        self, start_use_case, approve_use_case, token_credential_record_repository, user
    ):
        # The token is created during the exchange, so its plaintext never has
        # to wait anywhere for the extension to collect it.
        started = _start(start_use_case, PkceVerifier.generate())

        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        assert token_credential_record_repository.credential_records == []

    def test_should_approve_when_the_code_is_lowercase(
        self, start_use_case, approve_use_case, extension_pairing_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=f"  {started.user_code.lower()}  ", requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.approved_by_user_id == user.user_id

    def test_should_refuse_when_approving_twice(self, start_use_case, approve_use_case, user):
        started = _start(start_use_case, PkceVerifier.generate())
        command = ApproveExtensionPairingCommand(
            user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
        )
        approve_use_case.execute(command)

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            approve_use_case.execute(command)

    def test_should_refuse_when_approving_an_expired_pairing(
        self, start_use_case, approve_use_case, time_provider, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        time_provider.set_current_time(NOW + timedelta(seconds=PAIRING_LIFETIME + 1))

        with pytest.raises(ExtensionPairingExpiredError):
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
                )
            )

    def test_should_refuse_when_the_user_is_at_the_device_cap(
        self, start_use_case, approve_use_case, token_credential_record_repository, user
    ):
        # Checked at approval, while the user is still looking at a screen that
        # can explain it, rather than letting the extension fail silently later.
        # The check that actually bounds anything runs at the exchange, see
        # TestExchange.test_should_refuse_when_the_cap_filled_up_after_approval.
        for _ in range(MAX_ACTIVE_TOKENS_PER_USER):
            token_credential_record_repository.issue(user.user_id, NOW)
        started = _start(start_use_case, PkceVerifier.generate())

        with pytest.raises(TooManyActiveExtensionTokensError):
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
                )
            )


class TestResolutionAudit:
    def test_should_record_the_approver_when_approving(
        self, start_use_case, approve_use_case, admin_event_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        (entry,) = admin_event_repository.events
        assert entry["event_type"] == "ExtensionPairingApprovedEvent"
        assert entry["actor_principal_id"] == user.user_id
        assert entry["event_data"]["device_name"] == "Chrome on macOS"
        assert entry["event_data"]["created_from_ip"] == "203.0.113.5"

    def test_should_record_the_denial_when_denying(self, start_use_case, deny_use_case, admin_event_repository, user):
        # A denial is the trace of a phishing attempt the user caught; the
        # pairing row itself is purged minutes later.
        started = _start(start_use_case, PkceVerifier.generate())

        deny_use_case.execute(DenyExtensionPairingCommand(user_code=started.user_code, requesting_user=user))

        (entry,) = admin_event_repository.events
        assert entry["event_type"] == "ExtensionPairingDeniedEvent"
        assert entry["actor_principal_id"] == user.user_id

    def test_should_record_nothing_when_the_approval_loses_a_race(
        self, start_use_case, approve_use_case, extension_pairing_repository, admin_event_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        pairing_id = next(iter(extension_pairing_repository.pairings))
        extension_pairing_repository.deny(pairing_id, NOW)

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
                )
            )

        assert admin_event_repository.events == []

    def test_should_keep_the_approval_when_the_audit_trail_fails(
        self, start_use_case, approve_use_case, extension_pairing_repository, admin_event_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        admin_event_repository.raise_on_append = True

        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.approved_by_user_id == user.user_id


class TestResolutionRaces:
    """The write, not the read, decides.

    The use cases check state on the copy they read; the store may have moved
    on by the time they write. The fake hands out copies for exactly this
    reason: it lets a test change the store between the read and the write,
    which is what two concurrent requests do to each other.
    """

    def test_should_refuse_the_approval_when_a_denial_landed_after_the_read(
        self, start_use_case, approve_use_case, extension_pairing_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        pairing_id = next(iter(extension_pairing_repository.pairings))
        # The colleague's Deny lands after Approve read the row but before it
        # wrote. The approval must lose: Deny is the escape from phishing, and
        # a 204 on it has to mean what it says.
        original = extension_pairing_repository.get_by_user_code

        def read_then_deny(user_code):
            pairing = original(user_code)
            extension_pairing_repository.deny(pairing_id, NOW)
            return pairing

        extension_pairing_repository.get_by_user_code = read_then_deny

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
                )
            )

        stored = extension_pairing_repository.pairings[pairing_id]
        assert stored.denied_at == NOW
        assert stored.approved_at is None

    def test_should_refuse_the_denial_when_an_approval_landed_after_the_read(
        self, start_use_case, deny_use_case, extension_pairing_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        pairing_id = next(iter(extension_pairing_repository.pairings))
        original = extension_pairing_repository.get_by_user_code

        def read_then_approve(user_code):
            pairing = original(user_code)
            extension_pairing_repository.approve(pairing_id, user.user_id, NOW)
            return pairing

        extension_pairing_repository.get_by_user_code = read_then_approve

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            deny_use_case.execute(DenyExtensionPairingCommand(user_code=started.user_code, requesting_user=user))

        assert extension_pairing_repository.pairings[pairing_id].approved_by_user_id == user.user_id


class TestDeny:
    def test_should_mark_the_pairing_denied_when_denying(
        self, start_use_case, deny_use_case, extension_pairing_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        deny_use_case.execute(DenyExtensionPairingCommand(user_code=started.user_code, requesting_user=user))

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.denied_at == NOW
        assert stored.approved_at is None

    def test_should_refuse_when_denying_an_approved_pairing(
        self, start_use_case, approve_use_case, deny_use_case, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=user, approved_from_ip=PAIRING_IP
            )
        )

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            deny_use_case.execute(DenyExtensionPairingCommand(user_code=started.user_code, requesting_user=user))


class TestExchange:
    def test_should_mint_a_credential_for_the_approver_when_exchanging(
        self, start_use_case, approve_use_case, exchange_use_case, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert isinstance(result, ExchangedExtensionTokenResponse)
        assert result.user_id == registered_user.user_id
        assert result.email == registered_user.email
        assert result.expires_at == NOW + timedelta(seconds=TOKEN_LIFETIME)
        assert len(result.token) >= 43

    def test_should_store_only_the_hash_when_exchanging(
        self, start_use_case, approve_use_case, exchange_use_case, token_credential_record_repository, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        stored = token_credential_record_repository.get_by_id(result.token_id)
        # The plaintext exists in this response and in the extension's storage,
        # nowhere else.
        assert stored.token_hash != result.token
        assert result.token not in stored.token_hash

    def test_should_reject_when_the_verifier_is_wrong(
        self, start_use_case, approve_use_case, exchange_use_case, registered_user
    ):
        # The binding that stops someone who merely read the user_code off the
        # screen, or out of the URL fragment, from redeeming the pairing.
        started = _start(start_use_case, PkceVerifier.generate())
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        with pytest.raises(InvalidPkceVerifierError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(
                    user_code=started.user_code, code_verifier=PkceVerifier.generate().value
                )
            )

    @pytest.mark.parametrize(
        "verifier",
        [
            "a" * 42,  # below the RFC 7636 floor
            "a" * 129,  # above its ceiling
            "a" * 42 + "/",  # outside the unreserved alphabet
            "a" * 42 + " ",
        ],
    )
    def test_should_treat_a_malformed_verifier_as_unknown(
        self, start_use_case, approve_use_case, exchange_use_case, registered_user, verifier
    ):
        # Indistinguishable from a wrong one, so the shape check cannot be used
        # to probe which pairings exist.
        started = _start(start_use_case, PkceVerifier.generate())
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        with pytest.raises(ExtensionPairingNotFoundError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier)
            )

    def test_should_mint_nothing_when_the_verifier_is_wrong(
        self, start_use_case, approve_use_case, exchange_use_case, token_credential_record_repository, registered_user
    ):
        started = _start(start_use_case, PkceVerifier.generate())
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        with pytest.raises(InvalidPkceVerifierError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(
                    user_code=started.user_code, code_verifier=PkceVerifier.generate().value
                )
            )

        assert token_credential_record_repository.credential_records == []

    def test_should_report_pending_when_the_pairing_is_unapproved(
        self, start_use_case, exchange_use_case, registered_user
    ):
        # Only reachable with a matching verifier, so "pending" is never an
        # oracle for anyone who cannot already prove they own the pairing.
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert isinstance(result, PendingExtensionPairingResponse)
        assert result.poll_interval_seconds == POLL_INTERVAL

    def test_should_refuse_when_exchanging_a_denied_pairing(
        self, start_use_case, deny_use_case, exchange_use_case, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        deny_use_case.execute(DenyExtensionPairingCommand(user_code=started.user_code, requesting_user=registered_user))

        with pytest.raises(ExtensionPairingDeniedError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
            )

    def test_should_refuse_when_exchanging_an_expired_pairing(
        self, start_use_case, approve_use_case, exchange_use_case, time_provider, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        time_provider.set_current_time(NOW + timedelta(seconds=PAIRING_LIFETIME + 1))

        with pytest.raises(ExtensionPairingExpiredError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
            )

    def test_should_yield_exactly_one_credential_when_exchanging_twice(
        self, start_use_case, approve_use_case, exchange_use_case, token_credential_record_repository, registered_user
    ):
        # The single-mint guarantee. A second exchange must not walk away with
        # another credential from the same approval.
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )
        command = ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)

        exchange_use_case.execute(command)

        with pytest.raises(ExtensionPairingAlreadyResolvedError):
            exchange_use_case.execute(command)
        assert len(token_credential_record_repository.credential_records) == 1

    def test_should_refuse_when_the_cap_filled_up_after_approval(
        self, start_use_case, approve_use_case, exchange_use_case, token_credential_record_repository, registered_user
    ):
        # The approval-time check bounds nothing on its own: approving mints no
        # token, so every one of these approvals sees the same count and passes.
        # Without a check where the token is actually created, banking eight
        # approvals and redeeming them afterwards yields eight credentials
        # against a documented maximum of five.
        approved = []
        for _ in range(MAX_ACTIVE_TOKENS_PER_USER + 3):
            verifier = PkceVerifier.generate()
            started = _start(start_use_case, verifier)
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
                )
            )
            approved.append((started.user_code, verifier))

        refused = 0
        for user_code, verifier in approved:
            try:
                exchange_use_case.execute(
                    ExchangeExtensionPairingCommand(user_code=user_code, code_verifier=verifier.value)
                )
            except TooManyActiveExtensionTokensError:
                refused += 1

        assert refused == 3
        active = token_credential_record_repository.count_usable(registered_user.user_id, NOW)
        assert active == MAX_ACTIVE_TOKENS_PER_USER

    def test_should_stay_redeemable_when_a_slot_frees_after_being_refused(
        self, start_use_case, approve_use_case, exchange_use_case, token_credential_record_repository, registered_user
    ):
        # Refusing over the cap must not burn the pairing: the user revokes a
        # device from their profile and the extension's next poll goes through,
        # rather than the pairing dying and forcing the whole flow again.
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        for _ in range(MAX_ACTIVE_TOKENS_PER_USER):
            filler = PkceVerifier.generate()
            filler_started = _start(start_use_case, filler)
            approve_use_case.execute(
                ApproveExtensionPairingCommand(
                    user_code=filler_started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
                )
            )
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=filler_started.user_code, code_verifier=filler.value)
            )

        command = ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        with pytest.raises(TooManyActiveExtensionTokensError):
            exchange_use_case.execute(command)

        token_credential_record_repository.delete([token_credential_record_repository.credential_records[0].id])

        assert isinstance(exchange_use_case.execute(command), ExchangedExtensionTokenResponse)

    def test_should_refuse_when_the_approver_was_deleted_after_approving(
        self, start_use_case, approve_use_case, exchange_use_case, user_repository, registered_user
    ):
        # The one credential the deletion cascade could not reach: it revokes
        # issued tokens, and this token is not issued yet. The SSO row would
        # still resolve an identity, so the account row has to be the
        # authority.
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )
        user_repository.delete(registered_user.user_id)

        with pytest.raises(ExtensionPairingApprovalWithdrawnError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
            )

    def test_should_refuse_when_the_sessions_were_cut_after_approving(
        self, start_use_case, approve_use_case, exchange_use_case, user_repository, time_provider, registered_user
    ):
        # A password change (or refresh-token reuse detection) sets the cutoff
        # and revokes issued tokens. An approval given before it must not be
        # redeemable after it: the minted token would be dated after the cutoff
        # and pass validation.
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )
        account = user_repository.get_by_id(registered_user.user_id)
        account.session_invalid_before = NOW + timedelta(seconds=1)
        user_repository.update(account)
        time_provider.set_current_time(NOW + timedelta(seconds=2))

        with pytest.raises(ExtensionPairingApprovalWithdrawnError):
            exchange_use_case.execute(
                ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
            )

    def test_should_redeem_when_the_approval_postdates_the_session_cutoff(
        self, start_use_case, approve_use_case, exchange_use_case, user_repository, registered_user
    ):
        # An old cutoff must not block a fresh approval, or nobody who ever
        # changed their password could pair an extension again.
        account = user_repository.get_by_id(registered_user.user_id)
        account.session_invalid_before = NOW - timedelta(days=1)
        user_repository.update(account)
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert isinstance(result, ExchangedExtensionTokenResponse)

    def test_should_still_return_the_token_when_the_audit_trail_fails(
        self,
        start_use_case,
        approve_use_case,
        exchange_use_case,
        admin_event_repository,
        token_credential_record_repository,
        registered_user,
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )
        admin_event_repository.raise_on_append = True

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert isinstance(result, ExchangedExtensionTokenResponse)
        assert token_credential_record_repository.get_by_id(result.token_id) is not None

    def test_should_record_an_audit_event_when_exchanging(
        self, start_use_case, approve_use_case, exchange_use_case, admin_event_repository, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        approve_use_case.execute(
            ApproveExtensionPairingCommand(
                user_code=started.user_code, requesting_user=registered_user, approved_from_ip=PAIRING_IP
            )
        )

        exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert any(event["event_type"] == "ExtensionPairedEvent" for event in admin_event_repository.events)


DAY = 86400


def _approve(approve_use_case, started, user, approved_from_ip=OTHER_IP, confirmed=True):
    approve_use_case.execute(
        ApproveExtensionPairingCommand(
            user_code=started.user_code,
            requesting_user=user,
            approved_from_ip=approved_from_ip,
            other_address_confirmed=confirmed,
        )
    )


class TestApprovalFromAnotherAddress:
    def test_a_request_whose_address_cannot_be_compared_keeps_it_for_the_audit(
        self, start_use_case, get_use_case, approve_use_case, admin_event_repository, user
    ):
        started = start_use_case.execute(
            StartExtensionPairingCommand(
                code_challenge=PkceVerifier.generate().challenge().value,
                code_challenge_method="S256",
                device_name="Chrome on macOS",
                created_from_ip=PAIRING_IP,
                created_from_comparable_ip=None,
            )
        )

        details = get_use_case.execute(
            GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=PAIRING_IP)
        )
        _approve(approve_use_case, started, user, approved_from_ip=PAIRING_IP)

        assert (details.created_from_ip, details.from_viewer_address) == (None, False)
        (entry,) = admin_event_repository.events
        assert entry["event_data"]["created_from_ip"] == PAIRING_IP

    def test_the_approval_page_tells_a_request_from_another_address_and_its_short_access(
        self, start_use_case, get_use_case, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        details = get_use_case.execute(
            GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=OTHER_IP)
        )

        assert details.from_viewer_address is False
        assert details.access_lifetime_seconds == DAY

    def test_the_approval_page_tells_a_request_from_the_viewer_s_address(self, start_use_case, get_use_case, user):
        started = _start(start_use_case, PkceVerifier.generate())

        details = get_use_case.execute(
            GetExtensionPairingCommand(user_code=started.user_code, requesting_user=user, viewer_ip=PAIRING_IP)
        )

        assert details.from_viewer_address is True
        assert details.access_lifetime_seconds == TOKEN_LIFETIME
        assert details.other_address_access_lifetime_seconds == DAY

    @pytest.mark.parametrize("approved_from_ip", [OTHER_IP, None], ids=["another address", "unknown address"])
    def test_an_approval_from_another_address_needs_a_confirmation(
        self, start_use_case, approve_use_case, extension_pairing_repository, user, approved_from_ip
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        with pytest.raises(ExtensionPairingFromAnotherAddressError):
            _approve(approve_use_case, started, user, approved_from_ip=approved_from_ip, confirmed=False)

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert stored.approved_at is None

    def test_a_confirmed_approval_from_another_address_is_recorded_with_that_address(
        self, start_use_case, approve_use_case, extension_pairing_repository, admin_event_repository, user
    ):
        started = _start(start_use_case, PkceVerifier.generate())

        _approve(approve_use_case, started, user)

        stored = next(iter(extension_pairing_repository.pairings.values()))
        assert (stored.approved_by_user_id, stored.approved_from_ip) == (user.user_id, OTHER_IP)
        (entry,) = admin_event_repository.events
        assert entry["event_data"]["approved_from_ip"] == OTHER_IP
        assert entry["event_data"]["from_another_address"] is True
        assert entry["event_data"]["other_address_confirmed"] is True

    def test_a_token_approved_from_another_address_lasts_a_day(
        self, start_use_case, approve_use_case, exchange_use_case, registered_user
    ):
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        _approve(approve_use_case, started, registered_user)

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert result.expires_at == NOW + timedelta(seconds=DAY)

    def test_a_confirmed_approval_lasts_a_day_even_from_the_request_s_address(
        self, start_use_case, approve_use_case, exchange_use_case, registered_user
    ):
        """The confirmation is what the page showed a day of access for: the address may have changed since."""
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        _approve(approve_use_case, started, registered_user, approved_from_ip=PAIRING_IP)

        result = exchange_use_case.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert result.expires_at == NOW + timedelta(seconds=DAY)

    def test_a_configured_lifetime_shorter_than_a_day_still_applies(
        self,
        start_use_case,
        approve_use_case,
        extension_pairing_repository,
        token_credential_record_repository,
        user_repository,
        event_publisher,
        admin_event_repository,
        time_provider,
        registered_user,
    ):
        exchange = ExchangeExtensionPairingUseCase(
            extension_pairing_repository=extension_pairing_repository,
            token_credential_record_repository=token_credential_record_repository,
            user_repository=user_repository,
            event_publisher=event_publisher,
            admin_event_repository=admin_event_repository,
            time_provider=time_provider,
            token_lifetime_seconds=3600,
            token_inactivity_seconds=TOKEN_INACTIVITY,
            poll_interval_seconds=POLL_INTERVAL,
        )
        verifier = PkceVerifier.generate()
        started = _start(start_use_case, verifier)
        _approve(approve_use_case, started, registered_user)

        result = exchange.execute(
            ExchangeExtensionPairingCommand(user_code=started.user_code, code_verifier=verifier.value)
        )

        assert result.expires_at == NOW + timedelta(seconds=3600)
