<div align="center">

<img src="./assets/header.svg" width="100%" alt="AskQL — Ask your database, in plain English"/>

<img src="./assets/typing.svg" width="100%" alt="Ask a question, get one safe read-only query"/>

<a href="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml"><img src="https://github.com/JDevender007/AskQL/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+"/>
<img src="https://img.shields.io/badge/Tests-111%20passing-brightgreen?style=flat-square" alt="111 tests passing"/>
<img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License"/>

<img src="./assets/marquee.svg" width="100%" alt="Python · Flask · SQLite · PostgreSQL · MySQL · MongoDB · Docker · Ollama"/>

</div>

<img src="./assets/divider.svg" width="100%" alt=""/>

AskQL turns plain-English questions into **one safe, read-only query** — validated, permission-checked, executed with a timeout, and audited. Works fully offline, or with Claude, OpenAI, or a local Ollama model.

```bash
pip install flask
python -m askql init-demo                  # sample database
python -m askql "average salary per city"  # → SELECT city, AVG(salary) ... GROUP BY city
```

## Highlights

- **Databases:** SQLite · PostgreSQL/MySQL (SQLAlchemy) · MongoDB
- **Safe by default:** read-only validation, RBAC allow-lists, PII masking, query timeouts
- **Offline-first:** rule-based translator needs no API key or internet
- **Production-ready:** API keys with expiry, audit log, rate limiting, Prometheus metrics, Docker, CI eval gate — 111 tests

## Run the API

```bash
python -m askql keys create --user alice --role analyst --expires-days 90
python -m askql serve   # http://127.0.0.1:8000
```

`POST /ask` · `GET /schema` · `GET /health` · `GET /metrics` (admin) — full details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), security model in [docs/SECURITY.md](docs/SECURITY.md), settings in [.env.example](.env.example).

```bash
python -m pytest tests -q                                    # test suite
python -m askql eval evals/demo_cases.json --min-accuracy 0.9  # accuracy gate
```

<img src="./assets/divider.svg" width="100%" alt=""/>

<div align="center">

<a href="https://github.com/JDevender007"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"/></a>
<a href="https://www.linkedin.com/in/devender-j"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" alt="LinkedIn"/></a>

**Building. Learning. Sharing.** · MIT License

</div>
