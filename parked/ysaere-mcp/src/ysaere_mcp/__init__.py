"""Reserved name for Ysaere MCP tooling. The hosted MCP server is at https://mcp.ysaere.com/mcp.

This distribution is a reserved name held by Ysaere, Inc. It contains no
functionality and never will — it exists so that an obvious guess resolves
to a pointer rather than to someone else's package.

    pip install ysaere

Then:

    from ysaere import Ysaere
    y = Ysaere()
    print(y.balance().credits)

Docs and keys: https://app.ysaere.com/developer/keys
"""
from __future__ import annotations

__version__ = "0.0.1"
__all__ = ["__version__"]

#: Where the real package lives.
REAL_PACKAGE = "ysaere"

_MESSAGE = (
    "`ysaere_mcp` is a reserved placeholder and provides no API. "
    "Install the real SDK instead:  pip install ysaere  "
    "then:  from ysaere import Ysaere"
)


def __getattr__(name: str):
    # PEP 562 — anything other than the two names above fails loudly and
    # usefully, instead of a bare AttributeError the caller has to decode.
    raise ImportError(_MESSAGE + f" (no attribute {name!r})")
