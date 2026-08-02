# ysaere-cli

**This is a reserved name. It contains no code.**

The Ysaere Python SDK is published as **[`ysaere`](https://pypi.org/project/ysaere/)**:

```bash
pip install ysaere
```

```python
from ysaere import Ysaere

y = Ysaere()                                        # reads YSAERE_API_KEY
report = y.run_and_wait("dd-report", "Acme Corp")
print(report.text)
print(report.sources)
```

Ysaere runs multi-agent research swarms and returns the report together with
the evidence chain behind it — a Trust Receipt signed with Ed25519 and
ML-DSA-65 (FIPS 204), checkable by anyone at
`https://api.ysaere.com/.well-known/trust-keys`.

Other surfaces: TypeScript SDK `@ysaere/sdk` · CLI `@ysaere/cli` ·
MCP server `https://mcp.ysaere.com/mcp` ·
[OpenAPI](https://api.ysaere.com/v1/openapi.json)

Keys: <https://app.ysaere.com/developer/keys>

MIT © Ysaere, Inc.
