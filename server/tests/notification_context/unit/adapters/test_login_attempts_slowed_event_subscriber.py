import logging
from concurrent.futures import Executor, Future

from identity_access_management_context.domain.events import LoginAttemptsSlowedEvent
from notification_context.adapters.primary.events import LoginAttemptsSlowedEventSubscriber
from notification_context.application.use_cases import NotifyLoginAttemptsSlowedUseCase
from notification_context.domain.value_objects import UserContact

EMAIL = "alice@example.com"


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


def test_the_holder_is_looked_up_and_emailed_off_the_sign_in_request(user_contact_gateway, email_gateway, app_base_url):
    user_contact_gateway.set_password_login_contact(EMAIL, UserContact(email=EMAIL, display_name="Alice"))
    executor = _HeldExecutor()
    subscriber = LoginAttemptsSlowedEventSubscriber(
        NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url), executor=executor
    )

    subscriber.handle(LoginAttemptsSlowedEvent(email=EMAIL))

    assert email_gateway.sent_emails == []
    executor.run_all()
    (sent,) = email_gateway.sent_emails
    assert sent["to"] == EMAIL


def test_a_failure_on_the_executor_is_logged(user_contact_gateway, email_gateway, app_base_url, caplog):
    def _fail(command):
        raise RuntimeError("boom")

    executor = _HeldExecutor()
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)
    use_case.execute = _fail
    subscriber = LoginAttemptsSlowedEventSubscriber(use_case, executor=executor)

    subscriber.handle(LoginAttemptsSlowedEvent(email=EMAIL))
    with caplog.at_level(logging.ERROR):
        executor.run_all()

    assert "Failed to send the login-slowdown notification" in caplog.text


def test_warnings_past_the_bound_are_dropped_rather_than_queued(
    user_contact_gateway, email_gateway, app_base_url, caplog
):
    executor = _HeldExecutor()
    subscriber = LoginAttemptsSlowedEventSubscriber(
        NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url),
        executor=executor,
        max_pending=2,
    )

    with caplog.at_level(logging.WARNING):
        for index in range(3):
            subscriber.handle(LoginAttemptsSlowedEvent(email=f"user{index}@example.com"))

    assert len(executor.jobs) == 2
    assert "Too many login-slowdown notifications waiting to be sent" in caplog.text


def test_a_sent_or_failed_warning_frees_its_place(user_contact_gateway, email_gateway, app_base_url):
    def _fail(command):
        raise RuntimeError("boom")

    executor = _HeldExecutor()
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)
    use_case.execute = _fail
    subscriber = LoginAttemptsSlowedEventSubscriber(use_case, executor=executor, max_pending=1)

    subscriber.handle(LoginAttemptsSlowedEvent(email=EMAIL))
    executor.run_all()
    subscriber.handle(LoginAttemptsSlowedEvent(email=EMAIL))

    assert len(executor.jobs) == 1
