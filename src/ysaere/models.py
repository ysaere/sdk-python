"""Lightweight typed results.

Deliberately dict-backed: every model keeps the server payload on `.raw`, so a
new field on the server never breaks a client that has not upgraded, and nothing
the server sent is ever hidden from the caller.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _envelope(d: Any) -> Dict[str, Any]:
    return d if isinstance(d, dict) else {}


def _data(d: Any) -> Dict[str, Any]:
    env = _envelope(d)
    inner = env.get("data")
    return inner if isinstance(inner, dict) else env


@dataclass
class Run:
    """A submitted job. `id` is what you poll."""

    id: str
    status: str
    endpoint: Optional[str] = None
    swarm_type: Optional[str] = None
    poll_url: Optional[str] = None
    estimated_time_seconds: Optional[int] = None
    credits_consumed: Optional[int] = None
    balance_remaining: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Run":
        env = _envelope(d)
        data = _data(d)
        usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
        return cls(
            id=str(data.get("run_id") or data.get("id") or ""),
            status=str(data.get("status") or "queued"),
            endpoint=data.get("endpoint"),
            swarm_type=data.get("swarm_type"),
            poll_url=data.get("poll_url"),
            estimated_time_seconds=data.get("estimated_time_seconds"),
            credits_consumed=usage.get("credits_consumed"),
            balance_remaining=usage.get("balance_remaining"),
            raw=env,
        )


@dataclass
class Section:
    section_id: str
    title: Optional[str]
    narrative: str
    confidence: Optional[float] = None
    data_sources: List[Dict[str, Any]] = field(default_factory=list)
    data: Any = None


@dataclass
class Report:
    """A report at whatever stage it is in. Check `.status` before reading text."""

    run_id: str
    status: str
    target: Optional[str] = None
    swarm_type: Optional[str] = None
    sections: List[Section] = field(default_factory=list)
    quality_score: Optional[float] = None
    created_at: Optional[str] = None
    completed_at: Optional[str] = None
    provenance: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    TERMINAL = ("completed", "failed", "cancelled")

    @property
    def is_complete(self) -> bool:
        return self.status == "completed"

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL

    def section(self, section_id: str) -> Optional[Section]:
        return next((s for s in self.sections if s.section_id == section_id), None)

    @property
    def sources(self) -> List[Dict[str, Any]]:
        """Every source reference across the provenance chain."""
        src = self.provenance.get("sources")
        return src if isinstance(src, list) else []

    @property
    def content_hashes(self) -> Dict[str, Any]:
        """section_key → output hash, from the provenance chain."""
        h = self.provenance.get("content_hashes")
        return h if isinstance(h, dict) else {}

    @property
    def text(self) -> str:
        """The whole report as markdown."""
        return "\n\n".join(
            f"## {s.title or s.section_id}\n\n{s.narrative}" for s in self.sections
        )

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Report":
        env = _envelope(d)
        data = _data(d)
        rep = data.get("report") if isinstance(data.get("report"), dict) else {}
        raw_sections = rep.get("sections") or data.get("sections") or []
        sections = [
            Section(
                section_id=str(s.get("section_id", "")),
                title=s.get("title"),
                narrative=str(s.get("narrative", "")),
                confidence=s.get("confidence"),
                data_sources=s.get("data_sources") or [],
                data=s.get("data"),
            )
            for s in raw_sections
            if isinstance(s, dict)
        ]
        # `provenance` is a SIBLING of `data` in the /v1/reports/:id envelope,
        # not a child of it. Check both so either shape resolves.
        prov = env.get("provenance")
        if not isinstance(prov, dict):
            prov = data.get("provenance") if isinstance(data.get("provenance"), dict) else {}
        return cls(
            run_id=str(data.get("run_id") or data.get("id") or ""),
            status=str(data.get("status") or "unknown"),
            target=data.get("target"),
            swarm_type=data.get("swarm_type"),
            sections=sections,
            quality_score=data.get("quality_score"),
            created_at=data.get("created_at"),
            completed_at=data.get("completed_at"),
            provenance=prov,
            raw=env,
        )


@dataclass
class Balance:
    credits: int
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Balance":
        data = _data(d)
        val = data.get("balance", data.get("credits", 0))
        if isinstance(val, dict):
            val = val.get("balance", 0)
        return cls(credits=int(val or 0), raw=data)


@dataclass
class Receipt:
    """A Trust Receipt resolved from the public verify endpoint.

    `independently_verifiable` is the field that matters to a third party: it
    says whether the receipt can be checked against the published signing keys
    at `/.well-known/trust-keys` without trusting Ysaere's answer.
    """

    verified: bool
    run_id: Optional[str] = None
    generated_at: Optional[str] = None
    overall_score: Optional[float] = None
    failure_reason: Optional[str] = None
    independently_verifiable: Optional[bool] = None
    signing_kid: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Receipt":
        data = _data(d)
        return cls(
            verified=bool(data.get("verified")),
            run_id=data.get("run_id"),
            generated_at=data.get("generated_at"),
            overall_score=data.get("overall_score"),
            failure_reason=data.get("failure_reason"),
            independently_verifiable=data.get("independently_verifiable"),
            signing_kid=data.get("signing_kid") or data.get("kid"),
            raw=data,
        )
