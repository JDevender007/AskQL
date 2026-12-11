"""Read-only guards for generated queries.

LLM output is untrusted. Every query is validated here *and* executed on a
read-only connection/transaction (see the adapters) - two independent layers.
"""
from __future__ import annotations

import json
import re

from .errors import UnsafeQueryError

_TOKEN = re.compile(
    r"""
    (?P<str>'(?:''|[^'])*')            # string literal
  | (?P<qid>"(?:""|[^"])*"|`[^`]*`|\[[^\]]*\])   # quoted identifier
  | (?P<comment>--[^\n]*|/\*.*?\*/|\#[^\n]*)
  | (?P<word>[A-Za-z_][A-Za-z0-9_$]*)
  | (?P<semi>;)
  | (?P<other>.)
    """,
    re.S | re.X,
)

# Whole-word, outside literals/quoted identifiers/comments.
FORBIDDEN_WORDS = {
    "insert", "update", "delete", "drop", "alter", "create", "truncate",
    "merge", "grant", "revoke", "exec", "execute", "call", "attach",
    "detach", "pragma", "vacuum", "into", "load_extension", "pg_sleep",
    "sleep", "benchmark", "copy", "set", "lock", "commit", "rollback",
    "begin", "outfile", "dumpfile",
}


def significant_tokens(sql: str) -> list[tuple[str, str]]:
    """(kind, text) for every token except comments and whitespace."""
    out = []
    for m in _TOKEN.finditer(sql):
        kind, text = m.lastgroup, m.group()
        if kind == "comment" or (kind == "other" and text.isspace()):
            continue
        out.append((kind, text))
    return out


def ident(text: str) -> str:
    """Strip quoting from an identifier token."""
    if text[:1] in {'"', "`", "["}:
        return text[1:-1].replace('""', '"')
    return text


def validate_sql(sql: str) -> str:
    """Return a cleaned single SELECT/WITH statement or raise UnsafeQueryError."""
    if not sql or not sql.strip():
        raise UnsafeQueryError("Empty query.")

    kept: list[str] = []
    words: list[str] = []
    semicolons = 0
    trailing_after_semicolon = False
    for m in _TOKEN.finditer(sql):
        kind, text = m.lastgroup, m.group()
        if kind == "comment":
            kept.append(" ")
            continue
        if kind == "semi":
            semicolons += 1
            continue
        if semicolons and not text.isspace():
            trailing_after_semicolon = True
        if kind == "word":
            words.append(text.lower())
        kept.append(text)

    if semicolons > 1 or trailing_after_semicolon:
        raise UnsafeQueryError("Multiple statements are not allowed.")
    if not words or words[0] not in {"select", "with"}:
        raise UnsafeQueryError("Only SELECT queries are allowed.")
    bad = FORBIDDEN_WORDS.intersection(words)
    if bad:
        raise UnsafeQueryError(f"Forbidden keyword(s): {', '.join(sorted(bad))}")
    return "".join(kept).strip()


_MONGO_BAD_STAGES = {"$out", "$merge", "$function", "$accumulator", "$where"}


def _walk_keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_keys(item)


def validate_mongo(text: str, collections: list[str]) -> str:
    """Validate a MongoDB query spec:
    {"collection": "...", "operation": "find|aggregate", "filter": {...},
     "projection": {...}, "sort": {...}, "pipeline": [...]}"""
    try:
        spec = json.loads(text)
    except json.JSONDecodeError as e:
        raise UnsafeQueryError(f"Query is not valid JSON: {e}") from e
    if not isinstance(spec, dict):
        raise UnsafeQueryError("Query must be a JSON object.")
    if spec.get("collection") not in collections:
        raise UnsafeQueryError(f"Unknown collection: {spec.get('collection')!r}")
    if spec.get("operation", "find") not in {"find", "aggregate"}:
        raise UnsafeQueryError("Only 'find' and 'aggregate' are allowed.")
    bad = _MONGO_BAD_STAGES.intersection(_walk_keys(spec))
    if bad:
        raise UnsafeQueryError(f"Forbidden operator(s): {', '.join(sorted(bad))}")
    return json.dumps(spec)
