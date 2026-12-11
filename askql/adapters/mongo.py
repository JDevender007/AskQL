"""MongoDB adapter (NoSQL example). Needs `pip install pymongo`.

The LLM emits a JSON query spec instead of SQL:
  {"collection": "orders", "operation": "find",
   "filter": {"status": "shipped"}, "projection": {"_id": 0},
   "sort": {"amount": -1}}
  {"collection": "orders", "operation": "aggregate",
   "pipeline": [{"$group": {"_id": "$status", "n": {"$sum": 1}}}]}
"""
from __future__ import annotations

import json

from ..errors import AskQLError, QueryExecutionError, QueryTimeoutError
from ..safety import validate_mongo
from ..schema import Column, Schema, Table
from .base import DatabaseAdapter, jsonable


class MongoAdapter(DatabaseAdapter):
    kind = "document"
    dialect = "mongodb"

    def __init__(self, url: str):
        try:
            import pymongo
        except ImportError as e:
            raise AskQLError("pip install pymongo to use MongoDB.") from e
        self.client = pymongo.MongoClient(url, serverSelectionTimeoutMS=5000)
        db = pymongo.uri_parser.parse_uri(url).get("database")
        if not db:
            raise AskQLError("MongoDB URL must include a database name: mongodb://host/dbname")
        self.db = self.client[db]

    def get_schema(self, sample_rows: int = 0) -> Schema:
        tables = []
        for name in sorted(self.db.list_collection_names()):
            docs = list(self.db[name].find().limit(20))  # infer fields from a sample
            fields: dict[str, str] = {}
            for d in docs:
                for k, v in d.items():
                    fields.setdefault(k, type(v).__name__)
            table = Table(name, [Column(k, t, k == "_id") for k, t in fields.items()])
            if sample_rows > 0:
                table.sample_rows = [jsonable(d) for d in docs[:sample_rows]]
            tables.append(table)
        return Schema("document", self.dialect, tables)

    def validate(self, query: str) -> str:
        return validate_mongo(query, self.db.list_collection_names())

    def execute(self, query: str, limit: int = 100, timeout_s: float | None = None):
        spec = json.loads(query)
        coll = self.db[spec["collection"]]
        ms = int(timeout_s * 1000) if timeout_s else None
        try:
            if spec.get("operation", "find") == "aggregate":
                kw = {"maxTimeMS": ms} if ms else {}
                cursor = coll.aggregate(spec.get("pipeline", []) + [{"$limit": limit + 1}], **kw)
            else:
                cursor = coll.find(spec.get("filter", {}), spec.get("projection"))
                if spec.get("sort"):
                    cursor = cursor.sort(list(spec["sort"].items()))
                cursor = cursor.limit(limit + 1)
                if ms:
                    cursor = cursor.max_time_ms(ms)
            docs = [jsonable(d) for d in cursor]
        except Exception as e:  # pymongo raises many error types
            if "time limit" in str(e).lower() or e.__class__.__name__ == "ExecutionTimeout":
                raise QueryTimeoutError(f"Query exceeded {timeout_s}s and was cancelled.") from e
            raise QueryExecutionError(str(e)) from e
        truncated = len(docs) > limit
        docs = docs[:limit]
        cols = sorted({k for d in docs for k in d})
        return cols, [[d.get(c) for c in cols] for d in docs], truncated

    def ping(self) -> None:
        self.client.admin.command("ping")

    def close(self) -> None:
        self.client.close()
