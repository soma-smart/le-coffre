import logging
from concurrent.futures import Executor, Future
from uuid import uuid4

from identity_access_management_context.domain.events import ServiceAccountIssuerLeftGroupEvent
from notification_context.adapters.primary.events import ServiceAccountIssuerLeftEventSubscriber
from notification_context.application.use_cases import NotifyServiceAccountIssuerLeftUseCase
from notification_context.domain.value_objects import Recipient

ALICE = Recipient(user_id=uuid4(), email="alice@example.com", display_name="Alice")


class _HeldExecutor(Executor):
    """Keeps submitted jobs until the test runs them."""

    def __init__(self) -> None:
        self.jobs: list = []

    def submit(self, fn, /, *args, **kwargs) -> Future:
        self.jobs.append((fn, args, kwargs))
        return Future()

    def run_all(self) -> None:
        jobs, self.jobs = self.jobs, []
        for fn, args, kwargs in jobs:
            fn(*args, **kwargs)


def _event() -> ServiceAccountIssuerLeftGroupEvent:
    return ServiceAccountIssuerLeftGroupEvent(
        group_id=uuid4(),
        group_name="Platform",
        departed_user_id=uuid4(),
        departed_user_name="Lea Ver",
        service_account_names=["nightly"],
        remaining_owner_ids=[ALICE.user_id],
    )


def test_the_owners_are_emailed_off_the_departure_request(recipient_gateway, email_gateway, app_base_url):
    recipient_gateway.add(ALICE)
    executor = _HeldExecutor()
    subscriber = ServiceAccountIssuerLeftEventSubscriber(
        NotifyServiceAccountIssuerLeftUseCase(recipient_gateway, email_gateway, app_base_url), executor=executor
    )

    subscriber.handle(_event())

    assert email_gateway.sent_emails == []
    executor.run_all()
    (sent,) = email_gateway.sent_emails
    assert sent["to"] == ALICE.email


def test_a_failure_on_the_executor_is_logged(recipient_gateway, email_gateway, app_base_url, caplog):
    def _fail(command):
        raise RuntimeError("boom")

    executor = _HeldExecutor()
    use_case = NotifyServiceAccountIssuerLeftUseCase(recipient_gateway, email_gateway, app_base_url)
    use_case.execute = _fail
    subscriber = ServiceAccountIssuerLeftEventSubscriber(use_case, executor=executor)

    subscriber.handle(_event())
    with caplog.at_level(logging.ERROR):
        executor.run_all()

    assert "Failed to send the service account issuer notice" in caplog.text
