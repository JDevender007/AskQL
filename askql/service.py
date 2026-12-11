"""QueryService: the one place that combines the engine with every enterprise
concern (RBAC policy, PII masking, cache, memory, audit, metrics)."""
from __future__ import annotations

import time
import uuid

from .config import Settings
from .engine import AskQLEngine
from .errors import PolicyViolationError
from .auth import Principal
from .infra import ConversationMemory, Metrics, TTLCache, log, setup_logging
from .llm.base import BaseLLM
from .policy import Policy, check_query, mask_rows, referenced_tables
from .schema import Schema
from .store import Store


class QueryService:
    def __init__(
        self,
        engine: AskQLEngine,
        settings: Settings,
        policy: Policy | None = None,
        store: Store | None = None,
        cache: TTLCache | None = None,
        memory: ConversationMemory | None = None,
        metrics: Metrics | None = None,
    ):
        self.engine = engine
        self.settings = settings
        self.policy = policy or Policy.default()
        self.store = store or Store(settings.audit_db)
        self.cache = cache or TTLCache(settings.cache_ttl_s, settings.cache_size)
        self.memory = memory or ConversationMemory(settings.history_turns, settings.session_ttl_s)
        self.metrics = metrics or Metrics()
        self.logger = setup_logging(settings.log_level)
        self._epoch = 0
        self._views: dict[str, tuple[Schema, set[str]]] = {}

    @classmethod
    def from_settings(cls, settings: Settings | None = None, llm: BaseLLM | None = None,
                      engine: AskQLEngine | None = None) -> "QueryService":
        settings = settings or Settings.from_env()
        engine = engine or AskQLEngine.from_url(
            settings.database_url,
            llm=llm,
            row_limit=settings.row_limit,
            max_retries=settings.max_retries,
            sample_rows=settings.sample_rows,
            query_timeout_s=settings.query_timeout_s,
        )
        return cls(engine, settings, Policy.load(settings.policy_file))

    # ------------------------------------------------------------ schema views
    def _view(self, role: str) -> tuple[Schema, set[str]]:
        if role not in self._views:
            rp = self.policy.for_role(role)
            restricted = self.policy.restricted_columns(self.engine.schema, role)
            self._views[role] = (self.engine.schema.view(rp.allowed_tables, restricted), restricted)
        return self._views[role]

    def schema_text(self, principal: Principal) -> str:
        return self._view(principal.role)[0].to_prompt()

    def refresh_schema(self) -> None:
        self.engine.refresh_schema()
        self._views.clear()
        self._epoch += 1
        self.cache.clear()

    def ready(self) -> None:
        self.engine.adapter.ping()

    # --------------------------------------------------------------------- ask
    def _usable_examples(self, question: str, check) -> list[tuple[str, str]]:
        ok = []
        for q, query in self.store.similar_examples(question):
            try:
                check(query)
                ok.append((q, query))
            except PolicyViolationError:
                continue  # never show a role an example that touches data it cannot see
        return ok

    def ask(self, question: str, principal: Principal, session_id: str | None = None,
            request_id: str | None = None) -> dict:
        t0 = time.perf_counter()
        rid = request_id or uuid.uuid4().hex[:16]
        question = (question or "").strip()
        cached = False

        if not question:
            d = {"question": question, "ok": False, "error": "Question is empty.", "error_code": "empty",
                 "rows": [], "columns": [], "row_count": 0}
        elif len(question) > self.settings.max_question_chars:
            d = {"question": question[:80] + "...", "ok": False, "error_code": "too_long", "rows": [],
                 "columns": [], "row_count": 0,
                 "error": f"Question too long (max {self.settings.max_question_chars} characters)."}
        else:
            d, cached = self._answer(question, principal, session_id)

        duration = time.perf_counter() - t0
        d.update(request_id=rid, cached=cached, duration_ms=round(duration * 1000, 1))
        status = "ok" if d["ok"] else "error"
        self.store.record(
            request_id=rid, user=principal.user, role=principal.role, question=question[:2000],
            query=d.get("query"), status=status, error_code=d.get("error_code"),
            error=(d.get("error") or "")[:500] or None, rows=d.get("row_count", 0),
            attempts=d.get("attempts", 0), duration_ms=d["duration_ms"], cached=int(cached), llm=d.get("llm"),
        )
        self.metrics.inc("askql_requests_total", status=status, code=d.get("error_code") or "none")
        if cached:
            self.metrics.inc("askql_cache_hits_total")
        self.metrics.observe(duration)
        log(self.logger, "ask", request_id=rid, user=principal.user, role=principal.role,
            status=status, code=d.get("error_code"), rows=d.get("row_count", 0),
            attempts=d.get("attempts", 0), cached=cached, duration_ms=d["duration_ms"])
        return d

    def _answer(self, question: str, principal: Principal, session_id: str | None) -> tuple[dict, bool]:
        view, restricted = self._view(principal.role)
        rp = self.policy.for_role(principal.role)
        all_tables = {t.lower() for t in self.engine.schema.table_names()}

        def check(query: str) -> None:
            check_query(query, view, all_tables, rp.allowed_tables, restricted)

        history = self.memory.messages(principal.user, session_id)
        key = None if history else (self._epoch, principal.role, " ".join(question.lower().split()))
        if key:
            hit = self.cache.get(key)
            if hit:
                return dict(hit), True

        res = self.engine.ask(
            question,
            schema=view,
            history=history,
            examples=self._usable_examples(question, check),
            glossary=self.policy.glossary or None,
            check=check,
        )
        if res.error is None:
            res.rows, res.masked_columns = mask_rows(res.columns, res.rows, restricted)
            if res.query:
                self.memory.add(principal.user, session_id, question, res.query)
        d = res.to_dict()
        if key and d["ok"]:
            self.cache.set(key, d)
        return d, False

    # ---------------------------------------------------------------- feedback
    def feedback(self, request_id: str, verdict: str, principal: Principal) -> bool:
        if verdict not in {"up", "down"}:
            raise ValueError("verdict must be 'up' or 'down'")
        row = self.store.get(request_id)
        if not row or (row["user"] != principal.user and not principal.can("admin")):
            return False
        ok = self.store.add_feedback(request_id, principal.user, verdict)
        if ok:
            self.cache.clear()  # a down-vote must not keep serving the cached answer
            self.metrics.inc("askql_feedback_total", verdict=verdict)
        return ok
