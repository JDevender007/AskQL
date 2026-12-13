"""Offline, rule-based translator: no API key, no network.

Understands single-table questions: counts (incl. COUNT DISTINCT), averages,
sums, min/max, top-N and single-record superlatives, sorted lists, group-by,
and filters - comparisons (>=, <=, !=, BETWEEN, date after/before),
case-insensitive text equality, NOT-equals, and IN lists ("shipped or
pending"). No joins and no follow-ups: use a real LLM provider for those.
It exists so the project runs end-to-end out of the box and tests are
deterministic.
"""
from __future__ import annotations

import re

from ..ml import best_fuzzy, tfidf_scores
from ..schema import Schema, Table
from .base import BaseLLM, Prompt

_NUMERIC = ("int", "real", "num", "dec", "float", "double", "money")
_AGG = [
    ("count", ("how many", "count", "number of")),
    ("AVG", ("average", "avg", "mean")),
    ("SUM", ("total", "sum")),
    ("MAX", ("highest", "maximum", "max", "largest", "biggest", "most expensive")),
    ("MIN", ("lowest", "minimum", "min", "smallest", "cheapest")),
]
_ASC_WORDS = ("bottom", "lowest", "smallest", "cheapest", "least")
_DESC_WORDS = ("highest", "largest", "biggest", "most expensive", "maximum")

# Longest phrases first so the regex alternation prefers ">=" over ">".
_CMP_PHRASES = [
    ("greater than or equal to", ">="), ("at least", ">="), ("no less than", ">="), (">=", ">="),
    ("less than or equal to", "<="), ("at most", "<="), ("no more than", "<="), ("<=", "<="),
    ("greater than", ">"), ("more than", ">"), ("above", ">"), ("over", ">"), (">", ">"),
    ("less than", "<"), ("below", "<"), ("under", "<"), ("<", "<"),
    ("not equal to", "!="), ("!=", "!="),
]
_CMP_RE = "|".join(re.escape(p) for p, _ in _CMP_PHRASES)
_CMP_MAP = dict(_CMP_PHRASES)
_DATE_PHRASES = {"after": ">", "since": ">=", "before": "<", "on or after": ">=", "on or before": "<="}


def _q(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_]\w*", name) else '"' + name.replace('"', '""') + '"'


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _forms(name: str) -> set[str]:
    n = name.lower().replace("_", " ")
    out = {n, n + "s", n + "es"}
    if n.endswith("s"):
        out.add(n[:-1])
    if n.endswith("ies"):
        out.add(n[:-3] + "y")
    return out


def _has(q: str, phrase: str) -> bool:
    return re.search(rf"\b{re.escape(phrase)}\b", q) is not None


def _pick_table(q: str, schema: Schema) -> Table | None:
    # Keyword score (table name hits weigh most) blended with TF-IDF cosine
    # over each table's name + columns + value hints (schema linking):
    # rare-term matches outweigh ubiquitous ones.
    docs = [
        " ".join([t.name.replace("_", " ")]
                 + [c.name.replace("_", " ") for c in t.columns]
                 + [str(v) for vals in t.value_hints.values() for v in vals])
        for t in schema.tables
    ]
    sims = tfidf_scores(q, docs)
    best, best_score = None, 0.0
    for t, sim in zip(schema.tables, sims):
        score = sum(2 for f in _forms(t.name) if _has(q, f))
        score += sum(1 for c in t.columns if any(_has(q, f) for f in _forms(c.name)))
        score += 4.0 * sim
        if score > best_score:
            best, best_score = t, score
    if best is None and len(schema.tables) == 1:
        return schema.tables[0]
    return best


def _numeric_cols(t: Table):
    return [
        c for c in t.columns
        if any(k in c.type.lower() for k in _NUMERIC) and not c.primary_key and not c.name.lower().endswith("id")
    ]


def _is_text(col) -> bool:
    typ = col.type.lower()
    if any(k in typ for k in _NUMERIC) or "date" in typ or "time" in typ:
        return False
    return any(k in typ for k in ("char", "text", "clob")) or typ == ""


def _mentioned(q: str, cols):
    """Columns mentioned in the question (any singular/plural form), in order."""
    found = []
    for c in cols:
        positions = [q.find(f) for f in _forms(c.name) if _has(q, f)]
        positions = [p for p in positions if p >= 0]
        if positions:
            found.append((min(positions), c))
    return [c for _, c in sorted(found, key=lambda x: x[0])]


def _eq(col, val: str) -> str:
    """Equality condition; text compares case-insensitively so 'Shipped' matches 'shipped'."""
    if re.fullmatch(r"-?\d+(\.\d+)?", val):
        return f"{_q(col.name)} = {val}"
    if _is_text(col):
        return f"LOWER({_q(col.name)}) = LOWER({_lit(val)})"
    return f"{_q(col.name)} = {_lit(val)}"


def _snap(t: Table, col, val: str) -> str:
    """Snap a user-typed literal to the closest known column value, if any.

    Uses the schema's value hints (present when sample rows are enabled):
    'shiped' -> 'shipped', 'Shipped' -> 'shipped'. No hints -> unchanged.
    """
    hints = t.value_hints.get(col.name)
    if not hints:
        return val
    return str(best_fuzzy(val, hints) or val)


def _filters(question: str, q: str, t: Table):
    """Build WHERE conditions from the question. Returns (conditions, used_columns)."""
    where, used = [], set()
    original = question.strip().rstrip("?.!")
    for c in t.columns:
        name = re.escape(c.name.lower().replace("_", " "))
        # BETWEEN x AND y
        m = re.search(rf"\b{name}\s+(?:is\s+)?between\s+(-?\d+(?:\.\d+)?)\s+and\s+(-?\d+(?:\.\d+)?)", q)
        if m:
            where.append(f"{_q(c.name)} BETWEEN {m.group(1)} AND {m.group(2)}")
            used.add(c.name)
            continue
        # numeric comparisons: >=, <=, >, <, !=
        m = re.search(rf"\b{name}\s*(?:is\s+)?({_CMP_RE})\s*(-?\d+(?:\.\d+)?)", q)
        if m:
            where.append(f"{_q(c.name)} {_CMP_MAP[m.group(1)]} {m.group(2)}")
            used.add(c.name)
            continue
        # date comparisons on date-typed columns: hired after 2020-01-01
        if "date" in c.type.lower() or "time" in c.type.lower():
            m = re.search(rf"\b{name}\s+(?:is\s+)?(after|before|since|on or after|on or before)\s+(\d{{4}}-\d{{2}}-\d{{2}})", q)
            if m:
                where.append(f"{_q(c.name)} {_DATE_PHRASES[m.group(1)]} {_lit(m.group(2))}")
                used.add(c.name)
                continue
        # NOT equals (checked before plain equality so "is not" is not read as a value)
        m = re.search(rf"\b{name}\s+(?:is\s+not|isn't|not equal to)\s+'?([\w\-\.]+(?: [A-Za-z][\w\-]*)*)'?", original, re.I)
        if m:
            val = _snap(t, c, m.group(1).strip())
            if re.fullmatch(r"-?\d+(\.\d+)?", val):
                where.append(f"{_q(c.name)} != {val}")
            elif _is_text(c):
                where.append(f"LOWER({_q(c.name)}) != LOWER({_lit(val)})")
            else:
                where.append(f"{_q(c.name)} != {_lit(val)}")
            used.add(c.name)
            continue
        # IN list: "status is shipped or pending"
        m = re.search(rf"\b{name}\s*(?:is|=|==|equals|:)\s+(.+)$", original, re.I)
        if m and " or " in m.group(1).lower():
            parts = [_snap(t, c, p.strip().strip("'\"")) for p in re.split(r"\s+or\s+", m.group(1), flags=re.I)]
            if 2 <= len(parts) <= 5 and all(re.fullmatch(r"[\w\-\. ]+", p) and len(p.split()) <= 3 for p in parts) \
                    and not any(_has(q, other.name.lower().replace("_", " "))
                                for other in t.columns if other.name != c.name):
                if all(re.fullmatch(r"-?\d+(\.\d+)?", p) for p in parts):
                    where.append(f"{_q(c.name)} IN ({', '.join(parts)})")
                elif _is_text(c):
                    vals = ", ".join(f"LOWER({_lit(p)})" for p in parts)
                    where.append(f"LOWER({_q(c.name)}) IN ({vals})")
                else:
                    vals = ", ".join(_lit(p) for p in parts)
                    where.append(f"{_q(c.name)} IN ({vals})")
                used.add(c.name)
                continue
        # plain equality
        m = re.search(rf"\b{name}\s*(?:is|=|==|equals|:)\s*'?([\w\-\.]+(?: [A-Z][\w\-]*)*)'?", original, re.I)
        if m:
            where.append(_eq(c, _snap(t, c, m.group(1).strip())))
            used.add(c.name)
    return where, used


def translate(question: str, schema: Schema) -> str:
    q = question.lower().strip().rstrip("?.!")
    t = _pick_table(q, schema)
    if t is None:
        return "-- CANNOT_ANSWER: no table in the schema matches the question"

    where, used = _filters(question, q, t)
    where_sql = f" WHERE {' AND '.join(where)}" if where else ""

    agg = next((fn for fn, kws in _AGG if any(_has(q, k) for k in kws)), None)
    nums = [c for c in _numeric_cols(t) if c.name not in used]
    num_mentioned = [c for c in _mentioned(q, nums)]
    target = (num_mentioned or nums or [None])[0]
    distinct = _has(q, "unique") or _has(q, "distinct")

    group_col = None
    gm = re.search(r"\b(?:per|by|for each|each|grouped by)\s+(.*)$", q)
    if gm:
        tail = gm.group(1)
        # "sorted by X" is an ordering, not a grouping
        if not re.search(r"\b(sorted by|order by|ordered by)\s*$", q[: gm.start()] + "by "):
            for c in t.columns:
                if any(_has(tail, f) for f in _forms(c.name)) and c.name != getattr(target, "name", None):
                    group_col = c
                    break

    top = re.search(r"\b(top|first|bottom|lowest|highest)\s+(\d+)\b", q)
    if top and not (agg and group_col):
        n = int(top.group(2))
        desc = not any(_has(q, w) for w in _ASC_WORDS)
        by = target or (_numeric_cols(t) or [None])[0]
        order = f" ORDER BY {_q(by.name)} {'DESC' if desc else 'ASC'}" if by else ""
        return f"SELECT * FROM {_q(t.name)}{where_sql}{order} LIMIT {n}"

    # Single-record superlative: "which employee has the highest salary?"
    # (a row, not MAX(salary)) — unless an explicit average/total was asked.
    superlative_row = (
        re.match(r"\s*(who|which)\b", q)
        and ("average" not in q and "total" not in q and "sum" not in q)
        and target is not None
        and (any(_has(q, w) for w in _DESC_WORDS) or any(_has(q, w) for w in _ASC_WORDS))
        and num_mentioned
        and not group_col
    )
    if superlative_row:
        desc = any(_has(q, w) for w in _DESC_WORDS)
        return (f"SELECT * FROM {_q(t.name)}{where_sql} "
                f"ORDER BY {_q(target.name)} {'DESC' if desc else 'ASC'} LIMIT 1")

    # Explicit sorting without aggregation: "list employees sorted by salary descending"
    sm = re.search(r"\b(?:sorted by|order by|ordered by)\s+(.+)$", q)
    if sm and not agg and not group_col:
        tail_cols = _mentioned(sm.group(1), t.columns)
        if tail_cols:
            desc = any(_has(q, w) for w in ("descending", "desc", "highest", "largest", "biggest"))
            return f"SELECT * FROM {_q(t.name)}{where_sql} ORDER BY {_q(tail_cols[0].name)} {'DESC' if desc else 'ASC'}"

    # Bare "orders per status" (plural table name first) implies a count by group.
    bare_group = (group_col is not None and not agg
                  and any(re.match(rf"\s*(?:the\s+)?{re.escape(f)}\s+(per|by)\b", q) for f in _forms(t.name)))

    if agg == "count" or bare_group:
        if group_col:
            g = _q(group_col.name)
            return f"SELECT {g}, COUNT(*) AS count FROM {_q(t.name)}{where_sql} GROUP BY {g}"
        if distinct:
            mentioned = _mentioned(q, [c for c in t.columns if not c.primary_key])
            fk_cols = [c for c in t.columns if c.references]
            col = (mentioned or fk_cols or [c for c in t.columns if not c.primary_key] or [None])[0]
            if col is not None:
                return f"SELECT COUNT(DISTINCT {_q(col.name)}) AS count FROM {_q(t.name)}{where_sql}"
        return f"SELECT COUNT(*) AS count FROM {_q(t.name)}{where_sql}"
    if agg and target:
        expr = f"{agg}({_q(target.name)})"
        alias = f"{agg.lower()}_{target.name}"
        if group_col:
            g = _q(group_col.name)
            return f"SELECT {g}, {expr} AS {alias} FROM {_q(t.name)}{where_sql} GROUP BY {g}"
        return f"SELECT {expr} AS {alias} FROM {_q(t.name)}{where_sql}"

    return f"SELECT * FROM {_q(t.name)}{where_sql} LIMIT 50"


class OfflineLLM(BaseLLM):
    name = "offline"

    def generate(self, prompt: Prompt) -> str:
        if prompt.schema is None or prompt.schema.kind != "sql":
            return "```sql\n-- CANNOT_ANSWER: offline mode supports SQL databases only\n```"
        return f"```sql\n{translate(prompt.question, prompt.schema)}\n```"
