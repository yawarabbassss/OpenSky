"""WebSocket sessions and an owner-only local control channel.

POSIX uses a unix socket in ~/.opensky (0700). Windows has no asyncio unix
server, so there the control channel is a loopback TCP port; its port and a
random per-run token go to ~/.opensky/control-<port>.json, protected by the
user profile's ACLs, and every request must carry that token.
"""

import asyncio
import functools
import hashlib
import hmac
import itertools
import json
import logging
import os
import secrets
import socket
import sqlite3
import struct
import sys
import tempfile
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidUpgrade

from ..policy import Policy
from ..store import Store
from ..workflows import WorkflowBook, WorkflowRunner, run_schedule
from .approvals import ApprovalDesk
from .dispatch import DryRunOnly, MissingKey
from .session import Session


def socket_path(port):
    directory = Path.home() / ".opensky"
    if sys.platform == "win32":
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"control-{port}.json"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        directory.chmod(0o700)
        info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("~/.opensky must be private (0700)")
    return directory / f"control-{port}.sock"


# The app that starts this brain puts a fresh random token here (public
# #958). Read once and removed from the environment, so programs the brain
# starts never inherit it; never logged, never written anywhere.
OWNER_TOKEN_ENV = "OPENSKY_OWNER_TOKEN"

# The token itself never crosses the socket. The app sends a fresh nonce and
# HMAC(token, APP_ROLE + nonce); the brain answers HMAC(token, BRAIN_ROLE +
# nonce) in session.created. Each side proves it holds the token, and the
# two labels keep one side's proof from being replayed as the other's.
OWNER_APP_ROLE = b"opensky owner app\n"
OWNER_BRAIN_ROLE = b"opensky owner brain\n"


def take_owner_token() -> str | None:
    token = os.environ.pop(OWNER_TOKEN_ENV, None)
    return token if token and len(token) >= 32 else None


def owner_proof(token: str, role: bytes, nonce: str) -> str:
    return hmac.new(token.encode(), role + nonce.encode(), hashlib.sha256).hexdigest()


def _valid_nonce(nonce) -> bool:
    return isinstance(nonce, str) and 32 <= len(nonce) <= 128 and nonce.isascii() and nonce.isalnum()


class Hub:
    def __init__(self, cfg, owner_token=None):
        self.cfg = cfg
        self.sessions = set()
        # A session that proves this token in session.create is the app that
        # started the brain: it may set the user's settings (Drive,
        # confirmations, the Live provider). A brain started with a token
        # serves that app only; a brain started by hand (no token) serves any
        # local client, and those can only make settings stricter.
        self._owner_token = owner_token
        # Task ids for every session of this brain: a reconnect starts a new
        # session but never reuses an id, so an MCP client polling an id from
        # before it gets "unknown task", not a newer task (public #1039).
        self.task_ids = functools.partial(next, itertools.count(1))
        # Shared by every session of this brain: the local record, the user's
        # app rules, and the confirmations the Control Center answers.
        self.desk = ApprovalDesk()
        self._store = None
        self._runner = None
        self.preview = None  # a dry-run session of the brain's own, when no client is connected
        self._nonces = set()  # owner nonces already used: a proof is good once

    @property
    def store(self):
        """The local record. The Control Center and workflows cannot work
        without it, so a file that cannot be opened is an error here."""
        if self._store is None:
            self._store = Store.in_data_dir(self.cfg.data_dir)
        return self._store

    @property
    def policy(self):
        return Policy.in_data_dir(self.cfg.data_dir)

    @property
    def book(self):
        return WorkflowBook(self.store)

    @property
    def runner(self):
        if self._runner is None:
            self._runner = WorkflowRunner(self.book, self.session)
        return self._runner

    def session(self):
        """The one connected client's session, for workflows and the mode switch."""
        if not self.sessions:
            raise ValueError("No OpenSky client is connected, so nothing can act")
        if len(self.sessions) > 1:
            raise ValueError("More than one client is connected. Close all but one")
        return next(iter(self.sessions))

    def view(self):
        """The session the Control Center shows: the client's, else the preview."""
        return next(iter(self.sessions)) if len(self.sessions) == 1 else self.preview

    @property
    def acting(self) -> bool:
        return any(s.turn_busy() for s in [*self.sessions, *filter(None, [self.preview])])

    async def run_text(self, text):
        """A task typed in the Control Center. Without a client it is a dry
        run on the brain's own capture: planned and shown, nothing is sent."""
        if self.sessions:
            return await self.session().start(text, user=True)
        if self.preview is None:
            self.preview = Session(self.cfg, task_ids=self.task_ids, store=self._store)
        try:
            await self.preview.ensure_capture()
        except Exception as exc:
            # Linux has no capture of the brain's own, a Mac may lack the permission.
            preview, self.preview = self.preview, None
            await preview.close()
            raise ValueError(
                f"OpenSky cannot see the screen by itself here ({type(exc).__name__}). Connect a client first: "
                "the Mac app, or opensky-windows or opensky-linux with --stay"
            ) from exc
        return await self.preview.start(text, user=True)

    async def close(self):
        if self._runner is not None and self._runner.busy:
            self._runner.stop()
            self._runner.job.cancel()
            await asyncio.gather(self._runner.job, return_exceptions=True)
        preview, self.preview = self.preview, None
        if preview is not None:
            await preview.close()
        if self._store is not None:
            self._store.close()
            self._store = None

    async def hub_call(self, op, name="", params=None):
        """Control calls about the brain, not one session (MCP, the CLI)."""
        if op == "workflows":
            keep = ("name", "steps", "blanks", "schedule")
            return [{k: w[k] for k in keep} for w in self.book.all()]
        params = params or {}
        if not isinstance(name, str) or not isinstance(params, dict):
            raise ValueError("invalid workflow call")
        return dict(run=self.runner.start(name, {str(k): str(v) for k, v in params.items()}, trigger="agent"))

    @property
    def owner_only(self) -> bool:
        return self._owner_token is not None

    def owner_proof(self, data) -> str | None:
        """The brain's answer when `data` proves the owner token, else None.
        Pops the owner fields so nothing after this sees them."""
        nonce = data.pop("owner_nonce", None)
        presented = data.pop("owner_proof", None)
        data.pop("owner_token", None)  # the old form: the raw token is no longer accepted
        token = self._owner_token
        if token is None or not _valid_nonce(nonce) or not isinstance(presented, str) or nonce in self._nonces:
            return None
        if not hmac.compare_digest(presented.encode(), owner_proof(token, OWNER_APP_ROLE, nonce).encode()):
            return None
        self._nonces.add(nonce)
        return owner_proof(token, OWNER_BRAIN_ROLE, nonce)

    def is_owner(self, data) -> bool:
        return self.owner_proof(data) is not None

    async def websocket(self, ws):
        if ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        s = Session(self.cfg, ws, task_ids=self.task_ids, desk=self.desk, store=self._store)
        try:
            async with asyncio.timeout(10):
                raw = await ws.recv()
            if not isinstance(raw, str):
                raise ValueError
            first = json.loads(raw)
            if not isinstance(first["data"], dict):
                raise ValueError
            if first["type"] != "session.create":
                raise ValueError
            proof = self.owner_proof(first["data"])  # pops the owner fields before anything sees the data
            if proof is None and self.owner_only:
                # The app's brain: another local process or user gets no
                # session, so no planning on the user's keys and no notes.
                await ws.close(1008, "this brain serves only the app that started it")
                return
            s.owner = proof is not None
            s.owner_proof = proof
            await s.create(first["data"])
            self.sessions.add(s)
            if self.preview is not None:  # the client's screen from here on
                preview, self.preview = self.preview, None
                await preview.close()
            async for msg in ws:
                try:
                    await s.receive(msg)
                except DryRunOnly as exc:
                    await s.emit("error", code="dry_run_only", message=str(exc))
                except MissingKey as exc:
                    await s.emit("error", code="missing_key", message=str(exc))
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    RecursionError,
                    OverflowError,
                    SyntaxError,
                    struct.error,
                    OSError,
                ):
                    await s.emit(
                        "error",
                        code="bad_event",
                        message="Invalid event or busy session",
                    )
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
            await ws.close(1008, "invalid session.create or missing consent")
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(self, reader, writer, *, token=None):
        try:
            async with asyncio.timeout(5):
                line = await reader.readline()
            req = json.loads(line)
            if token is not None:  # Windows loopback port: anyone local can connect
                presented = req.pop("token", None) if isinstance(req, dict) else None
                if not isinstance(presented, str) or not hmac.compare_digest(presented, token):
                    raise ValueError("unauthorized")
            if isinstance(req, dict) and req.get("op") in ("workflows", "run_workflow"):
                result = {"value": await self.hub_call(**req)}
            elif not self.sessions:
                result = {"offline": True}
            elif len(self.sessions) > 1:
                raise ValueError("connect only one app for MCP control")
            else:
                result = {"value": await next(iter(self.sessions)).call(**req)}
        except ValueError as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "control request failed"}
        try:
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()


class _WindowsControl:
    """Loopback control server plus its endpoint file, removed on exit."""

    def __init__(self, server, path):
        self.server = server
        self.path = path

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.path.unlink(missing_ok=True)
        self.server.close()
        await self.server.wait_closed()
        return False


async def _start_windows_control(hub, path):
    token = secrets.token_hex(32)
    server = await asyncio.start_server(lambda r, w: hub.control(r, w, token=token), "127.0.0.1", 0, limit=256 << 10)
    path = Path(path)
    tmp = None
    try:
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"port": server.sockets[0].getsockname()[1], "token": token}))
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        server.close()
        await server.wait_closed()
        raise
    return _WindowsControl(server, path)


class _ProbeFilter(logging.Filter):
    """Drop websockets' "opening handshake failed" traceback when the peer was
    only checking the port: the macOS app connects and closes to see whether a
    brain is listening, and plain HTTP clients send `Connection: close`. Any
    other handshake failure keeps its traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage() != "opening handshake failed" or not record.exc_info:
            return True
        exc = record.exc_info[1]
        probe = isinstance(exc, InvalidUpgrade) or (
            isinstance(exc, InvalidMessage) and isinstance(exc.__cause__, EOFError)
        )
        return not probe


def ws_logger() -> logging.Logger:
    log = logging.getLogger("opensky.server.ws")
    if not any(isinstance(f, _ProbeFilter) for f in log.filters):
        log.addFilter(_ProbeFilter())
    return log


@asynccontextmanager
async def control_center(hub, port, pinned, on_ready):
    """The Control Center's web server and the workflow schedule, for the
    life of the brain. Loopback only, whatever --host says."""
    import uvicorn

    from ..center import Center

    hub.store.close_stale_runs()
    hub.store.prune()
    center = Center(hub, port, pinned)
    # Bound here, so a port in use is a plain error before the brain says it is ready.
    sock = socket.create_server(("127.0.0.1", port))
    server = uvicorn.Server(
        uvicorn.Config(center.app(), log_level="warning", access_log=False, lifespan="off", timeout_graceful_shutdown=2)
    )
    server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]
    web = asyncio.create_task(server._serve([sock]))  # serve() would take over Ctrl+C
    schedule = asyncio.create_task(run_schedule(hub.book, hub.runner, lambda line: print(line, flush=True)))
    try:
        on_ready(center)
        yield center
    finally:
        schedule.cancel()
        server.should_exit = True
        await asyncio.gather(schedule, web, return_exceptions=True)


async def serve(host, port, cfg, *, center_port=None, pinned=None, on_center=lambda center: None):
    """`center_port`: also serve the Control Center there and run scheduled
    workflows; `on_center` gets it once it listens."""
    hub = Hub(cfg, owner_token=take_owner_token())
    path = socket_path(port)
    if getattr(cfg, "record_runs", False):
        try:
            _ = hub.store
        except (OSError, sqlite3.Error) as exc:
            print(f"note: the local record is off: {exc}", flush=True)
            cfg.record_runs = False
    extra = control_center(hub, center_port, pinned or {}, on_center) if center_port else nullcontext()
    try:
        await _serve(hub, host, port, path, extra)
    finally:
        await hub.close()


async def _serve(hub, host, port, path, extra):
    async with listen(hub.websocket, host, port, max_size=8 << 20, origins=[None], logger=ws_logger()):
        if sys.platform == "win32":
            control = await _start_windows_control(hub, path)
        else:
            control = await asyncio.start_unix_server(hub.control, path)
        async with control, extra:
            await asyncio.Future()
