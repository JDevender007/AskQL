import json

import pytest

from askql.api import create_app
from askql.auth import KeyStore
from askql.cli import main as cli_main


@pytest.fixture()
def api(make_service, tmp_path):
    svc = make_service(rate_limit_per_min=5)
    ks = KeyStore(svc.settings.keys_file)
    keys = {r: ks.create(f"{r}-user", r) for r in ("viewer", "analyst", "admin")}
    client = create_app(svc, keystore=ks).test_client()
    h = lambda role: {"Authorization": f"Bearer {keys[role]}"}  # noqa: E731
    return client, h, svc


def test_public_endpoints(api):
    client, _, _ = api
    assert client.get("/health").json == {"status": "ok"}
    assert client.get("/ready").json == {"status": "ready"}
    assert client.get("/openapi.json").json["paths"]["/ask"]
    r = client.get("/")
    assert r.status_code == 200 and "Content-Security-Policy" in r.headers
    assert "X-Request-ID" in r.headers and r.headers["X-Content-Type-Options"] == "nosniff"


def test_auth_required(api):
    client, _, _ = api
    r = client.post("/ask", json={"question": "how many orders"})
    assert r.status_code == 401 and r.json["error_code"] == "unauthorized"
    assert r.headers["WWW-Authenticate"] == "Bearer"
    bad = client.post("/ask", json={"question": "x"}, headers={"Authorization": "Bearer askql_abc.def"})
    assert bad.status_code == 401
    # X-API-Key header works too
    assert client.get("/schema", headers={"X-API-Key": "askql_nope.nope"}).status_code == 401


def test_ask_roundtrip_and_request_id(api):
    client, h, _ = api
    r = client.post("/ask", json={"question": "how many orders"},
                    headers={**h("viewer"), "X-Request-ID": "trace-123"})
    assert r.status_code == 200 and r.json["rows"] == [[60]] and r.json["request_id"] == "trace-123"
    assert r.headers["X-Request-ID"] == "trace-123" and r.headers["Cache-Control"] == "no-store"
    spoof = client.post("/ask", json={"question": "how many orders"},
                        headers={**h("viewer"), "X-Request-ID": "bad id <script>"})
    assert spoof.json["request_id"] != "bad id <script>" and "<" not in spoof.headers["X-Request-ID"]


def test_validation_errors(api):
    client, h, _ = api
    assert client.post("/ask", json={}, headers=h("viewer")).status_code == 400
    assert client.post("/ask", json={"question": 5}, headers=h("viewer")).status_code == 400
    assert client.post("/ask", data="not json", headers=h("viewer")).status_code == 400
    assert client.post("/ask", json={"question": "hi", "session_id": "../etc"}, headers=h("viewer")).status_code == 400
    assert client.post("/ask", json={"question": "x" * 20000}, headers=h("viewer")).status_code == 413
    assert client.get("/nope").json["error_code"] == "not_found"
    assert client.put("/ask").status_code == 405


def test_error_code_to_status_mapping(api):
    client, h, _ = api
    r = client.post("/ask", json={"question": "weather on mars"}, headers=h("analyst"))
    assert r.status_code == 422 and r.json["error_code"] == "cannot_answer"


def test_rbac_on_admin_endpoints(api):
    client, h, _ = api
    for path in ("/audit", "/metrics"):
        assert client.get(path, headers=h("analyst")).status_code == 403
        assert client.get(path, headers=h("viewer")).status_code == 403
    assert client.post("/admin/refresh-schema", headers=h("analyst")).status_code == 403
    assert client.get("/audit", headers=h("admin")).json["stats"]["requests"] >= 0
    assert client.post("/admin/refresh-schema", headers=h("admin")).json["tables"] == 4


def test_pii_masked_over_http(api):
    client, h, _ = api
    v = client.post("/ask", json={"question": "show customers"}, headers=h("viewer")).json
    assert v["masked_columns"] and all(r[v["columns"].index("email")] == "***" for r in v["rows"])
    a = client.post("/ask", json={"question": "show customers"}, headers=h("admin")).json
    assert "@" in a["rows"][0][a["columns"].index("email")]
    assert "email" not in client.get("/schema", headers=h("viewer")).json["schema"]


def test_rate_limit(api):
    client, h, _ = api
    codes = [client.post("/ask", json={"question": "how many orders"}, headers=h("viewer")).status_code
             for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    r = client.post("/ask", json={"question": "how many orders"}, headers=h("viewer"))
    assert int(r.headers["Retry-After"]) >= 1 and r.json["error_code"] == "rate_limited"
    # another key has its own budget
    assert client.post("/ask", json={"question": "how many orders"}, headers=h("analyst")).status_code == 200


def test_feedback_and_audit_flow(api):
    client, h, _ = api
    rid = client.post("/ask", json={"question": "how many orders"}, headers=h("analyst")).json["request_id"]
    assert client.post("/feedback", json={"request_id": rid, "verdict": "up"}, headers=h("analyst")).status_code == 200
    assert client.post("/feedback", json={"request_id": rid, "verdict": "up"}, headers=h("viewer")).status_code == 404
    assert client.post("/feedback", json={"request_id": rid, "verdict": "maybe"}, headers=h("analyst")).status_code == 400
    audit = client.get("/audit?limit=5", headers=h("admin")).json
    assert audit["rows"][0]["request_id"] == rid and audit["stats"]["examples"] == 1


def test_metrics_endpoint(api):
    client, h, _ = api
    client.post("/ask", json={"question": "how many orders"}, headers=h("viewer"))
    body = client.get("/metrics", headers=h("admin")).get_data(as_text=True)
    assert 'askql_requests_total{code="none",status="ok"} 1' in body
    assert "askql_ask_seconds_count 1" in body


def test_auth_disabled_mode(make_service):
    svc = make_service(auth_enabled=False, anon_role="viewer")
    c = create_app(svc).test_client()
    assert c.post("/ask", json={"question": "how many orders"}).status_code == 200
    assert c.get("/audit").status_code == 403   # anonymous is only a viewer


def test_ready_reports_failure(make_service):
    svc = make_service()
    svc.engine.adapter.conn.close()
    r = create_app(svc).test_client().get("/ready")
    assert r.status_code == 503


# ---- CLI ----------------------------------------------------------------------
def test_cli_end_to_end(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ASKQL_KEYS_FILE", str(tmp_path / "keys.json"))
    monkeypatch.setenv("ASKQL_AUDIT_DB", str(tmp_path / "audit.db"))
    monkeypatch.setenv("ASKQL_POLICY_FILE", "")
    monkeypatch.setenv("ASKQL_DATABASE_URL", "sqlite:///demo.db")
    assert cli_main(["init-demo"]) == 0
    assert cli_main(["how many employees are there"]) == 0
    assert "20" in capsys.readouterr().out
    assert cli_main(["ask", "what is the weather on mars"]) == 1
    assert cli_main(["keys", "create", "--user", "zed", "--role", "viewer"]) == 0
    out = capsys.readouterr().out
    assert "askql_" in out
    assert cli_main(["keys", "list"]) == 0 and "zed" in capsys.readouterr().out
    key_id = json.loads((tmp_path / "keys.json").read_text())["keys"][0]["id"]
    assert cli_main(["keys", "revoke", key_id]) == 0 and cli_main(["keys", "revoke", "zzzz"]) == 1
    (tmp_path / "t.csv").write_text("a,b\n1,x\n2,y\n")
    assert cli_main(["import", "t.csv", "--db", "demo.db"]) == 0
    assert cli_main(["import", "t.csv", "--db", "demo.db"]) == 2          # exists -> clean error
    assert cli_main(["eval", str(tmp_path / "missing.json")]) == 2          # bad input -> clean error


def test_cli_eval_gate(tmp_path, monkeypatch):
    from pathlib import Path
    cases = Path(__file__).resolve().parent.parent / "evals" / "demo_cases.json"
    monkeypatch.chdir(tmp_path)
    for k, v in {"ASKQL_AUDIT_DB": str(tmp_path / "a.db"), "ASKQL_POLICY_FILE": "",
                 "ASKQL_DATABASE_URL": "sqlite:///demo.db", "ASKQL_KEYS_FILE": str(tmp_path / "k.json")}.items():
        monkeypatch.setenv(k, v)
    cli_main(["init-demo"])
    assert cli_main(["eval", str(cases), "--min-accuracy", "0.9"]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"question": "weather on mars", "gold_sql": "SELECT 1"}]))
    assert cli_main(["eval", str(bad), "--min-accuracy", "0.9"]) == 1     # gate fails the build
