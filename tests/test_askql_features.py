"""Tests for the AskQL rename + completed features."""
import json

import pytest

import askql
from askql import Ask2DBEngine, Ask2DBError, AskQLEngine, NL2QueryEngine
from askql.api import create_app
from askql.auth import KeyStore
from askql.cli import main as cli_main
from askql.config import Settings
from askql.errors import AskQLError, NL2QueryError


@pytest.fixture()
def api(make_service):
    svc = make_service(rate_limit_per_min=0)
    ks = KeyStore(svc.settings.keys_file)
    key = ks.create("viewer-user", "viewer")
    client = create_app(svc, keystore=ks).test_client()
    return client, {"Authorization": f"Bearer {key}"}, key


def test_rename_aliases_and_version():
    assert NL2QueryEngine is AskQLEngine
    assert NL2QueryError is AskQLError
    assert Ask2DBEngine is AskQLEngine     # Ask2DB-era name
    assert Ask2DBError is AskQLError
    assert askql.__version__ == "1.0.0"


def test_legacy_env_prefix_still_works(monkeypatch):
    monkeypatch.delenv("ASKQL_ROW_LIMIT", raising=False)
    monkeypatch.delenv("ASK2DB_ROW_LIMIT", raising=False)
    monkeypatch.setenv("NL2Q_ROW_LIMIT", "7")          # oldest (NL2Query-era) name
    assert Settings.from_env().row_limit == 7
    monkeypatch.setenv("ASK2DB_ROW_LIMIT", "8")        # middle (Ask2DB-era) name wins over NL2Q_
    assert Settings.from_env().row_limit == 8
    monkeypatch.setenv("ASKQL_ROW_LIMIT", "9")         # new name wins over both
    assert Settings.from_env().row_limit == 9


def test_version_endpoint_is_public(api):
    client, _, _ = api
    r = client.get("/version")
    assert r.status_code == 200 and r.json == {"name": "AskQL", "version": "1.0.0"}


def test_ask_csv_format(api):
    client, h, _ = api
    r = client.post("/ask", json={"question": "how many orders", "format": "csv"}, headers=h)
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert r.get_data(as_text=True).strip().splitlines() == ["count", "60"]
    assert r.headers["X-Row-Count"] == "1"
    bad = client.post("/ask", json={"question": "how many orders", "format": "xml"}, headers=h)
    assert bad.status_code == 400 and bad.json["error_code"] == "bad_request"


def test_legacy_api_key_prefix_works_over_http(api):
    client, _, key = api
    for prefix in ("ask2db_", "nlq_"):  # both pre-AskQL key eras still verify (same secret)
        legacy = prefix + key[len("askql_"):]
        r = client.post("/ask", json={"question": "how many orders"},
                        headers={"Authorization": f"Bearer {legacy}"})
        assert r.status_code == 200, prefix


def test_schema_json_format(api):
    client, h, _ = api
    r = client.get("/schema?format=json", headers=h)
    assert r.status_code == 200
    tables = {t["name"] for t in r.json["schema"]["tables"]}
    assert "orders" in tables and "email" not in json.dumps(r.json["schema"])  # viewer view


def test_cli_version_json_and_schema_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for k, v in {"ASKQL_AUDIT_DB": str(tmp_path / "a.db"), "ASKQL_POLICY_FILE": "",
                 "ASKQL_DATABASE_URL": "sqlite:///demo.db",
                 "ASKQL_KEYS_FILE": str(tmp_path / "k.json")}.items():
        monkeypatch.setenv(k, v)
    assert cli_main(["version"]) == 0 and "AskQL 1.0.0" in capsys.readouterr().out
    assert cli_main(["init-demo"]) == 0
    capsys.readouterr()  # discard "Created demo.db"
    assert cli_main(["ask", "how many orders", "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["ok"] and d["rows"] == [[60]]
    assert cli_main(["schema", "--json"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert {t["name"] for t in s["tables"]} == {"employees", "departments", "customers", "orders"}
