from types import SimpleNamespace

import pytest

from security import client_ip as client_ip_module
from security.client_ip import TrustedProxies, resolve_client_ip, resolve_distinct_client_ip


@pytest.fixture(autouse=True)
def _reset_missing_peer_latch():
    """The module-level latch that suppresses repeated "missing peer" warnings
    persists across tests in the same process; reset it per-test so tests that
    assert on the WARNING can run independently of ordering."""
    client_ip_module._missing_peer_warned = False
    client_ip_module._untrusted_proxy_warned = False
    yield
    client_ip_module._missing_peer_warned = False
    client_ip_module._untrusted_proxy_warned = False


def _request(peer: str | None, xff: str | None = None):
    """Minimal Request-shaped stub — resolve_client_ip only reads .client.host and .headers."""
    headers = {}
    if xff is not None:
        headers["X-Forwarded-For"] = xff
    client = SimpleNamespace(host=peer) if peer is not None else None
    return SimpleNamespace(client=client, headers=headers)


def test_given_no_xff_header_when_resolving_should_return_peer_host():
    request = _request(peer="10.0.0.5")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "10.0.0.5"


def test_given_no_client_and_no_xff_when_resolving_should_return_unknown_and_log_warning(
    caplog: pytest.LogCaptureFixture,
):
    """When the TCP peer cannot be determined every such request keys on the
    same `unknown` bucket. That's a small blast radius on its own, but the
    condition must surface at WARNING so an operator can spot a misconfigured
    proxy — silent fallback hides the signal entirely."""
    request = _request(peer=None)

    with caplog.at_level("WARNING", logger="security.client_ip"):
        assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "unknown"

    warnings = [rec for rec in caplog.records if rec.levelname == "WARNING"]
    assert warnings, "Missing TCP peer must log a WARNING so misconfigured proxies are visible to SRE"
    msg = warnings[0].getMessage().lower()
    assert "unknown" in msg or "peer" in msg


def test_given_repeated_missing_peer_when_resolving_should_log_warning_only_once(
    caplog: pytest.LogCaptureFixture,
):
    """A misconfigured reverse proxy could produce thousands of peer-less
    requests per minute; the WARNING must be latched per process so SRE sees
    the signal once without log-flood. Subsequent peer-less requests still get
    the 'unknown' bucket, so the rate-limit 429 continues to cap volume."""
    request = _request(peer=None)

    with caplog.at_level("WARNING", logger="security.client_ip"):
        for _ in range(100):
            assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "unknown"

    warnings = [rec for rec in caplog.records if rec.levelname == "WARNING"]
    assert len(warnings) == 1, f"Expected one latched WARNING, got {len(warnings)}"


def test_given_untrusted_peer_when_resolving_should_ignore_xff_header():
    request = _request(peer="203.0.113.7", xff="1.2.3.4, 5.6.7.8")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "203.0.113.7"


def test_given_one_trusted_hop_when_resolving_should_use_rightmost_xff_entry():
    request = _request(peer="127.0.0.1", xff="203.0.113.1, 10.0.0.5")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "10.0.0.5"


def test_given_n_trusted_hops_when_resolving_should_use_nth_from_right_xff_entry():
    request = _request(peer="127.0.0.1", xff="203.0.113.1, 10.0.0.5, 192.168.0.1")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=2) == "10.0.0.5"


def test_given_xff_shorter_than_hops_when_resolving_should_fall_back_to_peer():
    request = _request(peer="127.0.0.1", xff="10.0.0.5")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=3) == "127.0.0.1"


def test_given_empty_xff_header_when_resolving_should_return_peer():
    request = _request(peer="127.0.0.1", xff="")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "127.0.0.1"


@pytest.mark.parametrize("hops", [0, -1])
def test_given_non_positive_hops_when_resolving_should_return_peer(hops: int):
    request = _request(peer="127.0.0.1", xff="10.0.0.5")

    assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=hops) == "127.0.0.1"


def test_given_peer_inside_a_trusted_range_when_resolving_should_use_xff():
    request = _request(peer="172.28.0.10", xff="203.0.113.7")

    assert resolve_client_ip(request, trusted_proxies=TrustedProxies.parse("172.28.0.0/24"), hops=1) == "203.0.113.7"


def test_given_peer_outside_the_trusted_ranges_when_resolving_should_ignore_xff():
    request = _request(peer="172.29.0.10", xff="203.0.113.7")
    trusted = TrustedProxies.parse("127.0.0.1, 172.28.0.0/24")

    assert resolve_client_ip(request, trusted_proxies=trusted, hops=1) == "172.29.0.10"


def test_given_ipv4_mapped_peer_when_resolving_should_match_its_ipv4_entry():
    request = _request(peer="::ffff:172.28.0.10", xff="203.0.113.7")

    assert resolve_client_ip(request, trusted_proxies=TrustedProxies.parse("172.28.0.10"), hops=1) == "203.0.113.7"


@pytest.mark.parametrize("entry", ["::ffff:172.28.0.10", "::ffff:0:0/96"])
def test_given_ipv4_mapped_peer_when_resolving_should_match_its_ipv6_entry(entry: str):
    request = _request(peer="::ffff:172.28.0.10", xff="203.0.113.7")

    assert resolve_client_ip(request, trusted_proxies=TrustedProxies.parse(entry), hops=1) == "203.0.113.7"


@pytest.mark.parametrize("peer", ["unknown", "testclient", ""])
def test_given_peer_that_is_not_an_ip_when_checking_trust_should_not_trust_it(peer: str):
    assert peer not in TrustedProxies.parse("0.0.0.0/0,::/0")


def test_given_invalid_entry_when_parsing_trusted_proxies_should_name_it():
    with pytest.raises(ValueError, match="nginx"):
        TrustedProxies.parse("127.0.0.1,nginx")


def _untrusted_proxy_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelname == "WARNING" and "TRUSTED_PROXIES" in r.getMessage()]


def test_given_private_untrusted_peer_forwarding_a_client_when_resolving_should_warn_once(
    caplog: pytest.LogCaptureFixture,
):
    request = _request(peer="172.20.0.7", xff="203.0.113.7")

    with caplog.at_level("WARNING", logger="security.client_ip"):
        for _ in range(3):
            assert resolve_client_ip(request, trusted_proxies={"127.0.0.1"}, hops=1) == "172.20.0.7"

    assert len(_untrusted_proxy_warnings(caplog)) == 1


@pytest.mark.parametrize(
    ("peer", "xff"),
    [
        ("1.1.1.1", "203.0.113.7"),  # a public client forging the header
        ("172.17.0.1", "172.17.0.1"),  # uvicorn already replaced the peer with the forwarded client
        ("172.20.0.7", None),  # no proxy in front
    ],
)
def test_given_no_sign_of_a_forgotten_proxy_when_resolving_should_not_warn(
    caplog: pytest.LogCaptureFixture, peer: str, xff: str | None
):
    with caplog.at_level("WARNING", logger="security.client_ip"):
        resolve_client_ip(_request(peer=peer, xff=xff), trusted_proxies={"127.0.0.1"}, hops=1)

    assert _untrusted_proxy_warnings(caplog) == []


@pytest.mark.parametrize(
    ("peer", "xff", "expected"),
    [
        ("10.0.0.1", "203.0.113.5", "203.0.113.5"),
        ("93.184.216.34", None, "93.184.216.34"),
        ("93.184.216.34", "198.51.100.1", "93.184.216.34"),
        ("10.0.0.1", "192.168.1.20", "192.168.1.20"),
        ("10.0.0.1", "198.51.100.1, 93.184.216.34", "93.184.216.34"),
    ],
    ids=[
        "through a trusted proxy",
        "direct",
        "direct, forging the header",
        "private client through a trusted proxy",
        "through a trusted proxy, forging the header",
    ],
)
def test_given_an_address_of_its_own_when_resolving_a_distinct_ip_should_return_it(peer, xff, expected):
    request = _request(peer=peer, xff=xff)

    assert resolve_distinct_client_ip(request, trusted_proxies=TrustedProxies.parse("10.0.0.0/8"), hops=1) == expected


@pytest.mark.parametrize(
    ("peer", "xff", "hops"),
    [
        (None, None, 1),
        ("10.0.0.1", None, 1),
        ("10.0.0.1", "203.0.113.5", 2),
        ("10.0.0.1", "203.0.113.5", 0),
        ("10.0.0.1", "not-an-address", 1),
        ("192.168.1.4", "203.0.113.5", 1),
        ("10.0.0.1", "203.0.113.5, 172.17.0.1", 1),
    ],
    ids=[
        "no peer",
        "trusted proxy forwarding nobody",
        "fewer hops than configured",
        "no hop read",
        "forwarded entry that is no address",
        "proxy left out of the trusted list",
        "one proxy more than the hops count",
    ],
)
def test_given_an_address_shared_by_many_clients_when_resolving_a_distinct_ip_should_return_none(peer, xff, hops):
    request = _request(peer=peer, xff=xff)

    assert resolve_distinct_client_ip(request, trusted_proxies=TrustedProxies.parse("10.0.0.0/8"), hops=hops) is None
