"""Offline, rule-based translator: no API key, no network.

It only understands simple single-table questions (counts, averages, sums,
min/max, top-N, one-column filters, group-by). It exists so the project runs
end-to-end out of the box and so tests are deterministic. Use a real LLM
provider for joins and anything non-trivial.
"""
from __future__ import annotations

import re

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


def _q(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_]\w*", name) else '"' + name.replace('"', '""') + '"'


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
    best, best_score = None, 0
    for t in schema.tables:
        score = sum(2 for f in _forms(t.name) if _has(q, f))
        score += sum(1 for c in t.columns if _has(q, c.name.lower().replace("_", " ")))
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


def _mentioned(q: str, cols):
    found = [(q.find(c.name.lower().replace("_", " ")), c) for c in cols if _has(q, c.name.lower().replace("_", " "))]
    return [c for _, c in sorted(found, key=lambda x: x[0])]


def translate(question: str, schema: Schema) -> str:
    q = question.lower().strip().rstrip("?.!")
    t = _pick_table(q, schema)
    if t is None:
        return "-- CANNOT_ANSWER: no table in the schema matches the question"

    where, used = [], set()
    for c in t.columns:
        name = re.escape(c.name.lower().replace("_", " "))
        m = re.search(rf"\b{name}\s*(?:is\s+)?(greater than|more than|above|over|>|less than|below|under|<)\s*(-?\d+(?:\.\d+)?)", q)
        if m:
            op = ">" if m.group(1) in ("greater than", "more than", "above", "over", ">") else "<"
            where.append(f"{_q(c.name)} {op} {m.group(2)}")
            used.add(c.name)
            continue
        m = re.search(rf"\b{name}\s*(?:is|=|==|equals|:)\s*'?([\w\-\.]+(?: [A-Z][\w\-]*)*)'?", question.strip().rstrip("?.!"), re.I)
        if m:
            val = m.group(1).replace("'", "''")
            num = re.fullmatch(r"-?\d+(\.\d+)?", val)
            where.append(f"{_q(c.name)} = {val if num else repr(val)}")
            used.add(c.name)
    where_sql = f" WHERE {' AND '.join(where)}" if where else ""

    agg = next((fn for fn, kws in _AGG if any(_has(q, k) for k in kws)), None)
    nums = [c for c in _numeric_cols(t) if c.name not in used]
    num_mentioned = [c for c in _mentioned(q, nums)]
    target = (num_mentioned or nums or [None])[0]

    group_col = None
    gm = re.search(r"\b(?:per|by|for each|each|grouped by)\s+(.*)$", q)
    if gm and agg:
        tail = gm.group(1)
        for c in t.columns:
            if _has(tail, c.name.lower().replace("_", " ")) and c.name != getattr(target, "name", None):
                group_col = c
                break

    top = re.search(r"\b(top|first|bottom|lowest|highest)\s+(\d+)\b", q)
    if top and not (agg and group_col):
        n = int(top.group(2))
        desc = not any(_has(q, w) for w in _ASC_WORDS)
        by = target or (_numeric_cols(t) or [None])[0]
        order = f" ORDER BY {_q(by.name)} {'DESC' if desc else 'ASC'}" if by else ""
        return f"SELECT * FROM {_q(t.name)}{where_sql}{order} LIMIT {n}"

    if agg == "count":
        if group_col:
            g = _q(group_col.name)
            return f"SELECT {g}, COUNT(*) AS count FROM {_q(t.name)}{where_sql} GROUP BY {g}"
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
