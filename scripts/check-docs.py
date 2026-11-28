#!/usr/bin/env python3
"""Check authored documentation against the repository so it cannot silently go stale.

Checks every authored Markdown file (docs/ except evidence receipts, plus the root
README, CONTRIBUTING and AGENTS):

- relative links and their #anchors resolve (GitHub heading slugs);
- repository paths named in code spans exist;
- REST routes named as `METHOD /api/...` exist in contracts/openapi.json;
- environment variables named in code spans, and every variable in .env.example, are
  read or set somewhere in the code or Compose files;
- versioned contract identifiers such as `engine.context/v2` or `RCAAdvice/v1` occur
  in source code.

Exit status 1 lists every finding. Evidence receipts are immutable and are not checked.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
REF = re.compile(r"^\s*\[[^\]]+\]:\s*<?(\S+?)>?(?:\s+\".*\")?\s*$", re.M)
HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$", re.M)
FENCE = re.compile(r"```.*?```", re.S)
SPAN = re.compile(r"`([^`\n]+)`")
PATH_PREFIXES = (
    "services/",
    "apps/",
    "scripts/",
    "config/",
    "contracts/",
    "deploy/",
    "runbooks/",
    "tools/",
    "docs/",
    ".github/",
)
ROUTE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/api/[A-Za-z0-9_{}/.\-]*)")
ENV = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")
VERSION = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*/v\d+$")
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".yaml", ".yml", ".json", ".sh", ".toml", ".tf", ".ini"}
# Upper-case names that are not configuration: manual failure tags.
ENV_IGNORE = {"SCORER_SUSPECT"}


def git_files(*patterns: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", *patterns], capture_output=True, text=True, check=True
    )
    return out.stdout.splitlines()


def authored_docs() -> list[Path]:
    names = [
        p for p in git_files("docs/*.md", "docs/**/*.md") if not p.startswith("docs/evidence/")
    ]
    names += [p for p in ("README.md", "CONTRIBUTING.md", "AGENTS.md") if (ROOT / p).exists()]
    names += [p for p in git_files("docs/evidence/README.md")]
    return [ROOT / p for p in sorted(set(names))]


def slugs(path: Path, cache: dict = {}) -> set[str]:
    if path not in cache:
        seen: dict[str, int] = {}
        found: set[str] = set()
        for _, title in HEAD.findall(FENCE.sub("", path.read_text(encoding="utf-8"))):
            title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
            slug = re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")
            count = seen.get(slug, 0)
            found.add(slug if count == 0 else f"{slug}-{count}")
            seen[slug] = count + 1
        cache[path] = found
    return cache[path]


def code_corpus() -> str:
    parts = []
    for name in git_files():
        path = ROOT / name
        if name.startswith("docs/") or not path.is_file():
            continue
        if path.name.startswith(".env"):
            continue  # .env.example documents variables; it is not evidence of use
        if path.suffix in CODE_SUFFIXES or path.name == "Dockerfile":
            try:
                parts.append(path.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                continue
    return "\n".join(parts)


def main() -> int:
    routes = {
        (method.upper(), re.sub(r"\{[^}]+\}", "{}", path))
        for path, item in json.loads((ROOT / "contracts/openapi.json").read_text())["paths"].items()
        for method in item
    }
    corpus = code_corpus()
    findings: list[str] = []
    for doc in authored_docs():
        rel = doc.relative_to(ROOT).as_posix()
        raw = doc.read_text(encoding="utf-8")
        text = FENCE.sub("", raw)
        for target in LINK.findall(text) + REF.findall(text):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("/"):
                continue
            part, _, anchor = target.partition("#")
            dest = (doc.parent / part) if part else doc
            if part and not dest.exists():
                findings.append(f"{rel}: link target missing: {target}")
            elif (
                anchor
                and dest.suffix == ".md"
                and dest.is_file()
                and anchor not in slugs(dest.resolve())
            ):
                findings.append(f"{rel}: anchor missing: {target}")
        for span in SPAN.findall(raw):
            token = span.strip().split()[0] if span.strip() else ""
            token = token.rstrip(".,;:)").split("#")[0].split("::")[0]
            last = token.rstrip("/").rsplit("/", 1)[-1]
            looks_like_path = "." in last or token.endswith("/")
            if (
                token.startswith(PATH_PREFIXES)
                and looks_like_path
                and not any(c in token for c in "*<>{}$")
            ):
                if not (ROOT / token).exists():
                    findings.append(f"{rel}: path missing: {token}")
            elif ENV.match(token) and token not in ENV_IGNORE and len(token) > 4:
                if not re.search(rf"\b{re.escape(token)}\b", corpus):
                    findings.append(f"{rel}: env/config name not in code: {token}")
            elif VERSION.match(token) and "/" in token:
                if token not in corpus:
                    findings.append(f"{rel}: version identifier not in code: {token}")
        for method, path in ROUTE.findall(raw):
            key = (method, re.sub(r"\{[^}]+\}", "{}", path.rstrip(".,;:)")))
            if key not in routes:
                findings.append(f"{rel}: route not in OpenAPI: {method} {path}")
    example = ROOT / ".env.example"
    if example.exists():
        for name in re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", example.read_text(), re.M):
            if not re.search(rf"\b{re.escape(name)}\b", corpus):
                findings.append(f".env.example: variable not used by code or Compose: {name}")
    for line in sorted(set(findings)):
        print(line)
    print(f"findings={len(set(findings))}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
