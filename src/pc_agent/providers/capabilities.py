"""Capability records and pre-flight filter (Phase 3, S1 — S0-02).

Capabilities are per ``(connection_id, model_id)`` — never inherited from
the provider kind (S0-02 §1). Two structures with separate lifetimes:

- :class:`CapabilityEvidence` — persistent; the only serialized form
  (declared/discovered inputs plus observed confirmations and TTL-bound
  refutations).
- :class:`SuspectState` — transient; session-scoped, in-memory only,
  never written to config or state files (S0-02 §3).

Effective set: ``(declared + discovered) minus refuted minus suspect``.
The pre-flight hard filter (S0-02 §4.3/§6) runs **before scoring and
before any HTTP**; requirements are never silently downgraded.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

__all__ = [
    "REFUTATION_TTL",
    "Capability",
    "CapabilityEvidence",
    "CapabilityRegistry",
    "ModelKey",
    "SuspectState",
    "parse_capabilities",
    "preflight_filter",
]


class Capability(StrEnum):
    """Model-level capability enum (S0-02 §2).

    Future modalities append new members; config values not in the enum
    are item-scoped quarantined (S0-01 §4 forward-compat rule).
    """

    TEXT = "text"
    VISION = "vision"
    TOOLS = "tools"
    SPEECH_IN = "speech_in"
    SPEECH_OUT = "speech_out"
    IMAGE_GEN = "image_gen"
    VIDEO_GEN = "video_gen"


#: Refutations expire after this TTL and are re-probed before long-term
#: stickiness (S0-02 §5, 7 days proposed).
REFUTATION_TTL: timedelta = timedelta(days=7)

#: Identity of a configurable model: ``(connection_id, model_id)``.
ModelKey = tuple[str, str]


def parse_capabilities(values: Iterable[str]) -> tuple[frozenset[Capability], list[str]]:
    """Split raw config strings into known enum members and unknowns.

    Unknown strings are *not* an error here — they quarantine the item
    at resolution time (S0-02 §2 / S0-01 §4).
    """
    known: set[Capability] = set()
    unknown: list[str] = []
    for value in values:
        try:
            known.add(Capability(value))
        except ValueError:
            unknown.append(value)
    return frozenset(known), unknown


class CapabilityEvidence(BaseModel):
    """Persistent evidence record — the only persisted form (S0-02 §3)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    capability: Capability
    status: Literal["supported", "refuted"]
    source: Literal["declared", "discovered", "observed"]
    at: datetime

    @field_validator("at", mode="before")
    @classmethod
    def _coerce_datetime(cls, value: object) -> object:
        """Accept ISO-8601 strings on JSON round-trips inside strict models."""
        if value is None or isinstance(value, datetime):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value)
        raise TypeError("at must be a datetime or ISO-8601 string")


def evidence_expired(evidence: CapabilityEvidence, *, now: datetime) -> bool:
    """True when a *refuted* record has passed its TTL (S0-02 §5).

    Only refutations are TTL-bound; supported records do not expire.
    """
    if evidence.status != "refuted":
        return False
    at = evidence.at
    if at.tzinfo is None and now.tzinfo is not None:
        at = at.replace(tzinfo=now.tzinfo)
    elif at.tzinfo is not None and now.tzinfo is None:
        now = now.replace(tzinfo=at.tzinfo)
    return at + REFUTATION_TTL <= now


@dataclass
class SuspectState:
    """Transient suspect marker (S0-02 §3/§5) — session-scoped, never persisted."""

    capability: Capability
    since: datetime
    hits: int = 1


class CapabilityRegistry:
    """In-memory capability evidence + suspect state per model key.

    Refutation *transitions* (second qualifying event, re-probe restore)
    are orchestrated by the S5 refutation machine; S1 provides the
    records, the effective-set computation and the hard pre-flight
    filter.
    """

    def __init__(self) -> None:
        self._declared: dict[ModelKey, set[Capability]] = {}
        self._discovered: dict[ModelKey, set[Capability]] = {}
        self._evidence: dict[ModelKey, list[CapabilityEvidence]] = {}
        self._suspects: dict[ModelKey, dict[Capability, SuspectState]] = {}

    def set_declared(self, key: ModelKey, capabilities: Iterable[Capability]) -> None:
        """Replace the declared set for a model (config load / live edit)."""
        self._declared[key] = set(capabilities)

    def add_discovered(self, key: ModelKey, capabilities: Iterable[Capability]) -> None:
        """Union discovered evidence (adapter ``list_models``, S3)."""
        self._discovered.setdefault(key, set()).update(capabilities)

    def add_evidence(self, key: ModelKey, evidence: CapabilityEvidence) -> None:
        """Append a persistent evidence record (declared/discovered/observed)."""
        self._evidence.setdefault(key, []).append(evidence)

    def evidence_for(self, key: ModelKey) -> list[CapabilityEvidence]:
        return list(self._evidence.get(key, ()))

    def mark_suspect(self, key: ModelKey, capability: Capability, *, now: datetime) -> SuspectState:
        """Record (or bump) a session-scoped suspect marker — nothing persisted."""
        bucket = self._suspects.setdefault(key, {})
        existing = bucket.get(capability)
        if existing is not None:
            existing.hits += 1
            return existing
        state = SuspectState(capability=capability, since=now)
        bucket[capability] = state
        return state

    def clear_suspect(self, key: ModelKey, capability: Capability) -> None:
        """Drop a suspect marker (re-probe success or decay)."""
        bucket = self._suspects.get(key)
        if bucket is not None:
            bucket.pop(capability, None)

    def suspects_for(self, key: ModelKey) -> dict[Capability, SuspectState]:
        return dict(self._suspects.get(key, {}))

    def effective(self, key: ModelKey, *, now: datetime) -> set[Capability]:
        """``(declared + discovered) minus refuted minus suspect`` (S0-02 §3)."""
        base = set(self._declared.get(key, set())) | set(self._discovered.get(key, set()))
        refuted = {
            ev.capability
            for ev in self._evidence.get(key, ())
            if ev.status == "refuted" and not evidence_expired(ev, now=now)
        }
        suspect = set(self._suspects.get(key, {}))
        return base - refuted - suspect

    def inverted_index(self, *, now: datetime) -> dict[Capability, set[ModelKey]]:
        """``capability → {(connection_id, model_id), …}`` over effective sets.

        Recomputed on demand (cheap at config scale); callers cache per
        config generation (S0-02 §4.1).
        """
        index: dict[Capability, set[ModelKey]] = {}
        keys = set(self._declared) | set(self._discovered) | set(self._evidence)
        for key in keys:
            for capability in self.effective(key, now=now):
                index.setdefault(capability, set()).add(key)
        return index


def preflight_filter(
    candidates: Iterable[ModelKey],
    required: Iterable[Capability],
    registry: CapabilityRegistry,
    *,
    now: datetime,
) -> list[ModelKey]:
    """Hard pre-flight capability filter (S0-02 §4.3/§6).

    Keeps only candidates where ``required ⊆ effective``. Runs before
    scoring and before any HTTP. Requirements are never downgraded — an
    empty result means the caller must raise ``NoCandidateError``
    (S0-02 §6), never silently proceed.
    """
    required_set = set(required)
    return [key for key in candidates if required_set <= registry.effective(key, now=now)]
