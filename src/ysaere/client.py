"""Ysaere Python SDK — sync and async clients for the /v1 API."""
from __future__ import annotations

import os
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Union

import httpx

from . import offerings
from ._version import __version__
from .errors import (
    ServerError,
    TimeoutError_,
    UsageError,
    from_response,
)
from .models import Balance, Receipt, Report, Run

DEFAULT_BASE_URL = os.environ.get("YSAERE_BASE_URL", "https://api.ysaere.com/v1")
_UA = f"ysaere-python/{__version__}"

#: Value of the `x-ysaere-client` attribution header.
#:
#: The platform rolls this up by prefix — `sdk/`, `cli/`, `mcp/` — so anything
#: not starting `sdk/` lands in an "other" bucket and Python traffic becomes
#: invisible as SDK traffic. Hence `sdk/<version>-python`: the family resolves
#: correctly and the per-version row still distinguishes this client from
#: `@ysaere/sdk`. Never used for auth or billing.
_CLIENT_TAG = f"sdk/{__version__}-python"

#: Status codes worth retrying. 501 is deliberately absent — a published-but-
#: unwired endpoint will answer identically forever.
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

#: For a request that cannot be replayed safely, only a pre-work rejection is
#: retried. A 502/504 may mean the server did the work and the gateway dropped
#: the response; replaying that would debit twice.
_RETRY_STATUS_UNSAFE = frozenset({429})

#: Measured, not advertised: Company Intelligence runs ~1,185s and Market
#: Intelligence ~2,119s. The server's `estimated_time_seconds` is far lower, so
#: this default is set from observation.
DEFAULT_WAIT_TIMEOUT = 1800.0

#: Endpoints that answer in one response with no run_id. Never poll these.
SYNC_ENDPOINTS = frozenset(o.endpoint for o in offerings.CATALOG if o.sync)

#: method name → endpoint path, for the generated one-line submit helpers.
INTEL_ENDPOINTS: Dict[str, str] = {
    o.method: o.endpoint
    for o in offerings.CATALOG
    if o.method and not o.sync
}


class _Base:
    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        max_retries: int = 3,
    ) -> None:
        # No key is legal: `verify()` and `pricing()` are public. Authenticated
        # calls raise UsageError with an actionable message instead of a 401.
        self.api_key = api_key or os.environ.get("YSAERE_API_KEY") or None
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries

    def _headers(self, idempotency_key: Optional[str] = None,
                 extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        if not self.api_key:
            raise UsageError(
                "No API key. Pass api_key= or set YSAERE_API_KEY. "
                "Create one at https://app.ysaere.com/developer/keys"
            )
        h = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": _UA,
            # Lets the platform attribute traffic to the SDK rather than 'raw'.
            "x-ysaere-client": _CLIENT_TAG,
        }
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        if extra:
            h.update(extra)
        return h

    def _public_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h = {"User-Agent": _UA, "Accept": "application/json",
             "x-ysaere-client": _CLIENT_TAG}
        if extra:
            h.update(extra)
        return h

    @staticmethod
    def _backoff(attempt: int, resp: Optional[httpx.Response]) -> float:
        if resp is not None:
            ra = resp.headers.get("retry-after")
            if ra:
                try:
                    return min(float(ra), 60.0)
                except ValueError:
                    pass
        return min(2 ** attempt, 30.0)

    @staticmethod
    def _parse(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except Exception:
            return {"error": {"message": resp.text[:500] or f"HTTP {resp.status_code}"}}

    # ── shared request shaping ───────────────────────────────────────────────
    @staticmethod
    def _resolve_endpoint(endpoint: str, *, allow_sync: bool) -> offerings.Offering:
        off = offerings.resolve(endpoint)
        if off is None:
            known = ", ".join(sorted(o.endpoint for o in offerings.CATALOG if o.debiting))
            raise UsageError(f"Unknown endpoint {endpoint!r}. Known debiting endpoints: {known}")
        if off.sync and not allow_sync:
            raise UsageError(
                f"{off.endpoint!r} is a sync micro-SKU: it returns its payload in one "
                f"response and issues no run_id, so it cannot be polled. "
                f"Call client.{off.method}(...) instead."
            )
        return off

    @staticmethod
    def _intel_body(target: str, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(target, str) or not target.strip():
            raise UsageError("target must be a non-empty string")
        body: Dict[str, Any] = {"target": target.strip()}
        if config:
            body["config"] = config
        return body

    # ── local catalog helpers — no network ───────────────────────────────────
    @staticmethod
    def estimate_credits(endpoint_or_tool: str) -> Optional[int]:
        """Base credit cost for an endpoint, alias, or MCP tool name.

        Local lookup against the shipped catalog — no request, no latency, no
        charge. Returns None for an unknown name.
        """
        return offerings.credits_for(endpoint_or_tool)

    @staticmethod
    def catalog(debiting_only: bool = True) -> List[offerings.Offering]:
        """The intel catalog this SDK was built against."""
        return [o for o in offerings.CATALOG if o.debiting or not debiting_only]


class Ysaere(_Base):
    """Synchronous client.

        from ysaere import Ysaere

        y = Ysaere()                                   # reads YSAERE_API_KEY
        run = y.company_intelligence("Acme Corp")      # 202 + run_id
        report = y.wait(run)                           # polls to completion
        print(report.text)

    Sync micro-SKUs answer in one call and return a plain dict:

        y.quick_brief("Acme Corp")["brief"]
    """

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._http = httpx.Client(timeout=self.timeout)

    def __enter__(self) -> "Ysaere":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # ── transport ────────────────────────────────────────────────────────────
    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        idempotency_key: Optional[str] = None,
        auth: bool = True,
        extra_headers: Optional[Dict[str, str]] = None,
        replayable: bool = True,
    ) -> Any:
        """Call any /v1 path directly. The escape hatch — nothing is unreachable.

        `replayable=False` narrows retries to pre-work rejections only, for a
        request that would double-charge if the server had already done the work.
        """
        url = f"{self.base_url}{path}"
        headers = (
            self._headers(idempotency_key, extra_headers) if auth
            else self._public_headers(extra_headers)
        )
        retry_status = _RETRY_STATUS if replayable else _RETRY_STATUS_UNSAFE
        last: Optional[httpx.Response] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._http.request(method, url, json=json, headers=headers)
            except httpx.TimeoutException:
                # A timed-out non-replayable POST may already have been charged.
                # Surface it rather than silently paying twice.
                if not replayable or attempt >= self.max_retries:
                    raise
                time.sleep(self._backoff(attempt, None))
                continue
            if resp.status_code in retry_status and attempt < self.max_retries:
                last = resp
                time.sleep(self._backoff(attempt, resp))
                continue
            if resp.status_code >= 400:
                raise from_response(resp.status_code, self._parse(resp))
            return self._parse(resp)
        if last is not None:
            raise from_response(last.status_code, self._parse(last))
        raise ServerError("exhausted retries")

    _request = request  # internal alias, kept for readability at call sites

    # ── intelligence: async swarms ───────────────────────────────────────────
    def run(self, endpoint: str, target: str, *, config: Optional[Dict[str, Any]] = None,
            idempotency_key: Optional[str] = None) -> Run:
        """Submit a swarm run by endpoint path, alias, or MCP tool name.

        Returns as soon as the job is queued — pass the Run to `wait()`.
        An Idempotency-Key is generated automatically, so a retried submit
        replays the original 202 instead of debiting twice.
        """
        off = self._resolve_endpoint(endpoint, allow_sync=False)
        return Run.from_dict(self.request(
            "POST", f"/intel/{off.endpoint}",
            json=self._intel_body(target, config),
            idempotency_key=idempotency_key or str(uuid.uuid4()),
        ))

    def run_and_wait(self, endpoint: str, target: str, *,
                     timeout: float = DEFAULT_WAIT_TIMEOUT, **kw: Any) -> Report:
        return self.wait(self.run(endpoint, target, **kw), timeout=timeout)

    # ── intelligence: sync micro-SKUs ────────────────────────────────────────
    def _sync_call(self, endpoint: str, body: Dict[str, Any]) -> Dict[str, Any]:
        # No Idempotency-Key: the server only replays 202s from swarm submits.
        # No replay on timeout: these debit on success and cannot be deduped.
        out = self.request("POST", f"/intel/{endpoint}", json=body, replayable=False)
        data = out.get("data") if isinstance(out, dict) else None
        return data if isinstance(data, dict) else (out if isinstance(out, dict) else {})

    def classify(self, target: Optional[str] = None, *,
                 candidates: Optional[Iterable[Dict[str, str]]] = None,
                 context: Optional[str] = None) -> Dict[str, Any]:
        """Entity classification, one response. 10 credits.

        Pass a single `target` (with optional `context`), or a batch of
        `candidates` as `[{"name": ..., "context": ...}, ...]`.
        """
        body: Dict[str, Any]
        if candidates is not None:
            rows = [dict(c) for c in candidates]
            if not rows:
                raise UsageError("candidates must be a non-empty list of {'name': ...}")
            body = {"candidates": rows}
        else:
            if not target:
                raise UsageError("pass target= or candidates=")
            body = {"target": target}
            if context:
                body["context"] = context
        return self._sync_call("classify", body)

    def quick_brief(self, target: str, *, focus: Optional[str] = None,
                    context: Optional[str] = None) -> Dict[str, Any]:
        """Short triage brief, one response. 20 credits. Ungrounded — no citations."""
        body: Dict[str, Any] = {"target": target}
        if focus:
            body["focus"] = focus
        if context:
            body["context"] = context
        return self._sync_call("quick-brief", body)

    def sourced_brief(self, target: str, *, focus: Optional[str] = None,
                      context: Optional[str] = None,
                      sources: Optional[List[str]] = None,
                      file_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """Retrieval-grounded brief with citations, one response. 40 credits.

        `sources` is any of `["web", "vault"]`; defaults to `["web"]`. When the
        retrieval turns up too little, the response reports `coverage: "thin"`
        rather than inventing support.
        """
        body: Dict[str, Any] = {"target": target}
        if focus:
            body["focus"] = focus
        if context:
            body["context"] = context
        if sources is not None:
            bad = [s for s in sources if s not in ("web", "vault")]
            if bad or not sources:
                raise UsageError('sources must be a non-empty list of "web" and/or "vault"')
            body["sources"] = list(sources)
        if file_ids is not None:
            body["file_ids"] = list(file_ids)
        return self._sync_call("sourced-brief", body)

    def vault_search(self, query: str, *, limit: Optional[int] = None,
                     min_similarity: Optional[float] = None,
                     file_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """Search your own uploaded documents. 5 credits. Retrieval only, no model.

        Note the body field is `query`, not `target` — this endpoint searches a
        corpus rather than analysing a subject.
        """
        if not isinstance(query, str) or not query.strip():
            raise UsageError("query must be a non-empty string")
        body: Dict[str, Any] = {"query": query.strip()}
        if limit is not None:
            body["limit"] = int(limit)
        if min_similarity is not None:
            body["min_similarity"] = float(min_similarity)
        if file_ids is not None:
            body["file_ids"] = list(file_ids)
        return self._sync_call("vault-search", body)

    # ── pricing ──────────────────────────────────────────────────────────────
    def estimate(self, endpoint: Optional[str] = None, *,
                 tool: Optional[str] = None) -> Dict[str, Any]:
        """Server-side cost estimate. Free — debits nothing.

        Pass `endpoint` (REST path suffix) or `tool` (MCP tool name). Pass
        neither to list the whole debiting catalog.
        """
        body: Dict[str, Any] = {}
        if endpoint:
            off = offerings.resolve(endpoint)
            body["endpoint"] = off.endpoint if off else endpoint
        if tool:
            body["tool"] = tool
        return self.request("POST", "/intel/estimate", json=body)

    def pricing(self, sku: Optional[str] = None) -> Dict[str, Any]:
        """Public price list. Needs no key."""
        return self.request("GET", f"/pricing/{sku}" if sku else "/pricing", auth=False)

    # ── polling ──────────────────────────────────────────────────────────────
    def get_report(self, run_id: str) -> Report:
        return Report.from_dict(self.request("GET", f"/reports/{run_id}"))

    def wait(self, run: Union[Run, str], *, timeout: float = DEFAULT_WAIT_TIMEOUT,
             poll_interval: float = 5.0) -> Report:
        """Block until a run reaches a terminal state.

        The 1800s default is measured, not guessed: Company Intelligence runs
        ~1,185s and Market Intelligence ~2,119s, both far above the server's
        advertised `estimated_time_seconds`. Raises `TimeoutError_` (carrying
        `run_id`) if the budget expires — the run keeps going and can still be
        fetched later, and nothing is lost.
        """
        run_id = run.id if isinstance(run, Run) else str(run)
        if not run_id:
            raise UsageError("no run_id to poll — sync micro-SKUs return their payload directly")
        deadline = time.monotonic() + timeout
        interval = poll_interval
        while True:
            report = self.get_report(run_id)
            if report.is_terminal:
                return report
            if time.monotonic() >= deadline:
                raise TimeoutError_(
                    f"run {run_id} still {report.status} after {timeout:.0f}s",
                    run_id=run_id,
                )
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
            interval = min(interval * 1.5, 30.0)  # gentle backoff

    # ── account ──────────────────────────────────────────────────────────────
    def balance(self) -> Balance:
        return Balance.from_dict(self.request("GET", "/account/balance"))

    def usage(self) -> Dict[str, Any]:
        return self.request("GET", "/account/usage")

    # ── trust ────────────────────────────────────────────────────────────────
    def verify(self, signature: str) -> Receipt:
        """Resolve a Trust Receipt from its signature. Public — needs no key."""
        return Receipt.from_dict(
            self.request("GET", f"/verify/{signature}", auth=False)
        )

    def trust_receipt(self, run_id: str) -> Dict[str, Any]:
        """The signed receipt for one of your own runs."""
        return self.request("GET", f"/reports/{run_id}/trust-receipt")

    def provenance(self, run_id: str) -> Dict[str, Any]:
        """The full provenance chain: per-agent inputs, outputs, hashes, sources."""
        return self.request("GET", f"/reports/{run_id}/provenance")

    # ── webhooks ─────────────────────────────────────────────────────────────
    def create_webhook(self, url: str, events: Optional[List[str]] = None) -> Dict[str, Any]:
        return self.request("POST", "/webhooks",
                            json={"url": url, "events": events or ["report.completed"]})

    def list_webhooks(self) -> Dict[str, Any]:
        return self.request("GET", "/webhooks")

    def delete_webhook(self, webhook_id: str) -> Dict[str, Any]:
        return self.request("DELETE", f"/webhooks/{webhook_id}")

    def webhook_deliveries(self, webhook_id: str) -> Dict[str, Any]:
        return self.request("GET", f"/webhooks/{webhook_id}/deliveries")


def _bind(name: str, endpoint: str, off: offerings.Offering):
    def method(self: Ysaere, target: str, **kw: Any) -> Run:
        return self.run(endpoint, target, **kw)
    method.__name__ = name
    method.__qualname__ = f"Ysaere.{name}"
    method.__doc__ = (
        f"{off.notes}\n\n"
        f"POST /v1/intel/{endpoint} — {off.credits} credits. Returns a Run; "
        f"pass it to .wait()."
    )
    return method


for _o in offerings.CATALOG:
    if _o.method and not _o.sync:
        setattr(Ysaere, _o.method, _bind(_o.method, _o.endpoint, _o))


class AsyncYsaere(_Base):
    """Asynchronous client — same surface as `Ysaere`, awaitable.

        async with AsyncYsaere() as y:
            run = await y.company_intelligence("Acme Corp")
            report = await y.wait(run)
    """

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._http = httpx.AsyncClient(timeout=self.timeout)

    async def __aenter__(self) -> "AsyncYsaere":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        idempotency_key: Optional[str] = None,
        auth: bool = True,
        extra_headers: Optional[Dict[str, str]] = None,
        replayable: bool = True,
    ) -> Any:
        import asyncio

        url = f"{self.base_url}{path}"
        headers = (
            self._headers(idempotency_key, extra_headers) if auth
            else self._public_headers(extra_headers)
        )
        retry_status = _RETRY_STATUS if replayable else _RETRY_STATUS_UNSAFE
        last: Optional[httpx.Response] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = await self._http.request(method, url, json=json, headers=headers)
            except httpx.TimeoutException:
                if not replayable or attempt >= self.max_retries:
                    raise
                await asyncio.sleep(self._backoff(attempt, None))
                continue
            if resp.status_code in retry_status and attempt < self.max_retries:
                last = resp
                await asyncio.sleep(self._backoff(attempt, resp))
                continue
            if resp.status_code >= 400:
                raise from_response(resp.status_code, self._parse(resp))
            return self._parse(resp)
        if last is not None:
            raise from_response(last.status_code, self._parse(last))
        raise ServerError("exhausted retries")

    _request = request

    async def run(self, endpoint: str, target: str, *,
                  config: Optional[Dict[str, Any]] = None,
                  idempotency_key: Optional[str] = None) -> Run:
        off = self._resolve_endpoint(endpoint, allow_sync=False)
        return Run.from_dict(await self.request(
            "POST", f"/intel/{off.endpoint}",
            json=self._intel_body(target, config),
            idempotency_key=idempotency_key or str(uuid.uuid4()),
        ))

    async def run_and_wait(self, endpoint: str, target: str, *,
                           timeout: float = DEFAULT_WAIT_TIMEOUT, **kw: Any) -> Report:
        return await self.wait(await self.run(endpoint, target, **kw), timeout=timeout)

    async def _sync_call(self, endpoint: str, body: Dict[str, Any]) -> Dict[str, Any]:
        out = await self.request("POST", f"/intel/{endpoint}", json=body, replayable=False)
        data = out.get("data") if isinstance(out, dict) else None
        return data if isinstance(data, dict) else (out if isinstance(out, dict) else {})

    async def classify(self, target: Optional[str] = None, *,
                       candidates: Optional[Iterable[Dict[str, str]]] = None,
                       context: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any]
        if candidates is not None:
            rows = [dict(c) for c in candidates]
            if not rows:
                raise UsageError("candidates must be a non-empty list of {'name': ...}")
            body = {"candidates": rows}
        else:
            if not target:
                raise UsageError("pass target= or candidates=")
            body = {"target": target}
            if context:
                body["context"] = context
        return await self._sync_call("classify", body)

    async def quick_brief(self, target: str, *, focus: Optional[str] = None,
                          context: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"target": target}
        if focus:
            body["focus"] = focus
        if context:
            body["context"] = context
        return await self._sync_call("quick-brief", body)

    async def sourced_brief(self, target: str, *, focus: Optional[str] = None,
                            context: Optional[str] = None,
                            sources: Optional[List[str]] = None,
                            file_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"target": target}
        if focus:
            body["focus"] = focus
        if context:
            body["context"] = context
        if sources is not None:
            bad = [s for s in sources if s not in ("web", "vault")]
            if bad or not sources:
                raise UsageError('sources must be a non-empty list of "web" and/or "vault"')
            body["sources"] = list(sources)
        if file_ids is not None:
            body["file_ids"] = list(file_ids)
        return await self._sync_call("sourced-brief", body)

    async def vault_search(self, query: str, *, limit: Optional[int] = None,
                           min_similarity: Optional[float] = None,
                           file_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise UsageError("query must be a non-empty string")
        body: Dict[str, Any] = {"query": query.strip()}
        if limit is not None:
            body["limit"] = int(limit)
        if min_similarity is not None:
            body["min_similarity"] = float(min_similarity)
        if file_ids is not None:
            body["file_ids"] = list(file_ids)
        return await self._sync_call("vault-search", body)

    async def estimate(self, endpoint: Optional[str] = None, *,
                       tool: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if endpoint:
            off = offerings.resolve(endpoint)
            body["endpoint"] = off.endpoint if off else endpoint
        if tool:
            body["tool"] = tool
        return await self.request("POST", "/intel/estimate", json=body)

    async def pricing(self, sku: Optional[str] = None) -> Dict[str, Any]:
        return await self.request("GET", f"/pricing/{sku}" if sku else "/pricing", auth=False)

    async def get_report(self, run_id: str) -> Report:
        return Report.from_dict(await self.request("GET", f"/reports/{run_id}"))

    async def wait(self, run: Union[Run, str], *, timeout: float = DEFAULT_WAIT_TIMEOUT,
                   poll_interval: float = 5.0) -> Report:
        import asyncio

        run_id = run.id if isinstance(run, Run) else str(run)
        if not run_id:
            raise UsageError("no run_id to poll — sync micro-SKUs return their payload directly")
        deadline = time.monotonic() + timeout
        interval = poll_interval
        while True:
            report = await self.get_report(run_id)
            if report.is_terminal:
                return report
            if time.monotonic() >= deadline:
                raise TimeoutError_(
                    f"run {run_id} still {report.status} after {timeout:.0f}s",
                    run_id=run_id,
                )
            await asyncio.sleep(min(interval, max(0.0, deadline - time.monotonic())))
            interval = min(interval * 1.5, 30.0)

    async def balance(self) -> Balance:
        return Balance.from_dict(await self.request("GET", "/account/balance"))

    async def usage(self) -> Dict[str, Any]:
        return await self.request("GET", "/account/usage")

    async def verify(self, signature: str) -> Receipt:
        return Receipt.from_dict(
            await self.request("GET", f"/verify/{signature}", auth=False)
        )

    async def trust_receipt(self, run_id: str) -> Dict[str, Any]:
        return await self.request("GET", f"/reports/{run_id}/trust-receipt")

    async def provenance(self, run_id: str) -> Dict[str, Any]:
        return await self.request("GET", f"/reports/{run_id}/provenance")

    async def create_webhook(self, url: str,
                             events: Optional[List[str]] = None) -> Dict[str, Any]:
        return await self.request("POST", "/webhooks",
                                  json={"url": url, "events": events or ["report.completed"]})

    async def list_webhooks(self) -> Dict[str, Any]:
        return await self.request("GET", "/webhooks")

    async def delete_webhook(self, webhook_id: str) -> Dict[str, Any]:
        return await self.request("DELETE", f"/webhooks/{webhook_id}")


def _bind_async(name: str, endpoint: str, off: offerings.Offering):
    async def method(self: AsyncYsaere, target: str, **kw: Any) -> Run:
        return await self.run(endpoint, target, **kw)
    method.__name__ = name
    method.__qualname__ = f"AsyncYsaere.{name}"
    method.__doc__ = (
        f"{off.notes}\n\nPOST /v1/intel/{endpoint} — {off.credits} credits (async)."
    )
    return method


for _o in offerings.CATALOG:
    if _o.method and not _o.sync:
        setattr(AsyncYsaere, _o.method, _bind_async(_o.method, _o.endpoint, _o))
