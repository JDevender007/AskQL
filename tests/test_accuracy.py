"""Accuracy regressions: offline translator patterns, schema value hints, prompt rules."""
from askql.llm.offline import translate
from askql.schema import Column, Schema, Table

EMPLOYEES = Table("employees", [
    Column("id", "INTEGER", True),
    Column("name", "TEXT"),
    Column("city", "TEXT"),
    Column("salary", "REAL"),
    Column("department_id", "INTEGER", references="departments.id"),
    Column("hire_date", "DATE"),
])
ORDERS = Table("orders", [
    Column("id", "INTEGER", True),
    Column("employee_id", "INTEGER", references="employees.id"),
    Column("customer", "TEXT"),
    Column("amount", "REAL"),
    Column("status", "TEXT"),
    Column("order_date", "DATE"),
])
SCHEMA = Schema("sql", "sqlite", [EMPLOYEES, ORDERS])


def test_between_filter():
    sql = translate("employees with salary between 100000 and 120000", SCHEMA)
    assert "salary BETWEEN 100000 AND 120000" in sql


def test_at_least_and_at_most():
    assert "salary >= 100000" in translate("employees with salary at least 100000", SCHEMA)
    assert "salary <= 50000" in translate("employees with salary at most 50000", SCHEMA)


def test_not_equal_and_case_insensitive_text():
    sql = translate("orders where status is not shipped", SCHEMA)
    assert "status) != LOWER('shipped')" in sql
    # capitalised user input still matches lowercase stored values
    sql = translate("orders where status is Shipped", SCHEMA)
    assert "LOWER(status) = LOWER('Shipped')" in sql


def test_in_list():
    sql = translate("orders where status is shipped or pending", SCHEMA)
    assert "IN (LOWER('shipped'), LOWER('pending'))" in sql


def test_superlative_single_row_not_aggregate():
    sql = translate("which employee has the highest salary", SCHEMA)
    assert sql.startswith("SELECT * FROM employees")
    assert "ORDER BY salary DESC LIMIT 1" in sql
    assert "MAX(" not in sql
    # ...while a bare "what is the highest salary" stays an aggregate
    assert "MAX(salary)" in translate("what is the highest salary", SCHEMA)


def test_count_distinct():
    sql = translate("how many unique employee ids are in orders", SCHEMA)
    assert "COUNT(DISTINCT employee_id)" in sql and "FROM orders" in sql


def test_sorted_list_without_limit():
    sql = translate("list employees sorted by salary descending", SCHEMA)
    assert "ORDER BY salary DESC" in sql and "LIMIT 50" not in sql


def test_bare_group_by_implies_count():
    sql = translate("orders per status", SCHEMA)
    assert "COUNT(*) AS count" in sql and "GROUP BY status" in sql


def test_date_filter():
    sql = translate("employees with hire date after 2020-01-01", SCHEMA)
    assert "hire_date > '2020-01-01'" in sql


def test_value_hints_render_and_view():
    t = Table("orders", [Column("id", "INTEGER", True), Column("status", "TEXT"),
                         Column("secret", "TEXT")],
              value_hints={"status": ["shipped", "pending"], "secret": ["x"]})
    assert "values: shipped|pending" in t.render()
    view = Schema("sql", "sqlite", [t]).view(hidden_columns={"secret"})
    assert view.tables[0].value_hints == {"status": ["shipped", "pending"]}


def test_sqlite_adapter_populates_value_hints(db_path):
    from askql.adapters.sqlite import SQLiteAdapter

    schema = SQLiteAdapter(db_path).get_schema(sample_rows=1)
    orders = schema.get("orders")
    assert orders is not None
    assert set(orders.value_hints.get("status", [])) >= {"shipped"}
    # no hints without sample rows (privacy opt-in stays off by default)
    plain = SQLiteAdapter(db_path).get_schema()
    assert all(not t.value_hints for t in plain.tables)


def _join_schema() -> Schema:
    departments = Table("departments", [Column("id", "INTEGER", True), Column("name", "TEXT"),
                                        Column("location", "TEXT")])
    employees = Table("employees", [Column("id", "INTEGER", True), Column("name", "TEXT"),
                                    Column("salary", "REAL"),
                                    Column("department_id", "INTEGER", references="departments.id")])
    orders = Table("orders", [Column("id", "INTEGER", True),
                              Column("employee_id", "INTEGER", references="employees.id"),
                              Column("amount", "REAL"), Column("status", "TEXT")])
    return Schema("sql", "sqlite", [departments, employees, orders])


def test_join_group_by_related_table():
    sql = translate("average salary per department", _join_schema())
    assert "JOIN departments ON employees.department_id = departments.id" in sql
    assert "GROUP BY departments.name" in sql
    assert "AVG(employees.salary)" in sql


def test_join_two_hop_count():
    sql = translate("how many orders per department", _join_schema())
    assert "JOIN employees ON orders.employee_id = employees.id" in sql
    assert "JOIN departments ON employees.department_id = departments.id" in sql
    assert "GROUP BY departments.name" in sql


def test_join_related_filter():
    sql = translate("employees in department Engineering", _join_schema())
    assert "JOIN departments ON employees.department_id = departments.id" in sql
    assert "LOWER(departments.name) = LOWER('Engineering')" in sql
    assert sql.startswith("SELECT employees.*")


def test_empty_result_retry_for_llm_only(make_service):
    from tests.conftest import ADMIN, ScriptedLLM

    llm = ScriptedLLM([
        "```sql\nSELECT name FROM employees WHERE city = 'Nowhere'\n```",
        "```sql\nSELECT name FROM employees WHERE city = 'Chennai'\n```",
    ])
    svc = make_service(llm)
    d = svc.ask("names of employees in Chennai", ADMIN)
    assert d["ok"] and d["attempts"] == 2 and len(llm.prompts) == 2
    # offline translator is deterministic: an empty result is returned as-is
    svc2 = make_service()
    d2 = svc2.ask("employees with salary greater than 999999999", ADMIN)
    assert d2["ok"] and d2["rows"] == [] and d2["attempts"] == 1


def test_prompt_rules_present(make_service):
    svc = make_service()
    prompt = svc.engine._system(svc.engine.schema, "how many unique customers are there")
    assert "COUNT(DISTINCT" in prompt
    assert "LIMIT 1 instead of MAX()" in prompt
    assert "values:" in prompt  # literal-copying rule present
