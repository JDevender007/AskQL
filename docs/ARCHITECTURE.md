# Architecture

```
            +-------------------------- QueryService ---------------------------+
 HTTP/CLI   |  cache  memory  policy(RBAC/PII)  audit  metrics  logging          |
 --------> auth/rate limit -> ask() -> AskQLEngine -> LLM provider            |
            |                              |   ^ error feedback (self-repair)    |
            |                      validate -> policy check -> adapter.execute   |
            +------------------------------|-------------------------------------+
                                           v
                       SQLiteAdapter | SQLAlchemyAdapter | MongoAdapter
```

## Request flow (`QueryService.ask`)

1. Validate length / emptiness.
2. Look up the role's **schema view** (tables allowed, PII columns removed). Cached per role.
3. Cache lookup keyed by `(schema epoch, role, normalised question)`. Skipped for follow-ups.
4. Build the prompt: schema view + glossary + up to 3 verified examples (filtered by the role's policy) + session history.
5. Engine: LLM -> parse -> `adapter.validate` -> policy `check` -> `adapter.execute(timeout)`. On a database error the error text goes back to the model (max `ASKQL_MAX_RETRIES`). Unsafe, policy and timeout errors are **never retried**.
6. Mask restricted columns, store the turn in session memory, cache the success.
7. Audit row, metrics, structured log line; return JSON with `request_id`.

## Key design decisions

- **Adapters, not if-statements.** A new database is one class with `get_schema / validate / execute / ping`. The engine never knows the dialect.
- **Defence in depth over a single clever check.** Prompt restriction, validator, policy check, read-only connection, timeout and masking each fail independently.
- **Fail closed.** Unknown role -> no tables. A hidden table's name appearing anywhere in a query is a violation even if the parser missed it.
- **Offline-first.** The rule-based translator keeps the whole system runnable and testable without network or keys; real LLMs plug in via `BaseLLM.generate`.
- **Verified learning without fine-tuning.** Thumbs-up answers become few-shot examples (word-overlap retrieval); a thumbs-down removes the example and clears the cache. Examples that touch tables a role cannot see are never shown to that role.
- **Measure, don't guess.** `askql eval` scores *result-set* correctness so prompt/model changes are judged on evidence, and it gates CI.
- **Config is validated at start-up** (`config.py`) with messages that name the bad variable.
- **Classical ML where it pays, neural models where they belong.** TF-IDF cosine schema linking and example retrieval, plus fuzzy literal snapping against value hints (`askql/ml.py`, standard library only), measurably improve accuracy offline with deterministic cost. A fine-tuned seq2seq DL translator (T5/CodeT5-class) would need multi-GB weights, GPU-class latency, and hundreds of in-domain training pairs to beat the LLM providers behind the same `BaseLLM` interface, so it is not a default dependency.

## Extension points

| Want to | Change |
|---|---|
| Add a database | subclass `DatabaseAdapter`, register in `adapters/__init__.py` |
| Add an LLM | subclass `BaseLLM`, register in `llm/providers.get_llm` |
| Multi-replica | swap `RateLimiter` / `TTLCache` for Redis-backed classes with the same methods |
| SSO | replace `KeyStore.verify` in `api.requires` with an OIDC token check returning `Principal` |
| Huge schemas | `Schema.to_prompt` already prunes by keyword; replace with embedding retrieval |
| Postgres audit store | reimplement the 7 methods of `Store` |

## Known limits

- Offline translator: single-table questions plus simple FK joins (group-by and filters on related tables, multi-hop paths via the FK graph) — aggregates incl. COUNT DISTINCT, group-by, top-N, single-record superlatives, sorted lists, and filters: comparisons, BETWEEN, NOT-equals, IN lists, date after/before, case-insensitive text equality; no arbitrary joins, complex nested logic, or follow-ups — use an LLM provider for those. With `ASKQL_SAMPLE_ROWS>0`, SQL adapters also expose low-cardinality column values (`values: ...` in the prompt) so LLMs copy literals exactly, and the translator snaps typed literals to those values.
- Follow-up quality depends on the LLM; the engine only supplies history.
- Result masking is by column *name*; a computed alias of a restricted column is prevented by rejecting the restricted name in the query rather than by data tracing.
- SQLite adapter shares one connection behind a lock (fine for a demo / small team; use PostgreSQL/MySQL for real concurrency).
- Docker image: built and smoke-tested end-to-end (init-demo, key creation, authenticated `/ask` CSV + JSON, `/metrics`) under gunicorn. SQLAlchemy adapter: executed against a real SQLite database via SQLAlchemy URLs (schema, sampling, execution, truncation, error mapping, full engine ask). MongoDB adapter: unit-tested against an in-memory fake DB (schema inference, find/aggregate execution, `$out` rejection); not yet run against a live MongoDB server.
