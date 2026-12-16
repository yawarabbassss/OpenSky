"""Workflows: named steps in plain words that OpenSky runs in order, by hand or on a schedule.

A step is a request like one the user would type, with `{name}` blanks filled
in for each run. Each step is an ordinary task: planned on the live screen,
verified, through the same safety gate, confirmations, app rules and limits. A
step that does not finish is tried again (`retries`), then the workflow stops
there and can be continued from that step.

A scheduled run gets no extra rights. It starts only when one client is
connected and idle, and a confirmation nobody answers counts as no.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from .redact import redact
from .store import Store, StoreError

MAX_STEPS = 30
MAX_STEP_CHARS = 1000
MAX_WORKFLOWS = 100
LATE_S = 15 * 60  # a due run that cannot start this long after its time is skipped
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
BLANK = re.compile(r"\{([A-Za-z][A-Za-z0-9_ ]{0,39})\}")
# How a step may end and still be worth another try. Not: a stop by the user,
# a block, a limit, a refusal.
RETRY = {"error", "max_turns", "stuck", "unverified", "timeout"}


def workflow_key(name: str) -> str:
    return " ".join(name.split()).casefold()


@dataclass(frozen=True)
class Schedule:
    at: str  # "HH:MM", this computer's time
    days: tuple[str, ...] = DAYS

    @classmethod
    def read(cls, data: Any) -> Schedule | None:
        if data is None:
            return None
        if not isinstance(data, dict) or set(data) - {"at", "days"}:
            raise StoreError("A schedule has a time and days.")
        at, days = data.get("at"), data.get("days", list(DAYS))
        if not isinstance(at, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
            raise StoreError("Write the time as HH:MM, such as 09:30.")
        if not isinstance(days, list) or not days or any(d not in DAYS for d in days):
            raise StoreError("Pick at least one day.")
        return cls(at, tuple(d for d in DAYS if d in days))

    def after(self, t: float) -> float:
        """The first due time after `t`, in local time (so it stays at 09:30
        when the clocks change)."""
        hour, minute = map(int, self.at.split(":"))
        day = datetime.datetime.fromtimestamp(t).date()
        for ahead in range(8):
            d = day + datetime.timedelta(days=ahead)
            due = datetime.datetime.combine(d, datetime.time(hour, minute)).timestamp()
            if due > t and DAYS[d.weekday()] in self.days:
                return due
        raise AssertionError("a schedule with a day is due within a week")


@dataclass(frozen=True)
class Workflow:
    name: str
    steps: tuple[str, ...]
    retries: int = 1
    schedule: Schedule | None = None
    defaults: tuple[tuple[str, str], ...] = ()

    @property
    def blanks(self) -> list[str]:
        return list(dict.fromkeys(b for s in self.steps for b in BLANK.findall(s)))

    @classmethod
    def read(cls, data: Any) -> Workflow:
        if not isinstance(data, dict):
            raise StoreError("That is not a workflow.")
        if extra := set(data) - {"name", "steps", "retries", "schedule", "defaults"}:
            raise StoreError(f"Unknown workflow fields: {', '.join(sorted(map(str, extra)))}.")
        name, steps, retries = data.get("name"), data.get("steps"), data.get("retries", 1)
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or not name.isprintable():
            raise StoreError("Give the workflow a name of up to 80 characters.")
        if not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
            raise StoreError("Write the steps as lines of text.")
        steps = [" ".join(s.split()) for s in steps if s.strip()]
        if not 1 <= len(steps) <= MAX_STEPS:
            raise StoreError(f"A workflow has 1 to {MAX_STEPS} steps.")
        if any(len(s) > MAX_STEP_CHARS for s in steps):
            raise StoreError(f"Keep each step under {MAX_STEP_CHARS} characters.")
        if any(redact(s) != s for s in steps):
            raise StoreError("A step looks like it holds a key or password. OpenSky does not store those.")
        if type(retries) is not int or not 0 <= retries <= 3:
            raise StoreError("Retries go from 0 to 3.")
        defaults = data.get("defaults") or {}
        if not isinstance(defaults, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in defaults.items()
        ):
            raise StoreError("Default values are text.")
        flow = cls(
            " ".join(name.split()),
            tuple(steps),
            retries,
            Schedule.read(data.get("schedule")),
            tuple(sorted((k, v) for k, v in defaults.items() if v.strip())),
        )
        if flow.schedule and (empty := [b for b in flow.blanks if b not in dict(flow.defaults)]):
            raise StoreError(f"A scheduled workflow needs a default value for {', '.join(empty)}.")
        return flow

    def payload(self) -> dict[str, Any]:
        s = self.schedule
        return dict(
            name=self.name,
            steps=list(self.steps),
            retries=self.retries,
            schedule=dict(at=s.at, days=list(s.days)) if s else None,
            defaults=dict(self.defaults),
        )

    def fill(self, params: dict[str, str]) -> list[str]:
        values = dict(self.defaults) | {k: v for k, v in params.items() if isinstance(v, str) and v.strip()}
        if missing := [b for b in self.blanks if b not in values]:
            raise StoreError(f"Fill in {', '.join(missing)}.")
        values = {k: " ".join(v.split())[:500] for k, v in values.items()}
        return [BLANK.sub(lambda m: values[m.group(1)], s) for s in self.steps]


class WorkflowBook:
    """The saved workflows (store.py tables workflows and workflow_runs)."""

    def __init__(self, store: Store):
        self.store = store
        self.db = store.db

    def all(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self.db.execute("SELECT * FROM workflows ORDER BY name COLLATE NOCASE")]

    @staticmethod
    def _row(r) -> dict[str, Any]:
        flow = Workflow.read(json.loads(r["spec"]))
        return dict(id=r["id"], next_due=r["next_due"], blanks=flow.blanks, **flow.payload())

    def get(self, ref: int | str) -> dict[str, Any]:
        col, value = ("id", ref) if isinstance(ref, int) else ("key", workflow_key(ref))
        row = self.db.execute(f"SELECT * FROM workflows WHERE {col}=?", (value,)).fetchone()
        if row is None:
            raise StoreError("No workflow by that name.")
        return self._row(row)

    def save(self, data: Any, workflow_id: int | None = None) -> int:
        flow = Workflow.read(data)
        now, key, spec = time.time(), workflow_key(flow.name), json.dumps(flow.payload(), ensure_ascii=False)
        due = flow.schedule.after(now) if flow.schedule else None
        other = self.db.execute("SELECT id FROM workflows WHERE key=?", (key,)).fetchone()
        if other and other["id"] != workflow_id:
            raise StoreError(f"A workflow named {flow.name!r} already exists.")
        if workflow_id is None:
            if self.db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0] >= MAX_WORKFLOWS:
                raise StoreError(f"OpenSky keeps up to {MAX_WORKFLOWS} workflows.")
            return self.store._insert(
                "INSERT INTO workflows (name, key, spec, created, updated, next_due) VALUES (?,?,?,?,?,?)",
                (flow.name, key, spec, now, now, due),
            )
        self.get(workflow_id)
        self.db.execute(
            "UPDATE workflows SET name=?, key=?, spec=?, updated=?, next_due=? WHERE id=?",
            (flow.name, key, spec, now, due, workflow_id),
        )
        return workflow_id

    def remove(self, workflow_id: int) -> bool:
        return self.db.execute("DELETE FROM workflows WHERE id=?", (workflow_id,)).rowcount > 0

    def due(self, now: float) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM workflows WHERE next_due <= ? ORDER BY next_due", (now,))
        return [self._row(r) for r in rows]

    def reschedule(self, workflow_id: int, now: float) -> None:
        flow = Workflow.read({k: v for k, v in self.get(workflow_id).items() if k not in ("id", "next_due", "blanks")})
        due = flow.schedule.after(now) if flow.schedule else None
        self.db.execute("UPDATE workflows SET next_due=? WHERE id=?", (due, workflow_id))

    # ------------------------------------------------------------------ runs
    def open_run(self, flow: dict, steps: list[str], params: dict, trigger: str) -> int:
        return self.store._insert(
            "INSERT INTO workflow_runs (workflow, name, spec, params, trigger, started, status) "
            "VALUES (?,?,?,?,?,?,'running')",
            (
                flow["id"],
                flow["name"],
                json.dumps(dict(steps=steps, retries=flow["retries"]), ensure_ascii=False),
                json.dumps(params, ensure_ascii=False),
                trigger,
                time.time(),
            ),
        )

    def at_step(self, run_id: int, step: int) -> None:
        self.db.execute("UPDATE workflow_runs SET step=? WHERE id=?", (step, run_id))

    def close_run(self, run_id: int, status: str, message: str = "") -> None:
        self.db.execute(
            "UPDATE workflow_runs SET ended=?, status=?, message=? WHERE id=?",
            (time.time(), status, redact(message)[:500], run_id),
        )

    def skipped(self, flow: dict, why: str) -> None:
        run_id = self.open_run(flow, list(flow["steps"]), {}, "schedule")
        self.close_run(run_id, "skipped", why)

    def runs(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self.store._rows("SELECT * FROM workflow_runs ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["steps"] = json.loads(r.pop("spec"))["steps"]
            r.pop("params")
        return rows

    def run(self, run_id: int) -> dict[str, Any]:
        row = self.store._one("SELECT * FROM workflow_runs WHERE id=?", (run_id,))
        if row is None:
            raise StoreError("Unknown workflow run.")
        return row


class WorkflowRunner:
    """Runs one workflow at a time in the connected client's session."""

    def __init__(self, book: WorkflowBook, session_for):
        self.book = book
        # () -> the one connected session, or raises ValueError saying why not.
        self.session_for = session_for
        self.job: asyncio.Task | None = None
        self.current: int | None = None  # workflow run id
        self._stop = False

    @property
    def busy(self) -> bool:
        return self.job is not None and not self.job.done()

    def start(self, ref: int | str, params: dict[str, str] | None = None, trigger: str = "you") -> int:
        flow = self.book.get(ref)
        spec = {k: v for k, v in flow.items() if k not in ("id", "next_due", "blanks")}
        steps = Workflow.read(spec).fill(params or {})
        session = self._ready()
        run_id = self.book.open_run(flow, steps, params or {}, trigger)
        self._launch(session, run_id, steps, flow["retries"], 0, trigger)
        return run_id

    def resume(self, run_id: int) -> int:
        """Carry on from the step that did not finish."""
        row = self.book.run(run_id)
        if row["status"] in ("running", "done", "skipped"):
            raise StoreError("Only a run that stopped part-way can continue.")
        spec = json.loads(row["spec"])
        session = self._ready()
        self.book.db.execute("UPDATE workflow_runs SET status='running', ended=NULL, message='' WHERE id=?", (run_id,))
        self._launch(session, run_id, spec["steps"], spec["retries"], row["step"], "you")
        return run_id

    def _ready(self):
        if self.busy:
            raise StoreError("Another workflow is running.")
        session = self.session_for()
        session.idle()
        return session

    def _launch(self, session, run_id, steps, retries, first, trigger) -> None:
        self._stop = False
        self.current = run_id
        self.job = asyncio.create_task(self._run(session, run_id, steps, retries, first, trigger))

    def stop(self) -> None:
        """No further step or retry starts. The session's own stop ends the step running now."""
        self._stop = True

    async def _run(self, session, run_id, steps, retries, first, trigger) -> None:
        status, message = "error", ""
        try:
            for i in range(first, len(steps)):
                self.book.at_step(run_id, i)
                for attempt in range(retries + 1):
                    status, message = await self._step(session, run_id, steps[i], trigger)
                    if self._stop or status not in RETRY or attempt == retries:
                        break
                if status != "done":
                    message = f"Step {i + 1}: {message or status}"
                    return
            self.book.at_step(run_id, len(steps))
            message = ""
        except asyncio.CancelledError:
            status, message = "stopped", "OpenSky closed while this ran"
            raise
        except Exception as exc:
            status, message = "error", f"{type(exc).__name__}: {exc}"
        finally:
            session.workflow_run = None
            self.current = None
            self.book.close_run(run_id, status, message)

    async def _step(self, session, run_id, text, trigger) -> tuple[str, str]:
        if self._stop:
            return "stopped", "You stopped it"
        session.workflow_run = run_id
        # Not user=True: a step never saves a fact or starts a saved routine.
        source = "schedule" if trigger == "schedule" else "workflow"
        done = None
        for provider in (None, session.cfg.provider):
            task = await session.start(text, provider=provider, source=source)
            if session.job is not None:
                await asyncio.gather(session.job, return_exceptions=True)
            done = session.last_result
            # "Open the sales sheet" reads like the instant command `open`.
            # When no app has that name, the step goes to the model.
            if self._stop or done is None or not (done[3] and done[1] == "error"):
                break
        if self._stop:
            return "stopped", "You stopped it"
        if done is None or done[0] != task["task_id"]:
            return "stopped", "The task was stopped"
        return done[1], done[2]


async def run_schedule(book: WorkflowBook, runner: WorkflowRunner, log, *, every_s: float = 15.0) -> None:
    """Start what is due. A run that cannot start (no client, busy) waits up to
    LATE_S, then is recorded as skipped, so nothing runs at a surprising time."""
    while True:
        tick(book, runner, log, time.time())
        await asyncio.sleep(every_s)


def tick(book: WorkflowBook, runner: WorkflowRunner, log, now: float) -> None:
    for flow in book.due(now):
        late = now - flow["next_due"]
        why = "OpenSky was not running at its time"
        if late <= LATE_S:
            try:
                runner.start(flow["id"], trigger="schedule")
                book.reschedule(flow["id"], now)
                log(f"scheduled workflow started: {flow['name']}")
                return  # one at a time; the next tick sees the others
            except ValueError as exc:
                why = str(exc)
                if late < LATE_S - 30:
                    continue  # try again on the next tick
        book.skipped(flow, why)
        book.reschedule(flow["id"], now)
        log(f"scheduled workflow skipped: {flow['name']} ({why})")
