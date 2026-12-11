<div align="center">

<img src="./assets/header.svg" width="100%" alt="AskQL — Ask your database, in plain English"/>

<img src="./assets/typing.svg" width="100%" alt="Ask a question, get one safe read-only query"/>

<a href="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml"><img src="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"/>
<img src="https://img.shields.io/badge/Tests-111%20passing-brightgreen?style=for-the-badge&logo=pytest&logoColor=white" alt="111 tests passing"/>
<img src="https://img.shields.io/badge/License-MIT-blueviolet?style=for-the-badge" alt="MIT License"/>
<img src="https://komarev.com/ghpvc/?username=JDevender007&style=for-the-badge&color=blueviolet&label=PROFILE+VIEWS" alt="Profile views"/>

<img src="./assets/marquee.svg" width="100%" alt="Python · Flask · SQLite · PostgreSQL · MySQL · MongoDB · SQLAlchemy · Docker · Ollama"/>

</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 💬 What is AskQL?

Type a question in plain English. **AskQL** reads only the schema your role is allowed to see, has an LLM (cloud or fully local) write the query, validates it as read-only, enforces access policy, runs it with a timeout, masks sensitive columns, and returns rows. Every request is audited.

```text
question → auth → rate limit → cache → schema view (RBAC) → LLM
         ← mask PII ← execute (read-only, timeout) ← policy check ← validate
                          \__ DB error? send it back to the LLM to self-repair __/
```

```bash
$ python -m askql "average salary per city"

  query: SELECT city, AVG(salary) AS avg_salary FROM employees GROUP BY city
  city       | avg_salary
  -----------+-----------
  Bengaluru  | 74375.0
  Chennai    | 92500.0
  Delhi      | 115500.0
  Mumbai     | 76300.0
  5 row(s)  [offline, 8.2 ms]
```

No API key? No internet? No problem — the built-in offline translator runs everything locally.

<img src="./assets/divider.svg" width="100%" alt=""/>

## ✨ Features

<table>
<tr>
<td align="center" width="25%"><h3>🗄️</h3><b>Databases</b><br/><sub>SQLite built in; PostgreSQL / MySQL / SQL Server / Oracle / Snowflake via SQLAlchemy; MongoDB</sub></td>
<td align="center" width="25%"><h3>🤖</h3><b>LLMs</b><br/><sub>Claude, OpenAI, Ollama (fully local), or an offline rule-based fallback</sub></td>
<td align="center" width="25%"><h3>🔒</h3><b>Safety first</b><br/><sub>Single-SELECT validator, read-only connection, query timeout, row limit, self-repair on DB errors</sub></td>
<td align="center" width="25%"><h3>👥</h3><b>Access control</b><br/><sub>Hashed API keys with viewer/analyst/admin roles, per-role table allow-lists, PII masked end-to-end</sub></td>
</tr>
<tr>
<td align="center" width="25%"><h3>📊</h3><b>Operations</b><br/><sub>Audit log, JSON logs with request IDs, Prometheus /metrics, /health + /ready, rate limiting, result cache</sub></td>
<td align="center" width="25%"><h3>🎯</h3><b>Quality</b><br/><sub>Follow-up questions (session memory), business glossary, learns from thumbs-up answers, execution-accuracy eval gate for CI</sub></td>
<td align="center" width="25%"><h3>📥</h3><b>Data onboarding</b><br/><sub>Import a CSV/Excel file into SQLite and query it offline</sub></td>
<td align="center" width="25%"><h3>🐳</h3><b>Delivery</b><br/><sub>Non-root hardened Docker image with healthcheck, docker-compose, GitHub Actions CI</sub></td>
</tr>
</table>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🚀 Quick Start

```bash
pip install flask
python -m askql init-demo                       # sample DB: employees, departments, customers, orders
python -m askql "average salary per city"       # offline translator — no key, no internet
python -m askql import mydata.csv --db demo.db  # your own data
python -m askql shell                           # interactive, supports follow-ups
```

For joins and nested logic, use a real model:

```bash
export ANTHROPIC_API_KEY=...                    # or OPENAI_API_KEY
# or fully local:
ollama pull qwen2.5-coder:7b
export ASKQL_LLM_PROVIDER=ollama ASKQL_MODEL=qwen2.5-coder:7b
```

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🔐 Run the API Securely

```bash
python -m askql keys create --user alice --role analyst --expires-days 90   # key shown once
python -m askql serve                                                       # http://127.0.0.1:8000
curl -s localhost:8000/ask -H "Authorization: Bearer askql_..." \
     -H 'Content-Type: application/json' -d '{"question":"top 5 employees by salary","session_id":"s1"}'
```

| Endpoint | Role | Purpose |
|---|---|---|
| `POST /ask` | viewer+ | `{question, session_id?, format?: "json"\|"csv"}` → query, columns, rows, `request_id` (or a CSV download) |
| `POST /feedback` | viewer+ | `{request_id, verdict: up\|down}` — thumbs-up answers become verified examples |
| `GET /schema` | viewer+ | Schema as *your role* sees it (`?format=json` for structured tables/columns) |
| `GET /audit`, `GET /metrics`, `POST /admin/refresh-schema` | admin | Operations |
| `GET /health`, `/ready`, `/version`, `/openapi.json`, `/` | public | Probes, version, docs, browser UI |

Error codes → HTTP: `401` bad key · `403` forbidden/policy · `422` unsafe/unanswerable/DB error · `429` rate limited (`Retry-After`) · `503` database unavailable · `504` query timeout.

CLI scripting: `askql ask "..." --json`, `askql schema --json`, `askql version`.
Retention: `askql audit purge --days 90` (and `askql audit stats`).

### Access policy

Copy `policy.example.json` to `policy.json`:

```json
{"roles": {"viewer": {"allowed_tables": ["departments", "orders"], "mask_pii": true}},
 "pii_column_patterns": ["e?mail", "phone", "aadh?aar"],
 "glossary": {"high value order": "amount greater than 3000"}}
```

Restricted columns are removed from the prompt, rejected if the model uses them anyway, and masked in results. **The real security boundary is a read-only database user** with `SELECT` on only the tables you expose — read [docs/SECURITY.md](docs/SECURITY.md) before going live.

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🛠️ Tech Stack

<div align="center">

<img src="https://skillicons.dev/icons?theme=dark&i=python,flask,sqlite,postgres,mongodb,docker,pytest,git,github&perline=9" alt="AskQL tech stack"/>

<p>
<img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python"/>
<img src="https://img.shields.io/badge/Flask-000000?style=flat-square&logo=flask&logoColor=white" alt="Flask"/>
<img src="https://img.shields.io/badge/SQLAlchemy-D71F00?style=flat-square" alt="SQLAlchemy"/>
<img src="https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite"/>
<img src="https://img.shields.io/badge/PostgreSQL-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL"/>
<img src="https://img.shields.io/badge/MySQL-4479A1?style=flat-square&logo=mysql&logoColor=white" alt="MySQL"/>
<img src="https://img.shields.io/badge/MongoDB-47A248?style=flat-square&logo=mongodb&logoColor=white" alt="MongoDB"/>
<img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"/>
<img src="https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white" alt="pytest"/>
</p>

</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 📈 Measuring Quality

```bash
python -m askql eval evals/demo_cases.json --min-accuracy 0.9   # exit code 1 below the bar
# accuracy 100% (8/8) on the bundled demo cases
```

Cases are `{question, gold_sql}`; a case passes when the result *set* matches the gold query's. Write 30+ cases from your real schema and run them whenever you change the model, prompt, or glossary — CI already runs this gate.

## 🧪 Testing

```bash
python -m pytest tests -q    # 111 tests: core engine, policy/RBAC, platform, API+CLI, adapters, Excel import, key expiry, audit purge
```

## ⚙️ Configuration

All settings are environment variables (see `.env.example`), validated at startup with clear errors. Key ones: `ASKQL_DATABASE_URL`, `ASKQL_QUERY_TIMEOUT_S`, `ASKQL_ROW_LIMIT`, `ASKQL_RATE_LIMIT_PER_MIN`, `ASKQL_AUTH`, `ASKQL_POLICY_FILE`.

## 🗂️ Project Structure

```text
askql/
├── service.py      # orchestration: policy, cache, memory, audit, metrics around the engine
├── engine.py       # prompt → LLM → validate → execute → self-repair
├── policy.py       # RBAC table allow-lists, PII protection, table extraction
├── safety.py       # read-only SQL / Mongo validators
├── auth.py         # hashed API keys (optional expiry), roles
├── store.py        # audit log, feedback, verified examples (SQLite)
├── infra.py        # rate limiter, TTL cache, conversation memory, metrics, JSON logs
├── api.py cli.py   # Flask API + UI; CLI (ask, shell, import, keys, audit, eval, serve, version)
├── adapters/       # sqlite, sqlalchemy, mongo
├── llm/            # providers (anthropic/openai/ollama), offline translator
└── importer.py evaluation.py demo.py config.py schema.py errors.py
tests/  evals/  docs/  assets/ (animated README art)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for design decisions and [docs/SECURITY.md](docs/SECURITY.md) for the threat model.

## 🏭 Production

```bash
cp .env.example .env     # database URL, LLM, keys file path
docker compose run --rm api python -m askql init-demo --path /data/demo.db
docker compose run --rm api python -m askql keys create --user ops --role admin --expires-days 90
docker compose up -d --build
```

Without Docker: `pip install ".[prod,postgres]"` then `gunicorn -w 2 --threads 4 "askql.api:create_app()"`. Put a TLS-terminating reverse proxy in front — the compose file binds to localhost only.

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🔁 Renamed from NL2Query → Ask2DB → AskQL

Breaking: `python -m nl2query` / `python -m ask2db` and `import nl2query` / `import ask2db` no longer exist — use `python -m askql` / `import askql`. Kept compatible on purpose: env vars `ASK2DB_*` and `NL2Q_*` are still read when `ASKQL_*` is unset, `Ask2DBEngine`/`NL2QueryEngine` (and the matching error classes) alias the new names, and existing `ask2db_...` / `nlq_...` API keys still verify (new keys are `askql_...`). Prometheus metric names changed each rename (`askql_*` now) — update dashboards/alerts.

## ⚠️ Known Limits

- Offline translator: single-table questions only, no follow-ups (use a real LLM for joins).
- SQLAlchemy adapter is executed-tested via SQLite; MongoDB adapter is tested against an in-memory fake — do a smoke test against your live server before production.
- In-process rate limiter/cache: use Redis-backed implementations for multi-replica deployments (same method signatures).

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🤝 Connect With Me

<div align="center">

<a href="https://github.com/JDevender007"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"/></a>
<a href="https://www.linkedin.com/in/devender-j"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>

### Ask your database, in plain English.

**Building. Learning. Sharing.**

⭐ Star this repo if AskQL is useful to you.

</div>
