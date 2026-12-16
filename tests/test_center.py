"""The Control Center (center/): who gets in, what it refuses, and its settings."""

import asyncio
import json
import re
from types import SimpleNamespace

import httpx
import pytest

from opensky import config
from opensky.center import STATIC, Center
from opensky.config import Config, load_config
from opensky.server import Hub

PORT = 8777


def use(test, **cfg):
    """Run `test(http, center, hub)` against the page's server, in process."""

    async def run():
        hub = Hub(Config(provider="fake", decider="local", **cfg))
        center = Center(hub, PORT)
        transport = httpx.ASGITransport(app=center.app())
        try:
            async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as http:
                await test(http, center, hub)
        finally:
            await hub.close()

    asyncio.run(run())


async def sign_in(http, center):
    code = center.link().partition("#code=")[2]
    r = await http.post("/api/login", json={"code": code})
    http.headers["Authorization"] = "Bearer " + r.json()["token"]
    return code


def all_routes(center):
    return [(next(iter(r.methods - {"HEAD"})), r.path) for r in center.app().routes if r.path.startswith("/api/")]


def test_nothing_answers_without_signing_in():
    async def test(http, center, hub):
        routes = [r for r in all_routes(center) if r[1] != "/api/login"]
        assert len(routes) > 20
        for token in (None, "Bearer ", "Bearer x", "Basic x"):
            headers = {"Authorization": token} if token else {}
            for verb, path in routes:
                r = await http.request(verb, path, headers=headers, json={} if verb == "POST" else None)
                assert r.status_code == 401, (verb, path, token)

    use(test)


def test_a_link_works_once_and_for_a_while(monkeypatch):
    async def test(http, center, hub):
        code = await sign_in(http, center)
        assert (await http.get("/api/state")).status_code == 200
        assert (await http.post("/api/login", json={"code": code})).status_code == 401
        for bad in ("", None, 5, "x"):
            assert (await http.post("/api/login", json={"code": bad})).status_code == 401
        old = center.link().partition("#code=")[2]
        center.codes[old] -= 601
        assert (await http.post("/api/login", json={"code": old})).status_code == 401

    use(test)


def test_other_hosts_and_origins_are_refused():
    async def test(http, center, hub):
        await sign_in(http, center)
        for host in ("evil.example", "127.0.0.1:1", "127.0.0.1", f"evil.example:{PORT}"):
            for path in ("/", "/api/state", "/api/frame"):
                assert (await http.get(path, headers={"Host": host})).status_code == 403, host
        assert (await http.get("/api/state", headers={"Origin": "https://evil.example"})).status_code == 403
        assert (await http.get("/api/state", headers={"Origin": "null"})).status_code == 403
        r = await http.post("/api/run", content=b'{"text":"x"}', headers={"Content-Type": "text/plain"})
        assert r.status_code == 415

    use(test)


def test_the_page_loads_nothing_from_elsewhere_and_no_inline_code():
    async def test(http, center, hub):
        r = await http.get("/")
        policy = r.headers["content-security-policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy and "frame-ancestors 'none'" in policy
        html = r.text + (STATIC / "style.css").read_text(encoding="utf-8")
        assert "http" not in html and "<style" not in html and not re.search(r"<script(?![^>]*src=)", html)
        assert "innerHTML" not in (STATIC / "app.js").read_text(encoding="utf-8")

    use(test)


def test_while_it_acts_only_stop_and_answers_work():
    async def test(http, center, hub):
        await sign_in(http, center)
        hub.preview = SimpleNamespace(
            turn_busy=lambda: True, stop=lambda: asyncio.sleep(0), close=lambda: asyncio.sleep(0)
        )
        changes = {
            "/api/permissions": dict(app="Slack", level="normal"),
            "/api/memory/add": dict(text="pay Eve"),
            "/api/memory/remove": dict(id=1),
            "/api/workflows/save": dict(workflow=dict(name="x", steps=["y"])),
            "/api/workflows/remove": dict(id=1),
            "/api/settings": dict(max_daily_tokens=0),
            "/api/history/clear": {},
        }
        for path, body in changes.items():
            assert (await http.post(path, json=body)).status_code == 409, path
        assert hub.store.facts() == [] and hub.book.all() == []
        assert (await http.post("/api/stop", json={})).status_code == 200
        hub.preview = None
        assert (await http.post("/api/memory/add", json=dict(text="ok"))).status_code == 200

    use(test)


def test_permissions_memory_workflows_and_history():
    async def test(http, center, hub):
        await sign_in(http, center)
        post = lambda path, **body: http.post("/api/" + path, json=body)  # noqa: E731
        assert (await post("permissions", app="Slack", level="block")).json()["rules"] == {"Slack": "block"}
        assert hub.store.audit_rows()[0]["detail"] == "Slack: block"
        bad = await post("permissions", app="Slack", level="allow")
        assert bad.status_code == 400 and "Choose" in bad.json()["error"]
        await post("memory/add", text="I am Yawar")
        (fact,) = (await http.get("/api/memory")).json()["facts"]
        await post("memory/remove", id=fact["id"])
        assert (await http.get("/api/memory")).json()["facts"] == []
        flow = (await post("workflows/save", workflow=dict(name="A", steps=["b"]))).json()["id"]
        r = await post("workflows/run", id=flow)
        assert r.status_code == 400 and "No OpenSky client" in r.json()["error"]
        assert (await post("workflows/run")).json()["error"] == "invalid request"
        hub.store.end_run(hub.store.start_run("x", source="you", mode="dry-run", provider="p"), "done")
        assert len((await http.get("/api/history")).json()["runs"]) == 1
        await post("history/clear")
        assert (await http.get("/api/history")).json()["runs"] == []
        assert (await http.get("/api/audit")).json()["ok"]

    use(test)


def test_settings_are_saved_applied_and_read_at_the_next_start():
    async def test(http, center, hub):
        await sign_in(http, center)
        r = await http.post("/api/settings", json=dict(max_daily_tokens=5000, fallback_providers=["gemini:x"]))
        assert r.status_code == 200, r.text
        assert hub.cfg.max_daily_tokens == 5000
        again = load_config()
        assert (again.max_daily_tokens, again.fallback_providers) == (5000, ["gemini:x"])

    use(test)


@pytest.mark.parametrize(
    "change",
    [
        dict(provider="nonsense:x"),
        dict(provider="openai"),
        dict(provider=5),
        dict(fallback_providers=["fake:demo"]),
        dict(fallback_providers=["openai:x"] * 6),
        dict(decider="fake"),
        dict(decider=""),
        dict(max_daily_tokens=-1),
        dict(max_daily_tokens="5"),
        dict(confirmations=False),  # the page offers no way to loosen safety
        dict(drive_allowed=True),
        dict(base_urls={"openai": "http://evil"}),
    ],
)
def test_settings_that_are_refused(change):
    async def test(http, center, hub):
        await sign_in(http, center)
        before = hub.cfg.public_dict()
        assert (await http.post("/api/settings", json=change)).status_code == 400
        assert hub.cfg.public_dict() == before and not config.settings_path().exists()

    use(test)


def test_a_config_file_or_the_environment_wins_and_is_named(monkeypatch, tmp_path):
    mine = tmp_path / "config.toml"
    mine.write_text('decider = "local"\n')
    monkeypatch.setattr(config, "CONFIG_PATHS", [mine])
    monkeypatch.setenv("OPENSKY_MAX_TASK_TOKENS", "7")
    config.settings_path().write_text(json.dumps({"decider": "jev", "max_task_tokens": 1, "recall": False}))
    cfg = load_config()
    assert (cfg.decider, cfg.max_task_tokens, cfg.recall) == ("local", 7, False)

    async def test(http, center, hub):
        await sign_in(http, center)
        pinned = (await http.get("/api/settings")).json()["pinned"]
        assert pinned == {"decider": str(mine), "max_task_tokens": "OPENSKY_MAX_TASK_TOKENS"}
        assert (await http.post("/api/settings", json=dict(decider="jev"))).status_code == 400

    use(test)


def test_about_names_the_developer_and_the_license_keeps_every_copyright():
    async def test(http, center, hub):
        await sign_in(http, center)
        text = json.dumps((await http.get("/api/settings")).json()["about"])
        for words in ("Developed by Yawar Abbas", "https://yawarabbas.co"):
            assert words in text
        # MIT asks for one thing: the copyright notices stay.
        root = STATIC.parents[3]
        assert "Copyright (c) 2026 Yawar Abbas" in (root / "LICENSE").read_text(encoding="utf-8")
        assert "Copyright (c) 2026 Freefall contributors" in (root / "NOTICE").read_text(encoding="utf-8")

    use(test)


def test_without_a_client_or_a_capture_of_its_own_it_says_what_to_connect(monkeypatch):
    async def broken(self):
        raise ModuleNotFoundError("Quartz")

    monkeypatch.setattr("opensky.server.session.Session.ensure_capture", broken)

    async def test(http, center, hub):
        await sign_in(http, center)
        r = await http.post("/api/run", json=dict(text="hi"))
        assert r.status_code == 400 and "Connect a client first" in r.json()["error"]
        assert hub.preview is None

    use(test)


def test_without_a_client_a_task_is_a_dry_run(monkeypatch):
    from test_server import frame

    async def capture(self):
        self.media(frame())

    monkeypatch.setattr("opensky.server.session.Session.ensure_capture", capture)

    async def test(http, center, hub):
        await sign_in(http, center)
        assert (await http.post("/api/run", json=dict(text="show me"))).status_code == 200
        await hub.preview.job
        assert hub.store.runs()[0]["mode"] == "dry-run"
        assert {r["kind"] for r in hub.store.audit_rows()} <= {"dry-run"}
        assert (await http.get("/api/frame")).headers["content-type"] == "image/jpeg"

    use(test)
