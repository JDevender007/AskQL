import pytest

from askql.errors import PolicyViolationError
from askql.policy import Policy, check_query, mask_rows, referenced_tables
from askql.schema import Column, Schema, Table
from tests.conftest import ADMIN, ANALYST, VIEWER, ScriptedLLM, policy_from


@pytest.mark.parametrize("sql,expected", [
    ("SELECT * FROM employees", {"employees"}),
    ("SELECT * FROM employees e JOIN departments d ON e.department_id = d.id", {"employees", "departments"}),
    ("SELECT * FROM employees, departments WHERE 1=1", {"employees", "departments"}),
    ("SELECT * FROM (SELECT * FROM orders) x", {"orders"}),
    ("WITH t AS (SELECT * FROM orders) SELECT * FROM t", {"orders"}),
    ("SELECT * FROM main.employees", {"employees"}),
    ('SELECT * FROM "Employees"', {"employees"}),
    ("SELECT EXTRACT(YEAR FROM hire_date) FROM employees", {"employees"}),
    ("SELECT * FROM a LEFT OUTER JOIN b ON a.x=b.x", {"a", "b"}),
    ("SELECT name FROM employees WHERE id IN (SELECT employee_id FROM orders)", {"employees", "orders"}),
    ("SELECT * FROM sqlite_master", {"sqlite_master"}),
    ("SELECT 1", set()),
])
def test_referenced_tables(sql, expected):
    assert referenced_tables(sql) == expected


def _schema():
    return Schema("sql", "sqlite", [
        Table("employees", [Column("id"), Column("name")]),
        Table("customers", [Column("id"), Column("email")]),
        Table("payroll", [Column("id")]),
    ])


@pytest.mark.parametrize("sql", [
    "SELECT * FROM payroll",
    "SELECT * FROM employees e JOIN payroll p ON p.id = e.id",
    "SELECT * FROM (SELECT * FROM payroll) x",
    "WITH p AS (SELECT * FROM payroll) SELECT * FROM p",
    "SELECT * FROM sqlite_master",
    "SELECT (SELECT COUNT(*) FROM payroll)",           # hidden table caught by token scan
])
def test_hidden_tables_blocked(sql):
    s = _schema()
    allowed = {"employees", "customers"}
    with pytest.raises(PolicyViolationError):
        check_query(sql, s.view(allowed), {t.lower() for t in s.table_names()}, allowed, set())


def test_allowed_query_passes():
    s = _schema()
    allowed = {"employees"}
    check_query("SELECT name FROM employees", s.view(allowed), {"employees", "customers", "payroll"}, allowed, set())


def test_restricted_column_blocked_and_masked():
    s = _schema()
    with pytest.raises(PolicyViolationError):
        check_query("SELECT email FROM customers", s, {"customers"}, None, {"email"})
    rows, masked = mask_rows(["id", "email"], [[1, "a@b.c"], [2, None]], {"email"})
    assert rows == [[1, "***"], [2, None]] and masked == ["email"]


def test_default_pii_detection():
    p = Policy.default()
    for col in ["email", "Phone", "mobile_no", "password_hash", "aadhaar", "date_of_birth"]:
        assert p.is_pii(col), col
    for col in ["name", "salary", "city", "status", "company"]:
        assert not p.is_pii(col), col


def test_policy_file_validation(tmp_path):
    from askql.errors import ConfigError
    with pytest.raises(ConfigError):
        policy_from(tmp_path, {"roles": {"boss": {}}})
    with pytest.raises(ConfigError):
        policy_from(tmp_path, {"pii_column_patterns": ["(unclosed"]})


# ---- end-to-end through the service ----------------------------------------
def test_viewer_cannot_see_pii_but_admin_can(make_service):
    svc = make_service()
    r = svc.ask("show customers", VIEWER)               # SELECT * LIMIT 50 -> masked
    assert r["ok"] and "email" in r["masked_columns"] and "phone" in r["masked_columns"]
    row = dict(zip(r["columns"], r["rows"][0]))
    assert row["email"] == "***" and row["name"].startswith("Customer")
    a = svc.ask("show customers", ADMIN)
    assert a["ok"] and a["masked_columns"] == []
    assert "@example.com" in dict(zip(a["columns"], a["rows"][0]))["email"]


def test_pii_hidden_from_llm_prompt(make_service):
    llm = ScriptedLLM(["```sql\nSELECT name FROM customers\n```"])
    make_service(llm).ask("customer names", ANALYST)
    sys_prompt = llm.prompts[0].system
    assert "customers" in sys_prompt and "email" not in sys_prompt and "phone" not in sys_prompt
    llm2 = ScriptedLLM(["```sql\nSELECT name FROM customers\n```"])
    make_service(llm2).ask("customer names", ADMIN)
    assert "email" in llm2.prompts[0].system


def test_llm_trying_to_read_pii_is_blocked(make_service):
    svc = make_service(ScriptedLLM(["```sql\nSELECT email FROM customers\n```"]))
    r = svc.ask("give me everyone's contact", VIEWER)
    assert not r["ok"] and r["error_code"] == "policy" and r["rows"] == []


def test_table_allowlist_per_role(make_service, tmp_path):
    pol = policy_from(tmp_path, {"roles": {"viewer": {"allowed_tables": ["departments"]}}})
    llm = ScriptedLLM(["```sql\nSELECT * FROM employees\n```", "```sql\nSELECT * FROM departments\n```"])
    svc = make_service(llm, policy=pol)
    r = svc.ask("employees please", VIEWER)
    assert r["error_code"] == "policy"
    assert "employees" not in llm.prompts[0].system         # never shown to the model
    assert svc.ask("departments", VIEWER)["ok"]
    assert "employees" in svc.schema_text(ANALYST) and "employees" not in svc.schema_text(VIEWER)


def test_glossary_reaches_prompt(make_service, tmp_path):
    pol = policy_from(tmp_path, {"glossary": {"senior": "hired before 2018"}})
    llm = ScriptedLLM(["```sql\nSELECT 1\n```"])
    make_service(llm, policy=pol).ask("senior staff", ADMIN)
    assert "senior: hired before 2018" in llm.prompts[0].system
