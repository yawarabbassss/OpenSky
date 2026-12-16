"""opensky about | history | memory | rules | audit | workflows: the local record from a terminal."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from .config import load_config
from .policy import LEVELS, Policy, PolicyError
from .store import Store, StoreError
from .workflows import WorkflowBook


def _when(t: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else ""


def _open(args):
    cfg = load_config(getattr(args, "config", None))
    return cfg, Store.in_data_dir(cfg.data_dir)


def _plain(fn):
    """Refusals in one line, and the store closed."""

    def run(args) -> int:
        cfg, store = _open(args)
        try:
            return fn(args, cfg, store) or 0
        except (StoreError, PolicyError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        finally:
            store.close()

    return run


def cmd_about(_args) -> int:
    from .about import text

    print(text())
    return 0


@_plain
def cmd_history(args, _cfg, store) -> int:
    if args.clear:
        store.clear_runs()
        print("history cleared")
        return 0
    for r in store.runs(args.n, args.query or ""):
        tokens = r["input_tokens"] + r["output_tokens"]
        print(
            f"{_when(r['started'])}  {r['status']:<11} {r['source']:<9} {r['title']}"
            + (f"  [{tokens} tokens]" if tokens else "")
        )
        if r["summary"] and r["status"] != "done":
            print(f"{'':18}{r['summary']}")
    return 0


@_plain
def cmd_memory(args, _cfg, store) -> int:
    if args.memory_cmd == "add":
        print(f"remembered as {store.add_fact(args.text)}")
    elif args.memory_cmd == "remove":
        if not store.remove_fact(args.id):
            raise StoreError("no fact with that number")
        print("forgotten")
    else:
        for f in store.facts():
            print(f"{f['id']:>3}  {f['text']}")
    return 0


@_plain
def cmd_rules(args, cfg, store) -> int:
    policy = Policy.in_data_dir(cfg.data_dir)
    if args.app:
        if not args.level:
            raise PolicyError(f"say what is allowed there: {', '.join(LEVELS)}")
        policy.set(args.app, args.level)
        store.audit("rule", f"{args.app}: {args.level}", result="saved")
    rules = policy.apps()
    for app, level in rules.items():
        print(f"{level:<6} {app}")
    if not rules:
        print("no rules: the safety gate decides in every app")
    return 0


@_plain
def cmd_audit(args, _cfg, store) -> int:
    check = store.verify_audit()
    if not args.verify:
        for r in reversed(store.audit_rows(args.n)):
            what = f"{_when(r['t'])}  {r['app'] or '-':<16} {r['detail']}"
            print(
                f"{what}  -> {r['verdict'] or r['kind']}, {r['result']}" + (f" ({r['reason']})" if r["reason"] else "")
            )
    print(("OK: " if check.ok else "CHANGED: ") + check.message)
    return 0 if check.ok else 1


@_plain
def cmd_workflows(args, _cfg, store) -> int:
    book = WorkflowBook(store)
    if args.workflows_cmd == "import":
        data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        for flow in data if isinstance(data, list) else [data]:
            book.save(flow)
            print(f"saved {flow['name']}")
    elif args.workflows_cmd == "export":
        keep = ("name", "steps", "retries", "schedule", "defaults")
        print(json.dumps([{k: w[k] for k in keep} for w in book.all()], ensure_ascii=False, indent=2))
    elif args.workflows_cmd == "run":
        from .mcp import Bridge

        params = {}
        for pair in args.set or []:
            name, eq, value = pair.partition("=")
            if not eq:
                raise StoreError(f"--set takes NAME=VALUE, got {pair!r}")
            params[name] = value
        try:
            asyncio.run(Bridge().brain_call("run_workflow", name=args.name, params=params))
        except ValueError as exc:
            raise StoreError(str(exc)) from None
        print("started; watch it in the Control Center")
    else:
        for w in book.all():
            print(
                f"{w['name']}  ({len(w['steps'])} steps)" + (f"  next {_when(w['next_due'])}" if w["next_due"] else "")
            )
    return 0


def add_parsers(sub) -> None:
    a = sub.add_parser("about", help="who makes OpenSky")
    a.set_defaults(func=cmd_about)

    h = sub.add_parser("history", help="what OpenSky ran, and how it ended")
    h.add_argument("query", nargs="?", help="only runs that contain this text")
    h.add_argument("-n", type=int, default=20)
    h.add_argument("--clear", action="store_true", help="forget every finished run")
    h.set_defaults(func=cmd_history)

    m = sub.add_parser("memory", help="facts OpenSky keeps in mind for every task")
    ms = m.add_subparsers(dest="memory_cmd")
    ms.add_parser("list", help="show them (the default)")
    ms.add_parser("add", help="remember one fact").add_argument("text")
    ms.add_parser("remove", help="forget one, by its number").add_argument("id", type=int)
    m.set_defaults(func=cmd_memory)

    r = sub.add_parser("rules", help="what OpenSky may do in an app: opensky rules Slack ask")
    r.add_argument("app", nargs="?")
    r.add_argument("level", nargs="?", choices=LEVELS)
    r.set_defaults(func=cmd_rules)

    u = sub.add_parser("audit", help="every click and key OpenSky sent, and whether the log is intact")
    u.add_argument("-n", type=int, default=40)
    u.add_argument("--verify", action="store_true", help="only check the log; exit 1 if it was changed")
    u.set_defaults(func=cmd_audit)

    w = sub.add_parser("workflows", help="saved workflows: list, run, import or export")
    ws = w.add_subparsers(dest="workflows_cmd")
    ws.add_parser("list", help="show them (the default)")
    wr = ws.add_parser("run", help="run one in the brain that is open now")
    wr.add_argument("name")
    wr.add_argument("--set", action="append", metavar="NAME=VALUE", help="fill in a {NAME} blank")
    ws.add_parser("import", help="add workflows from a JSON file").add_argument("file")
    ws.add_parser("export", help="print every workflow as JSON")
    w.set_defaults(func=cmd_workflows)
