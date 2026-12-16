"""The local record (store.py) and the user's per-app rules (policy.py)."""

import asyncio
import json
import os
import sys
import time

import pytest

from opensky import store as st
from opensky.commands import parse_line
from opensky.policy import Policy, PolicyError
from opensky.safety.gate import SafetyGate, Verdict
from opensky.store import Store, StoreError, recall, redacted_line


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


# ------------------------------------------------------------------ audit log
def fill(store, n=5):
    for i in range(n):
        store.audit("action", f"click {i} {i}", app="Notes", verdict="allow", result="ok")


def test_an_untouched_audit_log_verifies(store):
    assert store.verify_audit().ok
    fill(store)
    assert store.verify_audit() == st.AuditCheck(True, 5, "5 entries, unbroken.")


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE audit SET detail='click 9 9' WHERE n=3",
        "UPDATE audit SET verdict='deny' WHERE n=5",
        "UPDATE audit SET t=t+1 WHERE n=1",
        "DELETE FROM audit WHERE n=3",
        "DELETE FROM audit WHERE n=1",
        "DELETE FROM audit WHERE n=5",  # cutting off the newest leaves a valid chain, so the head is kept apart
        "DELETE FROM audit",
    ],
)
def test_a_changed_audit_log_is_noticed(store, tamper):
    fill(store)
    store.db.execute(tamper)
    assert not store.verify_audit().ok


def test_pruning_keeps_the_rest_verifiable(store):
    fill(store, 3)
    now = time.time() + (st.KEEP_DAYS + 1) * 86400
    old = store.db.execute("SELECT hash FROM audit WHERE n=3").fetchone()[0]
    store.prune(now)
    assert store.audit_rows() == [] and store.verify_audit().ok
    fill(store, 2)
    rows = store.audit_rows()
    assert [r["n"] for r in rows] == [5, 4] and rows[-1]["prev"] == old
    assert store.verify_audit().ok


@pytest.mark.parametrize(
    "line,kept",
    [
        ('type "hunter2 is mine"', 'type "[15 chars]"'),
        ('type #4 "my \\"quoted\\" words"', 'type #4 "[19 chars]"'),
        ("type secret words", "type [12 chars]"),
        ("click 4 6", "click 4 6"),
        ('open "Safari"', 'open "Safari"'),
        ("press cmd+s", "press cmd+s"),
    ],
)
def test_typed_text_is_logged_as_its_length(line, kept):
    assert redacted_line(line) == kept


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_record_is_readable_by_its_owner_only(tmp_path):
    s = Store(tmp_path / "new" / "opensky.db")
    s.close()
    assert os.stat(tmp_path / "new" / "opensky.db").st_mode & 0o077 == 0
    assert os.stat(tmp_path / "new").st_mode & 0o077 == 0


def test_two_processes_can_append(tmp_path):
    a, b = Store(tmp_path / "x.db"), Store(tmp_path / "x.db")
    for _ in range(5):
        fill(a, 1)
        fill(b, 1)
    assert a.verify_audit().ok and a.verify_audit().rows == 10
    a.close()
    b.close()


# --------------------------------------------------------------- runs, memory
def ended(store, title, status="done", summary="", provider="openai:x", mode="background"):
    i = store.start_run(title, source="you", mode=mode, provider=provider)
    store.end_run(i, status, summary, tokens=(100, 20))
    return i


def test_a_run_left_open_by_a_crash_is_closed(store):
    i = store.start_run("x", source="you", mode="background", provider="p")
    store.close_stale_runs()
    assert store.run(i)["status"] == "interrupted" and store.run(i)["ended"]


def test_search_takes_wildcards_as_text(store):
    ended(store, "Set the discount to 50%")
    ended(store, "Set the discount to 500")
    assert len(store.runs(query="50%")) == 1


def test_recall_tells_how_a_similar_task_went(store):
    store.add_fact("My manager is Sam")
    ended(store, "Export the invoice list from Xero", "error", "the Export menu is under Reports")
    ended(store, "Play some jazz")
    text = recall(store, "export the invoice list", "openai")
    assert "My manager is Sam" in text and "did not finish (error)" in text and "under Reports" in text
    assert "jazz" not in text


def test_an_earlier_task_is_never_shown_to_another_vendor(store):
    ended(store, "Export the invoice list", provider="ollama:qwen")
    assert recall(store, "Export the invoice list", "openai") == ""
    assert recall(store, "Export the invoice list", "ollama")


def test_dry_runs_teach_nothing(store):
    ended(store, "Export the invoice list", mode="dry-run")
    assert recall(store, "Export the invoice list", "openai") == ""


@pytest.mark.parametrize("text", ["", "  ", "x" * 301, "my key is sk-abcdefghijklmnopqrstuvwxyz123456"])
def test_facts_that_are_refused(store, text):
    with pytest.raises(StoreError):
        store.add_fact(text)
    assert store.facts() == []


def test_the_same_fact_twice(store):
    store.add_fact("I use  metric units")
    with pytest.raises(StoreError, match="Already"):
        store.add_fact("i use metric units")


# ------------------------------------------------------------------ app rules
@pytest.fixture
def policy(tmp_path):
    return Policy(tmp_path / "policy.json")


def test_the_strictest_rule_of_the_apps_wins(policy):
    policy.set("Slack", "ask")
    policy.set("1Password.app", "block")
    assert policy.level(["slack.exe"]) == ("ask", "Slack")
    assert policy.level(["Slack", "1password"])[0] == "block"
    assert policy.level(["Notes"]) == ("normal", "Notes")
    assert policy.level(["Slacker"])[0] == "normal"


def test_an_unknown_app_asks_once_there_are_rules(policy):
    assert policy.level([None]) == ("normal", "")
    policy.set("Slack", "ask")
    assert policy.level([None, ""]) == ("ask", "")


def test_normal_removes_a_rule(policy):
    policy.set("Slack", "block")
    policy.set("slack", "normal")
    assert policy.apps() == {}


@pytest.mark.parametrize("app,level", [("", "ask"), ("x", "allow"), ("a\nb", "ask"), (None, "ask")])
def test_bad_rules_are_refused(policy, app, level):
    with pytest.raises(PolicyError):
        policy.set(app, level)


@pytest.mark.parametrize("text", ["{", "[]", '{"version":2,"apps":{}}', '{"version":1,"apps":{"Slack":"allow"}}'])
def test_a_rules_file_that_cannot_be_read_is_an_error_not_no_rules(policy, text):
    policy.path.write_text(text)
    with pytest.raises(PolicyError):
        policy.level(["Notes"])


def test_an_edit_by_hand_is_picked_up(policy):
    policy.set("Slack", "ask")
    assert policy.level(["Slack"])[0] == "ask"
    policy.path.write_text(json.dumps({"version": 1, "apps": {"Slack": "block"}}))
    assert policy.level(["Slack"])[0] == "block"


def test_a_rule_only_tightens_the_gate(monkeypatch):
    """`ask` holds with confirmations off, `block` denies, and no rule loosens."""
    cmd = parse_line("click 5 5", width=100, height=100)
    gate = SafetyGate(None, live=True, confirmations=False)
    assert gate.ordered_verdict(cmd, Verdict("confirm", "risk")).action == "allow"
    gate.app_rule = lambda c: Verdict("confirm", "your rule for Slack")
    assert gate.ordered_verdict(cmd, Verdict("allow")).action == "confirm"
    assert gate.ordered_verdict(cmd, Verdict("deny", "x")).reason == "x"
    gate.app_rule = lambda c: Verdict("deny", "blocked")
    assert gate.ordered_verdict(cmd, Verdict("confirm", "risk")).action == "deny"
    gate.app_rule = lambda c: Verdict("allow", "")
    assert gate.ordered_verdict(cmd, Verdict("deny", "x")).action == "deny"
    gate.confirmations = True
    assert gate.ordered_verdict(cmd, Verdict("confirm", "risk")).action == "confirm"
    assert asyncio.run(gate.finalize(cmd, Verdict("confirm", "risk"))).action == "deny"  # nobody to ask
