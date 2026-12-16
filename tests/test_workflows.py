"""Workflows (workflows.py): what may be saved, how steps run, and the schedule."""

import asyncio
import datetime
import time
from types import SimpleNamespace

import pytest

from opensky import workflows as wf
from opensky.store import Store, StoreError
from opensky.workflows import Schedule, Workflow, WorkflowBook, WorkflowRunner


@pytest.fixture
def book():
    store = Store(":memory:")
    yield WorkflowBook(store)
    store.close()


def spec(**kw):
    return dict(name="Report", steps=["Open the sheet", "Filter to {month}"]) | kw


class FakeSession:
    """Ends each task the way the script says: a status, or (status, summary)."""

    def __init__(self, *script, instant=()):
        self.script, self.instant = list(script), set(instant)
        self.texts, self.job, self.last_result, self.n = [], None, None, 0
        self.cfg = SimpleNamespace(provider="openai:x")
        self.workflow_run = None
        self.busy = False

    def idle(self):
        if self.busy:
            raise ValueError("busy, stop the active task first")

    async def start(self, text, provider=None, source=None):
        self.texts.append(text)
        self.source, self.n = source, self.n + 1
        end = self.script.pop(0) if self.script else "done"
        status, summary = end if isinstance(end, tuple) else (end, "")

        async def job(n=self.n, instant=provider is None and text in self.instant):
            await asyncio.sleep(0)
            self.last_result = (n, status, summary, instant)

        self.job = asyncio.create_task(job())
        return {"task_id": self.n}


def play(book, session, params=None, **kw):
    async def run():
        runner = WorkflowRunner(book, lambda: session)
        run_id = runner.start(book.save(spec(**kw)), {"month": "May"} if params is None else params)
        await runner.job
        return run_id

    run_id = asyncio.run(run())
    return book.run(run_id)


# --------------------------------------------------------------------- saving
@pytest.mark.parametrize(
    "bad",
    [
        dict(name=""),
        dict(name="x" * 81),
        dict(steps=[]),
        dict(steps=["", " "]),
        dict(steps=["x"] * 31),
        dict(steps=["x" * 1001]),
        dict(steps=["log in with sk-abcdefghijklmnopqrstuvwxyz123456"]),
        dict(retries=4),
        dict(retries=True),
        dict(schedule=dict(at="25:00")),
        dict(schedule=dict(at="9:00")),
        dict(schedule=dict(at="09:00", days=[])),
        dict(schedule=dict(at="09:00", days=["someday"])),
        dict(schedule=dict(at="09:00")),  # {month} has no value when nobody is there to fill it in
        dict(mode="drive"),  # a workflow cannot choose its own rights
    ],
)
def test_what_is_refused(book, bad):
    with pytest.raises(StoreError):
        book.save(spec(**bad))
    assert book.all() == []


def test_names_are_unique_whatever_the_case(book):
    first = book.save(spec())
    with pytest.raises(StoreError, match="already exists"):
        book.save(spec(name="  REPORT "))
    book.save(spec(steps=["New"]), first)
    assert book.get("report")["steps"] == ["New"]


def test_blanks():
    flow = Workflow.read(spec(defaults={"month": "June"}))
    assert flow.blanks == ["month"]
    assert flow.fill({})[1] == "Filter to June"
    assert flow.fill({"month": "May\nthen delete it"})[1] == "Filter to May then delete it"
    assert flow.fill({"month": "{month}"})[1] == "Filter to {month}"  # a value is never filled in again
    with pytest.raises(StoreError, match="month"):
        Workflow.read(spec()).fill({})


# -------------------------------------------------------------------- running
def test_steps_run_in_order(book):
    s = FakeSession()
    row = play(book, s)
    assert (row["status"], row["step"]) == ("done", 2)
    assert s.texts == ["Open the sheet", "Filter to May"] and s.source == "workflow"
    assert s.workflow_run is None


def test_a_step_that_fails_is_tried_again(book):
    s = FakeSession("error", "done", "done")
    assert play(book, s)["status"] == "done"
    assert s.texts[:2] == ["Open the sheet"] * 2


@pytest.mark.parametrize("status", ["stopped", "blocked", "budget", "asked", "refused"])
def test_a_stop_a_rule_or_a_question_is_not_tried_again(book, status):
    s = FakeSession((status, "why"))
    row = play(book, s)
    assert (row["status"], row["message"], len(s.texts)) == (status, "Step 1: why", 1)


def test_it_ends_at_the_step_that_fails_and_continues_there(book):
    s = FakeSession("done", "error", "error")
    row = play(book, s)
    assert (row["status"], row["step"], len(s.texts)) == ("error", 1, 3)

    async def again():
        runner = WorkflowRunner(book, lambda: s)
        runner.resume(row["id"])
        await runner.job
        with pytest.raises(StoreError):
            runner.resume(row["id"])  # done now

    asyncio.run(again())
    assert s.texts[-1] == "Filter to May" and book.run(row["id"])["status"] == "done"


def test_a_step_that_only_looks_like_an_instant_command_goes_to_the_model(book):
    s = FakeSession(("error", "no app by that name"), "done", "done", instant=["Open the sheet"])
    assert play(book, s, retries=0)["status"] == "done"
    assert s.texts == ["Open the sheet", "Open the sheet", "Filter to May"]


def test_stop_ends_the_run_and_its_retries(book):
    s = FakeSession("error", "done")

    async def run():
        runner = WorkflowRunner(book, lambda: s)
        run_id = runner.start(book.save(spec()), {"month": "May"})
        runner.stop()
        await runner.job
        return book.run(run_id)

    assert asyncio.run(run())["status"] == "stopped" and s.texts == []


def test_one_at_a_time_and_not_over_a_task(book):
    async def run():
        s = FakeSession()
        runner = WorkflowRunner(book, lambda: s)
        key = book.save(spec())
        runner.start(key, {"month": "May"})
        with pytest.raises(StoreError, match="running"):
            runner.start(key, {"month": "May"})
        await runner.job
        s.busy = True
        with pytest.raises(ValueError, match="busy"):
            runner.start(key, {"month": "May"})

    asyncio.run(run())
    assert len(book.runs()) == 1  # a refused start leaves no row


# ------------------------------------------------------------------- schedule
def at(*a):
    return datetime.datetime(*a).timestamp()


def test_the_next_time():
    s = Schedule("09:30", ("mon", "fri"))
    assert s.after(at(2026, 12, 16, 12)) == at(2026, 12, 18, 9, 30)  # Wednesday -> Friday
    assert s.after(at(2026, 12, 18, 9, 30)) == at(2026, 12, 21, 9, 30)  # never the same minute twice
    assert Schedule("09:30").after(at(2026, 12, 16, 9, 29)) == at(2026, 12, 16, 9, 30)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_the_hour_stays_when_the_clocks_change(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    try:
        due = Schedule("09:00").after(at(2027, 3, 27, 10))  # clocks go forward that night
        assert datetime.datetime.fromtimestamp(due).hour == 9
        assert due - at(2027, 3, 27, 9) == 23 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


def due_now(book, late=0.0):
    key = book.save(dict(name="Daily", steps=["Check mail"], schedule=dict(at="09:00")))
    book.db.execute("UPDATE workflows SET next_due=?", (time.time() - late,))
    return key


def test_a_due_workflow_starts_once(book):
    async def run():
        s = FakeSession()
        runner = WorkflowRunner(book, lambda: s)
        due_now(book)
        wf.tick(book, runner, lambda _: None, time.time())
        wf.tick(book, runner, lambda _: None, time.time())
        await runner.job
        assert s.texts == ["Check mail"] and s.source == "schedule"

    asyncio.run(run())


def no_client():
    raise ValueError("No OpenSky client is connected, so nothing can act")


def test_without_a_client_it_waits_then_skips_and_says_why(book):
    runner = WorkflowRunner(book, no_client)
    due_now(book)
    wf.tick(book, runner, lambda _: None, time.time())
    assert book.runs() == [] and book.due(time.time())  # still waiting
    wf.tick(book, runner, lambda _: None, time.time() + wf.LATE_S - 10)
    (row,) = book.runs()
    assert row["status"] == "skipped" and "No OpenSky client" in row["message"]
    assert book.get("Daily")["next_due"] > time.time()


def test_a_time_missed_while_closed_is_skipped_not_run_late(book):
    s = FakeSession()
    runner = WorkflowRunner(book, lambda: s)
    due_now(book, late=5 * 3600)
    wf.tick(book, runner, lambda _: None, time.time())
    assert s.texts == [] and book.runs()[0]["message"] == "OpenSky was not running at its time"
