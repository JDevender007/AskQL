<div align="center">

<img src="./assets/header.svg" width="100%" alt="AskQL — Ask your database, in plain English"/>

<img src="./assets/typing.svg" width="100%" alt="Ask a question, get one safe read-only query"/>

<a href="https://github.com/JDevender007"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"/></a>
<a href="https://www.linkedin.com/in/devender-j"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>
<img src="https://komarev.com/ghpvc/?username=JDevender007&style=for-the-badge&color=blueviolet&label=PROFILE+VIEWS" alt="Profile views"/>

<img src="./assets/marquee.svg" width="100%" alt="Skills marquee"/>

<a href="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml"><img src="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+"/>
<img src="https://img.shields.io/badge/Tests-111%20passing-brightgreen?style=flat-square" alt="111 tests passing"/>
<img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License"/>

</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 💬 About AskQL

<div align="center">
<img src="./assets/terminal.svg" width="100%" alt="Terminal demo"/>
</div>

**AskQL** turns plain-English questions into one safe, read-only database query. It reads only the schema your role is allowed to see, has an LLM — cloud or fully local — write the query, validates it, enforces access policy, runs it with a timeout, masks sensitive columns, and audits every request.

It runs **fully offline** out of the box with a built-in rule-based translator (no API key, no internet), and scales up to Claude, OpenAI, or a local Ollama model for joins and complex logic. Databases: SQLite built in, PostgreSQL/MySQL and more via SQLAlchemy, and MongoDB.

- 🔭 **This repo:** AskQL v1.0 — CLI, HTTP API, Docker, and a 111-test suite with an accuracy gate in CI
- 🌱 **Next:** live-database smoke tests, SSO/OIDC, Redis-backed multi-replica state, embedding-based schema retrieval
- 🎨 **Also into:** the same profile's other work — Python, data analytics, networking, AI/ML (see [my profile](https://github.com/JDevender007))
- 📫 **Reach me:** [LinkedIn](https://www.linkedin.com/in/devender-j)

### 🎯 Focus Areas

<table>
<tr>
<td align="center" width="25%"><h3>🗄️</h3><b>Databases</b><br/><sub>SQLite, PostgreSQL, MySQL, MongoDB — one adapter interface</sub></td>
<td align="center" width="25%"><h3>🤖</h3><b>LLM Providers</b><br/><sub>Claude, OpenAI, Ollama local, offline translator</sub></td>
<td align="center" width="25%"><h3>🔒</h3><b>Safety &amp; Access</b><br/><sub>Read-only validation, RBAC allow-lists, PII masking, expiring keys</sub></td>
<td align="center" width="25%"><h3>📊</h3><b>Ops &amp; Quality</b><br/><sub>Audit log, metrics, cache, eval gate, Docker + CI</sub></td>
</tr>
</table>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 📈 By the Numbers

<div align="center">
<img src="./assets/stats.svg" width="100%" alt="111 tests passing, 100% eval accuracy, 3 database engines, 100% read-only and audited"/>
</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 📂 What You Get

| Component | What it is |
|---|---|
| ⌨️ **CLI** | `ask`, `shell` (follow-ups), `schema`, `import`, `keys`, `audit purge`, `eval`, `serve`, `version` |
| 🌐 **HTTP API** | `POST /ask` (JSON or CSV), `/schema`, `/feedback`, admin `/audit` + `/metrics`, browser UI, OpenAPI |
| 🗄️ **Adapters** | SQLite (stdlib only), SQLAlchemy (Postgres/MySQL/…), MongoDB — schema, validate, execute, ping |
| 🤖 **LLMs** | Anthropic, OpenAI-compatible, Ollama, and an offline rule-based translator |
| 🛡️ **Guardrails** | Single-SELECT validation, read-only execution, timeouts, self-repair, PII masking |
| 🧪 **Quality** | 111 pytest tests + execution-accuracy eval gate (100% on bundled cases) wired into CI |

<details>
<summary><b>🏗️ How AskQL is built</b></summary>

<br/>

```text
askql/
├── service.py      # orchestration: policy, cache, memory, audit, metrics
├── engine.py       # prompt → LLM → validate → execute → self-repair
├── policy.py       # RBAC allow-lists, PII protection
├── safety.py       # read-only SQL / MongoDB validators
├── auth.py         # hashed API keys with optional expiry, roles
├── store.py        # audit log, feedback, verified examples
├── infra.py        # rate limiter, TTL cache, session memory, metrics, JSON logs
├── api.py cli.py   # Flask API + UI; command-line interface
├── adapters/       # sqlite · sqlalchemy · mongo
├── llm/            # providers + offline translator
└── importer.py evaluation.py demo.py config.py schema.py errors.py
tests/  evals/  docs/  assets/
```

<br/>

```bash
pip install flask
python -m askql init-demo                       # sample database
python -m askql "average salary per city"       # works offline — no key needed
python -m askql serve                           # http://127.0.0.1:8000
```

</details>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🚀 Tech Stack

<div align="center">

<img src="https://skillicons.dev/icons?theme=dark&i=python,flask,sqlite,postgres,mongodb,docker,pytest,git,github,vscode&perline=10" alt="Skills"/>

</div>

### Languages
<p>
<img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white"/>
<img src="https://img.shields.io/badge/SQL-4479A1?style=flat-square&logo=mysql&logoColor=white"/>
</p>

### Frameworks & Libraries
<p>
<img src="https://img.shields.io/badge/Flask-000000?style=flat-square&logo=flask&logoColor=white"/>
<img src="https://img.shields.io/badge/SQLAlchemy-D71F00?style=flat-square"/>
<img src="https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white"/>
<img src="https://img.shields.io/badge/pandas-150458?style=flat-square&logo=pandas&logoColor=white"/>
</p>

### Databases
<p>
<img src="https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white"/>
<img src="https://img.shields.io/badge/PostgreSQL-336791?style=flat-square&logo=postgresql&logoColor=white"/>
<img src="https://img.shields.io/badge/MySQL-4479A1?style=flat-square&logo=mysql&logoColor=white"/>
<img src="https://img.shields.io/badge/MongoDB-47A248?style=flat-square&logo=mongodb&logoColor=white"/>
</p>

### Tools & Models
<p>
<img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white"/>
<img src="https://img.shields.io/badge/Git-F05032?style=flat-square&logo=git&logoColor=white"/>
<img src="https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white"/>
<img src="https://img.shields.io/badge/Ollama-000000?style=flat-square&logo=ollama&logoColor=white"/>
<img src="https://img.shields.io/badge/Claude-D97757?style=flat-square&logo=claude&logoColor=white"/>
<img src="https://img.shields.io/badge/OpenAI-412991?style=flat-square&logo=openai&logoColor=white"/>
</p>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🧭 Roadmap

<div align="center">
<img src="./assets/roadmap.svg" width="100%" alt="AskQL roadmap from v1.0 to embedding-based schema retrieval"/>
</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🐍 Contribution Snake

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/JDevender007/AskQL/output/github-snake-dark.svg" />
  <img alt="Contribution snake" src="https://raw.githubusercontent.com/JDevender007/AskQL/output/github-snake.svg" />
</picture>
</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

## 🤝 Connect With Me

<div align="center">

<a href="https://github.com/JDevender007"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"/></a>
<a href="https://www.linkedin.com/in/devender-j"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>

### Thanks for visiting AskQL.

**Building. Learning. Sharing.**

⭐ Explore the code and star the repo if AskQL is useful to you.

</div>
