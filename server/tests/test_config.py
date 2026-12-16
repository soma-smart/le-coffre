import pytest

from config import get_service_account_token_inactivity_seconds


@pytest.mark.parametrize(("days", "seconds"), [(None, 180 * 86400), ("30", 30 * 86400), ("0", 0)])
def test_given_a_service_account_token_inactivity_when_reading_it_then_days_become_seconds(monkeypatch, days, seconds):
    if days is None:
        monkeypatch.delenv("SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS", raising=False)
    else:
        monkeypatch.setenv("SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS", days)

    assert get_service_account_token_inactivity_seconds() == seconds


@pytest.mark.parametrize("days", ["-1", "ninety"])
def test_given_an_unusable_service_account_token_inactivity_when_reading_it_then_the_variable_is_named(
    monkeypatch, days
):
    monkeypatch.setenv("SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS", days)

    with pytest.raises(ValueError, match="SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS"):
        get_service_account_token_inactivity_seconds()
