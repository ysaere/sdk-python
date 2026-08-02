"""Typed errors. Every failure an agent can branch on has its own class."""
from __future__ import annotations

from typing import Any, Dict, Optional


class YsaereError(Exception):
    """Base for every Ysaere error."""

    def __init__(self, message: str, *, status_code: Optional[int] = None,
                 machine_code: Optional[str] = None, body: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.machine_code = machine_code
        self.body = body


class UsageError(YsaereError):
    """The call was wrong before it left the process. No request was sent."""


class ValidationError(YsaereError):
    """400 — the server rejected the request body. Do not retry unchanged."""


class AuthenticationError(YsaereError):
    """401 — missing, malformed, revoked, or unrecognised API key."""


class PermissionError_(YsaereError):
    """403 — authenticated but not permitted (key scope or a gated endpoint)."""


class PaymentRequiredError(YsaereError):
    """402 — the request was valid and permitted, but unpaid.

    Two shapes arrive on this status. Catch this base to handle both.
    """


class InsufficientCreditsError(PaymentRequiredError):
    """402 — out of prepaid credits.

    The commercially important one. Carries everything needed to resolve it
    programmatically rather than dead-ending: how many credits the call needed,
    what the balance is, and where to top up.
    """

    def __init__(self, message: str, *, required: Optional[int] = None,
                 balance: Optional[int] = None, topup_url: Optional[str] = None,
                 **kw: Any) -> None:
        super().__init__(message, **kw)
        self.required = required
        self.balance = balance
        self.topup_url = topup_url


class X402PaymentRequiredError(PaymentRequiredError):
    """402 with an x402 payment challenge — pay on-rail instead of in credits.

    `challenge` is the raw x402 object (`pay_to`, `max_amount_required`,
    `network`, `asset`, `resource`, `resource_hash`, `expires_at`, ...). This SDK
    deliberately does **not** sign it: Ysaere never custodies keys, and neither
    does this client. Inspect the challenge, decide with your own signer, then
    retry the request with the resulting `X-PAYMENT` header via
    `client.request(..., extra_headers=...)`.

    `credits_alternative` carries the credit-rail fallback when the server offers
    one, so a caller can top up instead of paying on-chain.
    """

    def __init__(self, message: str, *, challenge: Optional[Dict[str, Any]] = None,
                 credits_alternative: Optional[Dict[str, Any]] = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.challenge = challenge or {}
        self.credits_alternative = credits_alternative

    @property
    def pay_to(self) -> Optional[str]:
        return self.challenge.get("pay_to")

    @property
    def max_amount_required(self) -> Optional[str]:
        return self.challenge.get("max_amount_required")

    @property
    def expires_at(self) -> Optional[str]:
        return self.challenge.get("expires_at")


class NotFoundError(YsaereError):
    """404."""


class RateLimitError(YsaereError):
    """429 — retry after `retry_after` seconds. The client already retried."""

    def __init__(self, message: str, *, retry_after: Optional[float] = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.retry_after = retry_after


class NotImplementedYetError(YsaereError):
    """501 — the endpoint is published but not yet serving. Nothing was debited.

    Never retried: retrying cannot change the answer.
    """


class ServerError(YsaereError):
    """5xx — transient. The client retries these automatically before raising."""


class TimeoutError_(YsaereError):
    """A run did not finish inside the caller's wait budget.

    The run itself is unaffected and keeps going — fetch it later with
    `get_report(run_id)`. Nothing is refunded and nothing is lost.
    """

    def __init__(self, message: str, *, run_id: Optional[str] = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.run_id = run_id


def _x402_challenge(err: Any, body: Any) -> Optional[Dict[str, Any]]:
    """Pull an x402 challenge out of either envelope shape, or return None."""
    for node in (err, body):
        if isinstance(node, dict):
            if node.get("machine_code") == "x402_payment_required":
                c = node.get("x402")
                if isinstance(c, dict):
                    return c
    return None


def from_response(status: int, body: Any) -> YsaereError:
    """Map an HTTP response onto the right exception."""
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        msg = err.get("message") or err.get("code") or f"HTTP {status}"
        machine = err.get("machine_code") or err.get("code")
    else:
        msg = (err if isinstance(err, str) else None) or f"HTTP {status}"
        machine = None

    common = dict(status_code=status, machine_code=machine, body=body)

    def pick(*keys: str) -> Any:
        for k in keys:
            if isinstance(err, dict) and err.get(k) is not None:
                return err[k]
            if isinstance(body, dict) and body.get(k) is not None:
                return body[k]
        return None

    if status == 400:
        return ValidationError(msg, **common)
    if status == 401:
        return AuthenticationError(msg, **common)
    if status == 402:
        challenge = _x402_challenge(err, body)
        if challenge is not None:
            alt = pick("credits_alternative")
            return X402PaymentRequiredError(
                msg,
                challenge=challenge,
                credits_alternative=alt if isinstance(alt, dict) else None,
                **common,
            )
        return InsufficientCreditsError(
            msg,
            required=pick("required", "credits_required"),
            balance=pick("balance", "balance_remaining"),
            topup_url=pick("topup_url"),
            **common,
        )
    if status == 403:
        return PermissionError_(msg, **common)
    if status == 404:
        return NotFoundError(msg, **common)
    if status == 429:
        return RateLimitError(msg, **common)
    if status == 501:
        return NotImplementedYetError(msg, **common)
    if status >= 500:
        return ServerError(msg, **common)
    return YsaereError(msg, **common)
