import json
import sqlite3

import pytest

from askql.adapters.sqlite import SQLiteAdapter
from askql.auth import KeyStore
from askql.errors import QueryTimeoutError
from askql.evaluation import evaluate, load_cases
from askql.importer import import_file
from askql.infra import ConversationMemory, Metrics, RateLimiter, TTLCache
from askql.store import Store
from tests.conftest import ADMIN, ANALYST, VIEWER, ScriptedLLM


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ---- auth -------------------------------------------------------------------
def test_key_lifecycle(tmp_path):
    ks = KeyStore(str(tmp_path / "k.json"))
    key = ks.create("alice", "analyst")
    p = ks.verify(key)
    assert p and p.user == "alice" and p.role == "analyst" and p.can("viewer") and not p.can("admin")
    assert "hash" not in json.dumps(ks.list()) and key not in (tmp_path / "k.json").read_text()
    assert ks.verify(key[:-1] + "x") is None            # tampered secret
    assert ks.verify("askql_deadbeef.whatever") is None   # unknown id
    # pre-rename keys (nlq_ prefix, same secret) still verify
    legacy = "nlq_" + key[len("askql_"):]
    assert ks.verify(legacy) and ks.verify(legacy).user == "alice"
    assert ks.verify("garbage") is None and ks.verify(None) is None
    assert ks.revoke(p.key_id) and ks.verify(key) is None
    import os
    if os.name == "posix":  # POSIX modes are meaningless on Windows (ACLs apply there)
        assert (tmp_path / "k.json").stat().st_mode & 0o077 == 0  # not world/group readable


def test_key_validation(tmp_path):
    ks = KeyStore(str(tmp_path / "k.json"))
    with pytest.raises(ValueError):
        ks.create("bob", "superuser")


# ---- rate limit / cache / memory / metrics ---------------------------------
def test_rate_limiter_refills():
    c = Clock()
    rl = RateLimiter(60, clock=c)  # 1 token / second, burst 60
    assert all(rl.allow("k")[0] for _ in range(60))
    ok, retry = rl.allow("k")
    assert not ok and 0 < retry <= 1.0
    assert rl.allow("other")[0]                     # separate bucket
    c.t += 2
    assert rl.allow("k")[0]
    assert RateLimiter(0).allow("k") == (True, 0.0)  # disabled


def test_cache_ttl_and_lru():
    c = Clock()
    cache = TTLCache(10, 2, clock=c)
    cache.set("a", 1); cache.set("b", 2); cache.set("c", 3)
    assert cache.get("a") is None and cache.get("b") == 2   # LRU evicted a
    c.t += 11
    assert cache.get("b") is None                           # expired
    assert TTLCache(0, 5).get("x") is None


def test_memory_turns_and_expiry():
    c = Clock()
    m = ConversationMemory(2, 60, clock=c)
    for i in range(3):
        m.add("u", "s", f"q{i}", f"SELECT {i}")
    msgs = m.messages("u", "s")
    assert [x["content"] for x in msgs if x["role"] == "user"] == ["q1", "q2"]   # keeps last 2
    assert m.messages("other", "s") == [] and m.messages("u", None) == []
    c.t += 61
    assert m.messages("u", "s") == []


def test_metrics_render():
    m = Metrics()
    m.inc("x_total", status="ok"); m.inc("x_total", status="ok"); m.observe(0.2)
    out = m.render()
    assert 'x_total{status="ok"} 2' in out and "askql_ask_seconds_count 1" in out


# ---- service behaviour ------------------------------------------------------
def test_cache_hit_and_isolation_by_role(make_service):
    svc = make_service()
    a = svc.ask("how many employees", ANALYST)
    b = svc.ask("How many   employees", ANALYST)             # normalised key
    assert not a["cached"] and b["cached"] and a["rows"] == b["rows"]
    assert not svc.ask("how many employees", ADMIN)["cached"]  # different role, different key


def test_followup_gets_history_and_skips_cache(make_service):
    llm = ScriptedLLM(["```sql\nSELECT name FROM employees\n```",
                       "```sql\nSELECT name FROM employees WHERE city = 'Chennai'\n```"])
    svc = make_service(llm)
    svc.ask("list employees", ANALYST, session_id="s1")
    r = svc.ask("only in Chennai", ANALYST, session_id="s1")
    assert r["ok"] and not r["cached"]
    msgs = llm.prompts[1].messages
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert "SELECT name FROM employees" in msgs[1]["content"]


def test_sessions_are_per_user(make_service):
    llm = ScriptedLLM(["```sql\nSELECT 1\n```", "```sql\nSELECT 2\n```"])
    svc = make_service(llm)
    svc.ask("one", ANALYST, session_id="s")
    svc.ask("two", VIEWER, session_id="s")
    assert len(llm.prompts[1].messages) == 1               # viewer does not see analyst's history


def test_feedback_creates_verified_examples(make_service):
    llm = ScriptedLLM(["```sql\nSELECT COUNT(*) FROM employees WHERE salary > 50000\n```",
                       "```sql\nSELECT 1\n```"])
    svc = make_service(llm)
    r = svc.ask("how many well paid employees", ANALYST)
    assert svc.feedback(r["request_id"], "up", ANALYST)
    svc.ask("how many well paid employees are there", ADMIN)
    assert "Verified examples" in llm.prompts[1].system
    assert "salary > 50000" in llm.prompts[1].system


def test_feedback_ownership_and_validation(make_service):
    svc = make_service()
    r = svc.ask("how many orders", ANALYST)
    assert not svc.feedback(r["request_id"], "up", VIEWER)      # someone else's request
    assert svc.feedback(r["request_id"], "up", ADMIN)           # admin may
    assert not svc.feedback("nope", "up", ANALYST)
    with pytest.raises(ValueError):
        svc.feedback(r["request_id"], "meh", ANALYST)


def test_downvote_removes_example_and_invalidates_cache(make_service):
    svc = make_service()
    r = svc.ask("how many orders", ANALYST)
    svc.feedback(r["request_id"], "up", ANALYST)
    assert svc.store.stats()["examples"] == 1
    svc.feedback(r["request_id"], "down", ANALYST)
    assert svc.store.stats()["examples"] == 0
    assert not svc.ask("how many orders", ANALYST)["cached"]


def test_examples_not_shared_across_policy_boundaries(make_service, tmp_path):
    from tests.conftest import policy_from
    pol = policy_from(tmp_path, {"roles": {"viewer": {"allowed_tables": ["departments"]}}})
    llm = ScriptedLLM(["```sql\nSELECT COUNT(*) FROM employees\n```", "```sql\nSELECT 1\n```"])
    svc = make_service(llm, policy=pol)
    r = svc.ask("how many people work here", ADMIN)
    svc.feedback(r["request_id"], "up", ADMIN)
    svc.ask("how many people work here", VIEWER)
    assert "Verified examples" not in llm.prompts[1].system      # employees example hidden from viewer


def test_audit_records_every_request(make_service):
    svc = make_service(ScriptedLLM(["```sql\nDROP TABLE employees\n```"]))
    svc.ask("drop it", VIEWER)
    svc.ask("", VIEWER)
    rows = svc.store.recent(10)
    assert len(rows) == 2
    blocked = next(r for r in rows if r["question"] == "drop it")
    assert blocked["status"] == "error" and blocked["error_code"] == "unsafe" and blocked["user"] == "vic"


def test_input_limits(make_service):
    svc = make_service(max_question_chars=50)
    assert svc.ask("x" * 51, VIEWER)["error_code"] == "too_long"
    assert svc.ask("   ", VIEWER)["error_code"] == "empty"


# ---- timeout ------------------------------------------------------------------
def test_query_timeout(db_path):
    a = SQLiteAdapter(db_path)
    runaway = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c"
    with pytest.raises(QueryTimeoutError):
        a.execute(a.validate(runaway), 10, timeout_s=0.3)
    assert a.execute("SELECT 1", 10, 1)[1] == [[1]]          # adapter still healthy afterwards


def test_timeout_surfaces_as_error_code(make_service):
    runaway = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c"
    svc = make_service(ScriptedLLM([f"```sql\n{runaway}\n```"]), query_timeout_s=0.3)
    r = svc.ask("count forever", ADMIN)
    assert r["error_code"] == "timeout" and r["attempts"] == 1   # timeouts are not retried


# ---- importer & evaluation ----------------------------------------------------
def test_csv_import_types_and_ragged_rows(tmp_path):
    csv = tmp_path / "Sales Data.csv"
    csv.write_text("Region Name,Units,Price (USD),Note\nNorth,10,1,299.50,hi\nSouth,5,20\n,,,\nEast,7,3.25,ok\n",
                   encoding="utf-8")
    db = str(tmp_path / "x.db")
    table, n = import_file(str(csv), db)
    assert table == "sales_data" and n == 3
    conn = sqlite3.connect(db)
    cols = {r[1]: r[2] for r in conn.execute("PRAGMA table_info(sales_data)")}
    assert cols["units"] == "INTEGER" and cols["price_usd"] == "REAL" and cols["region_name"] == "TEXT"
    assert conn.execute("SELECT COUNT(*) FROM sales_data").fetchone()[0] == 3
    with pytest.raises(FileExistsError):
        import_file(str(csv), db)
    assert import_file(str(csv), db, replace=True)[1] == 3


def test_import_then_ask(tmp_path):
    from askql import AskQLEngine
    from askql.llm.offline import OfflineLLM
    csv = tmp_path / "pets.csv"
    csv.write_text("name,age,species\nRex,3,dog\nTom,5,cat\nMia,7,cat\n")
    db = str(tmp_path / "p.db")
    import_file(str(csv), db)
    r = AskQLEngine(SQLiteAdapter(db), OfflineLLM()).ask("average age per species")
    assert r.error is None and sorted(map(tuple, r.rows)) == [("cat", 6.0), ("dog", 3.0)]


def test_eval_harness(make_service):
    svc = make_service()
    rep = evaluate(svc.engine, load_cases("evals/demo_cases.json"))
    failed = [c for c in rep["cases"] if not c["pass"]]
    assert rep["accuracy"] == 1.0, failed


def test_eval_detects_wrong_answers(make_service):
    svc = make_service(ScriptedLLM(["```sql\nSELECT 41\n```", "```sql\nSELECT COUNT(*) FROM employees\n```"]))
    cases = [{"question": "a", "gold_sql": "SELECT COUNT(*) FROM employees"},
             {"question": "b", "gold_sql": "SELECT COUNT(*) FROM employees"}]
    rep = evaluate(svc.engine, cases)
    assert rep["passed"] == 1 and rep["errors"] == {"wrong_result": 1}


def test_eval_case_file_validation(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text('[{"question": "x"}]')
    with pytest.raises(ValueError):
        load_cases(str(p))
