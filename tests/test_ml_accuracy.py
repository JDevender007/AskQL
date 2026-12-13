"""ML accuracy helpers: TF-IDF linking/retrieval and fuzzy literal snapping."""
from askql.llm.offline import translate
from askql.ml import best_fuzzy, tfidf_scores
from askql.schema import Column, Schema, Table
from askql.store import Store


def test_tfidf_ranks_rare_term_match_first():
    docs = ["status orders amount", "city customers orders", "salary city employees"]
    scores = tfidf_scores("average salary per city", docs)
    assert scores[2] > scores[0] and scores[2] > scores[1]


def test_best_fuzzy_exact_and_near_and_far():
    candidates = ["shipped", "pending", "cancelled"]
    assert best_fuzzy("Shipped", candidates) == "shipped"      # canonical spelling
    assert best_fuzzy("shiped", candidates) == "shipped"       # typo snapped
    assert best_fuzzy("zzzzzz", candidates) is None            # too far -> no snap


def test_offline_translator_snaps_value_to_hint():
    orders = Table("orders", [Column("id", "INTEGER", True), Column("status", "TEXT")],
                   value_hints={"status": ["shipped", "pending", "cancelled"]})
    sql = translate("orders where status is shiped", Schema("sql", "sqlite", [orders]))
    assert "LOWER('shipped')" in sql


def test_offline_table_pick_uses_tfidf():
    # "zebra" matches no table name and no full column phrase — only TF-IDF
    # over the documents (beta's columns contain the token) can pick beta.
    schema = Schema("sql", "sqlite", [
        Table("alpha", [Column("id", "INTEGER", True), Column("code", "TEXT")]),
        Table("beta", [Column("id", "INTEGER", True), Column("zebra_code", "TEXT")]),
    ])
    assert translate("zebra", schema).startswith("SELECT * FROM beta")


def test_schema_pruning_keeps_tfidf_relevant_table():
    tables = [Table(f"t{i}", [Column("common", "TEXT")]) for i in range(49)]
    tables.append(Table("special", [Column("xylophone", "TEXT")]))
    prompt = Schema("sql", "sqlite", tables).to_prompt("xylophone please", max_tables=5)
    assert "xylophone" in prompt and len(prompt.splitlines()) <= 5


def test_similar_examples_rank_by_tfidf_blend():
    store = Store(":memory:")
    for rid, q, sql in [
        ("r1", "how many employees are there", "SELECT COUNT(*) FROM employees"),
        ("r2", "average salary per city", "SELECT city, AVG(salary) FROM employees GROUP BY city"),
    ]:
        store.record(request_id=rid, user="u", question=q, query=sql, status="ok")
        assert store.add_feedback(rid, "u", "up")
    top = store.similar_examples("average salary by city")
    assert top and top[0][1].startswith("SELECT city, AVG(salary)")
    top2 = store.similar_examples("how many employees are there")
    assert top2 and top2[0][1] == "SELECT COUNT(*) FROM employees"
