from concurrent.futures import Executor, Future
from uuid import uuid4

from identity_access_management_context.adapters.primary.private_api import UserContactInfoApi
from identity_access_management_context.adapters.secondary.sql import SqlUserRepository
from identity_access_management_context.domain.entities import User
from identity_access_management_context.domain.events import ServiceAccountIssuerLeftGroupEvent
from notification_context.adapters.primary.events import ServiceAccountIssuerLeftEventSubscriber
from notification_context.adapters.secondary import PrivateApiRecipientGateway
from notification_context.application.use_cases import NotifyServiceAccountIssuerLeftUseCase
from shared_kernel.adapters.secondary import SmtpEmailGateway


class _InlineExecutor(Executor):
    """Runs each job on submission, on the test's thread, where its database lives."""

    def submit(self, fn, /, *args, **kwargs) -> Future:
        future: Future = Future()
        future.set_result(fn(*args, **kwargs))
        return future


def test_given_an_issuer_left_event_when_handled_then_the_remaining_owners_are_emailed(session, session_maker, smtpd):
    owner_id = uuid4()
    SqlUserRepository(session).save(User(id=owner_id, username="alice", email="alice@example.com", name="Alice"))
    email_gateway = SmtpEmailGateway(host=smtpd.hostname, port=smtpd.port, from_address="noreply@le-coffre.local")
    use_case = NotifyServiceAccountIssuerLeftUseCase(
        PrivateApiRecipientGateway(UserContactInfoApi(session_maker=session_maker)),
        email_gateway,
        app_base_url="https://le-coffre.example.com",
    )

    ServiceAccountIssuerLeftEventSubscriber(use_case, executor=_InlineExecutor()).handle(
        ServiceAccountIssuerLeftGroupEvent(
            group_id=uuid4(),
            group_name="Platform",
            departed_user_id=uuid4(),
            departed_user_name="Lea Ver",
            service_account_names=["nightly"],
            remaining_owner_ids=[owner_id],
        )
    )

    (message,) = smtpd.messages
    assert message["To"] == "alice@example.com"
    assert message["Subject"] == 'Service account tokens to renew in "Platform"'
    payload = message.get_payload()
    assert "Lea Ver" in payload
    assert "- nightly" in payload
