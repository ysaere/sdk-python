"""Behavioural tests against a mock that mirrors the real response envelopes."""
from __future__ import annotations

import asyncio
import sys
import os

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import mock_server as ms  # noqa: E402

from ysaere import (  # noqa: E402
    AsyncYsaere,
    InsufficientCreditsError,
    NotImplementedYetError,
    PaymentRequiredError,
    UsageError,
    X402PaymentRequiredError,
    Ysaere,
    credits_for,
)


@pytest.fixture
def server():
    ms.reset()
    with ms.MockServer() as s:
        yield s


@pytest.fixture
def y(server):
    with Ysaere(api_key="test-key", base_url=server.base_url, max_retries=3) as c:
        yield c


# ── submit + poll ────────────────────────────────────────────────────────────
def test_submit_returns_run_with_usage(y):
    run = y.due_diligence("Acme Corp")
    assert run.id == ms.RUN_ID
    assert run.status == "queued"
    assert run.endpoint == "dd-report"
    assert run.credits_consumed == 200
    assert run.balance_remaining == 800


def test_submit_sends_idempotency_key_automatically(y):
    y.due_diligence("Acme Corp")
    _, _, headers, _ = ms.posts("/dd-report")[0]
    assert headers.get("Idempotency-Key")


def test_submit_sends_client_attribution_header(y):
    """Must start with `sdk/` — the platform buckets attribution by that prefix,
    so anything else makes Python traffic invisible as SDK traffic."""
    y.due_diligence("Acme Corp")
    _, _, headers, _ = ms.posts("/dd-report")[0]
    tag = headers.get("x-ysaere-client", "")
    assert tag.startswith("sdk/")
    assert tag.endswith("-python")
    assert headers.get("User-Agent", "").startswith("ysaere-python/")


def test_wait_polls_until_terminal(y):
    ms.reset(polls_until_done=3)
    report = y.wait(y.due_diligence("Acme"), poll_interval=0.01)
    assert report.is_complete
    assert ms.STATE["poll_count"] == 3


def test_report_parses_sections_and_markdown(y):
    report = y.wait(y.due_diligence("Acme"), poll_interval=0.01)
    assert len(report.sections) == 2
    assert report.section("financials").narrative.startswith("Revenue grew")
    assert "## Executive Summary" in report.text
    assert report.quality_score == 0.88
    assert report.target == "Acme Corp"
    assert report.completed_at is not None


def test_provenance_is_read_from_the_envelope_sibling(y):
    """The real API puts `provenance` next to `data`, not inside it."""
    report = y.wait(y.due_diligence("Acme"), poll_interval=0.01)
    assert report.provenance.get("verified") is True
    assert report.sources == [{"kind": "web", "url": "https://sec.gov/x"}]
    assert report.content_hashes["executive_summary"].startswith("v2:sha512:")


# ── sync micro-SKUs ──────────────────────────────────────────────────────────
def test_sync_skus_return_payload_not_a_run(y):
    assert y.classify("Acme")["results"][0]["type"] == "company"
    assert y.quick_brief("Acme")["brief"]["summary"] == "short"
    assert y.sourced_brief("Acme")["brief"]["coverage"] == "adequate"
    assert y.vault_search("cap table")["hits"][0]["chunk_index"] == 3


def test_vault_search_sends_query_not_target(y):
    y.vault_search("cap table")
    _, _, _, body = ms.posts("/vault-search")[0]
    assert body == {"query": "cap table"}
    assert "target" not in body


def test_classify_accepts_a_batch(y):
    y.classify(candidates=[{"name": "Acme"}, {"name": "Globex"}])
    _, _, _, body = ms.posts("/classify")[0]
    assert [c["name"] for c in body["candidates"]] == ["Acme", "Globex"]


def test_sourced_brief_rejects_an_unknown_source(y):
    with pytest.raises(UsageError):
        y.sourced_brief("Acme", sources=["twitter"])


def test_sync_skus_do_not_send_an_idempotency_key(y):
    """The server only replays 202s; a key here would imply dedup it won't do."""
    y.quick_brief("Acme")
    _, _, headers, _ = ms.posts("/quick-brief")[0]
    assert "Idempotency-Key" not in headers


def test_run_refuses_a_sync_endpoint_with_a_useful_message(y):
    with pytest.raises(UsageError) as e:
        y.run("vault-search", "anything")
    assert "vault_search" in str(e.value)


def test_run_refuses_an_unknown_endpoint(y):
    with pytest.raises(UsageError):
        y.run("not-a-real-endpoint", "Acme")


# ── aliases ──────────────────────────────────────────────────────────────────
def test_run_accepts_aliases_and_mcp_tool_names(y):
    y.run("dd", "Acme")
    y.run("due_diligence", "Acme")           # MCP tool name
    y.run("/v1/intel/dd-report", "Acme")     # full path
    assert len(ms.posts("/dd-report")) == 3


# ── errors ───────────────────────────────────────────────────────────────────
def test_402_credits_carries_everything_needed_to_recover(server):
    ms.reset(mode={"/v1/intel/dd-report": "402_credits"})
    with Ysaere(api_key="k", base_url=server.base_url) as c:
        with pytest.raises(InsufficientCreditsError) as e:
            c.due_diligence("Acme")
    err = e.value
    assert (err.required, err.balance) == (200, 12)
    assert err.topup_url == "https://app.ysaere.com/billing"
    assert isinstance(err, PaymentRequiredError)


def test_402_x402_surfaces_the_challenge_unsigned(server):
    ms.reset(mode={"/v1/intel/dd-report": "402_x402"})
    with Ysaere(api_key="k", base_url=server.base_url) as c:
        with pytest.raises(X402PaymentRequiredError) as e:
            c.due_diligence("Acme")
    err = e.value
    assert err.pay_to == "0xabc"
    assert err.max_amount_required == "20000000"
    assert err.credits_alternative["required"] == 200
    assert isinstance(err, PaymentRequiredError)


def test_501_is_not_retried(server):
    ms.reset(mode={"/v1/intel/dd-report": "501"})
    with Ysaere(api_key="k", base_url=server.base_url, max_retries=3) as c:
        with pytest.raises(NotImplementedYetError):
            c.due_diligence("Acme")
    assert len(ms.posts("/dd-report")) == 1


def test_503_is_retried_for_a_replayable_submit(server):
    ms.reset(mode={"/v1/intel/dd-report": "503_then_ok"}, fail_times=2)
    with Ysaere(api_key="k", base_url=server.base_url, max_retries=3) as c:
        run = c.due_diligence("Acme")
    assert run.id == ms.RUN_ID
    assert len(ms.posts("/dd-report")) == 3


def test_503_is_not_retried_for_a_sync_sku(server):
    """A 503 may follow completed work; replaying a non-dedupable call double-charges."""
    ms.reset(mode={"/v1/intel/quick-brief": "503_then_ok"}, fail_times=2)
    with Ysaere(api_key="k", base_url=server.base_url, max_retries=3) as c:
        with pytest.raises(Exception):
            c.quick_brief("Acme")
    assert len(ms.posts("/quick-brief")) == 1


def test_missing_key_fails_before_any_request(server):
    c = Ysaere(base_url=server.base_url)
    c.api_key = None
    with pytest.raises(UsageError):
        c.balance()
    assert ms.STATE["requests"] == []


# ── public, no-key surfaces ──────────────────────────────────────────────────
def test_verify_and_pricing_need_no_key(server):
    c = Ysaere(base_url=server.base_url)
    c.api_key = None
    receipt = c.verify("sig_abc")
    assert receipt.verified is True
    assert receipt.independently_verifiable is True
    assert c.pricing()["data"]["credit_usd"] == 0.10


# ── account, trust, webhooks ─────────────────────────────────────────────────
def test_balance_trust_and_webhooks(y):
    assert y.balance().credits == 1250
    assert y.provenance(ms.RUN_ID)["data"]["provenance_chain"]
    assert y.trust_receipt(ms.RUN_ID)["data"]["signature"] == "sig_abc"
    assert y.create_webhook("https://example.com/hook")["data"]["id"] == "wh_1"


# ── local catalog ────────────────────────────────────────────────────────────
def test_credits_are_answerable_without_a_request():
    assert credits_for("dd-report") == 200
    assert credits_for("dd") == 200
    assert credits_for("due_diligence") == 200
    assert credits_for("vault-search") == 5
    assert credits_for("nope") is None


def test_estimate_credits_makes_no_network_call(y):
    assert y.estimate_credits("ci-report") == 100
    assert ms.STATE["requests"] == []


# ── async parity ─────────────────────────────────────────────────────────────
def test_async_client_matches(server):
    async def main():
        async with AsyncYsaere(api_key="k", base_url=server.base_url) as c:
            run = await c.due_diligence("Acme")
            report = await c.wait(run, poll_interval=0.01)
            brief = await c.quick_brief("Acme")
            bal = await c.balance()
            return run, report, brief, bal

    ms.reset(polls_until_done=2)
    run, report, brief, bal = asyncio.run(main())
    assert run.id == ms.RUN_ID
    assert report.is_complete
    assert report.provenance["verified"] is True
    assert brief["brief"]["summary"] == "short"
    assert bal.credits == 1250


def test_async_exposes_the_same_intel_methods():
    from ysaere.client import INTEL_ENDPOINTS
    for name in INTEL_ENDPOINTS:
        assert hasattr(AsyncYsaere, name), name
        assert hasattr(Ysaere, name), name
