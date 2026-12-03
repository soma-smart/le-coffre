import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from identity_access_management_context.adapters.secondary.sql.sql_token_credential_record_repository import (
    SqlTokenCredentialRecordRepository,
)
from main import _build_engine, _shutdown_vault_notification_executor


def _block_until_told(started: threading.Event, release: threading.Event) -> None:
    started.set()
    release.wait(timeout=5.0)


@pytest.mark.asyncio
async def test_given_a_stuck_in_flight_job_shutdown_should_return_within_the_bound(caplog):
    # Regression: an unreachable SMTP relay (blocked send, e.g. a 10s connection
    # timeout) must not make this shutdown step block far past that — it runs right
    # before the OTel flush, and a SIGKILL from an orchestrator's grace period would
    # otherwise lose exactly the spans/logs of the incident.
    executor = ThreadPoolExecutor(max_workers=1)
    started = threading.Event()
    release = threading.Event()
    in_flight = executor.submit(_block_until_told, started, release)
    started.wait(timeout=2.0)
    assert started.is_set(), "the in-flight job never started — test setup is broken"

    start = time.monotonic()
    await _shutdown_vault_notification_executor(executor, timeout_seconds=0.2)
    elapsed = time.monotonic() - start

    assert elapsed < 2.0, f"shutdown blocked for {elapsed}s despite a 0.2s bound"
    assert "did not drain" in caplog.text

    # Let the leaked worker thread finish so it doesn't outlive the test.
    release.set()
    in_flight.result(timeout=5.0)


@pytest.mark.asyncio
async def test_given_jobs_still_queued_past_the_bound_should_cancel_them():
    executor = ThreadPoolExecutor(max_workers=1)
    started = threading.Event()
    release = threading.Event()
    in_flight = executor.submit(_block_until_told, started, release)
    started.wait(timeout=2.0)
    queued = executor.submit(_block_until_told, threading.Event(), threading.Event())

    await _shutdown_vault_notification_executor(executor, timeout_seconds=0.2)

    assert queued.cancelled()

    release.set()
    in_flight.result(timeout=5.0)


@pytest.mark.asyncio
async def test_given_the_executor_drains_in_time_should_not_cancel_anything():
    executor = ThreadPoolExecutor(max_workers=1)
    done = executor.submit(lambda: "ok")

    await _shutdown_vault_notification_executor(executor, timeout_seconds=5.0)

    assert done.result() == "ok"


def test_given_a_failing_lookup_by_token_hash_should_keep_the_hash_out_of_the_error_and_the_logs(tmp_path, caplog):
    """A database outage fails every bearer lookup: the hash it looked for must not follow the error out."""
    token_hash = "f" * 64
    # No tables: the lookup fails the way it would on an outage.
    engine = _build_engine(f"sqlite:///{tmp_path / 'no-tables.db'}")

    with Session(engine) as session, pytest.raises(SQLAlchemyError) as raised:
        try:
            SqlTokenCredentialRecordRepository(session).get_by_token_hash(token_hash)
        except SQLAlchemyError:
            logging.getLogger(__name__).exception("Token lookup failed")
            raise

    assert "Token lookup failed" in caplog.text, "nothing was logged: the checks below would prove nothing"
    assert "hidden" in str(raised.value)
    assert token_hash not in str(raised.value)
    assert token_hash not in caplog.text
