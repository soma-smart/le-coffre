from uuid import uuid4

import pytest

from notification_context.application.commands import NotifyServiceAccountIssuerLeftCommand
from notification_context.application.use_cases import NotifyServiceAccountIssuerLeftUseCase
from notification_context.domain.value_objects import Recipient

ALICE = Recipient(user_id=uuid4(), email="alice@example.com", display_name="Alice")
BOB = Recipient(user_id=uuid4(), email="bob@example.com", display_name="Bob")


@pytest.fixture
def use_case(recipient_gateway, email_gateway, app_base_url):
    return NotifyServiceAccountIssuerLeftUseCase(recipient_gateway, email_gateway, app_base_url)


def _command(owner_ids):
    return NotifyServiceAccountIssuerLeftCommand(
        group_name="Platform",
        departed_user_name="Lea Ver",
        service_account_names=("deploy", "nightly"),
        remaining_owner_ids=tuple(owner_ids),
    )


def test_given_remaining_owners_when_notifying_then_each_one_gets_the_list_of_tokens_to_renew(
    use_case, recipient_gateway, email_gateway
):
    recipient_gateway.add(ALICE)
    recipient_gateway.add(BOB)

    use_case.execute(_command([ALICE.user_id, BOB.user_id]))

    assert [sent["to"] for sent in email_gateway.sent_emails] == ["alice@example.com", "bob@example.com"]
    assert email_gateway.send_bulk_call_sizes == [2]
    sent = email_gateway.sent_emails[0]
    assert sent["subject"] == 'Service account tokens to renew in "Platform"'
    assert sent["body"] == (
        "Hello Alice,\n\n"
        'Lea Ver is no longer a member of the group "Platform" and issued the current token '
        "of these service accounts:\n"
        "- deploy\n"
        "- nightly\n\n"
        "These tokens still work. Renew each one and update the tools that use it, "
        "or revoke the account if it is no longer needed:\n"
        "https://le-coffre.example.com/groups"
    )


def test_given_no_remaining_owner_can_be_reached_when_notifying_then_nothing_is_sent(
    use_case, recipient_gateway, email_gateway
):
    use_case.execute(_command([uuid4()]))

    assert email_gateway.send_bulk_call_sizes == []


def test_given_one_delivery_fails_when_notifying_then_it_is_logged_and_the_others_are_sent(
    use_case, recipient_gateway, email_gateway, caplog: pytest.LogCaptureFixture
):
    recipient_gateway.add(ALICE)
    recipient_gateway.add(BOB)
    email_gateway.fail_next_send()

    use_case.execute(_command([ALICE.user_id, BOB.user_id]))

    assert [sent["to"] for sent in email_gateway.sent_emails] == ["bob@example.com"]
    assert "alice@example.com" in caplog.text


def test_given_a_group_name_with_line_breaks_when_notifying_then_the_subject_stays_on_one_line(
    use_case, recipient_gateway, email_gateway
):
    """A line break in a header is refused by the mail library, which would drop every owner's email."""
    recipient_gateway.add(ALICE)
    command = NotifyServiceAccountIssuerLeftCommand(
        group_name="Platform\r\nCI",
        departed_user_name="Lea Ver",
        service_account_names=("deploy",),
        remaining_owner_ids=(ALICE.user_id,),
    )

    use_case.execute(command)

    assert email_gateway.sent_emails[0]["subject"] == 'Service account tokens to renew in "Platform CI"'
