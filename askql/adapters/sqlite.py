"""SQLite adapter (stdlib only - no extra dependencies)."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from ..errors import QueryExecutionError, QueryTimeoutError
from ..safety import validate_sql
from ..schema import Column, Schema, Table
from .base import DatabaseAdapter, jsonable


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class SQLiteAdapter(DatabaseAdapter):
    kind = "sql"
    dialect = "sqlite"

    def __init__(self, path: str):
        self.path = path
        if path == ":memory:":
            self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            if not Path(path).exists():
                raise FileNotFoundError(f"SQLite database not found: {path}")
            # mode=ro: the OS-level handle itself cannot write.
            self.conn = sqlite3.connect(
                f"file:{Path(path).resolve()}?mode=ro", uri=True, check_same_thread=False
            )
        self.conn.execute("PRAGMA query_only = ON")
        self._lock = threading.Lock()  # one shared connection; serialise access

    def get_schema(self, sample_rows: int = 0) -> Schema:
        tables: list[Table] = []
        names = [
            r[0]
            for r in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for name in names:
            fks = {
                r[3]: f"{r[2]}.{r[4]}"
                for r in self.conn.execute(f"PRAGMA foreign_key_list({_quote(name)})")
            }
            cols = [
                Column(r[1], r[2] or "", bool(r[5]), fks.get(r[1]))
                for r in self.conn.execute(f"PRAGMA table_info({_quote(name)})")
            ]
            table = Table(name, cols)
            if sample_rows > 0:
                cur = self.conn.execute(f"SELECT * FROM {_quote(name)} LIMIT {int(sample_rows)}")
                heads = [d[0] for d in cur.description]
                table.sample_rows = [dict(zip(heads, map(jsonable, row))) for row in cur]
                # Distinct values for low-cardinality text columns (<=20):
                # helps the model copy literals exactly ('shipped', not 'Shipped').
                for c in cols:
                    typ = c.type.lower()
                    if c.primary_key or not any(k in typ for k in ("char", "text", "clob")):
                        continue
                    try:
                        vals = [r[0] for r in self.conn.execute(
                            f"SELECT DISTINCT {_quote(c.name)} FROM {_quote(name)} LIMIT 21")]
                    except Exception:
                        continue
                    if 0 < len(vals) < 21:
                        hints = [jsonable(v) for v in vals if v is not None]
                        if hints:
                            table.value_hints[c.name] = hints
            tables.append(table)
        return Schema("sql", self.dialect, tables)

    def validate(self, query: str) -> str:
        return validate_sql(query)

    def execute(self, query: str, limit: int = 100, timeout_s: float | None = None):
        timed_out = False
        with self._lock:
            if timeout_s:
                deadline = time.monotonic() + timeout_s

                def _check():
                    nonlocal timed_out
                    if time.monotonic() > deadline:
                        timed_out = True
                        return 1  # non-zero aborts the statement
                    return 0

                self.conn.set_progress_handler(_check, 10000)
            try:
                cur = self.conn.execute(query)
                rows = cur.fetchmany(limit + 1)
                cols = [d[0] for d in cur.description or []]
            except sqlite3.Error as e:
                if timed_out:
                    raise QueryTimeoutError(f"Query exceeded {timeout_s}s and was cancelled.") from e
                raise QueryExecutionError(str(e)) from e
            finally:
                self.conn.set_progress_handler(None, 0)
        truncated = len(rows) > limit
        return cols, [[jsonable(v) for v in r] for r in rows[:limit]], truncated

    def ping(self) -> None:
        with self._lock:
            self.conn.execute("SELECT 1").fetchone()

    def close(self) -> None:
        self.conn.close()
