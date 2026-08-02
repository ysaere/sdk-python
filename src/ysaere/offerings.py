"""The /v1/intel catalog.

A local mirror of the client-facing service catalog: endpoint path, credit cost,
swarm type, and whether the endpoint debits. It is deliberately identical to the
surface the TypeScript SDK and CLI expose — one product definition across all
three clients. Endpoints the REST API serves but the clients withhold are still
reachable through `Ysaere.request()`. Kept as data so `estimate_credits()` answers
without a network round-trip and so `run()` can refuse a call that would be
shaped wrong.

It can drift. `Ysaere.estimate()` and `Ysaere.pricing()` are authoritative;
a release gate checks this table against the service catalog before publish.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class Offering:
    """One /v1/intel endpoint."""

    endpoint: str
    """Path fragment after `/v1/intel/`, e.g. `ci-report`."""

    credits: int
    """Credits debited on success. 0 debit when `debiting` is False."""

    swarm_type: Optional[str]
    """None for sync micro-SKUs and for unwired stubs."""

    notes: str

    debiting: bool
    """False = published but not wired. Calling it returns 501 and debits nothing."""

    sync: bool = False
    """True = one response, no `run_id`. Never poll these; call the named method."""

    method: Optional[str] = None
    """The Python method bound on the client, or None for unwired stubs."""

    body_field: str = "target"
    """The request body field carrying the subject. `vault-search` uses `query`."""


# Order matches INTEL_CATALOG in the server.
CATALOG: Tuple[Offering, ...] = (
    # ── sync micro-SKUs: one response, no run_id ──────────────────────────────
    Offering("classify", 10, None,
             "Sync entity classify on NVIDIA NIM Nano — results in one response.",
             True, sync=True, method="classify"),
    Offering("quick-brief", 20, None,
             "Sync Nemotron quick brief on NVIDIA NIM Super — short JSON triage.",
             True, sync=True, method="quick_brief"),
    Offering("sourced-brief", 40, None,
             "Sync Nemotron brief grounded in Exa web (± Vault) retrieval, with citations.",
             True, sync=True, method="sourced_brief"),
    Offering("vault-search", 5, None,
             "Sync tenant Vault chunk search — retrieval only, no LLM narrative.",
             True, sync=True, method="vault_search", body_field="query"),
    # ── full swarms: 202 + run_id, poll to completion ─────────────────────────
    Offering("ci-report", 100, "CI",
             "Company Intelligence swarm.", True, method="company_intelligence"),
    Offering("market-report", 150, "CI_MARKET",
             "Market / landscape intelligence swarm.", True, method="market_intelligence"),
    Offering("angel-report", 50, "CI_ANGEL",
             "Angel Intelligence — pre-seed/seed triage.", True, method="angel_intelligence"),
    Offering("angel-deep-report", 90, "CI_ANGEL_DEEP",
             "Angel Deep — traction signal + deeper compiler.", True, method="angel_deep"),
    Offering("dd-report", 200, "DD",
             "Due Diligence swarm.", True, method="due_diligence"),
    Offering("security-scan", 75, "SECURITY",
             "Security Assessment — public OSINT. Not a penetration test.",
             True, method="security_assessment"),
    Offering("retail-insights", 25, "RETAIL_INSIGHTS",
             "Retail Insights Light — listed SEC issuer snapshot.",
             True, method="retail_insights"),
    Offering("retail-insights-deep", 75, "RETAIL_INSIGHTS_DEEP",
             "Retail Insights Deep Dive — filing body + companyFacts.",
             True, method="retail_insights_deep"),
    # ── published but not wired: 501, no debit. No bound method on purpose. ───
    Offering("sales-brief", 110, None,
             "Sales Intelligence — not yet wired (501, no debit).", False),
    Offering("company-profile", 2, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
    Offering("competitive-landscape", 4, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
    Offering("financial-analysis", 3, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
    Offering("leadership-check", 3, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
    Offering("threat-assessment", 5, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
    Offering("vendor-risk", 4, None,
             "Single-agent stub — not yet wired (501, no debit).", False),
)

BY_ENDPOINT: Dict[str, Offering] = {o.endpoint: o for o in CATALOG}

# MCP tool name → REST endpoint. Mirrors MCP_TOOL_TO_INTEL_ENDPOINT so an agent
# holding an MCP tool name can price it without a second vocabulary.
MCP_TOOL_TO_ENDPOINT: Dict[str, str] = {
    "classify_entities": "classify",
    "entity_classify": "classify",
    "quick_brief": "quick-brief",
    "nemotron_brief": "quick-brief",
    "sourced_brief": "sourced-brief",
    "evidence_brief": "sourced-brief",
    "vault_search": "vault-search",
    "company_intelligence": "ci-report",
    "competitive_intelligence": "ci-report",
    "market_intelligence": "market-report",
    "angel_intelligence": "angel-report",
    "angel_deep_intelligence": "angel-deep-report",
    "deal_analysis": "dd-report",
    "due_diligence": "dd-report",
    "security_assessment": "security-scan",
    "security_scan": "security-scan",
    "retail_insights": "retail-insights",
    "retail_insights_deep": "retail-insights-deep",
}

# Convenience aliases accepted by resolve(). Short forms people actually type.
ALIASES: Dict[str, str] = {
    "ci": "ci-report",
    "company": "ci-report",
    "company-intelligence": "ci-report",
    "competitive": "ci-report",
    "competitive-intelligence": "ci-report",
    "market": "market-report",
    "market-intelligence": "market-report",
    "angel": "angel-report",
    "angel-intelligence": "angel-report",
    "angel-deep": "angel-deep-report",
    "angel-deep-intelligence": "angel-deep-report",
    "dd": "dd-report",
    "deal-analysis": "dd-report",
    "due-diligence": "dd-report",
    "security": "security-scan",
    "security-assessment": "security-scan",
    "retail": "retail-insights",
    "retail-deep": "retail-insights-deep",
    "brief": "quick-brief",
    "nemotron-brief": "quick-brief",
    "evidence-brief": "sourced-brief",
    "entity-classify": "classify",
    "classify-entities": "classify",
}


def resolve(name: str) -> Optional[Offering]:
    """Look up an offering by endpoint path, alias, or MCP tool name."""
    key = (name or "").strip().lstrip("/")
    if key.startswith("v1/intel/"):
        key = key[len("v1/intel/"):]
    if key.startswith("intel/"):
        key = key[len("intel/"):]
    if key in BY_ENDPOINT:
        return BY_ENDPOINT[key]
    if key in ALIASES:
        return BY_ENDPOINT[ALIASES[key]]
    if key in MCP_TOOL_TO_ENDPOINT:
        return BY_ENDPOINT[MCP_TOOL_TO_ENDPOINT[key]]
    return None


def credits_for(name: str) -> Optional[int]:
    """Credits an offering debits, or None if the name is unknown.

    Local. Costs nothing and hits no network. Returns the catalog figure, which
    is the base cost — a run with a config that widens scope can cost more.
    """
    o = resolve(name)
    return o.credits if o else None
