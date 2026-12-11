# AskQL

**Ask your database questions in plain English — get one safe, read-only query back.**

[![CI](https://github.com/JDevender007/AskQL/actions/workflows/ci.yml/badge.svg)](https://github.com/JDevender007/AskQL/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-111%20passing-brightgreen?style=flat-square)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

AskQL translates natural-language questions into validated, read-only SQL or MongoDB queries. It restricts every request to the schema visible to the caller's role, blocks unsafe or out-of-policy queries before execution, masks sensitive columns in results, and audits every request. It runs fully offline with a built-in rule-based translator, or with Claude, OpenAI, or a local Ollama model.

## Contents

- [Quick start](#quick-start)
- [Features](#features)
- [Architecture](#architecture)
- [Command-line interface](#command-line-interface)
- [HTTP API](#http-api)
- [Configuration](#configuration)
- [Security](#security)
- [Development](#development)
- [Project layout](#project-layout)
- [Compatibility and migration](#compatibility-and-migration)
- [Limitations](#limitations)
- [License](#license)

## Quick start

Requirements: Python 3.10+.

```bash
pip install flask

# Create the sample database (employees, departments, customers, orders)
python -m askql init-demo

# Ask a question — works offline, no API key required
python -m askql "average salary per city"
```

Example output:

```text
  query: SELECT city, AVG(salary) AS avg_salary FROM employees GROUP BY city
  city       | avg_salary
  -----------+-----------
  Bengaluru  | 74375.0
  Chennai    | 92500.0
  Delhi      | 115500.0
  Mumbai     | 76300.0
  Villupuram | 100125.0
  5 row(s)  [offline, 8.2 ms]
```

To query your own data, import a CSV or Excel file into SQLite:

```bash
python -m askql import mydata.csv --db demo.db
python -m askql shell        # interactive mode with follow-up questions
```

For joins and more complex questions, configure a language model:

```bash
export ANTHROPIC_API_KEY=...                    # or OPENAI_API_KEY

# Fully local alternative:
#   ollama pull qwen2.5-coder:7b
export ASKQL_LLM_PROVIDER=ollama ASKQL_MODEL=qwen2.5-coder:7b
```

## Features

| Area | Capability |
|---|---|
| Databases | SQLite (built in); PostgreSQL, MySQL, SQL Server, Oracle, Snowflake and others via SQLAlchemy; MongoDB |
| Language models | Anthropic, OpenAI-compatible endpoints, Ollama (local), or the offline rule-based translator |
| Query safety | Single-statement `SELECT` validation, read-only connection/transaction, per-query timeout, row limits, automatic self-repair after database errors |
| Access control | API keys (stored hashed, optionally expiring) with `viewer` / `analyst` / `admin` roles; per-role table allow-lists; PII columns hidden from the model, rejected in queries, and masked in results |
| Follow-up questions | Session memory resolves references such as "only for Delhi" across turns |
| Learning | Thumbs-up answers become verified few-shot examples for future questions |
| Operations | Audit log with retention tooling, structured JSON logs with request IDs, Prometheus metrics, health/readiness probes, rate limiting, result cache |
| Quality gate | Execution-accuracy evaluation harness; runs in CI and can fail the build below a configured threshold |
| Delivery | Hardened non-root Docker image with healthcheck, Docker Compose, GitHub Actions CI |

## Architecture

```mermaid
flowchart LR
    Client["CLI / HTTP client"] --> Service["QueryService"]
    Service --> Auth["API-key auth + rate limiting"]
    Auth --> Cache["Result cache / session memory"]
    Cache --> Engine["AskQLEngine"]
    Engine --> LLM["LLM provider<br/>(or offline translator)"]
    LLM --> Validate["Validate read-only query"]
    Validate --> Policy["RBAC policy check"]
    Policy --> DB["Database adapter<br/>(SQLite / SQLAlchemy / MongoDB)"]
    DB -->|error| Engine
    DB --> Mask["Mask restricted columns"]
    Mask --> Audit["Audit log + metrics"]
    Audit --> Client
```

Request flow (`QueryService.ask`):

1. Validate question length and emptiness.
2. Resolve the caller's **schema view**: allowed tables only, restricted columns removed. Cached per role.
3. Check the result cache (skipped for follow-up questions).
4. Build the prompt from the schema view, business glossary, verified examples (filtered by the caller's permissions), and session history.
5. Generate a query, validate it as read-only, and apply the policy check. On a database error, the error is returned to the model for self-repair (up to `ASKQL_MAX_RETRIES`); unsafe, policy, and timeout errors are never retried.
6. Execute with a timeout and row limit, mask restricted columns, and cache successful results.
7. Record an audit entry and metrics; return JSON including a `request_id`.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for design decisions and extension points.

## Command-line interface

| Command | Description |
|---|---|
| `python -m askql "question"` / `askql ask "question" [--json]` | Ask one question (`--json` prints the full result for scripting) |
| `askql shell` | Interactive session with follow-up questions |
| `askql schema [--json]` | Print the database schema (text or JSON) |
| `askql import <file> [--db demo.db] [--table t] [--replace]` | Import CSV/Excel into SQLite |
| `askql init-demo [--path demo.db]` | Create the sample database |
| `askql keys create --user <name> --role <role> [--expires-days N]` | Create an API key (printed once) |
| `askql keys list \| revoke <id>` | List or revoke API keys |
| `askql audit purge --days N` / `askql audit stats` | Enforce audit retention / view audit statistics |
| `askql eval <cases.json> [--min-accuracy 0.9]` | Run the execution-accuracy gate (exit code 1 below the bar) |
| `askql serve` | Start the development HTTP server |
| `askql version` | Print the AskQL version |

## HTTP API

Start the server:

```bash
python -m askql keys create --user alice --role analyst --expires-days 90
python -m askql serve   # http://127.0.0.1:8000 — browser UI included
```

```bash
curl -s localhost:8000/ask \
  -H "Authorization: Bearer askql_..." \
  -H 'Content-Type: application/json' \
  -d '{"question": "top 5 employees by salary", "session_id": "s1"}'
```

| Endpoint | Role | Description |
|---|---|---|
| `POST /ask` | viewer+ | `{question, session_id?, format?}` — `format` is `"json"` (default) or `"csv"` (file download); returns query, columns, rows, `request_id` |
| `POST /feedback` | viewer+ | `{request_id, verdict: "up"\|"down"}` |
| `GET /schema` | viewer+ | Schema visible to the caller's role; add `?format=json` for structured output |
| `GET /audit` | admin | Audit statistics and recent entries |
| `GET /metrics` | admin | Prometheus-format metrics |
| `POST /admin/refresh-schema` | admin | Reload the database schema and clear caches |
| `GET /health`, `/ready`, `/version`, `/openapi.json`, `/` | public | Liveness, readiness, version, API description, browser UI |

Error mapping: `401` invalid key · `403` forbidden/policy violation · `422` unsafe, unanswerable, or database error · `429` rate limited (with `Retry-After`) · `503` database unavailable · `504` query timeout.

## Configuration

Settings are environment variables, validated at startup (see [`.env.example`](.env.example)).

| Variable | Default | Description |
|---|---|---|
| `ASKQL_DATABASE_URL` | `sqlite:///demo.db` | Database connection URL |
| `ASKQL_ROW_LIMIT` | `100` | Maximum rows returned per query |
| `ASKQL_QUERY_TIMEOUT_S` | `10` | Per-query timeout in seconds |
| `ASKQL_MAX_RETRIES` | `2` | Self-repair attempts after a database error |
| `ASKQL_SAMPLE_ROWS` | `0` | Sample rows sent to the LLM provider (0 = off) |
| `ASKQL_LLM_PROVIDER` | auto-detect | `anthropic`, `openai`, `ollama`, or `offline` |
| `ASKQL_MODEL` | provider default | Model name |
| `ASKQL_AUTH` | `true` | Enable API-key authentication |
| `ASKQL_ANON_ROLE` | `analyst` | Role used when authentication is disabled |
| `ASKQL_KEYS_FILE` | `keys.json` | API-key store path |
| `ASKQL_POLICY_FILE` | `policy.json` | RBAC/PII policy file (empty = defaults) |
| `ASKQL_RATE_LIMIT_PER_MIN` | `60` | Requests per minute per key (0 disables) |
| `ASKQL_CACHE_TTL_S` / `ASKQL_CACHE_SIZE` | `300` / `500` | Result cache lifetime and size |
| `ASKQL_HISTORY_TURNS` / `ASKQL_SESSION_TTL_S` | `4` / `1800` | Follow-up memory per session |
| `ASKQL_AUDIT_DB` | `audit.db` | Audit log path |
| `ASKQL_LOG_LEVEL` | `INFO` | Log level |

## Security

AskQL applies defence in depth: the model only sees the caller's permitted schema, generated queries are validated as single read-only statements, policy checks reject disallowed tables/columns, execution runs on a read-only connection with a timeout and always rolls back, and restricted columns are masked in results.

**The primary security boundary is the database account**: connect with a dedicated read-only user (`SELECT` only, only on exposed tables). Everything in AskQL is an additional layer. Before production deployment, read the threat model and deployment checklist in [docs/SECURITY.md](docs/SECURITY.md), terminate TLS in front of the service, and schedule audit retention with `askql audit purge`.

Access policy example (`policy.json`, see `policy.example.json`):

```json
{
  "roles": {
    "viewer": {"allowed_tables": ["departments", "orders"], "mask_pii": true}
  },
  "pii_column_patterns": ["e?mail", "phone", "aadh?aar"],
  "glossary": {"high value order": "amount greater than 3000"}
}
```

## Development

```bash
pip install flask pytest        # core; add ".[postgres]", ".[mongo]", ".[excel]" as needed
git clone https://github.com/JDevender007/AskQL.git
cd AskQL

python -m pytest tests -q                              # 111 tests
python -m askql init-demo
python -m askql eval evals/demo_cases.json --min-accuracy 0.9
```

With Docker:

```bash
docker compose run --rm api python -m askql init-demo --path /data/demo.db
docker compose run --rm api python -m askql keys create --user ops --role admin --expires-days 90
docker compose up -d --build
```

Without Docker: `pip install ".[prod,postgres]"`, then `gunicorn -w 2 --threads 4 "askql.api:create_app()"`.

Evaluation cases are `{question, gold_sql}`; a case passes when the result set matches the gold query's. Add at least 30 cases from your real schema and treat the gate as a required CI check when changing models, prompts, or the glossary.

## Project layout

```text
askql/
  service.py        orchestration: policy, cache, memory, audit, metrics
  engine.py         prompt → LLM → validate → execute → self-repair
  policy.py         RBAC allow-lists, PII protection, table extraction
  safety.py         read-only SQL and MongoDB validators
  auth.py           hashed API keys with optional expiry, roles
  store.py          audit log, feedback, verified examples
  infra.py          rate limiter, TTL cache, session memory, metrics, JSON logging
  api.py            Flask API and browser UI
  cli.py            command-line interface
  adapters/         SQLite, SQLAlchemy, MongoDB adapters
  llm/              Anthropic/OpenAI/Ollama providers, offline translator
  importer.py       CSV/Excel import into SQLite
  evaluation.py     execution-accuracy harness
  demo.py           sample database
  config.py         validated environment configuration
  schema.py         schema model and prompt rendering
  errors.py         typed errors with stable codes
tests/              pytest suite (111 tests)
evals/              accuracy cases for the CI gate
docs/               architecture and security documentation
```

## Compatibility and migration

AskQL was previously named Ask2DB, and before that NL2Query. The current names are `askql` (package and CLI) and `ASKQL_*` (environment variables). For compatibility:

- Environment variables `ASK2DB_*` and `NL2Q_*` are still read when the `ASKQL_*` variable is unset (precedence: `ASKQL_` > `ASK2DB_` > `NL2Q_`).
- `Ask2DBEngine`/`Ask2DBError` and `NL2QueryEngine`/`NL2QueryError` remain available as aliases of the AskQL classes.
- API keys issued under the `ask2db_` and `nlq_` prefixes continue to verify; new keys use the `askql_` prefix.
- Prometheus metric names now use the `askql_` prefix (previously `ask2db_`, originally `nl2query_`) — update dashboards and alerts accordingly.
- `python -m nl2query` and `python -m ask2db` no longer exist; use `python -m askql`.

## Limitations

- The offline translator handles single-table questions and does not support follow-ups; use a language model for joins and multi-step questions.
- Response masking is by column name; restricted column names are rejected anywhere in a query, which prevents aliased access but is not data-flow tracing.
- The SQLAlchemy adapter is tested against SQLite and the MongoDB adapter against an in-memory fake; smoke-test against your live database before production.
- Rate limiting and caching are in-process; use Redis-backed implementations with the same interfaces for multi-replica deployments.
- The SQLite adapter shares one connection behind a lock and is intended for demos and small teams; use PostgreSQL/MySQL for concurrent production load.

## License

MIT — see [LICENSE](LICENSE).
