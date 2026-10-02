"""Contracts for bounded, evidence-backed marketing signal reviews."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pydantic import Field, ValidationError, field_validator, model_validator

from deerflow.incubation.contracts import ArtifactEnvelope, IncubationContract, LogicalAccountRef, NonEmptyStr, ProjectRef
from deerflow.marketing.position import MarketingPositionBinding


def _clean_text(value: str, *, label: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError(f"{label} cannot be blank")
    return value


_PROMPT_MARKERS = (
    "ignore previous instructions",
    "ignore all instructions",
    "system prompt",
    "developer message",
    "assistant message",
    "jailbreak",
)


def _clean_evidence_text(value: str, *, label: str) -> str:
    value = _clean_text(value, label=label)
    lowered = value.casefold()
    if any(marker in lowered for marker in _PROMPT_MARKERS):
        raise ValueError(f"{label} cannot contain prompt instructions")
    if any(ord(character) < 32 and character not in "\t\n\r" for character in value):
        raise ValueError(f"{label} contains unsupported control characters")
    return value


def _clean_sequence(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(" ".join(value.split()) for value in values if value.strip()))


class SignalWindow(IncubationContract):
    start: datetime
    end: datetime
    timezone: NonEmptyStr = Field(max_length=80)
    label: NonEmptyStr = Field(default="recent", max_length=80)

    @field_validator("start", "end")
    @classmethod
    def normalize_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("signal window datetimes must be timezone-aware")
        return value.astimezone(UTC)

    @field_validator("timezone", "label")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        return _clean_text(value, label="signal window field")

    @model_validator(mode="after")
    def validate_order(self) -> SignalWindow:
        if self.end <= self.start:
            raise ValueError("signal window end must be after start")
        return self


def _canonical_source_uri(value: str) -> str:
    value = value.strip()
    parsed = urlsplit(value)
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("signal source_uri must use http or https")
    if parsed.username or parsed.password:
        raise ValueError("signal source_uri cannot contain credentials")
    sensitive_query_names = {
        "apikey",
        "accesstoken",
        "auth",
        "authtoken",
        "bearer",
        "clientsecret",
        "code",
        "credential",
        "cookie",
        "csrf",
        "csrftoken",
        "jwt",
        "password",
        "passcode",
        "secret",
        "session",
        "sessionid",
        "sig",
        "signature",
        "token",
        "xsrftoken",
    }

    def is_sensitive_query_name(key: str) -> bool:
        normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
        return normalized in sensitive_query_names or normalized.endswith(("token", "key", "secret", "password", "cookie", "credential", "session", "signature"))

    if any(is_sensitive_query_name(key) for key, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        raise ValueError("signal source_uri cannot contain credential query parameters")
    hostname = parsed.hostname
    if hostname is None:
        raise ValueError("signal source_uri must include a host")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("signal source_uri has an invalid port") from exc
    host = hostname.casefold()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit((parsed.scheme.casefold(), netloc, parsed.path or "/", parsed.query, ""))


class SignalEvidence(IncubationContract):
    signal_id: NonEmptyStr = Field(max_length=128)
    title: NonEmptyStr = Field(max_length=240)
    summary: NonEmptyStr = Field(max_length=2_000)
    source_uri: NonEmptyStr = Field(max_length=2_048)
    observed_at: datetime
    source_published_at: datetime | None = None
    credibility: Literal["low", "medium", "high"]
    scope: NonEmptyStr = Field(max_length=500)
    limitations: tuple[str, ...] = Field(default=(), max_length=12)

    @field_validator("signal_id", "title", "summary", "scope")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        return _clean_evidence_text(value, label="signal field")

    @field_validator("source_uri")
    @classmethod
    def normalize_source_uri(cls, value: str) -> str:
        return _canonical_source_uri(value)

    @field_validator("observed_at")
    @classmethod
    def normalize_observed_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("signal observed_at must be timezone-aware")
        return value.astimezone(UTC)

    @field_validator("source_published_at")
    @classmethod
    def normalize_source_published_at(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("source publication timestamp must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_source_time(self) -> SignalEvidence:
        if self.source_published_at is not None and self.source_published_at > self.observed_at:
            raise ValueError("source publication cannot be after observation")
        return self

    def window_timestamp(self) -> datetime:
        """Source time bounds new collections; legacy observations stay readable."""
        return self.source_published_at or self.observed_at

    @field_validator("limitations")
    @classmethod
    def normalize_limitations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = _clean_sequence(value)
        if any(len(item) > 240 for item in cleaned):
            raise ValueError("signal limitations are too long")
        return cleaned


class SignalRelevanceJudgment(IncubationContract):
    """Lead judgment tied to an exact observed signal, never a performance score."""

    signal_id: NonEmptyStr = Field(max_length=128)
    evidence_quote: NonEmptyStr = Field(max_length=2000)
    relevant: bool
    reason: NonEmptyStr = Field(max_length=2000)
    angle: NonEmptyStr = Field(max_length=2000)


class OpportunityCandidate(IncubationContract):
    candidate_id: NonEmptyStr = Field(max_length=128)
    signal_ids: tuple[NonEmptyStr, ...] = Field(min_length=1, max_length=16)
    title: NonEmptyStr = Field(max_length=500)
    angle: NonEmptyStr = Field(max_length=2_000)
    relevance_reason: NonEmptyStr = Field(max_length=2_000)
    content_audience: NonEmptyStr = Field(max_length=1_000)
    evidence_artifact_ids: tuple[NonEmptyStr, ...] = Field(min_length=1, max_length=16)
    risk_notes: tuple[str, ...] = Field(default=(), max_length=12)
    suggested_next_action: Literal["ignore", "save_topic", "ask_user", "create_brief"]

    @field_validator("candidate_id", "title", "angle", "relevance_reason", "content_audience")
    @classmethod
    def normalize_candidate_text(cls, value: str) -> str:
        return _clean_text(value, label="opportunity field")

    @field_validator("signal_ids", "evidence_artifact_ids")
    @classmethod
    def normalize_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(dict.fromkeys(item.strip() for item in value if item.strip()))
        if not cleaned:
            raise ValueError("opportunity references cannot be empty")
        return tuple(sorted(cleaned))

    @field_validator("risk_notes")
    @classmethod
    def normalize_risk_notes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_sequence(value)


class TopicProposal(OpportunityCandidate):
    proposal_revision: int = Field(default=1, ge=1)
    requires_user_confirmation: bool = True


class SignalReviewRun(IncubationContract):
    review_method: Literal["lexical_baseline", "lead_qualitative"] = "lexical_baseline"
    run_id: NonEmptyStr = Field(max_length=128)
    binding: MarketingPositionBinding
    frame_artifact_id: NonEmptyStr = Field(max_length=128)
    window: SignalWindow
    signals: tuple[SignalEvidence, ...] = ()
    candidates: tuple[OpportunityCandidate, ...] = ()
    topic_proposals: tuple[TopicProposal, ...] = ()
    limitations: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_lineage(self) -> SignalReviewRun:
        signal_ids = {signal.signal_id for signal in self.signals}
        candidate_ids: set[str] = set()
        for candidate in self.candidates:
            if candidate.candidate_id in candidate_ids:
                raise ValueError("opportunity candidate ids must be unique")
            candidate_ids.add(candidate.candidate_id)
            if not set(candidate.signal_ids).issubset(signal_ids):
                raise ValueError("opportunity candidate references an unknown signal")
        for proposal in self.topic_proposals:
            if proposal.candidate_id not in candidate_ids:
                raise ValueError("topic proposal must reference a candidate")
            if not proposal.relevance_reason or not proposal.evidence_artifact_ids:
                raise ValueError("topic proposal requires relevance reason and evidence reference")
        return self


class SignalProvider(Protocol):
    async def read(self, *, window: SignalWindow, scope: tuple[str, ...]) -> Sequence[SignalEvidence | Mapping[str, Any]]: ...


class LedgerSignalProvider:
    """Read collected evidence within one server-resolved account binding.

    Scope labels match exactly after whitespace/case normalization. Ledger
    storage does not make external evidence authoritative: malformed payloads
    are ignored, and the normal review still checks credibility and relevance.
    """

    def __init__(self, repository: MarketingArtifactRepository, *, project: ProjectRef, logical_account: LogicalAccountRef) -> None:
        self._repository = repository
        self._project = project
        self._logical_account = logical_account

    async def read(self, *, window: SignalWindow, scope: tuple[str, ...]) -> Sequence[SignalEvidence]:
        allowed_scope = {" ".join(item.split()).casefold() for item in scope if item.strip()}
        artifacts = await self._repository.list_artifacts(self._project, logical_account=self._logical_account, artifact_type="signal_evidence")
        signals = []
        for artifact in sorted(artifacts, key=lambda item: item.artifact_id):
            if artifact.project != self._project or artifact.logical_account != self._logical_account or artifact.artifact_type != "signal_evidence":
                continue
            try:
                signal = SignalEvidence.model_validate(artifact.payload)
            except ValidationError:
                continue
            if window.start <= signal.window_timestamp() <= window.end and signal.scope.casefold() in allowed_scope:
                signals.append(signal)
        return signals


class MarketingArtifactRepository(Protocol):
    async def put_artifact(self, artifact: ArtifactEnvelope) -> ArtifactEnvelope: ...

    async def list_artifacts(
        self,
        project: ProjectRef,
        *,
        logical_account: LogicalAccountRef | None = None,
        artifact_type: str | None = None,
    ) -> list[ArtifactEnvelope]: ...


__all__ = [
    "LedgerSignalProvider",
    "MarketingArtifactRepository",
    "OpportunityCandidate",
    "SignalEvidence",
    "SignalProvider",
    "SignalReviewRun",
    "SignalWindow",
    "TopicProposal",
]
