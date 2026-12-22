"""X-Forwarded-For-aware client IP resolution.

Rate limiting needs a correct client IP to key buckets against.  Reading
``X-Forwarded-For`` blindly lets any client forge an IP per request by setting
the header themselves, which defeats IP-based rate limiting entirely.

The rule encoded here: only trust ``X-Forwarded-For`` when the direct TCP
peer is a known proxy (``trusted_proxies``); and within that header, only
trust the rightmost ``hops`` entries — each one was appended by a link in the
proxy chain we control, so the entry at position ``len(xff) - hops`` is the
nearest hop we trust to have written an authentic value.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Container
from dataclasses import dataclass
from typing import Mapping, Protocol

logger = logging.getLogger(__name__)

# Module-level latch: a misconfigured proxy would otherwise fire one WARNING
# per request (hundreds per minute during an outage) before the 'unknown'
# bucket's 429s cap volume. Emit once per process — subsequent occurrences
# are still observable via the shared-bucket 429s, and the first warning is
# what SRE needs to start diagnosing. Module reload (e.g. test restart)
# resets the latch, which is the right scope.
_missing_peer_warned = False

# Same latch for a proxy the backend does not trust: every request through it
# would otherwise log the same line.
_untrusted_proxy_warned = False

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class TrustedProxies:
    """The proxies whose X-Forwarded-For is believed, as IPs or CIDR ranges."""

    networks: tuple[IPNetwork, ...]

    @classmethod
    def parse(cls, raw: str) -> TrustedProxies:
        networks = []
        for entry in (part.strip() for part in raw.split(",")):
            if not entry:
                continue
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
            except ValueError as e:
                raise ValueError(f"RATE_LIMIT_TRUSTED_PROXIES: {entry!r} is neither an IP nor a CIDR range") from e
        return cls(tuple(networks))

    def __contains__(self, peer: object) -> bool:
        address = _parse_ip(peer)
        if address is None:
            return False
        candidates = [address]
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            candidates.append(address.ipv4_mapped)
        return any(candidate in network for candidate in candidates for network in self.networks)


class _HasClientAndHeaders(Protocol):
    client: object | None
    # Starlette's ``Request.headers`` is a ``Headers`` mapping (case-insensitive,
    # multi-value-aware), not a plain ``dict[str, str]``.  We only need ``.get``
    # with a string key returning a string, so a read-only ``Mapping`` describes
    # exactly the surface we depend on without over-constraining the shape.
    headers: Mapping[str, str]


def resolve_client_ip(
    request: _HasClientAndHeaders,
    *,
    trusted_proxies: Container[str],
    hops: int,
) -> str:
    """Return the caller's client IP, honoring XFF only for trusted peers."""
    return _resolve(request, trusted_proxies, hops)[0]


def resolve_distinct_client_ip(
    request: _HasClientAndHeaders,
    *,
    trusted_proxies: Container[str],
    hops: int,
) -> str | None:
    """The caller's IP, or None when it is a fallback that many clients share.

    For comparing the addresses of two requests: a shared fallback, such as a
    proxy's own address, would make strangers match.
    """
    ip, distinct = _resolve(request, trusted_proxies, hops)
    return ip if distinct else None


def _resolve(request: _HasClientAndHeaders, trusted_proxies: Container[str], hops: int) -> tuple[str, bool]:
    """The caller's IP, and whether it tells this client apart from others."""
    client = getattr(request, "client", None)
    peer = getattr(client, "host", None)
    if peer is None:
        # No resolvable TCP peer: shared `unknown` bucket (small blast radius),
        # usually a misconfigured reverse proxy. Latched WARNING (see module).
        global _missing_peer_warned
        if not _missing_peer_warned:
            logger.warning(
                "resolve_client_ip: request has no TCP peer; keying to the shared 'unknown' bucket. "
                "This usually indicates a misconfigured reverse proxy. "
                "Subsequent occurrences suppressed for the life of this process."
            )
            _missing_peer_warned = True
        return "unknown", False

    raw = request.headers.get("X-Forwarded-For", "")
    entries = [p.strip() for p in raw.split(",") if p.strip()]

    if peer not in trusted_proxies:
        forgotten_proxy = _is_forgotten_proxy(peer, entries)
        _warn_if_proxy_is_untrusted(peer, forgotten_proxy)
        return peer, not forgotten_proxy
    if hops <= 0 or len(entries) < hops:
        return peer, False
    return entries[-hops], _is_own_address(entries[: len(entries) - hops], entries[-hops])


def _is_forgotten_proxy(peer: str, entries: list[str]) -> bool:
    """Whether a private peer forwards someone else: a proxy left out of the trusted list.

    A public peer is a client that may forge the header, and a peer equal to
    the last entry was already rewritten by uvicorn's own proxy handling.
    """
    if not entries or entries[-1] == peer:
        return False
    address = _parse_ip(peer)
    return address is not None and address.is_private


def _is_own_address(further: list[str], entry: str) -> bool:
    """Whether the trusted entry is the client's own address.

    A private one that forwards someone else is a proxy the hop count left out:
    every client behind it would share its address.
    """
    address = _parse_ip(entry)
    return address is not None and not (address.is_private and bool(further))


def _warn_if_proxy_is_untrusted(peer: str, forgotten_proxy: bool) -> None:
    """Warn once about a proxy left out of the trusted list."""
    global _untrusted_proxy_warned
    if _untrusted_proxy_warned or not forgotten_proxy:
        return
    logger.warning(
        "resolve_client_ip: %s forwards X-Forwarded-For but is not a trusted proxy, so every client behind it "
        "shares its rate-limit buckets. Add it to RATE_LIMIT_TRUSTED_PROXIES. "
        "Subsequent occurrences suppressed for the life of this process.",
        peer,
    )
    _untrusted_proxy_warned = True


def _parse_ip(value: object) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None
