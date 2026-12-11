"""Execution-accuracy evaluation.

A case file is JSON: [{"question": "...", "gold_sql": "SELECT ..."}, ...]
A case passes when the model's query returns the same result set as the gold
query (order ignored unless the gold query has ORDER BY). This measures what
matters - correct *answers* - not whether the SQL text matches.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter

from .engine import AskQLEngine


def _norm(v):
    if isinstance(v, float):
        return round(v, 4)
    return v


def _rows(rows):
    return [tuple(_norm(v) for v in r) for r in rows]


def evaluate(engine: AskQLEngine, cases: list[dict]) -> dict:
    results, errors = [], Counter()
    for case in cases:
        q, gold = case["question"], case["gold_sql"]
        t0 = time.perf_counter()
        try:
            _, gold_rows, _ = engine.adapter.execute(engine.adapter.validate(gold), 10000)
        except Exception as e:  # a broken gold query is a test-set bug
            results.append({"question": q, "pass": False, "reason": f"bad gold_sql: {e}"})
            errors["bad_gold"] += 1
            continue
        res = engine.ask(q)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if res.error:
            errors[res.error_code or "error"] += 1
            results.append({"question": q, "pass": False, "reason": res.error, "query": res.query, "ms": ms})
            continue
        got, want = _rows(res.rows), _rows(gold_rows)
        ordered = re.search(r"\border\s+by\b", gold, re.I) is not None
        ok = got == want if ordered else Counter(got) == Counter(want)
        if not ok:
            errors["wrong_result"] += 1
        results.append({"question": q, "pass": ok, "query": res.query, "ms": ms,
                        "reason": None if ok else f"expected {len(want)} row(s), got {len(got)}"})
    passed = sum(r["pass"] for r in results)
    return {
        "total": len(results),
        "passed": passed,
        "accuracy": round(passed / len(results), 4) if results else 0.0,
        "errors": dict(errors),
        "avg_ms": round(sum(r.get("ms", 0) for r in results) / len(results), 1) if results else 0.0,
        "cases": results,
    }


def load_cases(path: str) -> list[dict]:
    data = json.loads(open(path, encoding="utf-8").read())
    if not isinstance(data, list) or not all("question" in c and "gold_sql" in c for c in data):
        raise ValueError("Case file must be a JSON list of {question, gold_sql} objects.")
    return data
