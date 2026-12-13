"""Lightweight ML helpers (no third-party dependencies, fully offline).

These classic-IR techniques measurably improve translation accuracy without
the operational cost of a neural model:

- TF-IDF cosine similarity for schema linking (picking the right table /
  column for a question) and for retrieving verified examples.
- Fuzzy literal snapping: map a user-typed value ("shiped") to the closest
  actual column value ("shipped") from the schema's value hints.

A fine-tuned sequence-to-sequence DL model (e.g. T5/CodeT5 on Spider) is
the heavier-weight alternative; it needs multi-GB weights, a GPU for
sensible latency, and hundreds of in-domain training pairs to beat the
LLM providers AskQL already supports, so it is deliberately not a default
dependency here. See docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from difflib import SequenceMatcher

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def tfidf_scores(query: str, documents: list[str]) -> list[float]:
    """Cosine similarity between the query and each document, TF-IDF weighted.

    Rare terms (high IDF) count more than ubiquitous ones, which is exactly
    what schema linking and example retrieval need: "salary" in one table
    outweighs "employees" everywhere.
    """
    if not documents:
        return []
    doc_tokens = [tokenize(d) for d in documents]
    n = len(documents)
    df: Counter = Counter()
    for toks in doc_tokens:
        for tok in set(toks):
            df[tok] += 1

    def idf(tok: str) -> float:
        return math.log((n + 1) / (df.get(tok, 0) + 1)) + 1.0

    def vector(toks: list[str]) -> dict[str, float]:
        counts = Counter(toks)
        return {t: c * idf(t) for t, c in counts.items()}

    def norm(v: dict[str, float]) -> float:
        return math.sqrt(sum(x * x for x in v.values())) or 1.0

    qv = vector(tokenize(query))
    qn = norm(qv)
    scores = []
    for toks in doc_tokens:
        dv = vector(toks)
        dot = sum(qv.get(t, 0.0) * w for t, w in dv.items())
        scores.append(dot / (qn * norm(dv)) if qv else 0.0)
    return scores


def best_fuzzy(value: str, candidates, threshold: float = 0.8):
    """Closest candidate to `value` (case-insensitive), or None if too far.

    Exact case-insensitive matches always win (returning the canonical
    stored spelling), then the highest SequenceMatcher ratio >= threshold.
    """
    if not value or not candidates:
        return None
    low = value.lower()
    best, best_ratio = None, 0.0
    for cand in candidates:
        s = str(cand)
        if s.lower() == low:
            return cand
        ratio = SequenceMatcher(None, low, s.lower()).ratio()
        if ratio > best_ratio:
            best, best_ratio = cand, ratio
    return best if best_ratio >= threshold else None
