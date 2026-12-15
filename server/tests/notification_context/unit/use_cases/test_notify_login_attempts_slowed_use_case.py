"""The email telling an account holder that someone keeps guessing their password."""

import pytest

from notification_context.application.commands import NotifyLoginAttemptsSlowedCommand
from notification_context.application.use_cases import NotifyLoginAttemptsSlowedUseCase
from notification_context.domain.value_objects import UserContact

EMAIL = "alice@example.com"


def test_should_email_the_holder_of_the_password_login(user_contact_gateway, email_gateway, app_base_url):
    user_contact_gateway.set_password_login_contact(EMAIL, UserContact(email=EMAIL, display_name="Alice"))
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)

    use_case.execute(NotifyLoginAttemptsSlowedCommand(email=EMAIL))

    (sent,) = email_gateway.sent_emails
    assert sent["to"] == EMAIL
    assert sent["subject"] == "Repeated failed sign-in attempts on your account"
    assert sent["body"] == (
        "Hello Alice,\n\n"
        "Many sign-in attempts with a wrong password were made on your Le Coffre account, "
        "from several addresses. Further attempts are now slowed down, except from addresses "
        "that recently signed in to your account.\n\n"
        "If this was not you, someone may be trying to guess your password. "
        "If it is weak or used elsewhere, change it from your profile:\n"
        "https://le-coffre.example.com/profile"
    )


def test_should_send_nothing_when_no_password_login_uses_the_address(user_contact_gateway, email_gateway, app_base_url):
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)

    use_case.execute(NotifyLoginAttemptsSlowedCommand(email="nobody@example.com"))

    assert email_gateway.sent_emails == []


def test_should_swallow_and_log_when_the_lookup_fails(
    user_contact_gateway, email_gateway, app_base_url, caplog: pytest.LogCaptureFixture
):
    user_contact_gateway.fail_next_lookup()
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)

    with caplog.at_level("ERROR"):
        use_case.execute(NotifyLoginAttemptsSlowedCommand(email=EMAIL))

    assert email_gateway.sent_emails == []
    assert any(record.levelname == "ERROR" for record in caplog.records)


def test_should_swallow_and_log_when_delivery_fails(
    user_contact_gateway, email_gateway, app_base_url, caplog: pytest.LogCaptureFixture
):
    user_contact_gateway.set_password_login_contact(EMAIL, UserContact(email=EMAIL, display_name="Alice"))
    email_gateway.fail_next_send()
    use_case = NotifyLoginAttemptsSlowedUseCase(user_contact_gateway, email_gateway, app_base_url)

    with caplog.at_level("ERROR"):
        use_case.execute(NotifyLoginAttemptsSlowedCommand(email=EMAIL))

    errors = [r for r in caplog.records if r.levelname == "ERROR" and EMAIL in r.getMessage()]
    assert errors and errors[0].exc_info is not None
