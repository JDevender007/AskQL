"""Completion tests: adapters actually executed, Excel import, key expiry, audit purge."""
import json
import sqlite3
import time

import pytest

from askql.auth import KeyStore
from askql.cli import main as cli_main
from askql.errors import QueryExecutionError, UnsafeQueryError
from askql.importer import import_file
from askql.store import Store


# ---- SQLAlchemy adapter (real execution against a SQLite file)--------------
def test_sqlalchemy_adapter_end_to_end(db_path):
    pytest.importorskip("sqlalchemy")
    from askql.adapters.sqlalchemy_adapter import SQLAlchemyAdapter
    from askql.engine import AskQLEngine
    from askql.llm.offline import OfflineLLM

    ad = SQLAlchemyAdapter(f"sqlite:///{db_path}")
    try:
        ad.ping()
        schema = ad.get_schema()
        assert ad.dialect == "sqlite"
        assert set(schema.table_names()) == {"employees", "departments", "customers", "orders"}
        assert len(ad.get_schema(sample_rows=2).tables[0].sample_rows) == 2
        cols, rows, truncated = ad.execute("SELECT COUNT(*) AS n FROM employees")
        assert cols == ["n"] and rows == [[20]] and not truncated
        _, rows, truncated = ad.execute("SELECT * FROM employees", limit=5)
        assert len(rows) == 5 and truncated
        with pytest.raises(UnsafeQueryError):
            ad.validate("DELETE FROM employees")
        with pytest.raises(QueryExecutionError):
            ad.execute("SELECT nope FROM employees")
        result = AskQLEngine(ad, OfflineLLM()).ask("how many employees are there")
        assert result.to_dict()["ok"] and result.rows == [[20]]
    finally:
        ad.close()


# ---- MongoDB adapter (in-memory fake DB; no server needed)-------------------
class _FakeCursor(list):
    def limit(self, n):
        return _FakeCursor(self[:n])

    def sort(self, _spec):
        return self

    def max_time_ms(self, _ms):
        return self


class _FakeCollection:
    DOCS = [
        {"_id": 1, "status": "shipped", "amount": 10},
        {"_id": 2, "status": "pending", "amount": 5},
        {"_id": 3, "status": "shipped", "amount": 20},
    ]

    def find(self, filt=None, _proj=None):
        return _FakeCursor([d for d in self.DOCS
                            if not filt or all(d.get(k) == v for k, v in filt.items())])

    def aggregate(self, _pipeline, **_kw):
        return _FakeCursor([{"status": "shipped", "n": 2}])


class _FakeDB:
    def list_collection_names(self):
        return ["orders"]

    def __getitem__(self, _name):
        return _FakeCollection()


def test_mongo_adapter_with_fake_db():
    pytest.importorskip("pymongo")
    from askql.adapters.mongo import MongoAdapter

    m = MongoAdapter("mongodb://localhost:27017/shopdb")  # lazy client: no connection yet
    try:
        m.db = _FakeDB()
        schema = m.get_schema()
        assert schema.kind == "document" and schema.tables[0].name == "orders"
        assert {c.name for c in schema.tables[0].columns} == {"_id", "status", "amount"}
        ok = m.validate('{"collection": "orders", "operation": "find", "filter": {"status": "shipped"}}')
        assert json.loads(ok)["collection"] == "orders"
        with pytest.raises(UnsafeQueryError):
            m.validate('{"collection": "orders", "operation": "aggregate", "pipeline": [{"$out": "x"}]}')
        with pytest.raises(UnsafeQueryError):
            m.validate('{"collection": "secrets", "operation": "find"}')
        cols, rows, truncated = m.execute(
            '{"collection": "orders", "operation": "find", "filter": {"status": "shipped"}}')
        assert sorted(cols) == ["_id", "amount", "status"] and len(rows) == 2 and not truncated
        _, agg_rows, _ = m.execute('{"collection": "orders", "operation": "aggregate", "pipeline": []}')
        assert agg_rows == [[2, "shipped"]] or agg_rows == [["shipped", 2]] or set(agg_rows[0]) == {2, "shipped"}
    finally:
        m.close()


# ---- Excel import -------------------------------------------------------------
def test_excel_import(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("openpyxl")
    xlsx = tmp_path / "sales.xlsx"
    pd.DataFrame({"City Name": ["A", "B"], "Amount ($)": [1.5, 2.5]}).to_excel(xlsx, index=False)
    table, n = import_file(str(xlsx), str(tmp_path / "x.db"))
    assert (table, n) == ("sales", 2)
    conn = sqlite3.connect(tmp_path / "x.db")
    try:
        rows = conn.execute(f'SELECT city_name, amount FROM "{table}" ORDER BY city_name').fetchall()
    finally:
        conn.close()
    assert rows == [("A", 1.5), ("B", 2.5)]


# ---- key expiry -----------------------------------------------------------------
def test_key_expiry(tmp_path):
    path = str(tmp_path / "k.json")
    ks = KeyStore(path)
    key = ks.create("alice", "analyst", expires_days=30)
    assert ks.verify(key) is not None
    entry = ks.list()[0]
    assert entry["expires_at"] > time.time() and entry["expired"] is False
    # hand-expire the stored key (as if 31 days passed) and re-read from disk
    data = json.loads((tmp_path / "k.json").read_text())
    data["keys"][0]["expires_at"] = int(time.time()) - 1
    (tmp_path / "k.json").write_text(json.dumps(data))
    ks2 = KeyStore(path)
    assert ks2.verify(key) is None
    assert ks2.list()[0]["expired"] is True
    # keys without expiry never expire; invalid durations are rejected
    plain = ks2.create("bob", "viewer")
    assert ks2.verify(plain) is not None and "expires_at" not in ks2.list()[-1]
    with pytest.raises(ValueError):
        ks2.create("zed", "viewer", expires_days=0)


# ---- audit purge (store + CLI) ----------------------------------------------------
def test_audit_purge_store_and_cli(tmp_path, monkeypatch, capsys):
    audit_db = str(tmp_path / "audit.db")
    store = Store(audit_db)
    store.record(request_id="old1", user="u", question="q", status="ok")
    store.record(request_id="new1", user="u", question="q", status="ok")
    conn = sqlite3.connect(audit_db)
    conn.execute("UPDATE audit SET ts = ? WHERE request_id = 'old1'", (time.time() - 40 * 86400,))
    conn.commit(); conn.close()

    monkeypatch.setenv("ASKQL_AUDIT_DB", audit_db)
    assert cli_main(["audit", "purge", "--days", "0"]) == 2       # refuses absurd retention
    assert cli_main(["audit", "purge", "--days", "30"]) == 0
    assert "Purged 1" in capsys.readouterr().out
    assert cli_main(["audit", "stats"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["requests"] == 1                                  # only the fresh row remains
    assert Store(audit_db).get("new1") is not None and Store(audit_db).get("old1") is None


def test_missing_database_is_503_not_500(tmp_path):
    from askql.api import create_app
    from askql.config import Settings

    settings = Settings(database_url=f"sqlite:///{tmp_path}/missing.db", audit_db=str(tmp_path / "a.db"),
                        keys_file=str(tmp_path / "k.json"), policy_file=None,
                        auth_enabled=False, rate_limit_per_min=0)
    client = create_app(settings=settings).test_client()
    assert client.get("/ready").status_code == 503
    r = client.post("/ask", json={"question": "how many orders"})
    assert r.status_code == 503 and r.json["error_code"] == "unavailable"


def test_cli_keys_create_with_expiry(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ASKQL_KEYS_FILE", str(tmp_path / "k.json"))
    monkeypatch.setenv("ASKQL_AUDIT_DB", str(tmp_path / "a.db"))
    monkeypatch.setenv("ASKQL_POLICY_FILE", "")
    assert cli_main(["keys", "create", "--user", "zed", "--role", "viewer", "--expires-days", "7"]) == 0
    out = capsys.readouterr().out
    assert "askql_" in out
    data = json.loads((tmp_path / "k.json").read_text())
    assert data["keys"][0]["expires_at"] > time.time()
    assert cli_main(["keys", "create", "--user", "zed", "--role", "viewer", "--expires-days", "0"]) == 2
    assert cli_main(["keys", "list"]) == 0 and "active" in capsys.readouterr().out
