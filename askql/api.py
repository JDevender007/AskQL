"""Flask API.

  GET  /                 browser UI
  GET  /health           liveness
  GET  /ready            readiness (pings the database)
  GET  /version          {"name": "AskQL", "version": ...}
  GET  /openapi.json     API description
  GET  /schema           schema as visible to the caller's role      [viewer+]
  POST /ask              {"question", "session_id"?, "format"?}       [viewer+]
  POST /feedback         {"request_id", "verdict": "up"|"down"}      [viewer+]
  GET  /audit            recent audit rows                           [admin]
  GET  /metrics          Prometheus metrics                          [admin]
  POST /admin/refresh-schema                                         [admin]
"""
from __future__ import annotations

import csv
import functools
import io
import logging
import re
import time
import uuid

from flask import Flask, Response, g, jsonify, request

from .auth import KeyStore, Principal
from .config import Settings
from .infra import RateLimiter, log
from .service import QueryService

_SESSION_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_RID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_STATUS = {
    "empty": 400, "too_long": 400, "unsafe": 422, "policy": 403, "cannot_answer": 422,
    "execution": 422, "timeout": 504, "llm": 502,
}

PAGE = """<!doctype html><meta charset=utf-8><title>AskQL</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>
body{font:15px system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
.row{display:flex;gap:.5rem;margin-bottom:.6rem}input{flex:1;padding:.6rem;border:1px solid #bbb;border-radius:6px;font:inherit}
button{padding:.6rem 1.1rem;border:0;border-radius:6px;background:#2b5fd9;color:#fff;font:inherit;cursor:pointer}
button.s{background:#eee;color:#222;padding:.3rem .7rem}pre{background:#f4f4f6;padding:.8rem;border-radius:6px;overflow:auto}
table{border-collapse:collapse;width:100%;margin-top:.5rem}th,td{border:1px solid #ddd;padding:.35rem .6rem;text-align:left}
th{background:#f4f4f6}.err{color:#b00020}.meta{color:#666;font-size:13px}
</style>
<h2>Ask your database</h2>
<div class=row><input id=k type=password placeholder="API key (askql_...) - leave empty if auth is off"></div>
<form id=f class=row><input id=q placeholder="e.g. average salary per city" autofocus><button>Ask</button></form>
<div id=out></div>
<script>
const out=document.getElementById('out'), K=document.getElementById('k');
let sid=Math.random().toString(36).slice(2,12), last=null;
try{K.value=sessionStorage.getItem('askql_key')||''}catch(e){}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const hdr=()=>{const h={'Content-Type':'application/json'};if(K.value)h['Authorization']='Bearer '+K.value;return h};
async function fb(v){await fetch('/feedback',{method:'POST',headers:hdr(),body:JSON.stringify({request_id:last,verdict:v})});
  document.getElementById('fb').textContent='Thanks for the feedback.'}
window.fb=fb;
document.getElementById('f').onsubmit=async e=>{
  e.preventDefault(); out.textContent='Thinking...';
  try{sessionStorage.setItem('askql_key',K.value)}catch(e){}
  const r=await fetch('/ask',{method:'POST',headers:hdr(),
    body:JSON.stringify({question:document.getElementById('q').value,session_id:sid})});
  const d=await r.json(); last=d.request_id; let h='';
  if(d.query) h+='<h4>Generated query</h4><pre>'+esc(d.query)+'</pre>';
  if(d.error) h+='<p class=err>'+esc(d.error)+'</p>';
  else{
    h+='<p class=meta>'+d.row_count+' row(s)'+(d.truncated?' (truncated)':'')+(d.cached?' &middot; cached':'')
      +' &middot; '+esc(d.llm)+' &middot; '+d.duration_ms+' ms'
      +(d.masked_columns&&d.masked_columns.length?' &middot; masked: '+esc(d.masked_columns.join(', ')):'')+'</p>';
    h+='<table><tr>'+d.columns.map(c=>'<th>'+esc(c)+'</th>').join('')+'</tr>'
      +d.rows.map(r=>'<tr>'+r.map(v=>'<td>'+esc(typeof v==='object'&&v!==null?JSON.stringify(v):v)+'</td>').join('')+'</tr>').join('')+'</table>';
    h+='<p id=fb><button class=s onclick="fb(\\'up\\')">Correct</button> <button class=s onclick="fb(\\'down\\')">Wrong</button></p>';
  }
  out.innerHTML=h;
};
</script>"""

OPENAPI = {
    "openapi": "3.0.3",
    "info": {"title": "AskQL API", "version": "1.0.0",
             "description": "Natural-language questions to read-only database queries."},
    "components": {"securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}},
    "security": [{"bearer": []}],
    "paths": {
        "/ask": {"post": {"summary": "Ask a question", "requestBody": {"required": True, "content": {
            "application/json": {"schema": {"type": "object", "required": ["question"], "properties": {
                "question": {"type": "string"}, "session_id": {"type": "string"},
                "format": {"type": "string", "enum": ["json", "csv"], "default": "json"}}}}}},
            "responses": {"200": {"description": "Result"}, "400": {"description": "Bad input"},
                          "401": {"description": "Missing/invalid key"}, "403": {"description": "Policy violation"},
                          "422": {"description": "Unanswerable or rejected query"},
                          "429": {"description": "Rate limited"}, "504": {"description": "Query timed out"}}}},
        "/feedback": {"post": {"summary": "Mark an answer correct or wrong (improves future answers)"}},
        "/schema": {"get": {"summary": "Schema visible to your role"}},
        "/audit": {"get": {"summary": "Recent audit log (admin)"}},
        "/metrics": {"get": {"summary": "Prometheus metrics (admin)"}},
        "/health": {"get": {"summary": "Liveness", "security": []}},
        "/version": {"get": {"summary": "App name and version", "security": []}},
        "/ready": {"get": {"summary": "Readiness", "security": []}},
    },
}


def create_app(service: QueryService | None = None, settings: Settings | None = None,
               keystore: KeyStore | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
    app.json.sort_keys = False

    holder: dict = {"service": service}

    def svc() -> QueryService:
        if holder["service"] is None:  # lazy: lets gunicorn import the module without a DB
            holder["service"] = QueryService.from_settings(settings)
        return holder["service"]

    cfg = settings or (service.settings if service else Settings.from_env())
    keys = keystore or KeyStore(cfg.keys_file)
    limiter = RateLimiter(cfg.rate_limit_per_min)

    # --------------------------------------------------------------- plumbing
    @app.before_request
    def _start():
        rid = request.headers.get("X-Request-ID", "")
        g.request_id = rid if _RID_RE.match(rid) else uuid.uuid4().hex[:16]
        g.t0 = time.perf_counter()

    @app.after_request
    def _finish(resp: Response):
        resp.headers["X-Request-ID"] = g.get("request_id", "-")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.path == "/":
            resp.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'"
            )
            resp.headers["X-Frame-Options"] = "DENY"
        else:
            resp.headers["Cache-Control"] = "no-store"
        if request.path not in {"/health", "/ready"}:
            s = holder["service"]
            if s:
                s.metrics.inc("askql_http_requests_total", path=request.path, status=resp.status_code)
                log(s.logger, "http", level=logging.INFO, request_id=g.get("request_id"), method=request.method,
                    path=request.path, status=resp.status_code,
                    ms=round((time.perf_counter() - g.t0) * 1000, 1))
        return resp

    def err(message: str, status: int, code: str = "error", **extra):
        return jsonify(ok=False, error=message, error_code=code, request_id=g.request_id, **extra), status

    @app.errorhandler(404)
    def _404(_):
        return err("Not found.", 404, "not_found")

    @app.errorhandler(405)
    def _405(_):
        return err("Method not allowed.", 405, "method_not_allowed")

    @app.errorhandler(413)
    def _413(_):
        return err("Request body too large.", 413, "too_large")

    @app.errorhandler(FileNotFoundError)
    def _db_missing(e):
        # e.g. the configured SQLite file does not exist yet: the service
        # cannot be constructed, so report unavailable (503), not a 500 bug.
        logging.getLogger("askql").error("database unavailable", extra={"extra_fields": {"request_id": g.get("request_id")}})
        return err("Database unavailable.", 503, "unavailable")

    @app.errorhandler(Exception)
    def _500(e):
        logging.getLogger("askql").exception("unhandled", extra={"extra_fields": {"request_id": g.get("request_id")}})
        return err("Internal server error.", 500, "internal")

    def requires(minimum_role: str):
        def deco(fn):
            @functools.wraps(fn)
            def wrapper(*a, **kw):
                if cfg.auth_enabled:
                    h = request.headers.get("Authorization", "")
                    token = h[7:].strip() if h.lower().startswith("bearer ") else request.headers.get("X-API-Key", "")
                    principal = keys.verify(token)
                    if principal is None:
                        resp = err("Missing or invalid API key.", 401, "unauthorized")
                        resp[0].headers["WWW-Authenticate"] = "Bearer"
                        return resp
                else:
                    principal = Principal("anonymous", cfg.anon_role)
                if not principal.can(minimum_role):
                    return err(f"Requires role '{minimum_role}'.", 403, "forbidden")
                ok, retry = limiter.allow(principal.key_id if cfg.auth_enabled else request.remote_addr or "anon")
                if not ok:
                    svc().metrics.inc("askql_rate_limited_total")
                    resp = err("Rate limit exceeded.", 429, "rate_limited", retry_after=round(retry, 1))
                    resp[0].headers["Retry-After"] = str(max(1, int(retry + 0.999)))
                    return resp
                g.principal = principal
                return fn(*a, **kw)
            return wrapper
        return deco

    # ----------------------------------------------------------------- routes
    @app.get("/")
    def index():
        return Response(PAGE, mimetype="text/html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/version")
    def version():
        from . import __version__

        return {"name": "AskQL", "version": __version__}

    @app.get("/ready")
    def ready():
        try:
            svc().ready()
            return {"status": "ready"}
        except Exception as e:
            return jsonify(status="unavailable", detail=e.__class__.__name__), 503

    @app.get("/openapi.json")
    def openapi():
        return jsonify(OPENAPI)

    @app.get("/schema")
    @requires("viewer")
    def schema():
        s = svc()
        if request.args.get("format") == "json":
            view, _ = s._view(g.principal.role)
            return jsonify(dialect=s.engine.schema.dialect, schema=view.to_dict())
        return jsonify(dialect=s.engine.schema.dialect, schema=s.schema_text(g.principal))

    @app.post("/ask")
    @requires("viewer")
    def ask():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("question"), str):
            return err("Body must be JSON with a string 'question'.", 400, "bad_request")
        sid = body.get("session_id")
        if sid is not None and not (isinstance(sid, str) and _SESSION_RE.match(sid)):
            return err("session_id must match [A-Za-z0-9_-]{1,64}.", 400, "bad_request")
        fmt = body.get("format", "json")
        if fmt not in ("json", "csv"):
            return err("format must be 'json' (default) or 'csv'.", 400, "bad_request")
        d = svc().ask(body["question"], g.principal, sid, g.request_id)
        status = 200 if d["ok"] else _STATUS.get(d.get("error_code"), 422)
        if fmt == "csv" and d["ok"]:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(d["columns"])
            w.writerows(d["rows"])
            resp = Response(buf.getvalue(), mimetype="text/csv")
            resp.headers["Content-Disposition"] = "attachment; filename=askql-result.csv"
            resp.headers["X-Request-ID"] = g.request_id
            resp.headers["X-Row-Count"] = str(d["row_count"])
            return resp
        return jsonify(d), status

    @app.post("/feedback")
    @requires("viewer")
    def feedback():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get("verdict") not in ("up", "down") \
                or not isinstance(body.get("request_id"), str):
            return err("Body must be {'request_id': str, 'verdict': 'up'|'down'}.", 400, "bad_request")
        if not svc().feedback(body["request_id"], body["verdict"], g.principal):
            return err("Unknown request_id.", 404, "not_found")
        return jsonify(ok=True)

    @app.get("/audit")
    @requires("admin")
    def audit():
        limit = request.args.get("limit", "50", type=str)
        limit = int(limit) if limit.isdigit() else 50
        s = svc()
        return jsonify(stats=s.store.stats(), rows=s.store.recent(limit, request.args.get("user")))

    @app.get("/metrics")
    @requires("admin")
    def metrics():
        return Response(svc().metrics.render(), mimetype="text/plain; version=0.0.4")

    @app.post("/admin/refresh-schema")
    @requires("admin")
    def refresh():
        svc().refresh_schema()
        return jsonify(ok=True, tables=len(svc().engine.schema.tables))

    return app


def main() -> None:  # pragma: no cover
    import os

    # Dev server. In production run:  gunicorn -w 2 --threads 4 "askql.api:create_app()"
    # threaded=True: a keep-alive client must not be able to park the server.
    create_app().run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")), threaded=True)


if __name__ == "__main__":  # pragma: no cover
    main()
