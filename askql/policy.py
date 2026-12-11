"""Access policy: role-based table allow-lists, PII column protection, glossary.

Layers applied to every generated query for a given role:
  1. the LLM is only *shown* the tables/columns the role may use;
  2. the generated SQL is checked against the allow-list (parser + token scan);
  3. restricted columns are masked in the returned rows (covers SELECT *).
This is defence in depth. The real boundary is still database GRANTs - connect
with a least-privilege DB account.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError, PolicyViolationError
from .safety import ident, significant_tokens
from .schema import Schema

DEFAULT_PII_PATTERNS = [
    r"e?mail", r"phone", r"mobile", r"ssn", r"aadh?aar", r"passport", r"passw(or)?d",
    r"\bpan\b", r"pan_?(no|number)", r"dob", r"birth", r"address", r"card_?(no|num)",
    r"iban", r"account_?(no|num)", r"salary_?slip", r"secret", r"token",
]
ROLES = ("viewer", "analyst", "admin")
ROLE_LEVEL = {r: i for i, r in enumerate(ROLES)}


@dataclass
class RolePolicy:
    allowed_tables: set[str] | None = None  # None = all tables
    mask_pii: bool = True


@dataclass
class Policy:
    roles: dict[str, RolePolicy] = field(default_factory=dict)
    pii_patterns: list[re.Pattern] = field(default_factory=list)
    glossary: dict[str, str] = field(default_factory=dict)

    @classmethod
    def default(cls) -> "Policy":
        return cls(
            roles={
                "viewer": RolePolicy(None, True),
                "analyst": RolePolicy(None, True),
                "admin": RolePolicy(None, False),
            },
            pii_patterns=[re.compile(p, re.I) for p in DEFAULT_PII_PATTERNS],
        )

    @classmethod
    def load(cls, path: str | None) -> "Policy":
        pol = cls.default()
        if not path or not Path(path).exists():
            return pol
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, json.JSONDecodeError) as e:
            raise ConfigError(f"Cannot read policy file {path}: {e}") from e
        for name, cfg in (data.get("roles") or {}).items():
            if name not in ROLES:
                raise ConfigError(f"Unknown role in policy: {name!r} (use {ROLES})")
            tables = cfg.get("allowed_tables")
            pol.roles[name] = RolePolicy(
                {t.lower() for t in tables} if tables is not None else None,
                bool(cfg.get("mask_pii", name != "admin")),
            )
        if data.get("pii_column_patterns"):
            try:
                pol.pii_patterns = [re.compile(p, re.I) for p in data["pii_column_patterns"]]
            except re.error as e:
                raise ConfigError(f"Bad regex in pii_column_patterns: {e}") from e
        pol.glossary = {str(k): str(v) for k, v in (data.get("glossary") or {}).items()}
        return pol

    def for_role(self, role: str) -> RolePolicy:
        return self.roles.get(role) or RolePolicy(set(), True)  # unknown role: deny all

    def is_pii(self, column: str) -> bool:
        return any(p.search(column) for p in self.pii_patterns)

    def restricted_columns(self, schema: Schema, role: str) -> set[str]:
        if not self.for_role(role).mask_pii:
            return set()
        return {c.name.lower() for t in schema.tables for c in t.columns if self.is_pii(c.name)}


# --------------------------------------------------------------------------
# SQL table extraction
# --------------------------------------------------------------------------
_FROM_END = {
    "where", "group", "order", "having", "limit", "union", "intersect", "except",
    "on", "using", "window", "offset", "fetch", "select", "returning", "for",
}
_JOIN_MODS = {"left", "right", "inner", "outer", "full", "cross", "natural", "lateral", "join"}
_FROM_IN_FUNC = {"extract", "substring", "trim", "overlay", "position"}


def referenced_tables(sql: str) -> set[str]:
    """Best-effort set of (lower-cased) table names a SELECT reads, excluding CTE names."""
    toks = significant_tokens(sql)
    ctes = {
        ident(toks[i][1]).lower()
        for i in range(len(toks) - 2)
        if toks[i][0] in ("word", "qid")
        and toks[i + 1][1].lower() == "as"
        and toks[i + 2][1] == "("
    }
    tables: set[str] = set()
    depth = 0
    paren_fn: list[str] = []
    from_depths: list[int] = []
    expect = False
    i = 0
    while i < len(toks):
        kind, text = toks[i]
        low = text.lower()
        prev = toks[i - 1] if i else ("", "")
        if text == "(":
            paren_fn.append(prev[1].lower() if prev[0] == "word" else "")
            depth += 1
            expect = False
        elif text == ")":
            depth -= 1
            if paren_fn:
                paren_fn.pop()
            while from_depths and from_depths[-1] > depth:
                from_depths.pop()
            expect = False
        elif kind == "word" and low == "from":
            in_func = bool(paren_fn) and paren_fn[-1] in _FROM_IN_FUNC
            if not in_func and prev[1].lower() != "distinct":
                if not from_depths or from_depths[-1] != depth:
                    from_depths.append(depth)
                expect = True
        elif kind == "word" and low == "join":
            expect = True
        elif kind == "word" and low in _FROM_END and from_depths and from_depths[-1] == depth:
            from_depths.pop()
            expect = False
        elif text == "," and from_depths and from_depths[-1] == depth:
            expect = True
        elif expect:
            if kind in ("word", "qid") and low not in _JOIN_MODS:
                name = ident(text)
                j = i
                while j + 2 < len(toks) and toks[j + 1][1] == "." and toks[j + 2][0] in ("word", "qid"):
                    name = ident(toks[j + 2][1])
                    j += 2
                if name.lower() not in ctes:
                    tables.add(name.lower())
                i = j
                expect = False
            elif low not in _JOIN_MODS:
                expect = False
        i += 1
    return tables


def _words(sql: str) -> set[str]:
    return {ident(t).lower() for k, t in significant_tokens(sql) if k in ("word", "qid")}


def _walk_strings(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield str(k)
            yield from _walk_strings(v)
    elif isinstance(node, list):
        for x in node:
            yield from _walk_strings(x)
    elif isinstance(node, str):
        yield node


def check_query(
    query: str,
    schema: Schema,
    all_tables: set[str],
    allowed_tables: set[str] | None,
    restricted_columns: set[str],
) -> None:
    """Raise PolicyViolationError if the query is outside the role's policy.

    `all_tables` is every table in the real schema; `schema` is the role's view."""
    if schema.kind == "document":
        try:
            spec = json.loads(query)
        except json.JSONDecodeError:
            return  # validate_mongo already rejects this
        names = {s.lstrip("$").split(".")[0].lower() for s in _walk_strings(spec)}
        coll = str(spec.get("collection", "")).lower()
        if allowed_tables is not None and coll not in allowed_tables:
            raise PolicyViolationError(f"Access to collection {coll!r} is not permitted for your role.")
        hit = names & restricted_columns
        if hit:
            raise PolicyViolationError(f"Restricted field(s): {', '.join(sorted(hit))}")
        return

    words = _words(query)
    if allowed_tables is not None:
        used = referenced_tables(query)
        bad = {t for t in used if t not in allowed_tables}
        # Fail closed: a hidden table's name appearing anywhere is also a violation.
        bad |= {t for t in (all_tables - allowed_tables) if t in words}
        if bad:
            raise PolicyViolationError(f"Access to table(s) not permitted: {', '.join(sorted(bad))}")
    hit = words & restricted_columns
    if hit:
        raise PolicyViolationError(
            f"Query references restricted column(s): {', '.join(sorted(hit))}"
        )


def mask_rows(columns: list[str], rows: list[list], restricted: set[str]) -> tuple[list[list], list[str]]:
    """Mask values of restricted columns (catches SELECT *). Returns (rows, masked_columns)."""
    idx = [i for i, c in enumerate(columns) if str(c).lower() in restricted]
    if not idx:
        return rows, []
    out = [[("***" if i in idx and v is not None else v) for i, v in enumerate(r)] for r in rows]
    return out, [columns[i] for i in idx]
