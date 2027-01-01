"""Safe HTTP transport for provider adapters (Phase 3, S2 — S0-05).

One :class:`SafeHTTPTransport` is bound to one :class:`ConnectionConfig`
(R2): its base URL and credential ref come from that connection only, so a
key can never be sent to another connection's origin.

Enforced per request (S0-05):

- **R1** redirects are never followed (``follow_redirects=False``). A 3xx is
  returned to the caller, which classifies it as ``UnexpectedRedirectError``.
- **R2** the ``Authorization`` header is added at request-build time from the
  connection's own credential ref.
- **R3 / R4** the base URL is re-validated on every request (scheme, userinfo,
  host canonicalisation, and the two-flag ladder).
- **R5** the hostname is resolved and *every* address is classified before
  any dial. Cloud metadata is refused before resolution.
- TLS verification is always on (``verify=True``, never configurable).
- Separate connect, read, write, and pool timeouts.
- The response body is streamed and capped. Reading stops at the cap.

Known limitation (S0-05 §3): R5 narrows DNS rebinding but does not eliminate
it. The check and the dial are still separate steps. IP pinning is required
before custom endpoints are enabled, and it is not part of this module.

Error values never include the key, the request body, or the response body.
Transport exceptions are discarded before a new error is raised, so their
text cannot leak through ``__context__``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

from pc_agent.providers.classifier import (
    TransportAttempt,
    TransportFailure,
    TransportPhase,
    classify_http_status,
    classify_transport_failure,
)
from pc_agent.providers.config import ConnectionConfig
from pc_agent.providers.credentials import CredentialService
from pc_agent.providers.errors import ProviderError
from pc_agent.providers.urls import (
    Resolver,
    ValidatedUrl,
    _default_resolver,
    resolve_destination,
    validate_url,
)

__all__ = [
    "DEFAULT_MAX_RESPONSE_BYTES",
    "SafeHTTPTransport",
    "TransportResponse",
    "TransportTimeouts",
    "check_status",
]

logger = structlog.get_logger(__name__)

#: Response body ceiling (S0-05 §4 streamed size cap). Model replies are small;
#: a hostile or broken endpoint must not be able to exhaust memory.
DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TransportTimeouts:
    """Separate phase timeouts in seconds (S0-05 §4)."""

    connect_s: float = 10.0
    read_s: float = 60.0
    write_s: float = 30.0
    pool_s: float = 10.0


@dataclass(frozen=True, slots=True)
class TransportResponse:
    """A fully read, size-capped response. The body is raw bytes."""

    status_code: int
    body: bytes

    def json_or_none(self) -> Any:
        """Parse the body as JSON, or return ``None`` when it is not JSON."""
        try:
            return json.loads(self.body)
        except (ValueError, UnicodeDecodeError):
            return None


class SafeHTTPTransport:
    """Per-connection HTTP client with the S0-05 rules applied on every call."""

    def __init__(
        self,
        conn: ConnectionConfig,
        *,
        default_base_url: str,
        credentials: CredentialService,
        resolver: Resolver = _default_resolver,
        http_transport: httpx.BaseTransport | None = None,
        timeouts: TransportTimeouts | None = None,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        if max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        if conn.credential_ref is None:
            raise ProviderError("connection has no credential ref", connection_id=conn.id)
        self._conn = conn
        self._default_base_url = default_base_url
        self._credentials = credentials
        self._resolver = resolver
        self._credential_ref = conn.credential_ref
        self._max_bytes = max_response_bytes
        limits = timeouts or TransportTimeouts()
        self._timeout = httpx.Timeout(
            connect=limits.connect_s,
            read=limits.read_s,
            write=limits.write_s,
            pool=limits.pool_s,
        )
        # R1 pinned explicitly; R2 one client per connection; verify is the default
        # and is never disabled (R4). Connection limits follow the per-connection
        # in-flight default (S0-05 §5).
        self._client = httpx.Client(
            follow_redirects=False,
            verify=True,
            timeout=self._timeout,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            transport=http_transport,
        )
        # Validate once at construction so misconfiguration fails before any call.
        self._validated_base()

    @property
    def connection_id(self) -> str:
        return self._conn.id

    @property
    def provider_kind(self) -> str:
        return self._conn.kind

    def close(self) -> None:
        self._client.close()

    # -- request path -------------------------------------------------------

    def _validated_base(self) -> ValidatedUrl:
        """R3/R4: validate the base URL now (config can change between calls)."""
        raw = self._conn.base_url or self._default_base_url
        return validate_url(
            raw,
            allow_insecure_http=self._conn.allow_insecure_http,
            allow_private_network=self._conn.allow_private_network,
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
    ) -> TransportResponse:
        """Send one request under all S0-05 rules and return the capped response."""
        base = self._validated_base()
        # R5: classify every resolved address before any dial. Raises
        # DestinationPolicyError (all-or-nothing) on any violation.
        resolve_destination(
            base.host,
            allow_private_network=self._conn.allow_private_network,
            port=base.port,
            resolver=self._resolver,
        )
        # Pre-flight: resolve the key only now, immediately before use (S0-06 §7).
        secret = self._credentials.preflight(self._credential_ref)
        url = f"{base.origin}{base.path.rstrip('/')}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {secret}", "Accept": "application/json"}

        failure: TransportFailure | None = None
        body = b""
        status = 0
        try:
            with self._client.stream(method, url, headers=headers, json=json_body) as response:
                # A response began, so delivery is proven. Read up to the cap.
                body = self._read_capped(response)
                status = response.status_code
        except httpx.HTTPError as exc:
            # Keep only the phase. Raising after the except block means the httpx
            # exception (which may carry request detail) is not chained.
            failure = self._failure_for(exc)
        if failure is not None:
            logger.warning(
                "provider_transport_failed",
                connection_id=self._conn.id,
                provider_kind=self._conn.kind,
                phase=failure.phase.value,
                non_delivery_proven=failure.non_delivery_proven,
            )
            raise classify_transport_failure(
                failure,
                connection_id=self._conn.id,
                provider_kind=self._conn.kind,
            )
        return TransportResponse(status_code=status, body=body)

    def _read_capped(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > self._max_bytes:
                raise ProviderError(
                    "provider response exceeded the size limit",
                    connection_id=self._conn.id,
                    provider_kind=self._conn.kind,
                    status_code=response.status_code,
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _failure_for(exc: httpx.HTTPError) -> TransportFailure:
        """Map an httpx exception to a phase, using the state machine.

        A fresh attempt is entered only as far as the failure proves, and the
        phase is always the state reached. Only a connect-phase failure proves
        non-delivery. Pool, write, read, and unknown failures are uncertain and
        halt the logical request (S0-08 §6).
        """
        attempt = TransportAttempt()
        if isinstance(exc, httpx.PoolTimeout):
            attempt.enter(TransportPhase.POOL)
        elif isinstance(exc, (httpx.ConnectTimeout, httpx.ConnectError)):
            attempt.enter(TransportPhase.CONNECT)
            return attempt.fail(non_delivery_proven=True)
        elif isinstance(exc, (httpx.WriteTimeout, httpx.WriteError)):
            attempt.enter(TransportPhase.CONNECT)
            attempt.enter(TransportPhase.WRITE)
        elif isinstance(exc, (httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError)):
            attempt.enter(TransportPhase.CONNECT)
            attempt.enter(TransportPhase.WRITE)
            attempt.enter(TransportPhase.SEND)
            attempt.enter(TransportPhase.READ)
        else:
            attempt.enter(TransportPhase.CONNECT)
            attempt.enter(TransportPhase.WRITE)
            attempt.enter(TransportPhase.SEND)
        return attempt.fail()


def check_status(
    response: TransportResponse,
    *,
    error_code: str | None,
    connection_id: str,
    provider_kind: str,
) -> None:
    """Raise the classified error for a non-2xx response; return on 2xx."""
    result = classify_http_status(
        response.status_code,
        error_code=error_code,
        connection_id=connection_id,
        provider_kind=provider_kind,
    )
    if result is not None:
        raise result.error
