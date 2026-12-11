from __future__ import annotations

from urllib.parse import urlparse

from .base import DatabaseAdapter


def connect(url: str) -> DatabaseAdapter:
    """Pick the adapter from a database URL.

    sqlite:///path.db | sqlite:///:memory:   -> SQLiteAdapter (no extra deps)
    mongodb://host/db                         -> MongoAdapter (pymongo)
    anything else (postgresql://, mysql+pymysql://, mssql+pyodbc://, ...)
                                              -> SQLAlchemyAdapter
    """
    scheme = urlparse(url).scheme.split("+")[0].lower()
    if scheme == "sqlite":
        from .sqlite import SQLiteAdapter

        path = url.split("sqlite:///", 1)[1] if "sqlite:///" in url else ":memory:"
        return SQLiteAdapter(path or ":memory:")
    if scheme in {"mongodb", "mongodb+srv"}:
        from .mongo import MongoAdapter

        return MongoAdapter(url)
    from .sqlalchemy_adapter import SQLAlchemyAdapter

    return SQLAlchemyAdapter(url)


__all__ = ["DatabaseAdapter", "connect"]
