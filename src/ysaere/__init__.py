"""Ysaere — traceable swarm intelligence, with provenance on every claim.

    from ysaere import Ysaere

    y = Ysaere()                                 # reads YSAERE_API_KEY
    report = y.run_and_wait("dd-report", "Acme Corp")
    print(report.text)
    print(report.sources)                        # what it actually read

Keys: https://app.ysaere.com/developer/keys
OpenAPI: https://api.ysaere.com/v1/openapi.json
"""
from ._version import __version__
from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_WAIT_TIMEOUT,
    INTEL_ENDPOINTS,
    SYNC_ENDPOINTS,
    AsyncYsaere,
    Ysaere,
)
from .errors import (
    AuthenticationError,
    InsufficientCreditsError,
    NotFoundError,
    NotImplementedYetError,
    PaymentRequiredError,
    PermissionError_,
    RateLimitError,
    ServerError,
    TimeoutError_,
    UsageError,
    ValidationError,
    X402PaymentRequiredError,
    YsaereError,
)
from .models import Balance, Receipt, Report, Run, Section
from .offerings import CATALOG, Offering, credits_for, resolve

__all__ = [
    "__version__",
    # clients
    "Ysaere",
    "AsyncYsaere",
    # models
    "Run",
    "Report",
    "Section",
    "Balance",
    "Receipt",
    # catalog
    "CATALOG",
    "Offering",
    "resolve",
    "credits_for",
    "INTEL_ENDPOINTS",
    "SYNC_ENDPOINTS",
    "DEFAULT_BASE_URL",
    "DEFAULT_WAIT_TIMEOUT",
    # errors
    "YsaereError",
    "UsageError",
    "ValidationError",
    "AuthenticationError",
    "PermissionError_",
    "PaymentRequiredError",
    "InsufficientCreditsError",
    "X402PaymentRequiredError",
    "NotFoundError",
    "RateLimitError",
    "NotImplementedYetError",
    "ServerError",
    "TimeoutError_",
]
