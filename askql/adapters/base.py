from __future__ import annotations

import base64
import datetime as dt
import decimal
from abc import ABC, abstractmethod

from ..schema import Schema


def jsonable(value):
    """Make a DB value JSON serialisable."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    return str(value)


class DatabaseAdapter(ABC):
    """One adapter per database family. Adding a new database = one subclass."""

    kind = "sql"  # "sql" | "document"
    dialect = "sql"

    @abstractmethod
    def get_schema(self, sample_rows: int = 0) -> Schema: ...

    @abstractmethod
    def validate(self, query: str) -> str:
        """Return a cleaned, safe query or raise UnsafeQueryError."""

    @abstractmethod
    def execute(
        self, query: str, limit: int = 100, timeout_s: float | None = None
    ) -> tuple[list[str], list[list], bool]:
        """Run a validated query. Returns (columns, rows, truncated).
        Raise QueryExecutionError for database-side failures and
        QueryTimeoutError when timeout_s is exceeded."""

    @abstractmethod
    def ping(self) -> None:
        """Cheap connectivity check; raise on failure (used by /ready)."""

    def close(self) -> None:  # pragma: no cover
        pass
