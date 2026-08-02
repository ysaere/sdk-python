"""Invariants of the shipped catalog.

These need no outside input and always run. The check that compares this table
against the live service catalog is an internal release gate, not part of the
public test suite — it needs a checkout this package does not and should not
know about.
"""
from __future__ import annotations

from ysaere.offerings import BY_ENDPOINT, CATALOG, MCP_TOOL_TO_ENDPOINT, resolve


def test_every_debiting_endpoint_has_a_way_to_call_it():
    for o in CATALOG:
        if o.debiting:
            assert o.method, f"{o.endpoint} debits but has no bound method"


def test_no_unwired_stub_gets_a_convenience_method():
    """A method that always 501s is a promise the platform has not made."""
    for o in CATALOG:
        if not o.debiting:
            assert o.method is None, o.endpoint


def test_only_vault_search_uses_a_query_body():
    odd = [o.endpoint for o in CATALOG if o.body_field != "target"]
    assert odd == ["vault-search"]


def test_every_alias_and_tool_name_resolves():
    """A name we advertise must map to an endpoint that exists in the table."""
    for tool, endpoint in MCP_TOOL_TO_ENDPOINT.items():
        assert endpoint in BY_ENDPOINT, f"{tool} -> {endpoint}"
        assert resolve(tool) is BY_ENDPOINT[endpoint]


def test_sync_endpoints_carry_no_swarm_type():
    """Sync micro-SKUs are not swarms; a swarm_type here would imply polling."""
    for o in CATALOG:
        if o.sync:
            assert o.swarm_type is None, o.endpoint


def test_credits_are_positive_and_endpoints_unique():
    seen = set()
    for o in CATALOG:
        assert o.credits > 0, o.endpoint
        assert o.endpoint not in seen, f"duplicate {o.endpoint}"
        seen.add(o.endpoint)
