"""Persistent audit log, user feedback, and verified-example memory (SQLite).

Audit rows record WHO asked WHAT, the query that ran and the outcome - but
never the returned data. Treat the file as sensitive: questions can contain
business or personal information. Apply your own retention policy
(`purge_audit(days)`)."""
from __future__ import annotations

import re
import sqlite3
import threading
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL, request_id TEXT UNIQUE, user TEXT, role TEXT,
    question TEXT, query TEXT, status TEXT, error_code TEXT, error TEXT,
    rows INTEGER, attempts INTEGER, duration_ms REAL, cached INTEGER, llm TEXT);
CREATE INDEX IF NOT EXISTS audit_user_ts ON audit(user, ts);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, request_id TEXT, user TEXT, verdict TEXT);
CREATE TABLE IF NOT EXISTS examples (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, question TEXT, query TEXT, user TEXT,
    UNIQUE(question, query));
"""
_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


class Store:
    def __init__(self, path: str = "audit.db"):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)

    # -- audit ------------------------------------------------------------
    def record(self, **f) -> None:
        cols = ("request_id", "user", "role", "question", "query", "status", "error_code",
                "error", "rows", "attempts", "duration_ms", "cached", "llm")
        with self._lock:
            self._conn.execute(
                f"INSERT OR REPLACE INTO audit(ts,{','.join(cols)}) VALUES (?,{','.join('?' * len(cols))})",
                (time.time(), *[f.get(c) for c in cols]),
            )
            self._conn.commit()

    def recent(self, limit: int = 50, user: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM audit", []
        if user:
            sql += " WHERE user = ?"
            args.append(user)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(limit, 500)))
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args)]

    def get(self, request_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM audit WHERE request_id = ?", (request_id,)).fetchone()
        return dict(row) if row else None

    def purge_audit(self, older_than_days: int) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM audit WHERE ts < ?", (time.time() - older_than_days * 86400,))
            self._conn.commit()
            return cur.rowcount

    # -- feedback / verified examples ----------------------------------
    def add_feedback(self, request_id: str, user: str, verdict: str) -> bool:
        """Store feedback. An 'up' on a successful request promotes it to a
        verified example. Returns False if the request is unknown."""
        row = self.get(request_id)
        if not row:
            return False
        with self._lock:
            self._conn.execute(
                "INSERT INTO feedback(ts,request_id,user,verdict) VALUES (?,?,?,?)",
                (time.time(), request_id, user, verdict),
            )
            if verdict == "up" and row["status"] == "ok" and row["query"]:
                self._conn.execute(
                    "INSERT OR IGNORE INTO examples(ts,question,query,user) VALUES (?,?,?,?)",
                    (time.time(), row["question"], row["query"], user),
                )
            elif verdict == "down" and row["query"]:
                self._conn.execute(
                    "DELETE FROM examples WHERE question = ? AND query = ?", (row["question"], row["query"])
                )
            self._conn.commit()
        return True

    def similar_examples(self, question: str, k: int = 3, min_score: float = 0.35) -> list[tuple[str, str]]:
        """Top-k verified examples for a question.

        Blends word-overlap (Jaccard) with TF-IDF cosine similarity over
        the example corpus: rare discriminating terms ("salary", "status")
        outweigh words that appear in almost every question ("how many").
        """
        from .ml import tfidf_scores

        qw = _words(question)
        if not qw:
            return []
        with self._lock:
            rows = self._conn.execute("SELECT question, query FROM examples ORDER BY id DESC LIMIT 1000").fetchall()
        if not rows:
            return []
        sims = tfidf_scores(question, [r["question"] for r in rows])
        scored = []
        for r, sim in zip(rows, sims):
            ew = _words(r["question"])
            jaccard = len(qw & ew) / len(qw | ew) if ew else 0
            score = 0.5 * jaccard + 0.5 * sim
            if score >= min_score:
                scored.append((score, r["question"], r["query"]))
        scored.sort(reverse=True)
        return [(q, a) for _, q, a in scored[:k]]

    def stats(self) -> dict:
        with self._lock:
            c = self._conn.execute(
                "SELECT COUNT(*) n, SUM(status='ok') ok, AVG(duration_ms) avg_ms FROM audit"
            ).fetchone()
            ex = self._conn.execute("SELECT COUNT(*) FROM examples").fetchone()[0]
        return {"requests": c["n"], "ok": c["ok"] or 0, "avg_ms": round(c["avg_ms"] or 0, 1), "examples": ex}
