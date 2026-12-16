"""The Control Center: OpenSky's window in the browser, served by the brain.

It gives Windows and Linux what only the Mac app had (run, stop, watch,
approve) and every platform the history, workflows, app permissions, memory
and audit log.

Who may use it: the page holds a token it got for a one-time link. The link is
printed on the brain's terminal or opened by it, never written to a file, so
another program of the same user cannot pick it up from disk. The server
listens on 127.0.0.1 only, refuses any other Host name (DNS rebinding) and any
foreign Origin, and serves nothing from the network.

While a task is acting, the page can stop it, answer its confirmations and
nothing else: an agent that clicks its way to this page cannot loosen a rule,
plant a memory or edit a workflow.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .. import about, budget, config
from ..policy import LEVELS, SUGGESTED_BLOCKS, foreground_app
from ..providers import VENDORS
from ..store import StoreError
from ..workflows import DAYS

STATIC = Path(__file__).with_name("static")
PAGES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css", "/mark.svg": "mark.svg"}
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
LINK_S = 600.0
MAX_BODY = 256 * 1024
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
    "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Refused(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Center:
    def __init__(self, hub, port: int, pinned: dict[str, str] | None = None):
        self.hub = hub
        self.port = port
        self.pinned = pinned or {}  # settings the command line decided
        self.tokens: set[str] = set()
        self.codes: dict[str, float] = {}

    # --------------------------------------------------------------- sign-in
    def link(self) -> str:
        """A one-time link, good for LINK_S. The code is in the fragment, which
        browsers never send to a server or put in a referrer."""
        code = secrets.token_urlsafe(24)
        self.codes[code] = time.monotonic() + LINK_S
        return f"http://127.0.0.1:{self.port}/#code={code}"

    def _redeem(self, code: Any) -> str:
        now = time.monotonic()
        self.codes = {c: t for c, t in self.codes.items() if t > now}
        match = next((c for c in self.codes if isinstance(code, str) and hmac.compare_digest(c, code)), None)
        if match is None:
            raise Refused(
                "This link was already used or has expired. Press Enter in the OpenSky terminal for a new one.", 401
            )
        del self.codes[match]
        token = secrets.token_urlsafe(32)
        self.tokens.add(token)
        return token

    def _check(self, request: Request) -> None:
        own = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if request.headers.get("host", "") not in own:
            raise Refused("wrong host", 403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in {f"http://{h}" for h in own}:
            raise Refused("wrong origin", 403)

    def _signed_in(self, request: Request) -> None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme != "Bearer" or not any(hmac.compare_digest(t.encode(), token.encode()) for t in self.tokens):
            raise Refused("Sign in with a link from the OpenSky terminal.", 401)

    # ---------------------------------------------------------------- server
    def app(self) -> Starlette:
        api = {
            ("GET", "/api/state"): self.state,
            ("POST", "/api/run"): self.run,
            ("POST", "/api/stop"): self.stop,
            ("POST", "/api/mode"): self.mode,
            ("POST", "/api/answer"): self.answer,
            ("GET", "/api/history"): self.history,
            ("POST", "/api/history/clear"): self.locked(self.clear_history),
            ("GET", "/api/workflows"): self.workflows,
            ("POST", "/api/workflows/save"): self.locked(self.save_workflow),
            ("POST", "/api/workflows/remove"): self.locked(self.remove_workflow),
            ("POST", "/api/workflows/run"): self.run_workflow,
            ("POST", "/api/workflows/resume"): self.resume_workflow,
            ("GET", "/api/memory"): self.memory,
            ("POST", "/api/memory/add"): self.locked(self.add_fact),
            ("POST", "/api/memory/remove"): self.locked(self.remove_fact),
            ("GET", "/api/permissions"): self.permissions,
            ("POST", "/api/permissions"): self.locked(self.set_permission),
            ("GET", "/api/audit"): self.audit,
            ("GET", "/api/settings"): self.settings,
            ("POST", "/api/settings"): self.locked(self.save_settings),
        }
        routes = [Route(path, self._page, methods=["GET"]) for path in PAGES]
        routes += [
            Route("/api/login", self._api(self.login, signed_in=False), methods=["POST"]),
            Route("/api/frame", self._frame, methods=["GET"]),
            Route("/api/question.jpg", self._frame, methods=["GET"]),
        ]
        routes += [Route(path, self._api(fn), methods=[verb]) for (verb, path), fn in api.items()]
        return Starlette(routes=routes)

    async def _page(self, request: Request) -> Response:
        try:
            self._check(request)
        except Refused as exc:
            return Response(str(exc), exc.status, HEADERS)
        path = STATIC / PAGES[request.url.path]
        return Response(path.read_bytes(), media_type=TYPES[path.suffix], headers=HEADERS)

    def _api(self, fn, signed_in: bool = True):
        async def handle(request: Request) -> Response:
            try:
                self._check(request)
                if signed_in:
                    self._signed_in(request)
                data: Any = dict(request.query_params)
                if request.method == "POST":
                    # A form on another site cannot send this type without a preflight.
                    if request.headers.get("content-type", "").partition(";")[0] != "application/json":
                        raise Refused("expected JSON", 415)
                    body = bytearray()
                    async for part in request.stream():
                        body += part
                        if len(body) > MAX_BODY:
                            raise Refused("too large", 413)
                    data = json.loads(bytes(body) or b"{}")
                    if not isinstance(data, dict):
                        raise Refused("expected an object")
                return JSONResponse(await fn(data), headers=HEADERS)
            except Refused as exc:
                return JSONResponse({"error": str(exc)}, exc.status, HEADERS)
            except (ValueError, KeyError, TypeError) as exc:
                # ValueError messages are written for the user; the others are a malformed request.
                message = str(exc) if isinstance(exc, ValueError) and str(exc) else "invalid request"
                return JSONResponse({"error": message}, 400, HEADERS)
            except Exception as exc:  # a bug: the page still gets words, the terminal the trace
                logging.getLogger("opensky.center").exception("request failed: %s", request.url.path)
                return JSONResponse({"error": f"Something went wrong in OpenSky ({type(exc).__name__})."}, 500, HEADERS)

        return handle

    def locked(self, fn):
        async def guarded(data):
            if self.hub.acting or self.hub.runner.busy:
                raise Refused("Stop the running task first. Nothing can be changed while OpenSky is acting.", 409)
            return await fn(data)

        return guarded

    # ------------------------------------------------------------------ live
    async def login(self, data):
        return dict(token=self._redeem(data.get("code")))

    async def state(self, _data):
        hub, cfg = self.hub, self.hub.cfg
        hub.desk.seen()
        s = hub.view()
        sessions = len(hub.sessions)
        pending = hub.desk.pending
        task = s.describe(s.tasks.get(s.current)) if s is not None and s.current else None
        flow = hub.book.run(hub.runner.current) if hub.runner.current else None
        return dict(
            client=None
            if not sessions
            else dict(
                count=sessions,
                platform=s.platform or "",
                mode=s.mode,
                modes=sorted(s.modes),
                app=s.target_app or "",
                own_pill=s.platform not in ("windows", "linux"),
            ),
            status=s.status if s is not None else "Listening",
            busy=hub.acting or hub.runner.busy,
            held=s.frames_held[0] if s is not None and s.frames_held else "",
            task=task,
            steps=[
                dict(detail=r["detail"], verdict=r["verdict"], result=r["result"], reason=r["reason"], t=r["t"])
                for r in hub.store.audit_rows(40)
                if s is not None and r["session"] == s.id
            ][:8],
            workflow=dict(name=flow["name"], step=flow["step"], steps=len(json.loads(flow["spec"])["steps"]))
            if flow
            else None,
            question=pending.describe() if pending else None,
            frame=s.ring.seq if s is not None and s.ring.newest() and not s.frames_held else None,
            provider=cfg.provider,
            today=dict(tokens=budget.used_today(hub.store), limit=cfg.max_daily_tokens),
            recent=hub.store.runs(6),
            next=[dict(name=w["name"], due=w["next_due"]) for w in hub.book.all() if w["next_due"]][:3],
        )

    async def _frame(self, request: Request) -> Response:
        try:
            self._check(request)
            self._signed_in(request)
        except Refused as exc:
            return Response(str(exc), exc.status, HEADERS)
        if request.url.path == "/api/question.jpg":
            jpeg = self.hub.desk.pending.picture if self.hub.desk.pending else None
        else:
            s = self.hub.view()
            frame = s.ring.newest() if s is not None and not s.frames_held else None
            jpeg = frame.jpeg if frame is not None else None
        if jpeg is None:
            return Response(status_code=204, headers=HEADERS)
        return Response(jpeg, media_type="image/jpeg", headers=HEADERS)

    async def run(self, data):
        text = data.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise Refused("Say what OpenSky should do.")
        if self.hub.runner.busy:
            raise Refused("A workflow is running. Stop it first.", 409)
        return await self.hub.run_text(text.strip())

    async def stop(self, _data):
        self.hub.runner.stop()
        for s in [*self.hub.sessions, *filter(None, [self.hub.preview])]:
            await s.stop()
        return dict(stopped=True)

    async def mode(self, data):
        s = self.hub.session()
        return await s.call("set_mode", mode=data["mode"])

    async def answer(self, data):
        why = self.hub.desk.answer(str(data["id"]), data.get("approved") is True)
        if why:
            raise Refused(why, 409)
        return dict(ok=True)

    # --------------------------------------------------------------- records
    async def history(self, data):
        return dict(runs=self.hub.store.runs(100, data.get("q", "")[:200]))

    async def clear_history(self, _data):
        self.hub.store.clear_runs()
        return dict(ok=True)

    async def workflows(self, _data):
        return dict(workflows=self.hub.book.all(), runs=self.hub.book.runs(), days=list(DAYS))

    async def save_workflow(self, data):
        ref = data.get("id")
        return dict(id=self.hub.book.save(data["workflow"], int(ref) if ref is not None else None))

    async def remove_workflow(self, data):
        return dict(removed=self.hub.book.remove(int(data["id"])))

    async def run_workflow(self, data):
        params = data.get("params") or {}
        if not isinstance(params, dict):
            raise Refused("invalid values")
        return dict(run=self.hub.runner.start(int(data["id"]), {str(k): str(v) for k, v in params.items()}))

    async def resume_workflow(self, data):
        return dict(run=self.hub.runner.resume(int(data["id"])))

    async def memory(self, _data):
        return dict(facts=self.hub.store.facts(), recall=self.hub.cfg.recall)

    async def add_fact(self, data):
        return dict(id=self.hub.store.add_fact(data["text"]))

    async def remove_fact(self, data):
        return dict(removed=self.hub.store.remove_fact(int(data["id"])))

    async def permissions(self, _data):
        rules = self.hub.policy.apps()
        s = self.hub.view()
        front = next(iter(filter(None, s.front_apps())), "") if s is not None else foreground_app() or ""
        seen = [r["app"] for r in self.hub.store._rows("SELECT DISTINCT app FROM audit WHERE app != '' LIMIT 50")]
        return dict(rules=rules, levels=list(LEVELS), front=front, seen=seen, suggested=list(SUGGESTED_BLOCKS))

    async def set_permission(self, data):
        self.hub.policy.set(data["app"], data["level"])
        self.hub.store.audit("rule", f"{data['app']}: {data['level']}", result="saved")
        return dict(rules=self.hub.policy.apps())

    async def audit(self, data):
        before = data.get("before")
        check = self.hub.store.verify_audit()
        rows = self.hub.store.audit_rows(100, int(before) if before else None)
        return dict(rows=rows, ok=check.ok, message=check.message)

    # -------------------------------------------------------------- settings
    async def settings(self, _data):
        from ..cli import _key_vendor

        cfg = self.hub.cfg
        keys = {}
        for spec in [cfg.provider, cfg.decider, cfg.stt, *cfg.fallback_providers]:
            vendor = _key_vendor(spec)
            if vendor:
                names = cfg.key_envs.get(vendor) or [vendor.upper() + "_API_KEY"]
                keys[vendor] = dict(env=cfg.api_key_source(vendor) or names[0], found=cfg.api_key(vendor) is not None)
        return dict(
            values={k: getattr(cfg, k) for k in config.SETTINGS_KEYS},
            pinned=config.pinned_settings() | self.pinned,
            keys=keys,
            vendors=sorted(v for v in VENDORS if v != "fake"),
            file=str(config.settings_path()),
            data_dir=cfg.data_dir,
            about=about.payload(),
        )

    async def save_settings(self, data):
        pinned = config.pinned_settings() | self.pinned
        changes = {}
        for key, value in data.items():
            if key not in config.SETTINGS_KEYS:
                raise Refused(f"unknown setting {key}")
            if key in pinned:
                raise Refused(f"{key} is set in {pinned[key]}. Change it there.")
            changes[key] = _setting(key, getattr(config.Config(), key), value)
        saved = config.read_settings() | changes
        path = config.settings_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(saved, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        for key, value in changes.items():
            setattr(self.hub.cfg, key, value)  # the next task uses it
        self.hub.store.audit("settings", ", ".join(sorted(changes)), result="saved")
        return dict(saved=sorted(changes))


def _setting(key: str, default: Any, value: Any) -> Any:
    value = config._checked(key, default, value)
    if key.startswith("max_") and not 0 <= value <= 10**12:
        raise StoreError("A limit is 0 (none) or more.")
    if key == "provider" or key == "fallback_providers":
        specs = [value] if key == "provider" else value
        if len(specs) > 5:
            raise StoreError("List up to 5 fallback models.")
        for spec in specs:
            vendor, model = config.split_spec(spec)
            if vendor not in VENDORS or (not model and vendor not in ("chatgpt", "codex")):
                raise StoreError(f"{spec!r} is not a model. Write it as vendor:model, such as openai:gpt-6-luna.")
            if key == "fallback_providers" and vendor == "fake":
                raise StoreError("The demo model cannot be a fallback.")
    if key == "decider":
        from ..decide import DECIDERS

        if config.split_spec(value)[0] not in set(DECIDERS) - {"fake"}:
            raise StoreError(f"{value!r} is not a safety checker. Try local or openai:gpt-6-luna.")
    if key == "stt_language" and value and not (value.isascii() and len(value) <= 10):
        raise StoreError("Use a language code such as en, ur or fr.")
    return value
