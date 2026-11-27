"""Conservative URL validation for the optional webpage-fetch tool."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import SplitResult, urlsplit, urlunsplit

from errors import ToolError

ALLOWED_SCHEMES = frozenset({"http", "https"})


def _is_safe_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str, approved_hosts: tuple[str, ...]) -> str:
    """Validate syntax, hostname policy, and all current DNS answers.

    Fetching is disabled by default because validation before a requests call
    cannot alone eliminate DNS-rebinding risk. When deliberately enabled,
    only approved public hosts are permitted and redirects are rejected by the
    caller.
    """
    if not isinstance(url, str) or len(url) > 2_048:
        raise ToolError("invalid_url", "The webpage URL is invalid.")

    try:
        parsed: SplitResult = urlsplit(url.strip())
        port = parsed.port
    except ValueError as exc:
        raise ToolError("invalid_url", "The webpage URL is invalid.") from exc

    if parsed.scheme.lower() not in ALLOWED_SCHEMES or not parsed.hostname:
        raise ToolError("invalid_url", "The webpage URL is invalid.")
    if parsed.username or parsed.password or port not in (None, 80, 443):
        raise ToolError("invalid_url", "The webpage URL is invalid.")

    hostname = parsed.hostname.rstrip(".").lower()
    approved = {host.rstrip(".").lower() for host in approved_hosts}
    if hostname not in approved:
        raise ToolError("host_not_approved", "The webpage host is not approved.")

    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(
                hostname,
                port or 443,
                type=socket.SOCK_STREAM,
            )
        }
    except socket.gaierror as exc:
        raise ToolError(
            "dns_resolution_failed",
            "The webpage host could not be resolved.",
        ) from exc

    if not addresses or not all(_is_safe_ip(address) for address in addresses):
        raise ToolError(
            "unsafe_network_target",
            "The webpage host is not safe to fetch.",
        )

    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )
