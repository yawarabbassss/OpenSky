"""OpenSky's local record: runs, audit log, memory and workflows, in one SQLite file.

`~/.opensky/opensky.db`, readable by its owner only. Nothing here is uploaded.
What can reach a model is named where it is read: remembered facts and the
outcome of a similar earlier run (`recall`), and nothing else.

Typed text never enters this file: the audit log keeps its length, not its
words (`redacted_line`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .redact import redact

FILE_NAME = "opensky.db"
MAX_FACTS = 50
MAX_FACT_CHARS = 300
MAX_TITLE = 500
KEEP_DAYS = 90  # runs and audit rows older than this are dropped

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started REAL NOT NULL, ended REAL, source TEXT NOT NULL, title TEXT NOT NULL, mode TEXT NOT NULL,
  provider TEXT NOT NULL, app TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
  turns INTEGER NOT NULL DEFAULT 0, commands INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
  workflow_run INTEGER
);
CREATE INDEX IF NOT EXISTS runs_started ON runs(started);
CREATE TABLE IF NOT EXISTS audit (
  n INTEGER PRIMARY KEY, t REAL NOT NULL, session TEXT NOT NULL, app TEXT NOT NULL, kind TEXT NOT NULL,
  detail TEXT NOT NULL, verdict TEXT NOT NULL, reason TEXT NOT NULL, result TEXT NOT NULL,
  prev TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, text TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, key TEXT NOT NULL UNIQUE, spec TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, next_due REAL
);
CREATE TABLE IF NOT EXISTS workflow_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workflow INTEGER NOT NULL, name TEXT NOT NULL, spec TEXT NOT NULL,
  params TEXT NOT NULL, trigger TEXT NOT NULL, started REAL NOT NULL, ended REAL,
  status TEXT NOT NULL, step INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT ''
);
"""

GENESIS = "0" * 64
_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')
# Verbs whose quoted text is what the user or the model wrote, not a target.
_PRIVATE_TEXT = {"type", "note", "answer", "say", "card", "label", "task"}
_WORD = re.compile(r"\w{3,}")
_COMMON = frozenset(
    "the and for with from into this that then open click type please can you could would some any all new "
    "app window page file button".split()
)


def redacted_line(line: str) -> str:
    """A command line for the log, with typed or written text as its length."""
    verb = line.split(" ", 1)[0].lower()
    if verb in _PRIVATE_TEXT:
        line = _QUOTED.sub(lambda m: f'"[{len(m.group()) - 2} chars]"', line)
        if '"' not in line:  # unquoted text: keep the verb only
            line = f"{verb} [{max(0, len(line) - len(verb) - 1)} chars]"
    return redact(line)[:300]


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if w not in _COMMON}


def _digest(prev: str, row: tuple) -> str:
    return hashlib.sha256((prev + "\n" + json.dumps(row, ensure_ascii=False)).encode()).hexdigest()


class StoreError(ValueError):
    """A refusal in plain words."""


@dataclass(frozen=True)
class AuditCheck:
    ok: bool
    rows: int
    message: str


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Created private before SQLite opens it, so it is never world-readable.
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> Store:
        return cls(Path(data_dir).expanduser() / FILE_NAME)

    def close(self) -> None:
        self.db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(sql, args)]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _insert(self, sql: str, args: tuple) -> int:
        rowid = self.db.execute(sql, args).lastrowid
        assert rowid is not None
        return rowid

    # ------------------------------------------------------------------ runs
    def start_run(
        self, title: str, *, source: str, mode: str, provider: str, app: str = "", workflow_run: int | None = None
    ) -> int:
        return self._insert(
            "INSERT INTO runs (started, source, title, mode, provider, app, status, workflow_run) "
            "VALUES (?,?,?,?,?,?,'running',?)",
            (time.time(), source, redact(title)[:MAX_TITLE], mode, provider, app, workflow_run),
        )

    def end_run(
        self, run_id: int, status: str, summary: str = "", *, turns: int = 0, commands: int = 0, tokens=(0, 0)
    ) -> None:
        self.db.execute(
            "UPDATE runs SET ended=?, status=?, summary=?, turns=?, commands=?, input_tokens=?, output_tokens=? "
            "WHERE id=? AND ended IS NULL",
            (time.time(), status, redact(summary)[:1000], turns, commands, tokens[0], tokens[1], run_id),
        )

    def close_stale_runs(self) -> None:
        """At brain start: a run still marked running belonged to a brain that was closed or crashed."""
        now = time.time()
        for table, col in (("runs", "summary"), ("workflow_runs", "message")):
            self.db.execute(
                f"UPDATE {table} SET status='interrupted', ended=?, {col}='OpenSky closed while this ran' "
                "WHERE ended IS NULL",
                (now,),
            )

    def runs(self, limit: int = 50, query: str = "") -> list[dict[str, Any]]:
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self._rows(
            "SELECT * FROM runs WHERE title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?",
            (like, like, min(max(limit, 1), 500)),
        )

    def run(self, run_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM runs WHERE id=?", (run_id,))

    def clear_runs(self) -> None:
        self.db.execute("DELETE FROM runs WHERE ended IS NOT NULL")

    def tokens_since(self, t: float) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM runs WHERE started >= ?", (t,)
        ).fetchone()
        return int(row[0])

    def add_tokens(self, run_id: int, used: int, written: int) -> None:
        """Counted as the run goes, so a crash does not lose what was spent."""
        self.db.execute("UPDATE runs SET input_tokens=?, output_tokens=? WHERE id=?", (used, written, run_id))

    def similar_runs(self, title: str, vendor: str, limit: int = 2) -> list[dict[str, Any]]:
        """Earlier finished runs that look like `title`, best match first. Only
        runs of the same model vendor: an old request is never shown to a
        company that did not already get it."""
        want = words(title)
        if not want:
            return []
        scored = []
        for r in self._rows(
            "SELECT * FROM runs WHERE ended IS NOT NULL AND mode NOT IN ('dry-run', 'guide') "
            "AND status IN ('done','error','max_turns','timeout','stuck','unverified') ORDER BY id DESC LIMIT 400"
        ):
            if r["provider"].partition(":")[0] != vendor:
                continue
            have = words(r["title"])
            score = len(want & have) / max(1, len(want | have))
            if score >= 0.5:
                scored.append((score, r["id"], r))
        return [r for _, _, r in sorted(scored, key=lambda s: s[:2], reverse=True)[:limit]]

    # ----------------------------------------------------------------- audit
    def audit(self, kind: str, detail: str, *, session="", app="", verdict="", reason="", result="") -> None:
        """Append one row. Each row's hash covers the row before it, so an
        edited, removed or reordered row breaks the chain (`verify_audit`)."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            last = self.db.execute("SELECT n, hash FROM audit ORDER BY n DESC LIMIT 1").fetchone()
            if last:
                n, prev = last["n"] + 1, last["hash"]
            else:
                n, prev = int(self.get_meta("audit_next", "1")), self.get_meta("audit_anchor", GENESIS)
            clean = [redact(str(v))[:300] for v in (session, app, kind, detail, verdict, reason, result)]
            row = (n, round(time.time(), 3), *clean)
            self.db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*row, prev, _digest(prev, row)))
            # The head is kept apart from the rows, so cutting off the newest ones shows too.
            self.set_meta("audit_head", f"{n}:{_digest(prev, row)}")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def audit_rows(self, limit: int = 100, before: int | None = None) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT * FROM audit WHERE n < ? ORDER BY n DESC LIMIT ?",
            (before if before is not None else 1 << 62, min(max(limit, 1), 1000)),
        )

    def verify_audit(self) -> AuditCheck:
        prev, n, count = self.get_meta("audit_anchor", GENESIS), int(self.get_meta("audit_next", "1")), 0
        for r in self.db.execute("SELECT * FROM audit ORDER BY n"):
            row = tuple(r)[:9]
            if r["n"] != n or r["prev"] != prev or r["hash"] != _digest(prev, row):
                return AuditCheck(False, count, f"The log was changed at entry {r['n']}.")
            prev, n, count = r["hash"], n + 1, count + 1
        head = self.get_meta("audit_head", "")
        if head and head != f"{n - 1}:{prev}":
            return AuditCheck(False, count, "The newest entries were removed.")
        return AuditCheck(True, count, f"{count} entries, unbroken.")

    def prune(self, now: float | None = None) -> None:
        """Drop runs and audit rows past KEEP_DAYS. The audit chain restarts
        from the hash of the last dropped row, so what is left still verifies."""
        cutoff = (now or time.time()) - KEEP_DAYS * 86400
        self.db.execute("DELETE FROM runs WHERE started < ? AND ended IS NOT NULL", (cutoff,))
        self.db.execute("DELETE FROM workflow_runs WHERE started < ? AND ended IS NOT NULL", (cutoff,))
        self.db.execute("BEGIN IMMEDIATE")
        try:
            last = self.db.execute(
                "SELECT n, hash FROM audit WHERE t < ? ORDER BY n DESC LIMIT 1", (cutoff,)
            ).fetchone()
            if last:
                self.set_meta("audit_anchor", last["hash"])
                self.set_meta("audit_next", str(last["n"] + 1))
                self.db.execute("DELETE FROM audit WHERE n <= ?", (last["n"],))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    # ---------------------------------------------------------------- memory
    def facts(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM facts ORDER BY id")

    def add_fact(self, text: str) -> int:
        """Only the user adds facts (the CLI, the Control Center, a spoken or
        typed "remember that ..."). A model never can: text on a web page must
        not be able to plant a lasting instruction."""
        text = " ".join(str(text).split())
        if not text or not text.isprintable():
            raise StoreError("Write something to remember.")
        if len(text) > MAX_FACT_CHARS:
            raise StoreError(f"Keep it under {MAX_FACT_CHARS} characters.")
        if redact(text) != text:
            raise StoreError("That looks like a key or password. OpenSky does not store those.")
        if any(f["text"].casefold() == text.casefold() for f in self.facts()):
            raise StoreError("Already remembered.")
        if len(self.facts()) >= MAX_FACTS:
            raise StoreError(f"Memory holds {MAX_FACTS} facts. Remove one first.")
        return self._insert("INSERT INTO facts (created, text) VALUES (?,?)", (time.time(), text))

    def remove_fact(self, fact_id: int) -> bool:
        return self.db.execute("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
        )


def recall(store: Store, title: str, vendor: str) -> str:
    """What the planner is told from earlier work: the user's facts and how a
    similar task went, "" when there is nothing."""
    lines = [f"- The user asked you to remember: {f['text']}" for f in store.facts()]
    for r in store.similar_runs(title, vendor):
        how = "finished" if r["status"] == "done" else f"did not finish ({r['status']})"
        lines.append(f"- An earlier similar task, {r['title'][:160]!r}, {how}: {r['summary'][:240] or 'no note'}")
    return "\n".join(lines)
