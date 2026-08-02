#!/usr/bin/env python3
"""Pre-publish gate for a public Ysaere package.

Every check here exists because something got shipped that shouldn't have.
The comment above each one names the incident, so nobody deletes a check
without knowing what it was buying.

Dependency-free and language-aware: works on a Python package (pyproject.toml)
or an npm package (package.json). Exits non-zero on any finding.

    python3 scripts/preflight.py             # scan built artifacts + source
    python3 scripts/preflight.py --build     # build first, then scan
    python3 scripts/preflight.py --json      # machine-readable

The rule this enforces above all others: SCAN THE BUILT ARTIFACT, NOT THE
SOURCE TREE. A clean working tree next to a stale dist/ is how the leaked
comments nearly shipped a second time.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Iterable, NamedTuple

ROOT = Path(__file__).resolve().parent.parent


class Finding(NamedTuple):
    check: str
    severity: str  # "fail" | "warn"
    where: str
    detail: str


# ─────────────────────────────────────────────────────────────────────────────
# Pattern sets
# ─────────────────────────────────────────────────────────────────────────────

# 2026-08-02: every public commit was authored from a personal gmail carrying
# a retired entity name. Permanently visible on GitHub, harvestable.
IDENTITY = re.compile(
    r"(?i)\b(michael|hofmann|eraversa|prosper)\b"
    r"|[A-Za-z0-9._%+-]+@(?!ysaere\.com|example\.(com|org)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r"|/Users/|/home/[a-z]|C:\\\\Users"
)

SECRETS = re.compile(
    r"sk-[A-Za-z0-9]{16,}|sk_live_|rk_live_|whsec_|pk_live_"
    r"|ysa_(prod|test)_[A-Za-z0-9]{8,}|zyv_(prod|test)_[A-Za-z0-9]{8,}"
    r"|xai-[A-Za-z0-9]{8,}|AIza[A-Za-z0-9_-]{15,}|AKIA[0-9A-Z]{16}"
    r"|ghp_[A-Za-z0-9]{10,}|github_pat_|npm_[A-Za-z0-9]{20,}|lsv2_|sntrys_"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|postgres://|redis://|amqp://|mongodb://"
)

# 2026-08-02: a header comment in offerings.ts named a live feature-flag env
# var twice, three private-repo paths, an internal document, and a roadmap line
# revealing two deliberately-withheld products. It shipped in two npm releases
# because tsc preserves comments into dist/.
INTERNAL = re.compile(
    r"core/src|api/src|worker/src|connectors/src|frontend/src|ingestion/src"
    r"|tests/unit|tests/integration|infra/|migrations/"
    r"|docs/(handoff|strategy|mcp|architecture)"
    r"|LISTING-SUBMISSION|CLAUDE\.md|AGENTS\.md"
    r"|\b[A-Z][A-Z0-9]{3,}_(ENABLED|DISABLED|SECRET|TOKEN|WEBHOOK_URL)\b"
    r"|CREDIT_COSTS|intel-catalog|plans\.ts|swarm-cogs"
    r"|\bmonorepo\b|private repo"
    # roadmap / withheld-surface language
    r"|do not (add|list|expose)\b|until (those|they) are|not yet an? intentional"
    r"|retired from (MCP|the)|swarm not operating|deliberately withheld"
)

# Retired brands. CLAUDE.md permits grandfathered runtime prefixes (zyv_*,
# key ids) but not prose references.
RETIRED_BRAND = re.compile(r"(?i)\b(thryvq|zyphv)\b")
BRAND_ALLOWED = re.compile(r"zyv_(prod|test|oa)_|zyphv-trust-\d{4}-\d{2}")

# Infrastructure that must never appear in a client package.
INFRA = re.compile(r"\b159\.65\.166\.9\b|/opt/platform|docker-compose|Caddyfile")

# Business-confidential vocabulary.
CONFIDENTIAL = re.compile(
    r"(?i)\bCOGS\b|gross margin|\brunway\b|\bMRR\b|\bARR\b|burn rate"
    r"|CONFIDENTIAL|trade secret|internal only|not for external"
)

TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".toml", ".md",
    ".yml", ".yaml", ".txt", ".cfg", ".ini", ".d.ts", ".map", "",
}


def _looks_textual(name: str) -> bool:
    return Path(name).suffix in TEXT_SUFFIXES or name.endswith(".d.ts")


#: Inline exemption. Requires a reason, so a line can never be silenced blindly:
#:     redact('ysa_prod_abc') # preflight: allow — fake key, asserts redaction
ALLOW_PRAGMA = re.compile(r"preflight:\s*allow\s*[-—:]\s*\S")


def _scan_text(check: str, where: str, text: str, findings: list[Finding]) -> None:
    for lineno, line in enumerate(text.splitlines(), 1):
        if ALLOW_PRAGMA.search(line):
            continue
        for label, pattern, severity in (
            ("identity", IDENTITY, "fail"),
            ("secret", SECRETS, "fail"),
            ("internal-reference", INTERNAL, "fail"),
            ("infrastructure", INFRA, "fail"),
            ("confidential", CONFIDENTIAL, "fail"),
        ):
            m = pattern.search(line)
            if m:
                findings.append(Finding(f"{check}:{label}", severity,
                                        f"{where}:{lineno}", m.group(0)[:80]))
        m = RETIRED_BRAND.search(line)
        if m and not BRAND_ALLOWED.search(line):
            findings.append(Finding(f"{check}:retired-brand", "fail",
                                    f"{where}:{lineno}", m.group(0)))


# ─────────────────────────────────────────────────────────────────────────────
# Checks
# ─────────────────────────────────────────────────────────────────────────────

def check_artifacts(findings: list[Finding]) -> list[Path]:
    """Scan what actually ships, not the working tree.

    2026-08-02: dist/ on disk still held the pre-strip comments while src/ was
    clean. The npm `files` allowlist is `dist`, so a local publish would have
    re-shipped the leak. Source-only scanning cannot catch that.
    """
    dist = ROOT / "dist"
    if not dist.is_dir():
        findings.append(Finding("artifacts", "fail", "dist/",
                                "no build output — run with --build"))
        return []

    archives = sorted(list(dist.glob("*.whl")) + list(dist.glob("*.tar.gz"))
                      + list(dist.glob("*.tgz")))
    if not archives:
        findings.append(Finding("artifacts", "fail", "dist/", "no archives found"))
        return []

    for arc in archives:
        if arc.suffix == ".whl":
            with zipfile.ZipFile(arc) as z:
                for n in z.namelist():
                    if n.endswith("/") or not _looks_textual(n):
                        continue
                    _scan_text("artifact", f"{arc.name}!{n}",
                               z.read(n).decode("utf8", "replace"), findings)
        else:
            with tarfile.open(arc) as t:
                for m in t.getmembers():
                    if not m.isfile() or not _looks_textual(m.name):
                        continue
                    f = t.extractfile(m)
                    if f is None:
                        continue
                    _scan_text("artifact", f"{arc.name}!{m.name}",
                               f.read().decode("utf8", "replace"), findings)

    # A dist older than any source file is a stale build.
    newest_src = max((p.stat().st_mtime for p in _source_files()), default=0)
    oldest_art = min(a.stat().st_mtime for a in archives)
    if newest_src > oldest_art:
        findings.append(Finding("artifacts:stale", "fail", "dist/",
                                "source is newer than the built artifact — rebuild"))
    return archives


def _source_files() -> Iterable[Path]:
    skip = {"node_modules", "dist", "build", ".git", "__pycache__",
            ".venv", "venv", ".pytest_cache", "_to_delete"}
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in skip for part in p.parts):
            continue
        if p.suffix in TEXT_SUFFIXES:
            yield p


def check_source(findings: list[Finding]) -> None:
    """The working tree, for anything that would be committed."""
    for p in _source_files():
        rel = p.relative_to(ROOT).as_posix()
        # The runbook is gitignored by design; it names internal things.
        if rel in {"PUBLISH.md"} or rel.startswith("scripts/preflight"):
            continue
        try:
            _scan_text("source", rel, p.read_text("utf8", "replace"), findings)
        except OSError:
            continue


def check_git_identity(findings: list[Finding]) -> None:
    """2026-08-02: three public commits authored from a personal address."""
    if not (ROOT / ".git").exists():
        return
    try:
        out = subprocess.run(
            ["git", "log", "--all", "--format=%an <%ae>|%cn <%ce>"],
            cwd=ROOT, capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return
    for line in out.splitlines():
        for who in line.split("|"):
            if who and "@ysaere.com" not in who:
                findings.append(Finding("git:identity", "fail", "git log",
                                        f"non-ysaere.com committer: {who}"))
                break


def check_docs_api_drift(findings: list[Finding]) -> None:
    """Every symbol the README tells people to import must actually exist.

    2026-08-02: the README documented `YsaereTimeoutError`; index.ts never
    exported it. The documented import failed in two published releases.
    """
    readme = ROOT / "README.md"
    if not readme.is_file():
        return
    text = readme.read_text("utf8", "replace")

    documented: set[str] = set()
    for m in re.finditer(r"import\s*\{([^}]+)\}\s*from\s*'[^']+'", text):
        for name in m.group(1).split(","):
            n = name.strip().replace("type ", "").strip()
            if n:
                documented.add(n)
    for m in re.finditer(r"from\s+\w[\w.]*\s+import\s+([A-Za-z_][\w, ]*)", text):
        for name in m.group(1).split(","):
            n = name.strip()
            if n and n[0].isupper() or n in {"credits_for", "resolve"}:
                documented.add(n)
    if not documented:
        return

    exported: set[str] = set()
    if (ROOT / "pyproject.toml").is_file():
        sys.path.insert(0, str(ROOT / "src"))
        try:
            pkg = next((ROOT / "src").iterdir()).name
            mod = __import__(pkg)
            exported = {n for n in dir(mod) if not n.startswith("_")}
        except Exception as e:  # pragma: no cover
            findings.append(Finding("docs:api", "warn", "README.md",
                                    f"could not import package: {e}"))
            return
    else:
        idx = ROOT / "src" / "index.ts"
        if idx.is_file():
            src = idx.read_text("utf8", "replace")
            for m in re.finditer(r"\b(\w+)(?:\s*,|\s*\})", src):
                exported.add(m.group(1))

    missing = sorted(n for n in documented if n not in exported)
    if missing:
        findings.append(Finding("docs:api", "fail", "README.md",
                                f"documented but not exported: {', '.join(missing)}"))


def check_version_drift(findings: list[Finding]) -> None:
    """Any version literal in source must match package metadata.

    2026-08-02: SDK_CLIENT_TAG stayed 'sdk/0.2.0' through 0.2.1 and 0.2.2, so
    every call was attributed to the wrong release in the growth dashboards.
    """
    declared = None
    if (ROOT / "package.json").is_file():
        declared = json.loads((ROOT / "package.json").read_text())["version"]
    elif (ROOT / "pyproject.toml").is_file():
        for p in (ROOT / "src").rglob("_version.py"):
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)', p.read_text())
            if m:
                declared = m.group(1)
    if not declared:
        return

    for p in _source_files():
        rel = p.relative_to(ROOT).as_posix()
        if p.name in {"package.json", "package-lock.json", "_version.py"}:
            continue
        # scripts/ documents past incidents by version; parked/* are separate
        # distributions that carry their own version numbers.
        if rel.startswith("scripts/") or rel.startswith("parked/"):
            continue
        if p.suffix not in {".py", ".ts", ".mjs", ".js"}:
            continue
        for lineno, line in enumerate(p.read_text("utf8", "replace").splitlines(), 1):
            if "CLIENT_TAG" not in line and "__version__" not in line:
                continue
            for m in re.finditer(r"\d+\.\d+\.\d+", line):
                if m.group(0) != declared:
                    findings.append(Finding(
                        "version:drift", "fail",
                        f"{p.relative_to(ROOT)}:{lineno}",
                        f"literal {m.group(0)} != declared {declared}"))

    # npm only: package-lock must agree, or `npm ci` can refuse.
    lock = ROOT / "package-lock.json"
    if lock.is_file():
        d = json.loads(lock.read_text())
        for label, got in (("top-level", d.get("version")),
                           ("packages['']", d.get("packages", {}).get("", {}).get("version"))):
            if got and got != declared:
                findings.append(Finding("version:lockfile", "fail", "package-lock.json",
                                        f"{label} {got} != package.json {declared}"))


def check_urls(findings: list[Finding]) -> None:
    """Dead links in package metadata are public embarrassment.

    2026-08-02: PyPI `ysaere` 0.0.1 shipped a docs.ysaere.com URL that does
    not resolve, and it sat there for days.
    """
    known_dead = re.compile(r"https?://docs\.ysaere\.com")
    for p in _source_files():
        try:
            text = p.read_text("utf8", "replace")
        except OSError:
            continue
        if known_dead.search(text):
            findings.append(Finding("urls:dead", "fail", str(p.relative_to(ROOT)),
                                    "docs.ysaere.com does not resolve"))


# ─────────────────────────────────────────────────────────────────────────────

def build() -> None:
    if (ROOT / "pyproject.toml").is_file():
        subprocess.run([sys.executable, "-m", "build"], cwd=ROOT, check=True)
    elif (ROOT / "package.json").is_file():
        subprocess.run(["npm", "run", "build", "--if-present"], cwd=ROOT, check=True)
        subprocess.run(["npm", "pack", "--pack-destination", "dist"],
                       cwd=ROOT, check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="build before scanning")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    if args.build:
        for d in ("dist", "build"):
            p = ROOT / d
            if p.is_dir():
                subprocess.run(["rm", "-rf", str(p)], check=False)
        build()

    findings: list[Finding] = []
    check_source(findings)
    check_artifacts(findings)
    check_git_identity(findings)
    check_docs_api_drift(findings)
    check_version_drift(findings)
    check_urls(findings)

    if args.json:
        print(json.dumps([f._asdict() for f in findings], indent=2))
    else:
        fails = [f for f in findings if f.severity == "fail"]
        warns = [f for f in findings if f.severity == "warn"]
        for f in findings:
            mark = "FAIL" if f.severity == "fail" else "WARN"
            print(f"  {mark}  {f.check:28s} {f.where}\n        {f.detail}")
        print()
        if fails:
            print(f"preflight: {len(fails)} failure(s), {len(warns)} warning(s) — DO NOT PUBLISH")
        else:
            print(f"preflight: clean ({len(warns)} warning(s))")
    return 1 if any(f.severity == "fail" for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
