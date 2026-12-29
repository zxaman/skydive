"""URL validation, security flag ladder, destination policy and import
stripping (Phase 3, S1 — S0-05 R3/R4/R5/R6).

Static validation runs at config save and load (via adapter
``validate_config``) and is re-run pre-flight before every request (S2).
DNS-based destination resolution uses an injectable resolver so tests are
deterministic and never touch the network (S0-10: no live network).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.errors import DestinationPolicyError, UrlValidationError
from pc_agent.redaction import REDACTED, SECRET_QUERY_KEYS

__all__ = [
    "DEFAULT_PORTS",
    "SECRET_QUERY_KEYS",
    "ValidatedUrl",
    "canonicalize_host",
    "check_destination_policy",
    "custom_endpoint_origins",
    "is_private_destination",
    "redact_query",
    "redact_url",
    "resolve_destination",
    "strip_privilege_flags",
    "strip_privilege_flags_all",
    "validate_url",
]

DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}

#: Query parameters whose values are secret-shaped and redacted in all
#: logs/displays (S0-05 R3).
# Shared with free-text redaction; see pc_agent.redaction.SECRET_QUERY_KEYS.

_UINT32_RE = re.compile(r"(?:0[xX][0-9a-fA-F]+|[0-9]+)\Z")
_DOTTED_RE = re.compile(r"[^.]+(?:\.[^.]+){3}\Z")
#: Characters that never belong in a host; rejected before any parsing.
_FORBIDDEN_HOST_CHARS = re.compile(r"[\s\x00-\x1f\x7f/\\@?#\[\]%<>\"']")
#: One LDH DNS label: letters, digits and interior hyphens, 1-63 characters.
_LDH_LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
#: A final DNS label that is all digits or 0x-hex: an IPv4 shorthand, never a TLD.
_NUMERIC_LAST_LABEL_RE = re.compile(r"(?:[0-9]+|0[xX][0-9a-fA-F]*)\Z")


def _part_to_int(part: str) -> int | None:
    """Parse one non-canonical IPv4 part: decimal, 0x-hex, legacy octal."""
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
        return int(part, 16)
    if re.fullmatch(r"0[0-7]+", part):
        return int(part, 8)
    if re.fullmatch(r"[0-9]+", part):
        return int(part, 10)
    return None


def _decode_noncanonical_ipv4(host: str) -> str | None:
    """Normalize ``2130706433`` / ``0x7f000001`` / ``0177.0.0.1`` to dotted
    quad (S0-05 R5) — required *before* classification."""
    if _UINT32_RE.fullmatch(host):
        value = _part_to_int(host)
        if value is None or value > 0xFFFFFFFF:
            return None
        return f"{(value >> 24) & 0xFF}.{(value >> 16) & 0xFF}.{(value >> 8) & 0xFF}.{value & 0xFF}"
    if _DOTTED_RE.fullmatch(host):
        parts = host.split(".")
        values = [_part_to_int(p) for p in parts]
        if any(v is None for v in values) or any(v is not None and v > 255 for v in values):
            return None
        # Always re-emit the canonical dotted quad. Legacy octal parts such as
        # "0177" look decimal to a digits-only check, so no encoding detection
        # is attempted here — normalization is unconditional for valid input.
        return ".".join(str(v) for v in values if v is not None)
    return None


def canonicalize_host(host: str) -> str:
    """Return the canonical host (S0-05 R3/R5).

    - Forbidden characters (whitespace, controls, ``/ \\ @ ? # [ ] % < > " '``,
      including IPv6 zone identifiers) are rejected.
    - One trailing dot (fully-qualified root form) is removed, so
      ``localhost.`` classifies exactly like ``localhost``.
    - IP literals and the 1-4 part IPv4 forms the resolver expands
      (``2130706433``, ``0x7f000001``, ``0177.0.0.1``) return canonical text.
    - Any other numeric-looking host (``127.1``, ``0x7f.1``, ``10.1``,
      ``169.254.43518``, ``1.2.3.4.5``) is rejected: its final label is all
      digits or 0x-hex, which is never a valid DNS name.
    - Unicode hosts are punycode/IDNA-encoded (homograph defence).

    Error messages never echo the raw host, so malformed input cannot leak
    secrets through exceptions or logs.
    """
    if not host or not host.strip():
        raise UrlValidationError("host is required")
    candidate = host.strip()
    if _FORBIDDEN_HOST_CHARS.search(candidate):
        raise UrlValidationError("malformed host: contains forbidden characters")
    if candidate.endswith("."):
        candidate = candidate[:-1]
        if not candidate or candidate.endswith("."):
            raise UrlValidationError("malformed host: empty or repeated trailing dot")
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        pass
    decoded = _decode_noncanonical_ipv4(candidate)
    if decoded is not None:
        return str(ipaddress.ip_address(decoded))
    if ":" in candidate:
        raise UrlValidationError("malformed IPv6 host")
    if _NUMERIC_LAST_LABEL_RE.fullmatch(candidate.rsplit(".", 1)[-1]):
        raise UrlValidationError(
            "ambiguous numeric IPv4 host form is not accepted; use dotted-quad notation"
        )
    try:
        encoded = candidate.encode("idna").decode("ascii")
    except (UnicodeError, UnicodeDecodeError) as exc:
        raise UrlValidationError("cannot normalize host") from exc
    if len(encoded) > 253 or not all(_LDH_LABEL_RE.fullmatch(lbl) for lbl in encoded.split(".")):
        # The IDNA codec does not enforce LDH labels; a leading or trailing
        # hyphen, underscore or empty label is never a valid hostname.
        raise UrlValidationError("malformed host: invalid DNS label")
    return encoded


def _is_always_denied_address(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Multicast, unspecified and reserved addresses are denied regardless of
    flags (S0-05 R5). Loopback is excluded: ``::1`` is reserved in the stdlib
    but is a private-class destination that the private flag may allow."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_multicast or addr.is_unspecified or (addr.is_reserved and not addr.is_loopback)


def _host_is_always_denied(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return _is_always_denied_address(addr)


#: Cloud metadata and host-agent destinations: ALWAYS denied, regardless of
#: allow_private_network or any other flag (S0-05 R5). Exact list only; no
#: range is added beyond these addresses.
METADATA_IPV4_DESTINATIONS: frozenset[ipaddress.IPv4Address] = frozenset(
    ipaddress.IPv4Address(a)
    for a in (
        "169.254.169.254",  # AWS, GCP, Azure and OpenStack instance metadata
        "169.254.170.2",  # AWS ECS task metadata
        "100.100.100.200",  # Alibaba Cloud metadata
        "192.0.0.192",  # Oracle Cloud metadata
        "168.63.129.16",  # Azure WireServer (host agent)
    )
)
METADATA_IPV6_DESTINATIONS: frozenset[ipaddress.IPv6Address] = frozenset(
    {ipaddress.IPv6Address("fd00:ec2::254")}  # AWS IPv6 instance metadata
)
#: Exact hostnames (compared lowercase, trailing dot already removed).
METADATA_HOSTNAMES: frozenset[str] = frozenset({"metadata.google.internal", "metadata.goog"})

_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_SIXTOFOUR = ipaddress.IPv6Network("2002::/16")


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses embedded in an IPv6 address by the forms S0-05 R5 names:
    IPv4-mapped, IPv4-translated, IPv4-compatible, NAT64 well-known and 6to4."""
    value = int(addr)
    found: list[ipaddress.IPv4Address] = []
    if addr.ipv4_mapped is not None:  # ::ffff:a.b.c.d
        found.append(addr.ipv4_mapped)
    top96 = value >> 32
    if top96 in (0x0000_0000, 0xFFFF_0000):  # ::a.b.c.d and ::ffff:0:a.b.c.d
        found.append(ipaddress.IPv4Address(value & 0xFFFF_FFFF))
    if addr in _NAT64_WELL_KNOWN:  # 64:ff9b::a.b.c.d
        found.append(ipaddress.IPv4Address(value & 0xFFFF_FFFF))
    if addr in _SIXTOFOUR:  # 2002:AABB:CCDD::/48
        found.append(ipaddress.IPv4Address((value >> 80) & 0xFFFF_FFFF))
    return found


def _is_metadata_address(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address):
        if addr in METADATA_IPV6_DESTINATIONS:
            return True
        return any(e in METADATA_IPV4_DESTINATIONS for e in _embedded_ipv4(addr))
    return addr in METADATA_IPV4_DESTINATIONS


def _is_metadata_host(host: str) -> bool:
    """True for a listed metadata hostname or a metadata IP literal (any form)."""
    name = host.strip().lower()
    if name.endswith("."):  # one trailing dot is the same name (S0-05 R3)
        name = name[:-1]
    if name in METADATA_HOSTNAMES:
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return _is_metadata_address(addr)


def is_private_destination(host: str) -> bool:
    """True when *host* is a private/loopback-class destination (S0-05 R4/R5).

    Non-global unicast (loopback, RFC1918, link-local incl. metadata
    ``169.254.169.254``, ULA, CGNAT, v4-mapped forms) plus ``localhost``
    names. Fail-closed: anything not demonstrably global is private.
    """
    canon = canonicalize_host(host)
    lowered = canon.lower()
    if lowered == "localhost" or lowered.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(canon)
    except ValueError:
        return False  # ordinary hostname — classified after resolution (R5)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    # Fail closed: the stdlib reports reserved IPv6 forms (IPv4-translated, NAT64,
    # IPv4-compatible) as is_global=True, so reserved space is treated as private.
    return (not addr.is_global) or addr.is_reserved


def _format_netloc(host: str, port: int | None) -> str:
    """Render ``host[:port]`` for display, bracketing IPv6 literals (RFC 3986)."""
    shown = f"[{host}]" if ":" in host else host
    return f"{shown}:{port}" if port is not None else shown


@dataclass(frozen=True)
class ValidatedUrl:
    """A URL that passed R3/R4 validation — canonical host, effective port."""

    scheme: str
    host: str
    port: int
    path: str
    query: str

    @property
    def origin(self) -> str:
        """Effective origin ``scheme://host:port`` with the port always
        explicit (R7 visibility: shown even when the scheme default
        would omit it)."""
        return f"{self.scheme}://{_format_netloc(self.host, self.port)}"

    def redacted_url(self) -> str:
        """Full URL with secret-shaped query values redacted (logging)."""
        return urlunsplit(
            (
                self.scheme,
                _format_netloc(self.host, self.port),
                self.path,
                redact_query(self.query),
                "",
            )
        )


def redact_query(query: str) -> str:
    """Redact secret-shaped query parameter values (S0-05 R3)."""
    if not query:
        return ""
    pairs = parse_qsl(query, keep_blank_values=True)
    redacted = [
        (key, REDACTED if key.lower() in SECRET_QUERY_KEYS else value) for key, value in pairs
    ]
    return urlencode(redacted)


#: Generic label shown for any custom endpoint that cannot be safely parsed.
#: Never derived from the raw input, so malformed secrets cannot surface.
INVALID_ENDPOINT_LABEL = "<invalid custom endpoint: URL could not be parsed>"


def redact_url(url: str) -> str:
    """Redact a URL string for logs. Never raises.

    Malformed input (unparseable URL, invalid or out-of-range port,
    malformed IPv6 brackets, invalid host, or a scheme other than
    http/https) returns :data:`INVALID_ENDPOINT_LABEL`; the raw input is
    never echoed. Valid URLs keep scheme, canonical host, explicit port,
    and path, with secret-shaped query values redacted. Userinfo is dropped.
    """
    try:
        parts = urlsplit(url)
        if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
            return INVALID_ENDPOINT_LABEL
        host = canonicalize_host(parts.hostname)
        port = parts.port
    except (ValueError, UrlValidationError):
        return INVALID_ENDPOINT_LABEL
    netloc = _format_netloc(host, port)
    return urlunsplit((parts.scheme, netloc, parts.path, redact_query(parts.query), ""))


def validate_url(
    url: str,
    *,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> ValidatedUrl:
    """Validate a URL per R3 + the R4 two-flag ladder (S0-05).

    - scheme ∈ {https, http}; userinfo rejected; host canonicalized to
      punycode/IP-canonical form; sane port; path allowed; query kept
      (redacted for display).
    - Flag ladder: public ``https`` always OK; public ``http`` requires
      ``allow_insecure_http``; **any** private/loopback destination
      (S0-05 §6 default posture: deny all private) requires
      ``allow_private_network``. Each exception needs its own flag.
    """
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise UrlValidationError("malformed URL") from exc
    if parts.scheme not in DEFAULT_PORTS:
        raise UrlValidationError("unsupported URL scheme (allowed: https, http)")
    if parts.username is not None or parts.password is not None:
        raise UrlValidationError("userinfo (user:pass@host) is not allowed in URLs")
    if not parts.hostname:
        raise UrlValidationError("URL host is required")
    try:
        explicit_port = parts.port
    except ValueError as exc:
        raise UrlValidationError("invalid port in URL") from exc
    port = explicit_port if explicit_port is not None else DEFAULT_PORTS[parts.scheme]
    if not (1 <= port <= 65535):
        raise UrlValidationError(f"port out of range: {port}")

    host = canonicalize_host(parts.hostname)
    if _is_metadata_host(host):
        raise UrlValidationError("cloud metadata destination is always denied")
    if _host_is_always_denied(host):
        raise UrlValidationError(
            "destination is multicast, unspecified or reserved and is always denied"
        )
    private = is_private_destination(host)

    if private and not allow_private_network:
        raise UrlValidationError("private/loopback destination requires allow_private_network=True")
    if parts.scheme == "http" and not private and not allow_insecure_http:
        raise UrlValidationError("http:// to a public host requires allow_insecure_http=True")

    return ValidatedUrl(
        scheme=parts.scheme,
        host=host,
        port=port,
        path=parts.path,
        query=parts.query,
    )


def check_destination_policy(addresses: Sequence[str], *, allow_private_network: bool) -> list[str]:
    """Classify a full resolution set per R5 — **all-or-nothing**.

    Any violation rejects the *entire* set (never filtered down to a
    passing subset). Multicast, unspecified (``0.0.0.0``/``::``) and
    reserved addresses are always denied; other non-global addresses
    (loopback, RFC1918, link-local, ULA, v4-mapped) require
    ``allow_private_network``. An empty set fails closed.
    """
    if not addresses:
        raise DestinationPolicyError("empty resolution set — fail closed")

    always_denied: list[str] = []
    private_class: list[str] = []
    metadata_hit = False
    for raw in addresses:
        text = raw.split("%", 1)[0]  # strip IPv6 scope zone id
        try:
            addr = ipaddress.ip_address(text)
        except ValueError as exc:
            raise DestinationPolicyError(f"unparseable resolved address: {raw!r}") from exc
        if _is_metadata_address(addr):
            metadata_hit = True  # never echo the address; the whole set is refused
            continue
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if _is_always_denied_address(addr):
            always_denied.append(str(addr))
        elif not addr.is_global:
            private_class.append(str(addr))

    if metadata_hit:
        raise DestinationPolicyError(
            "resolved set contains a cloud metadata destination (always denied)"
        )
    if always_denied:
        raise DestinationPolicyError(
            f"resolved set contains denied addresses: {', '.join(always_denied)}"
        )
    if private_class and not allow_private_network:
        raise DestinationPolicyError(
            f"resolved set contains private addresses: {', '.join(private_class)} "
            "(allow_private_network not set)"
        )
    return [str(a) for a in addresses]


#: Resolver seam for S2 pinning; tests inject deterministic fakes.
Resolver = Callable[[str, int | None], Sequence[tuple[int, int, int, str, tuple]]]


def _default_resolver(host: str, port: int | None) -> Sequence[tuple[int, int, int, str, tuple]]:
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def resolve_destination(
    host: str,
    *,
    allow_private_network: bool,
    port: int | None = None,
    resolver: Resolver = _default_resolver,
) -> list[str]:
    """Resolve *host* (already canonicalized) and classify **every**
    address per R5 — all-or-nothing (S0-05 §3 step 1). A listed metadata
    hostname is refused before the resolver is called."""
    if _is_metadata_host(host):
        raise DestinationPolicyError("cloud metadata destination is always denied")
    infos = resolver(host, port)
    addresses = [info[4][0] for info in infos]
    check_destination_policy(addresses, allow_private_network=allow_private_network)
    return addresses


def strip_privilege_flags(conn: ConnectionConfig) -> ConnectionConfig:
    """Strip both privilege flags to ``False`` (S0-05 R6 / S0-01 §4)."""
    return conn.model_copy(update={"allow_insecure_http": False, "allow_private_network": False})


def strip_privilege_flags_all(items: Sequence[ConnectionConfig]) -> list[ConnectionConfig]:
    """Strip privilege flags across a config import (S0-06 §6)."""
    return [strip_privilege_flags(conn) for conn in items]


def _safe_origin(base_url: str) -> str:
    """Return ``scheme://host:port`` for a parseable http(s) URL, else the generic label.

    Builds the origin only from validated components. Userinfo, path, query,
    and fragment are never included, and no parser error text is echoed.
    """
    try:
        parts = urlsplit(base_url)
        scheme = parts.scheme
        if scheme not in DEFAULT_PORTS or not parts.hostname:
            return INVALID_ENDPOINT_LABEL
        host = canonicalize_host(parts.hostname)
        port = parts.port if parts.port is not None else DEFAULT_PORTS[scheme]
    except (ValueError, UrlValidationError):
        return INVALID_ENDPOINT_LABEL
    return f"{scheme}://{_format_netloc(host, port)}"


def custom_endpoint_origins(items: Sequence[ConnectionConfig]) -> list[str]:
    """Effective origins of custom-endpoint connections for the import
    visibility interstitial (S0-05 R7). Lenient: parses and canonicalizes
    without the flag ladder (the interstitial runs *after* stripping so
    the user can see where data would go before taking local action).

    An unparseable or non-http(s) endpoint is reported as
    :data:`INVALID_ENDPOINT_LABEL`, never as the raw input string.
    """
    origins: list[str] = []
    for conn in items:
        if not conn.base_url:
            continue  # built-in kinds without an override have no custom origin
        origins.append(_safe_origin(conn.base_url))
    return origins
