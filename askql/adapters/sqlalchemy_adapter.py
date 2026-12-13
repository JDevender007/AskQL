"""Generic adapter for every SQL database SQLAlchemy supports:
PostgreSQL, MySQL/MariaDB, SQL Server, Oracle, Snowflake, BigQuery, ...

Needs `pip install sqlalchemy` plus the driver for your database
(psycopg2-binary, pymysql, pyodbc, ...).
"""
from __future__ import annotations

from ..errors import AskQLError, QueryExecutionError, QueryTimeoutError
from ..safety import validate_sql
from ..schema import Column, Schema, Table
from .base import DatabaseAdapter, jsonable

_READ_ONLY_TX = {
    "postgresql": "SET TRANSACTION READ ONLY",
    "mysql": "SET TRANSACTION READ ONLY",
    "mariadb": "SET TRANSACTION READ ONLY",
}


class SQLAlchemyAdapter(DatabaseAdapter):
    kind = "sql"

    def __init__(self, url: str):
        try:
            from sqlalchemy import create_engine
        except ImportError as e:
            raise AskQLError(
                "SQLAlchemy is required for this database: pip install sqlalchemy "
                "and the driver for your database."
            ) from e
        self.engine = create_engine(url, pool_pre_ping=True)
        self.dialect = self.engine.dialect.name

    def get_schema(self, sample_rows: int = 0) -> Schema:
        from sqlalchemy import inspect, text

        insp = inspect(self.engine)
        names = insp.get_table_names() + insp.get_view_names()
        tables = []
        for name in sorted(names):
            pk = set(insp.get_pk_constraint(name).get("constrained_columns") or [])
            fks = {}
            for fk in insp.get_foreign_keys(name):
                for local, remote in zip(fk["constrained_columns"], fk["referred_columns"]):
                    fks[local] = f"{fk['referred_table']}.{remote}"
            cols = [
                Column(c["name"], str(c["type"]), c["name"] in pk, fks.get(c["name"]))
                for c in insp.get_columns(name)
            ]
            table = Table(name, cols)
            if sample_rows > 0:
                preparer = insp.bind.dialect.identifier_preparer
                with self.engine.connect() as conn:
                    res = conn.execute(text(f'SELECT * FROM "{name}" LIMIT {int(sample_rows)}'))
                    table.sample_rows = [
                        {k: jsonable(v) for k, v in row._mapping.items()} for row in res
                    ]
                    # Distinct values for low-cardinality text columns (<=20),
                    # mirroring the SQLite adapter's value hints.
                    for c in cols:
                        typ = c.type.lower()
                        if c.primary_key or not any(k in typ for k in ("char", "text", "clob", "string")):
                            continue
                        try:
                            vals = [r[0] for r in conn.execute(text(
                                f"SELECT DISTINCT {preparer.quote(c.name)} "
                                f"FROM {preparer.quote(name)} LIMIT 21"))]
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
        from sqlalchemy import text
        from sqlalchemy.exc import SQLAlchemyError

        try:
            with self.engine.connect() as conn:
                stmt = _READ_ONLY_TX.get(self.dialect)
                if stmt:
                    conn.execute(text(stmt))
                if timeout_s:
                    ms = int(timeout_s * 1000)
                    if self.dialect == "postgresql":
                        conn.execute(text(f"SET LOCAL statement_timeout = {ms}"))
                    elif self.dialect in ("mysql", "mariadb"):
                        conn.execute(text(f"SET SESSION max_execution_time = {ms}"))
                try:
                    res = conn.execute(text(query))
                    cols = list(res.keys())
                    rows = res.fetchmany(limit + 1)
                finally:
                    conn.rollback()  # nothing is ever committed
        except SQLAlchemyError as e:
            msg = str(getattr(e, "orig", e))
            if "statement timeout" in msg or "max_execution_time" in msg or "maximum statement execution time" in msg:
                raise QueryTimeoutError(f"Query exceeded {timeout_s}s and was cancelled.") from e
            raise QueryExecutionError(msg) from e
        truncated = len(rows) > limit
        return cols, [[jsonable(v) for v in r] for r in rows[:limit]], truncated

    def ping(self) -> None:
        from sqlalchemy import text

        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()
