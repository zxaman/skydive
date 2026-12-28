"""S1 — URL validation, flag ladder, destination policy (S0-05 R3-R6, §8)."""

from __future__ import annotations

import ipaddress

import pytest

from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.errors import DestinationPolicyError, UrlValidationError
from pc_agent.providers.urls import (
    INVALID_ENDPOINT_LABEL,
    canonicalize_host,
    check_destination_policy,
    custom_endpoint_origins,
    is_private_destination,
    redact_url,
    resolve_destination,
    strip_privilege_flags,
    validate_url,
)


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never touch the network: any real DNS lookup or socket
    connection fails the test. Resolution is exercised only via injected
    fakes (the S2 pinning seam)."""
    import socket

    def _forbid(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("unit test attempted real network access")

    monkeypatch.setattr(socket, "getaddrinfo", _forbid)
    monkeypatch.setattr(socket.socket, "connect", _forbid)
    monkeypatch.setattr(socket.socket, "connect_ex", _forbid)


# --- R3: scheme, userinfo, punycode, port, query -----------------------------


@pytest.mark.parametrize(
    "url",
    ["ftp://example.com", "file:///etc/passwd", "javascript:alert(1)", "gopher://example.com"],
)
def test_disallowed_schemes_rejected(url: str) -> None:
    with pytest.raises(UrlValidationError, match="scheme"):
        validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@api.example.com/v1",
        "https://user@api.example.com/v1",
        "https://:pw@api.example.com",
    ],
)
def test_userinfo_rejected(url: str) -> None:
    with pytest.raises(UrlValidationError, match="userinfo"):
        validate_url(url)


def test_public_https_accepted_with_default_port_made_explicit() -> None:
    validated = validate_url("https://api.example.com/v1")
    assert validated.port == 443
    assert validated.origin == "https://api.example.com:443"


def test_explicit_default_port_is_preserved_in_origin() -> None:
    assert validate_url("https://api.example.com:443/v1").port == 443


def test_out_of_range_port_rejected() -> None:
    with pytest.raises(UrlValidationError):
        validate_url("https://api.example.com:70000/")


def test_unicode_host_normalized_to_punycode() -> None:
    validated = validate_url("https://bücher.example/v1")
    assert validated.host == "xn--bcher-kva.example"


def test_secret_shaped_query_redacted_in_logs() -> None:
    validated = validate_url("https://api.example.com/v1/x?key=sk-canary-123&model=a")
    shown = validated.redacted_url()
    assert "sk-canary-123" not in shown
    assert "model=a" in shown
    assert "sk-canary-123" not in redact_url("https://api.example.com/?api_key=sk-canary-123")


def test_path_prefix_gateway_allowed() -> None:
    assert validate_url("https://gateway.example.com/openai/v1").path == "/openai/v1"


# --- R4: two-flag ladder ------------------------------------------------------


def test_public_http_requires_insecure_flag() -> None:
    with pytest.raises(UrlValidationError, match="allow_insecure_http"):
        validate_url("http://api.example.com/v1")


def test_public_http_allowed_only_with_insecure_flag() -> None:
    assert validate_url("http://api.example.com/v1", allow_insecure_http=True).scheme == "http"


def test_insecure_flag_does_not_grant_private_destination() -> None:
    with pytest.raises(UrlValidationError, match="allow_private_network"):
        validate_url("http://127.0.0.1:1234/v1", allow_insecure_http=True)


def test_private_destination_requires_private_flag() -> None:
    with pytest.raises(UrlValidationError, match="allow_private_network"):
        validate_url("https://10.0.0.5/v1")


def test_loopback_http_with_private_flag_only() -> None:
    validated = validate_url("http://127.0.0.1:1234/v1", allow_private_network=True)
    assert validated.origin == "http://127.0.0.1:1234"


@pytest.mark.parametrize(
    "url",
    [
        "https://169.254.169.254/latest/meta-data",
        "https://192.168.1.10/",
        "https://172.16.0.1/",
        "https://[::1]/",
        "https://localhost/",
        "https://admin.localhost/",
    ],
)
def test_private_and_metadata_destinations_denied_by_default(url: str) -> None:
    with pytest.raises(UrlValidationError):
        validate_url(url)


# --- R5: non-canonical host encodings normalized before classification --------


@pytest.mark.parametrize(
    "encoded",
    ["2130706433", "0x7f000001", "0177.0.0.1", "0x7F.0.0.1"],
)
def test_noncanonical_loopback_encodings_classified_as_loopback(encoded: str) -> None:
    assert canonicalize_host(encoded) == "127.0.0.1"
    assert is_private_destination(encoded) is True


def test_noncanonical_encoding_denied_by_default() -> None:
    with pytest.raises(UrlValidationError):
        validate_url("https://2130706433/")


def test_ipv4_mapped_ipv6_is_classified_by_embedded_v4() -> None:
    assert is_private_destination("::ffff:127.0.0.1") is True
    assert is_private_destination("::ffff:8.8.8.8") is False


def test_public_ip_literal_not_private() -> None:
    assert is_private_destination("93.184.216.34") is False


# --- R5 all-or-nothing destination policy ------------------------------------


def test_all_public_resolution_set_accepted() -> None:
    assert check_destination_policy(
        ["93.184.216.34", "2606:2800:220:1::1"], allow_private_network=False
    ) == [
        "93.184.216.34",
        "2606:2800:220:1::1",
    ]


def test_mixed_set_rejected_entirely_never_filtered() -> None:
    """One private address poisons the whole set — no passing subset."""
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["93.184.216.34", "10.0.0.7"], allow_private_network=False)


def test_mixed_set_still_rejected_when_private_flag_on_for_multicast() -> None:
    with pytest.raises(DestinationPolicyError, match="denied"):
        check_destination_policy(["93.184.216.34", "224.0.0.1"], allow_private_network=True)


def test_unspecified_address_always_denied() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["0.0.0.0"], allow_private_network=True)


def test_empty_resolution_set_fails_closed() -> None:
    with pytest.raises(DestinationPolicyError, match="fail closed"):
        check_destination_policy([], allow_private_network=True)


def test_private_set_accepted_only_with_flag() -> None:
    assert check_destination_policy(["127.0.0.1"], allow_private_network=True) == ["127.0.0.1"]


def test_resolve_destination_uses_injected_resolver_and_rejects_rebind() -> None:
    """Deterministic rebinding simulation: public name → private answer → denied."""

    def rebinding(host: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", ("127.0.0.1", 443))]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "api.example.com", allow_private_network=False, port=443, resolver=rebinding
        )


def test_resolve_destination_public_answer_passes() -> None:
    def public(host: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", ("93.184.216.34", 443))]

    assert resolve_destination(
        "api.example.com", allow_private_network=False, port=443, resolver=public
    ) == ["93.184.216.34"]


# --- R6 import stripping and R7 visibility -----------------------------------


def test_strip_privilege_flags_copies_and_clears() -> None:
    conn = ConnectionConfig.model_validate(
        {
            "id": "local",
            "kind": "openai-compat",
            "base_url": "http://127.0.0.1:1234/v1",
            "allow_insecure_http": True,
            "allow_private_network": True,
            "models": [],
        }
    )
    stripped = strip_privilege_flags(conn)
    assert stripped.allow_insecure_http is False
    assert stripped.allow_private_network is False
    assert conn.allow_private_network is True


def test_custom_endpoint_origin_shows_punycode_and_explicit_port() -> None:
    """S0-05 §8 R7: scheme://host:port, punycode hostname, port always shown."""
    conn = ConnectionConfig.model_validate(
        {
            "id": "custom",
            "kind": "openai-compat",
            "base_url": "https://bücher.example/v1",
            "models": [],
        }
    )
    assert custom_endpoint_origins([conn]) == ["https://xn--bcher-kva.example:443"]


def test_unicode_host_never_displayed_raw_in_origin() -> None:
    conn = ConnectionConfig.model_validate(
        {"id": "c", "kind": "openai-compat", "base_url": "https://bücher.example/", "models": []}
    )
    assert all("ü" not in origin for origin in custom_endpoint_origins([conn]))


# --- Finding 1: malformed custom endpoints must never echo their input -------

CANARY = "sk-canary-123"

MALFORMED_WITH_SECRET = [
    f"https://gw.example.com:{CANARY}/v1",  # bad port carries the secret
    f"https://[gw.example.com/v1?key={CANARY}",  # unbalanced IPv6 bracket
    f"ftp://user:{CANARY}@gw.example.com/v1",  # disallowed scheme + userinfo
    f"https://user:{CANARY}@[::1/v1",  # userinfo plus broken host
    f"https://gw.example.com:99999/v1?token={CANARY}",  # out-of-range port
    f"not a url {CANARY}",  # no scheme at all
]


@pytest.mark.parametrize("url", MALFORMED_WITH_SECRET)
def test_custom_endpoint_origins_never_echo_malformed_input(url: str) -> None:
    conn = ConnectionConfig.model_validate(
        {"id": "c", "kind": "openai-compat", "base_url": url, "models": []}
    )
    origins = custom_endpoint_origins([conn])
    assert len(origins) == 1
    assert CANARY not in origins[0]
    assert origins[0] == INVALID_ENDPOINT_LABEL


@pytest.mark.parametrize("url", MALFORMED_WITH_SECRET)
def test_validate_url_errors_never_echo_secret(url: str) -> None:
    with pytest.raises(UrlValidationError) as info:
        validate_url(url)
    assert CANARY not in str(info.value)


def test_non_http_scheme_is_labelled_invalid_not_given_port_zero() -> None:
    conn = ConnectionConfig.model_validate(
        {"id": "c", "kind": "openai-compat", "base_url": "ftp://gw.example.com/v1", "models": []}
    )
    assert custom_endpoint_origins([conn]) == [INVALID_ENDPOINT_LABEL]


def test_valid_custom_origin_still_shows_explicit_port_without_userinfo() -> None:
    conn = ConnectionConfig.model_validate(
        {
            "id": "c",
            "kind": "openai-compat",
            "base_url": "https://gw.example.com/v1?key=sk-canary-123",
            "models": [],
        }
    )
    origins = custom_endpoint_origins([conn])
    assert origins == ["https://gw.example.com:443"]
    assert CANARY not in origins[0]


def test_validate_url_accepts_query_secret_but_origin_excludes_it() -> None:
    validated = validate_url(f"https://gw.example.com/v1?api_key={CANARY}")
    assert CANARY not in validated.origin
    assert CANARY not in validated.redacted_url()


# --- Correction: redact_url() must never raise and never echo malformed input --

REDACT_URL_MALFORMED_WITH_SECRET = [
    f"https://gw.example.com:{CANARY}/v1",  # non-numeric port carrying the secret
    f"https://gw.example.com:{CANARY}/v1?api_key={CANARY}",  # secret in port and query
    "https://gw.example.com:99999/v1?token=" + CANARY,  # out-of-range port
    "https://gw.example.com:-1/v1?token=" + CANARY,  # negative port
    f"https://[gw.example.com/v1?key={CANARY}",  # unbalanced IPv6 bracket (open)
    f"https://gw.example.com]/v1?key={CANARY}",  # unbalanced IPv6 bracket (close)
    f"https://[::1]x:443/v1?key={CANARY}",  # junk after IPv6 literal
    f"https://[zz::1]:443/v1?key={CANARY}",  # invalid IPv6 literal
    f"https://user:{CANARY}@[::1/v1",  # userinfo plus broken host
    f"ftp://user:{CANARY}@gw.example.com/v1?key={CANARY}",  # disallowed scheme
    f"sk://{CANARY}",  # secret used as the scheme
    f"not a url {CANARY}",  # no scheme at all
    f"https:///v1?api_key={CANARY}",  # empty host
]


@pytest.mark.parametrize("url", REDACT_URL_MALFORMED_WITH_SECRET)
def test_redact_url_malformed_returns_label_and_never_raises(url: str) -> None:
    result = redact_url(url)  # must not raise
    assert result == INVALID_ENDPOINT_LABEL
    assert CANARY not in result


@pytest.mark.parametrize("url", ["", "::::", "https://", "https://[", "https://]"])
def test_redact_url_degenerate_inputs_never_raise(url: str) -> None:
    assert redact_url(url) == INVALID_ENDPOINT_LABEL


def test_redact_url_valid_url_keeps_structure_and_redacts_secret_query() -> None:
    result = redact_url(f"https://user:{CANARY}@API.Example.com:8443/v1?api_key={CANARY}&q=1")
    assert result.startswith("https://api.example.com:8443/v1?")
    assert "q=1" in result
    assert CANARY not in result
    assert "user" not in result


def test_ipv6_origin_and_redacted_url_are_bracketed() -> None:
    validated = validate_url("http://[::1]:8443/v1?token=x", allow_private_network=True)
    assert validated.origin == "http://[::1]:8443"
    assert validated.redacted_url() == "http://[::1]:8443/v1?token=%2A%2A%2AREDACTED%2A%2A%2A"
    conn = ConnectionConfig.model_validate(
        {
            "id": "c",
            "kind": "openai-compat",
            "base_url": "https://[2606:2800:220:1::1]:443/",
            "models": [],
        }
    )
    assert custom_endpoint_origins([conn]) == ["https://[2606:2800:220:1::1]:443"]


def test_redact_url_valid_ipv6_literal_still_redacted_not_labelled() -> None:
    result = redact_url(f"https://[::1]:8443/v1?token={CANARY}")
    assert result == "https://[::1]:8443/v1?token=%2A%2A%2AREDACTED%2A%2A%2A"
    assert CANARY not in result


def test_redact_url_plain_valid_url_unchanged_apart_from_explicit_port() -> None:
    assert redact_url("https://api.example.com/v1") == "https://api.example.com/v1"


# --- Security correction: numeric IPv4 shorthand, trailing dot, zone ids,
# --- IPv4-embedded IPv6 and resolver consistency -------------------------------

FLAG_COMBOS = [
    {"allow_insecure_http": False, "allow_private_network": False},
    {"allow_insecure_http": True, "allow_private_network": False},
    {"allow_insecure_http": False, "allow_private_network": True},
    {"allow_insecure_http": True, "allow_private_network": True},
]

# Every bypass identified in the investigation: 1-, 2-, 3- and 4-part forms that
# the resolver expands to loopback, private or metadata addresses.
NUMERIC_SHORTHAND_BYPASSES = [
    "127.1",  # loopback, 2-part
    "127.0.1",  # loopback, 3-part
    "0x7f.1",  # hex first octet, 2-part
    "0177.1",  # octal first octet, 2-part
    "127.0x0.1",  # mixed hex/decimal, 3-part
    "0x7f000001.1",  # integer followed by extra part
    "10.1",  # private 10.0.0.1
    "192.168.1",  # private 192.168.0.1
    "169.254.43518",  # metadata 169.254.169.254, 3-part
    "169.16689662",  # metadata 169.254.169.254, 2-part
    "1.2.3.4.5",  # five parts
    "256.1.1.1",  # overflow octet
]


@pytest.mark.parametrize("host", NUMERIC_SHORTHAND_BYPASSES)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_numeric_shorthand_rejected_under_every_flag_combination(
    host: str, flags: dict[str, bool]
) -> None:
    with pytest.raises(UrlValidationError):
        validate_url(f"https://{host}/", **flags)
    with pytest.raises(UrlValidationError):
        validate_url(f"http://{host}/", **flags)


@pytest.mark.parametrize("host", NUMERIC_SHORTHAND_BYPASSES)
def test_numeric_shorthand_is_not_canonicalized_to_a_host(host: str) -> None:
    with pytest.raises(UrlValidationError):
        canonicalize_host(host)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("2130706433", "127.0.0.1"),  # single integer: normalized, not rejected
        ("0x7f000001", "127.0.0.1"),  # single hex: normalized
        ("0177.0.0.1", "127.0.0.1"),  # 4-part octal: normalized
        ("127.0.0.1", "127.0.0.1"),
    ],
)
def test_full_form_numeric_ipv4_still_normalized(host: str, expected: str) -> None:
    assert canonicalize_host(host) == expected


# Trailing-dot localhost forms must classify as private.


@pytest.mark.parametrize("host", ["localhost.", "LOCALHOST.", "foo.localhost.", "localhost"])
def test_localhost_trailing_dot_forms_are_private(host: str) -> None:
    assert is_private_destination(host) is True
    with pytest.raises(UrlValidationError):
        validate_url(f"https://{host}/")
    validated = validate_url(f"https://{host}/", allow_private_network=True)
    assert validated.origin.endswith(":443")


def test_localhost_trailing_dot_origin_is_canonical_without_dot() -> None:
    validated = validate_url("https://localhost./", allow_private_network=True)
    assert validated.host == "localhost"
    assert validated.origin == "https://localhost:443"


@pytest.mark.parametrize("host", ["127.0.0.1.", "2130706433."])
def test_numeric_loopback_with_single_trailing_dot_normalized(host: str) -> None:
    assert is_private_destination(host) is True
    assert canonicalize_host(host) == "127.0.0.1"


@pytest.mark.parametrize("host", ["localhost..", "example.com.."])
def test_repeated_trailing_dot_rejected(host: str) -> None:
    with pytest.raises(UrlValidationError):
        canonicalize_host(host)


def test_public_hostname_with_trailing_dot_still_public() -> None:
    validated = validate_url("https://example.com./v1")
    assert validated.host == "example.com"
    assert validated.origin == "https://example.com:443"


# Zone identifiers and malformed host representations.


@pytest.mark.parametrize(
    "url",
    [
        "https://[fe80::1%25eth0]/",
        "https://[fe80::1%eth0]/",
        "https://127.0.0.1%25eth0/",
        "https://gw%2eexample.com/",
        "https://gw.example.com%00/",
        "https://a b.example/",
        "https://gw.example.com%41/",
    ],
)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_zone_identifiers_and_malformed_hosts_rejected(url: str, flags: dict[str, bool]) -> None:
    with pytest.raises(UrlValidationError):
        validate_url(url, **flags)


# IPv4-embedded IPv6 forms: fail closed for reserved and non-global space.

ALWAYS_DENIED_V6 = [
    "[::ffff:0:7f00:1]",  # IPv4-translated loopback
    "[::ffff:0:a9fe:a9fe]",  # IPv4-translated metadata
    "[64:ff9b::7f00:1]",  # NAT64 loopback
    "[64:ff9b::a9fe:a9fe]",  # NAT64 metadata
    "[64:ff9b::808:808]",  # NAT64 to a public IPv4 (denied: reserved space, fail closed)
    "[::7f00:1]",  # IPv4-compatible loopback
    "[::127.0.0.1]",  # IPv4-compatible loopback, dotted
    "[::]",  # unspecified
    "[ff02::1]",  # multicast
]


@pytest.mark.parametrize("url", ALWAYS_DENIED_V6)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_reserved_ipv4_embedded_ipv6_always_denied(url: str, flags: dict[str, bool]) -> None:
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"https://{url}/", **flags)


@pytest.mark.parametrize(
    "url",
    ["[::ffff:127.0.0.1]", "[::1]", "[fe80::1]", "[fc00::1]"],
)
def test_private_class_ipv6_needs_private_flag_not_always_denied(url: str) -> None:
    with pytest.raises(UrlValidationError, match="allow_private_network"):
        validate_url(f"https://{url}/")
    validated = validate_url(f"https://{url}/", allow_private_network=True)
    assert validated.port == 443


@pytest.mark.parametrize("address", ["0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255"])
def test_ipv4_multicast_unspecified_reserved_always_denied(address: str) -> None:
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"https://{address}/", allow_private_network=True)


# Consistency: validate_url and check_destination_policy must agree.

CONSISTENCY_ADDRESSES = [
    "93.184.216.34",
    "10.0.0.5",
    "127.0.0.1",
    "169.254.169.254",
    "224.0.0.1",
    "0.0.0.0",
    "240.0.0.1",
    "255.255.255.255",
    "2606:2800:220:1::1",
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "ff02::1",
    "::ffff:127.0.0.1",
    "::ffff:8.8.8.8",
    "::ffff:0:7f00:1",
    "64:ff9b::7f00:1",
    "64:ff9b::808:808",
    "::7f00:1",
    "2002:7f00:1::",
]


def _url_host(address: str) -> str:
    return f"[{address}]" if ":" in address else address


def _policy_rejects(address: str, *, allow_private_network: bool) -> bool:
    try:
        check_destination_policy([address], allow_private_network=allow_private_network)
    except DestinationPolicyError:
        return True
    return False


def _validate_rejects(address: str, *, allow_private_network: bool) -> bool:
    try:
        validate_url(f"https://{_url_host(address)}/", allow_private_network=allow_private_network)
    except UrlValidationError:
        return True
    return False


@pytest.mark.parametrize("allow_private_network", [False, True])
@pytest.mark.parametrize("address", CONSISTENCY_ADDRESSES)
def test_validate_url_and_destination_policy_agree(
    address: str, allow_private_network: bool
) -> None:
    assert _validate_rejects(
        address, allow_private_network=allow_private_network
    ) == _policy_rejects(address, allow_private_network=allow_private_network)


# Injected resolver: private, loopback and metadata answers are denied for a name.


@pytest.mark.parametrize(
    "answer",
    [
        "127.0.0.1",
        "10.0.0.5",
        "169.254.169.254",
        "::ffff:0:7f00:1",
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",
        "::7f00:1",
    ],
)
def test_injected_resolver_private_loopback_metadata_answers_denied(answer: str) -> None:
    def resolver(host: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", (answer, 443))]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "gw.example.com", allow_private_network=False, port=443, resolver=resolver
        )


def test_injected_resolver_mixed_public_and_metadata_answer_denied_entirely() -> None:
    def resolver(host: str, port: int | None) -> list[tuple]:
        return [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("169.254.169.254", 443)),
        ]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "gw.example.com", allow_private_network=False, port=443, resolver=resolver
        )


# Legitimate public destinations must keep working.


@pytest.mark.parametrize(
    "url",
    [
        "https://93.184.216.34/v1",
        "https://8.8.8.8/",
        "https://[2606:2800:220:1::1]/v1",
        "https://[2001:4860:4860::8888]/",
        "https://[::ffff:8.8.8.8]/",
        "https://api.example.com/v1",
        "https://gateway-1.example.co.uk/openai/v1",
        "https://xn--bcher-kva.example/",
        "https://0xdeadbeef.example.com/",
    ],
)
def test_legitimate_public_destinations_still_accepted(url: str) -> None:
    validated = validate_url(url)
    assert validated.origin.startswith("https://")


def test_public_ipv4_and_ipv6_origins_unchanged() -> None:
    assert validate_url("https://93.184.216.34/").origin == "https://93.184.216.34:443"
    assert (
        validate_url("https://[2606:2800:220:1::1]/").origin == "https://[2606:2800:220:1::1]:443"
    )


def test_public_policy_addresses_still_accepted() -> None:
    assert check_destination_policy(
        ["93.184.216.34", "2606:2800:220:1::1"], allow_private_network=False
    ) == ["93.184.216.34", "2606:2800:220:1::1"]


# Malformed inputs must never expose raw secrets in errors or logs.

SECRET_MALFORMED_INPUTS = [
    f"https://{CANARY}%41/",  # forbidden percent character in host
    f"https://gw.example.com%00{CANARY}/",  # control character in host
    f"https://[fe80::1%25{CANARY}]/",  # zone identifier carrying a secret
    f"https://{CANARY}.1/",  # numeric final label
    f"{CANARY}://gw.example.com/",  # secret used as scheme
    f"https://[{CANARY}]/",  # bracketed non-address
]


@pytest.mark.parametrize("url", SECRET_MALFORMED_INPUTS)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_new_error_paths_never_echo_secret(url: str, flags: dict[str, bool]) -> None:
    with pytest.raises(UrlValidationError) as info:
        validate_url(url, **flags)
    assert CANARY not in str(info.value)


@pytest.mark.parametrize("url", SECRET_MALFORMED_INPUTS)
def test_new_malformed_inputs_redacted_in_logs_and_origins(url: str) -> None:
    assert CANARY not in redact_url(url)
    conn = ConnectionConfig.model_validate(
        {"id": "c", "kind": "openai-compat", "base_url": url, "models": []}
    )
    origins = custom_endpoint_origins([conn])
    assert CANARY not in origins[0]


# --- S0-05 R5 (approved): cloud metadata destinations are always denied --------
# Regardless of allow_private_network, in every listed IPv4 or embedded form,
# and for listed hostnames. Non-metadata private access is unchanged.


METADATA_IPV4 = [
    "169.254.169.254",  # AWS, GCP, Azure, OpenStack instance metadata
    "169.254.170.2",  # AWS ECS task metadata
    "100.100.100.200",  # Alibaba Cloud metadata
    "192.0.0.192",  # Oracle Cloud metadata
    "168.63.129.16",  # Azure WireServer host agent
]
METADATA_IPV6 = ["fd00:ec2::254"]  # AWS IPv6 instance metadata
METADATA_HOSTNAMES = [
    "metadata.google.internal",
    "METADATA.GOOGLE.INTERNAL",
    "metadata.google.internal.",
    "metadata.goog",
    "Metadata.Goog.",
]


def _embedded_forms(v4: str) -> list[str]:
    """Every representation S0-05 R5 names that embeds the IPv4 address."""
    value = int(ipaddress.IPv4Address(v4))
    hi, lo = value >> 16, value & 0xFFFF
    return [
        f"::ffff:{v4}",  # IPv4-mapped, dotted
        f"::ffff:{hi:x}:{lo:x}",  # IPv4-mapped, hex
        f"::ffff:0:{v4}",  # IPv4-translated (SIIT)
        f"::{v4}",  # IPv4-compatible
        f"64:ff9b::{v4}",  # NAT64 well-known prefix
        f"64:ff9b::{hi:x}:{lo:x}",  # NAT64, hex
        f"2002:{hi:x}:{lo:x}::",  # 6to4
    ]


ALL_METADATA_ADDRESSES = (
    METADATA_IPV4 + METADATA_IPV6 + [form for v4 in METADATA_IPV4 for form in _embedded_forms(v4)]
)


@pytest.mark.parametrize("address", METADATA_IPV4 + METADATA_IPV6)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_metadata_address_always_denied_under_every_flag(
    address: str, flags: dict[str, bool]
) -> None:
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"https://{_url_host(address)}/", **flags)
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"http://{_url_host(address)}:8080/", **flags)


EMBEDDED_METADATA_FORMS = [(v4, form) for v4 in METADATA_IPV4 for form in _embedded_forms(v4)]


@pytest.mark.parametrize(("v4", "form"), EMBEDDED_METADATA_FORMS)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_embedded_metadata_forms_denied_by_url_and_policy(
    v4: str, form: str, flags: dict[str, bool]
) -> None:
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"https://[{form}]/", **flags)
    with pytest.raises(DestinationPolicyError, match="metadata"):
        check_destination_policy([form], allow_private_network=flags["allow_private_network"])


@pytest.mark.parametrize("address", ALL_METADATA_ADDRESSES)
def test_metadata_address_refused_by_policy_under_both_flags(address: str) -> None:
    for allow in (False, True):
        with pytest.raises(DestinationPolicyError):
            check_destination_policy([address], allow_private_network=allow)


@pytest.mark.parametrize("host", METADATA_HOSTNAMES)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_metadata_hostnames_denied_under_every_flag(host: str, flags: dict[str, bool]) -> None:
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"https://{host}/v1", **flags)
    with pytest.raises(UrlValidationError, match="always denied"):
        validate_url(f"http://{host}:80/", **flags)


@pytest.mark.parametrize("host", METADATA_HOSTNAMES)
@pytest.mark.parametrize("allow", [False, True])
def test_metadata_hostname_refused_before_any_resolver_call(host: str, allow: bool) -> None:
    calls: list[tuple] = []

    def recording(name: str, port: int | None) -> list[tuple]:
        calls.append((name, port))
        return [(2, 1, 6, "", ("93.184.216.34", 443))]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(host, allow_private_network=allow, port=443, resolver=recording)
    assert calls == []  # zero DNS resolution attempts


@pytest.mark.parametrize("answer", ALL_METADATA_ADDRESSES)
@pytest.mark.parametrize("allow", [False, True])
def test_injected_resolver_metadata_answer_refused_entire_set(answer: str, allow: bool) -> None:
    def resolver(name: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", (answer, 443))]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "gw.example.com", allow_private_network=allow, port=443, resolver=resolver
        )


@pytest.mark.parametrize("allow", [False, True])
def test_injected_resolver_public_plus_metadata_refused_entirely(allow: bool) -> None:
    def resolver(name: str, port: int | None) -> list[tuple]:
        return [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("169.254.169.254", 443)),
        ]

    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "gw.example.com", allow_private_network=allow, port=443, resolver=resolver
        )


@pytest.mark.parametrize("address", ALL_METADATA_ADDRESSES)
def test_url_and_policy_agree_on_metadata_forms(address: str) -> None:
    for allow in (False, True):
        assert _validate_rejects(address, allow_private_network=allow) is True
        assert _policy_rejects(address, allow_private_network=allow) is True


# Legitimate non-metadata private access, when explicitly authorized, still works.


@pytest.mark.parametrize(
    "url",
    [
        "https://10.0.0.5/v1",
        "https://192.168.1.10/",
        "https://[::1]/v1",
        "https://[fc00::1]/",
        "https://localhost/v1",
        "https://localhost./v1",
    ],
)
def test_private_non_metadata_destinations_allowed_with_private_flag(url: str) -> None:
    validated = validate_url(url, allow_private_network=True)
    assert validated.port == 443


def test_loopback_http_still_allowed_with_private_flag_and_not_metadata() -> None:
    validated = validate_url(
        "http://127.0.0.1:1234/v1", allow_insecure_http=True, allow_private_network=True
    )
    assert validated.origin == "http://127.0.0.1:1234"


def test_injected_resolver_private_non_metadata_answer_allowed_with_flag() -> None:
    def resolver(name: str, port: int | None) -> list[tuple]:
        return [(2, 1, 6, "", ("10.0.0.5", 443)), (2, 1, 6, "", ("10.0.0.6", 443))]

    assert resolve_destination(
        "lm-studio.intranet.example", allow_private_network=True, port=443, resolver=resolver
    ) == ["10.0.0.5", "10.0.0.6"]


# No silent expansion: near-miss addresses and names are not denied by this rule.


@pytest.mark.parametrize(
    "address",
    ["169.254.169.250", "169.254.169.253", "100.100.100.201", "192.0.0.193", "fd00:ec2::255"],
)
def test_near_miss_addresses_not_metadata_and_follow_private_flag(address: str) -> None:
    with pytest.raises(UrlValidationError, match="allow_private_network"):
        validate_url(f"https://{_url_host(address)}/")
    assert validate_url(f"https://{_url_host(address)}/", allow_private_network=True).port == 443


def test_public_near_miss_168_63_129_17_still_public() -> None:
    assert validate_url("https://168.63.129.17/").port == 443


@pytest.mark.parametrize(
    "host",
    [
        "metadata",  # bare single-label name: deliberately NOT listed (approved decision)
        "metadata.google.internal.example.com",
        "metadata.goog.example",
        "gcp-metadata.example.com",
    ],
)
def test_near_miss_hostnames_not_denied(host: str) -> None:
    assert validate_url(f"https://{host}/").port == 443


def test_public_addresses_still_accepted_under_metadata_rule() -> None:
    assert validate_url("https://93.184.216.34/").origin == "https://93.184.216.34:443"
    assert validate_url("https://[2606:2800:220:1::1]/").port == 443
    assert check_destination_policy(
        ["93.184.216.34", "2606:2800:220:1::1"], allow_private_network=False
    ) == ["93.184.216.34", "2606:2800:220:1::1"]


# Errors never expose credentials or sensitive URL content.


@pytest.mark.parametrize(
    "url",
    [
        f"https://{CANARY}@metadata.goog/v1",  # userinfo carrying a secret
        f"https://metadata.goog/v1?token={CANARY}",  # secret query on a metadata host
        f"https://[::ffff:169.254.169.254]/?api_key={CANARY}",  # secret query, metadata IP
    ],
)
@pytest.mark.parametrize("flags", FLAG_COMBOS)
def test_metadata_errors_never_expose_secret(url: str, flags: dict[str, bool]) -> None:
    with pytest.raises(UrlValidationError) as info:
        validate_url(url, **flags)
    assert CANARY not in str(info.value)


# --- S1 review: mixed / empty / encoded DNS results, zone ids, redaction ------


def test_mixed_public_and_metadata_resolution_refuses_whole_set() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["93.184.216.34", "169.254.169.254"], allow_private_network=True)


def test_ipv4_mapped_metadata_address_refused() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["::ffff:169.254.169.254"], allow_private_network=True)


def test_ipv6_metadata_address_with_zone_id_refused() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["fd00:ec2::254%eth0"], allow_private_network=True)


def test_empty_dns_result_fails_closed() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy([], allow_private_network=False)


def test_unparseable_resolved_address_refused() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["not-an-ip"], allow_private_network=False)


def test_mixed_public_and_private_refused_without_flag() -> None:
    with pytest.raises(DestinationPolicyError):
        check_destination_policy(["93.184.216.34", "10.0.0.5"], allow_private_network=False)


@pytest.mark.parametrize(
    "numeric",
    ["2852039166", "0xa9fea9fe", "0251.0376.0251.0376"],
)
def test_numeric_forms_of_metadata_canonicalize_and_are_refused(numeric: str) -> None:
    host = canonicalize_host(numeric)
    assert host == "169.254.169.254"
    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            host,
            allow_private_network=True,
            resolver=lambda _h, _p: pytest.fail("resolver must not be called for metadata"),
        )


@pytest.mark.parametrize(
    "name",
    ["METADATA.GOOGLE.INTERNAL", "metadata.google.internal.", "Metadata.Goog."],
)
def test_metadata_hostnames_refused_case_insensitively_and_with_trailing_dot(name: str) -> None:
    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            canonicalize_host(name),
            allow_private_network=False,
            resolver=lambda _h, _p: pytest.fail("resolver must not be called for metadata"),
        )


def test_bare_metadata_hostname_is_not_denied_by_policy() -> None:
    """User decision (metadata policy): bare 'metadata' is not denied."""
    assert canonicalize_host("metadata") == "metadata"


def test_userinfo_never_survives_into_redacted_url() -> None:
    with pytest.raises(UrlValidationError):
        validate_url("https://user:hunter2@example.com/")


# --- S1 independent review: malformed hostnames, IDN, ports, pinning contract -


@pytest.mark.parametrize(
    "host",
    ["-a.com", "a-.com", "a_b.com", "a..b", "a." + "b" * 64 + ".com", "x" * 250 + ".com"],
)
def test_malformed_dns_labels_rejected(host: str) -> None:
    with pytest.raises(UrlValidationError):
        canonicalize_host(host)


def test_valid_ldh_hostname_and_punycode_still_accepted() -> None:
    assert canonicalize_host("api-1.example.com") == "api-1.example.com"
    assert canonicalize_host("münchen.de") == "xn--mnchen-3ya.de"


def test_fullwidth_homograph_of_metadata_hostname_is_denied() -> None:
    host = canonicalize_host("\uff4d\uff45\uff54\uff41\uff44\uff41\uff54\uff41.goog")
    assert host == "metadata.goog"
    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            host,
            allow_private_network=True,
            resolver=lambda _h, _p: pytest.fail("resolver must not be called"),
        )


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://example.com:8443/v1", "https://example.com:8443"),
        ("https://example.com:443/v1", "https://example.com:443"),
        ("HTTPS://Example.COM/v1", "https://example.com:443"),
    ],
)
def test_explicit_ports_are_preserved_and_scheme_host_normalized(url: str, origin: str) -> None:
    assert validate_url(url).origin == origin


def test_ipv6_zone_identifier_in_url_is_rejected() -> None:
    with pytest.raises(UrlValidationError):
        validate_url("https://[fe80::1%25eth0]/")


@pytest.mark.parametrize(
    "url",
    ["https://[::1/", "https://[::1]x/", "https://[::1]]/"],
)
def test_malformed_bracketed_ipv6_rejected_without_echo(url: str) -> None:
    with pytest.raises(UrlValidationError) as info:
        validate_url(url)
    assert "::1" not in str(info.value)


def test_resolution_returns_the_full_validated_set_for_pinning() -> None:
    """Contract for S2 pinning: the caller receives every address that passed
    policy, so it can pin to that set. S1 does not pin; no transport exists."""
    addresses = resolve_destination(
        "api.example.com",
        allow_private_network=False,
        resolver=lambda _h, _p: [
            (2, 1, 6, "", ("93.184.216.34", 0)),
            (10, 1, 6, "", ("2606:2800:220:1::1", 0, 0, 0)),
        ],
    )
    assert addresses == ["93.184.216.34", "2606:2800:220:1::1"]


def test_dns_rebinding_mix_is_refused_as_a_whole() -> None:
    """A set that mixes a public address with a private one is refused entirely,
    never filtered down to the public subset."""
    with pytest.raises(DestinationPolicyError):
        resolve_destination(
            "api.example.com",
            allow_private_network=False,
            resolver=lambda _h, _p: [
                (2, 1, 6, "", ("93.184.216.34", 0)),
                (2, 1, 6, "", ("127.0.0.1", 0)),
            ],
        )
