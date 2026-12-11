# Security model

## Threats considered

| Threat | Mitigation | Residual risk |
|---|---|---|
| LLM writes a destructive query (hallucination or prompt injection in the question) | Validator allows one `SELECT`/`WITH` only; keywords checked outside literals/comments; read-only connection (`mode=ro`, `SET TRANSACTION READ ONLY`, always rollback) | Validator is a tokenizer, not a full SQL parser; the read-only connection is the backstop |
| User asks for data they should not see | Per-role table allow-list (schema view + parser check + hidden-table token scan); PII columns hidden from prompt, rejected if used, masked in results | Table extraction is best-effort. **Use DB GRANTs / row-level security as the real boundary.** WHERE-clause inference on a masked column is blocked only because restricted column names are rejected anywhere in the query |
| Expensive query exhausts the database | Row limit, per-query timeout (SQLite progress handler, PostgreSQL `statement_timeout`, MySQL `max_execution_time`, Mongo `maxTimeMS`), rate limit per key | In-process rate limiter: with N replicas each allows the full rate; use a shared store (Redis) |
| Stolen / leaked API key | Keys are 192-bit random, stored only as SHA-256, revocable, shown once; file mode 0600; optional expiry (`keys create --expires-days 90`) | Rotation is manual (issue new key, revoke old) |
| Credential brute force | 192-bit keys make guessing infeasible; constant-time compare | Add network-level throttling at the proxy |
| Sensitive data sent to an LLM vendor | Only table/column names are sent by default; `ASKQL_SAMPLE_ROWS=0`; PII columns removed from the prompt; local Ollama option | Table/column names themselves may be sensitive; question text is sent to the provider |
| Log / audit leakage | Audit stores questions and queries, never result rows; request IDs are validated | Questions may contain personal data; set a retention policy (`Store.purge_audit(days)`) |
| Web: XSS, clickjacking, MIME sniffing, oversize bodies | Output escaped in UI; CSP, `X-Frame-Options`, `nosniff`; 16 KB body cap; `no-store` on API responses | UI keeps the key in `sessionStorage`; serve over HTTPS only |

## Deployment checklist

1. **Create a dedicated read-only database user** with `SELECT` on only the tables you intend to expose. Never use an owner/admin account.
2. Terminate TLS in front of the app (nginx, Caddy, cloud load balancer). Do not expose port 8000 directly.
3. Keep `ASKQL_AUTH=true`. Issue one key per person or service; revoke on departure (`python -m askql keys revoke ID`).
4. Define `policy.json` for non-admin roles; review what `GET /schema` returns for each role.
5. Set `ASKQL_QUERY_TIMEOUT_S` and `ASKQL_ROW_LIMIT` to values your database can absorb.
6. Ship logs (stdout JSON) and scrape `/metrics`; alert on `askql_requests_total{code="policy"}` and `{code="unsafe"}` spikes, which indicate probing or injection attempts.
7. Decide a retention period for `audit.db` and schedule `python -m askql audit purge --days 90` (check size any time with `audit stats`).
8. Run the accuracy gate (`askql eval`) before changing model, prompt or glossary.

## Not included (known gaps)

- SSO / OIDC (keys only), row-level security rules. (Per-key expiry is supported via `--expires-days`.)
- Shared state for multi-replica rate limiting and caching.
- Full SQL AST parsing (e.g. `sqlglot`) for tighter table/column extraction.
- Encrypted-at-rest audit database.
