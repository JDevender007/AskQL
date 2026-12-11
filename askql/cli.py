"""Command line interface.

  python -m askql init-demo
  python -m askql import data.csv --db demo.db [--table t] [--replace]
  python -m askql ask "question"          (or just: python -m askql "question")
  python -m askql shell
  python -m askql schema
  python -m askql keys create --user alice --role analyst [--expires-days 90] | list | revoke ID
  python -m askql audit purge --days 90 | stats
  python -m askql eval cases.json [--min-accuracy 0.8]
  python -m askql serve
  python -m askql version
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .auth import KeyStore, Principal
from .config import Settings
from .errors import AskQLError

COMMANDS = {"init-demo", "import", "ask", "shell", "schema", "keys", "eval", "serve", "version", "audit"}


def _service(args):
    from .service import QueryService

    settings = Settings.from_env()
    if getattr(args, "db", None):
        settings = Settings(**{**settings.__dict__, "database_url": args.db})
    return QueryService.from_settings(settings)


def _print(d: dict) -> None:
    if d.get("query"):
        print(f"\n  query: {d['query']}")
    if not d["ok"]:
        print(f"  error: {d['error']}")
        return
    if not d["rows"]:
        print("  (no rows)")
        return
    cols, rows = d["columns"], d["rows"]
    widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) for i, c in enumerate(cols)]
    print("  " + " | ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
    print("  " + "-+-".join("-" * w for w in widths))
    for r in rows:
        print("  " + " | ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    extra = " (truncated)" if d["truncated"] else ""
    masked = f"  masked: {', '.join(d['masked_columns'])}" if d.get("masked_columns") else ""
    print(f"  {d['row_count']} row(s){extra}  [{d['llm']}, {d['duration_ms']} ms]{masked}")


def _db_path(url: str) -> str:
    return url.split("sqlite:///", 1)[1] if url.startswith("sqlite:///") else url


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv.insert(0, "ask")  # `python -m askql "question"` still works

    p = argparse.ArgumentParser(prog="askql", description="Ask your database questions in plain English.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_db(sp):
        sp.add_argument("--db", help="database URL (default: ASKQL_DATABASE_URL or sqlite:///demo.db)")

    sp = sub.add_parser("init-demo", help="create demo.db sample data")
    sp.add_argument("--path", default="demo.db")

    sp = sub.add_parser("import", help="import a CSV/Excel file into SQLite")
    sp.add_argument("file")
    sp.add_argument("--db", default="demo.db", help="SQLite file (default demo.db)")
    sp.add_argument("--table")
    sp.add_argument("--replace", action="store_true")

    sp = sub.add_parser("ask", help="ask one question")
    sp.add_argument("question")
    sp.add_argument("--json", action="store_true", help="print the full JSON result (for scripting/pipes)")
    add_db(sp)
    sp = sub.add_parser("shell", help="interactive mode")
    add_db(sp)
    sp = sub.add_parser("schema", help="print the schema")
    sp.add_argument("--json", action="store_true", help="print the schema as JSON")
    add_db(sp)

    sp = sub.add_parser("keys", help="manage API keys")
    ksub = sp.add_subparsers(dest="kcmd", required=True)
    kc = ksub.add_parser("create")
    kc.add_argument("--user", required=True)
    kc.add_argument("--role", required=True, choices=["viewer", "analyst", "admin"])
    kc.add_argument("--expires-days", type=int, default=None,
                    help="expire the key after this many days (default: never)")
    ksub.add_parser("list")
    kr = ksub.add_parser("revoke")
    kr.add_argument("key_id")

    sp = sub.add_parser("eval", help="measure execution accuracy on a case file")
    sp.add_argument("cases")
    sp.add_argument("--min-accuracy", type=float, default=0.0)
    sp.add_argument("--json", action="store_true", help="print the full JSON report")
    add_db(sp)

    sp = sub.add_parser("audit", help="inspect / maintain the audit log")
    asub = sp.add_subparsers(dest="acmd", required=True)
    ap = asub.add_parser("purge", help="delete audit rows older than N days")
    ap.add_argument("--days", type=int, required=True)
    asub.add_parser("stats", help="print audit statistics as JSON")

    sub.add_parser("serve", help="run the dev web server")
    sub.add_parser("version", help="print the AskQL version")

    args = p.parse_args(argv)
    local_admin = Principal("cli", "admin")

    try:
        if args.cmd == "version":
            from . import __version__

            print(f"AskQL {__version__}")
            return 0

        if args.cmd == "init-demo":
            from .demo import create_demo_db

            print("Created", create_demo_db(args.path))
            return 0

        if args.cmd == "import":
            from .importer import import_file

            table, n = import_file(args.file, _db_path(args.db), args.table, args.replace)
            print(f"Imported {n} row(s) into table '{table}' in {args.db}")
            return 0

        if args.cmd == "keys":
            ks = KeyStore(Settings.from_env().keys_file)
            if args.kcmd == "create":
                print("API key (shown once, store it safely):\n  "
                      + ks.create(args.user, args.role, expires_days=args.expires_days))
            elif args.kcmd == "list":
                for k in ks.list():
                    state = "REVOKED" if k["revoked"] else ("EXPIRED" if k.get("expired") else "active")
                    print(f"  {k['id']}  {k['user']:<16} {k['role']:<8} {state}")
            else:
                found = ks.revoke(args.key_id)
                print("Revoked." if found else "No such key id.")
                return 0 if found else 1
            return 0

        if args.cmd == "audit":
            from .store import Store

            store = Store(Settings.from_env().audit_db)
            if args.acmd == "purge":
                if args.days < 1:
                    print("error: --days must be at least 1", file=sys.stderr)
                    return 2
                n = store.purge_audit(args.days)
                print(f"Purged {n} audit row(s) older than {args.days} day(s).")
            else:  # stats
                print(json.dumps(store.stats(), indent=2))
            return 0

        if args.cmd == "serve":
            from .api import main as serve

            serve()
            return 0

        svc = _service(args)
        if args.cmd == "schema":
            if getattr(args, "json", False):
                print(json.dumps(svc.engine.schema.to_dict(), indent=2))
            else:
                print(svc.engine.schema.to_prompt())
            return 0
        if args.cmd == "eval":
            from .evaluation import evaluate, load_cases

            rep = evaluate(svc.engine, load_cases(args.cases))
            if args.json:
                print(json.dumps(rep, indent=2))
            else:
                for c in rep["cases"]:
                    print(f"  {'PASS' if c['pass'] else 'FAIL'}  {c['question']}"
                          + ("" if c["pass"] else f"   <- {c['reason']}"))
                print(f"\n  accuracy {rep['accuracy']:.0%} ({rep['passed']}/{rep['total']}), "
                      f"avg {rep['avg_ms']} ms, errors: {rep['errors'] or 'none'}")
            return 0 if rep["accuracy"] >= args.min_accuracy else 1
        if args.cmd == "ask":
            d = svc.ask(args.question, local_admin)
            if getattr(args, "json", False):
                print(json.dumps(d, indent=2, default=str))
            else:
                _print(d)
            return 0 if d["ok"] else 1

        print(f"Connected ({svc.engine.schema.dialect}, LLM: {svc.engine.llm.name}). "
              "Follow-ups work in this session. Type 'exit' to quit.")
        while True:
            try:
                q = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() in {"exit", "quit"}:
                break
            if q:
                _print(svc.ask(q, local_admin, session_id="shell"))
        return 0
    except (AskQLError, FileNotFoundError, FileExistsError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
