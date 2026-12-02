"""Web atlas: recording sites, script versions, test → deploy, scheduled runs, retry → repair, sensitive actions."""

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import atlas
from app.config import get_settings
from app.db import SessionLocal
from app.engine.agent_loop import _sensitive
from app.mcp.tools import McpTool
from app.models import AtlasRun, AtlasTask

from .conftest import make_room

SNAP_V1 = '- combobox "Hledat"\n- button "Hledat"\n- link "Košík"'
SNAP_V2 = '- searchbox "Co hledáte?"\n- button "Najít"\n- link "Košík"'


class FakeBrowser:
    """Stands in for the browser runner: a page with a snapshot, locators that exist, scripted run results."""

    def __init__(self):
        self.url, self.snapshot = "https://www.obchod.example/", SNAP_V1
        self.existing = {
            'role=combobox[name="Hledat"]',
            "input[name=q]",
            'role=button[name="Hledat"]',
            ".box",
            ".box >> nth=0 >> a.name",
        }
        self.run_results: list[dict] = []
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.calls.append(request.url.path)
        assert request.headers["x-runner-token"] == "tok"
        shot = base64.b64encode(b"\xff\xd8jpeg").decode()
        if request.url.path == "/capture":
            return httpx.Response(
                200, json={"url": self.url, "title": "Obchod", "snapshot": self.snapshot, "screenshot_b64": shot}
            )
        if request.url.path == "/check":
            return httpx.Response(
                200,
                json={
                    "url": self.url,
                    "results": [
                        {"locator": loc, "count": 1 if loc in self.existing else 0, "visible": loc in self.existing}
                        for loc in body["locators"]
                    ],
                },
            )
        if request.url.path == "/inspect":
            return httpx.Response(
                200, json={"url": self.url, "count": 24, "html": '<div class="box"><a class="name">PS5</a></div>'}
            )
        if request.url.path == "/run":
            out = self.run_results.pop(0) if self.run_results else {"status": "ok", "result": {"message": "ok"}}
            if out["status"] != "ok":
                out = {"snapshot": self.snapshot, "screenshot_b64": shot, "url": self.url, **out}
            return httpx.Response(200, json={"logs": ["▶ otevřít web"], "duration_ms": 12, **out})
        return httpx.Response(404, json={"error": "?"})


@pytest.fixture(autouse=True)
def _app(client):  # the app (and its database) is set up by the session client
    yield


@pytest.fixture
def browser(monkeypatch):
    fake = FakeBrowser()
    s = get_settings()
    monkeypatch.setattr(s, "browser_runner_url", "http://browser:8800")
    monkeypatch.setattr(s, "browser_runner_token", "tok")
    monkeypatch.setattr(s, "browser_view_url", "https://prohlizec.example.ts.net/vnc.html")
    monkeypatch.setattr(atlas, "TRANSPORT", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(atlas, "RETRY_DELAY_S", 0)
    return fake


SCRIPT = "export default async function ({ page, params, step, pick }) { return { message: 'ok' }; }"


def _task(key, room_id=None, trigger=None):
    with SessionLocal() as db:
        atlas.save_task(
            db,
            key=key,
            domain="https://www.obchod.example/",
            description="Hledání zboží",
            params={"dotaz": "co"},
            default_params={"dotaz": "ps5"},
            steps=[{"action": "fill", "page": "home", "element": "search"}],
            trigger=trigger,
            room_id=room_id,
            user_id=None,
        )
        v = atlas.save_script(db, key, SCRIPT, "první verze", "Tvůrce")
        db.commit()
        return v.version


def test_capture_and_elements_keep_only_working_locators(browser):
    out = asyncio.run(atlas.capture_page("obchod.example", "home", "home", "https://www.obchod.example/", "úvodní stránka"))
    assert "uložena" in out
    report = asyncio.run(
        atlas.save_elements(
            "obchod.example",
            "home",
            [
                {"key": "search", "purpose": "vyhledávací pole", "locators": ['role=combobox[name="Hledat"]', "#neni"]},
                {"key": "missing", "purpose": "nic", "locators": ["#nic"]},
                {"key": "login", "purpose": "přihlášení", "locators": ["input[name=q]"], "sensitive": "login"},
            ],
        )
    )
    assert "✓ `search`" in report and "nefunkční vynechány: #neni" in report and "✗ `missing`" in report
    with SessionLocal() as db:
        text = atlas.describe_site(db, "www.obchod.example")
    assert "`search`" in text and "#neni" not in text and "CITLIVÉ (login)" in text and "`missing`" not in text
    with pytest.raises(atlas.AtlasError):
        asyncio.run(atlas.capture_page("czc.cz", "home", "home", "x", "y"))  # the open tab is obchod, not czc


def test_script_must_pass_test_before_deploy(browser):
    version = _task("obchod-hledani-a")
    with SessionLocal() as db, pytest.raises(atlas.AtlasError, match="neprošla testem"):
        atlas.activate(db, "obchod-hledani-a", version)
    browser.run_results = [{"status": "failed", "error": "Žádný z lokátorů…", "step": "najít hledání"}]
    run = asyncio.run(atlas.execute("obchod-hledani-a", "test", version=version))
    assert run.status == "failed" and run.step == "najít hledání" and run.snapshot_path
    run = asyncio.run(atlas.execute("obchod-hledani-a", "test", version=version))
    assert run.status == "ok" and run.params == {"dotaz": "ps5"}
    with SessionLocal() as db:
        t = atlas.activate(db, "obchod-hledani-a", version)
        db.commit()
        assert t.status == "active" and t.active_version == version
    assert (atlas.root() / "scripts/obchod.example/obchod-hledani-a/active.mjs").read_text() == SCRIPT


def test_scheduled_run_retries_then_starts_repair(client, browser, monkeypatch):
    room = make_room(client, strategy="single", lead={"name": "Opravář"})
    version = _task("obchod-hledani-b", room_id=room["id"], trigger={"type": "interval", "minutes": 60})
    asyncio.run(atlas.execute("obchod-hledani-b", "test", version=version))
    with SessionLocal() as db:
        atlas.activate(db, "obchod-hledani-b", version)
        db.query(AtlasTask).filter_by(key="obchod-hledani-b").update(
            {"next_run_at": datetime.now(UTC) - timedelta(minutes=1)}
        )
        db.commit()
    repairs = []

    async def fake_repair(key, run):
        repairs.append((key, run.step))
        return "run-1"

    monkeypatch.setattr(atlas, "start_repair", fake_repair)
    fail = {"status": "failed", "error": "Timeout 30000ms", "step": "najít hledání"}
    browser.run_results = [fail, dict(fail)]
    asyncio.run(atlas.run_and_report("obchod-hledani-b", "schedule"))  # failed + failed retry = streak 2
    assert repairs == [("obchod-hledani-b", "najít hledání")]
    with SessionLocal() as db:
        t = db.query(AtlasTask).filter_by(key="obchod-hledani-b").one()
        assert t.fail_streak == 2 and t.status == "broken"
        assert db.query(AtlasRun).filter_by(task_id=t.id, trigger="schedule").count() == 2


def test_one_failure_then_success_needs_no_repair(browser, monkeypatch):
    version = _task("obchod-hledani-c")
    asyncio.run(atlas.execute("obchod-hledani-c", "test", version=version))
    with SessionLocal() as db:
        atlas.activate(db, "obchod-hledani-c", version)
        db.commit()
    monkeypatch.setattr(atlas, "start_repair", lambda *a: pytest.fail("no repair expected"))
    browser.run_results = [{"status": "failed", "error": "net::ERR", "step": "otevřít web"}]
    run = asyncio.run(atlas.run_and_report("obchod-hledani-c", "schedule"))
    assert run.status == "ok"
    with SessionLocal() as db:
        assert db.query(AtlasTask).filter_by(key="obchod-hledani-c").one().fail_streak == 0


def test_failure_report_shows_what_changed(browser):
    asyncio.run(atlas.capture_page("obchod.example", "home", "home", "https://www.obchod.example/", "úvod"))
    version = _task("obchod-hledani-d")
    asyncio.run(atlas.execute("obchod-hledani-d", "test", version=version))
    with SessionLocal() as db:
        atlas.activate(db, "obchod-hledani-d", version)
        db.commit()
    browser.snapshot = SNAP_V2  # the shop renamed its search box
    browser.run_results = [{"status": "failed", "error": "Žádný z lokátorů", "step": "najít hledání"}]
    asyncio.run(atlas.execute("obchod-hledani-d", "manual"))
    with SessionLocal() as db:
        report = atlas.failure_report(db, "obchod-hledani-d")
    assert '-- combobox "Hledat"' in report and '+- searchbox "Co hledáte?"' in report and "export default" in report


def test_needs_human_result_has_the_browser_link(browser):
    version = _task("obchod-kosik")
    browser.run_results = [{"status": "needs_human", "human": {"kind": "order", "message": "Potvrď objednávku"}}]
    run = asyncio.run(atlas.execute("obchod-kosik", "test", version=version))
    text = atlas.format_result("obchod-kosik", "Košík", run)
    assert "prohlizec.example.ts.net" in text and "hotovo obchod-kosik" in text


def test_bad_keys_and_schedules_are_refused():
    with SessionLocal() as db:
        with pytest.raises(atlas.AtlasError):
            atlas.save_task(
                db,
                key="Obchod Hledání",
                domain="obchod.example",
                description="x",
                params={},
                default_params={},
                steps=[],
                trigger=None,
                room_id=None,
                user_id=None,
            )
        with pytest.raises(atlas.AtlasError, match="plán"):
            atlas.save_task(
                db,
                key="obchod-x",
                domain="obchod.example",
                description="x",
                params={},
                default_params={},
                steps=[],
                trigger={"type": "interval", "minutes": 1},
                room_id=None,
                user_id=None,
            )
        with pytest.raises(atlas.AtlasError):
            atlas.domain_of("localhost")


def test_sensitive_browser_actions_always_need_a_person():
    rule = r"objedn|zaplat|koupit|přihl|login|heslo|password|platb|karta|card|checkout|pokladn"
    tool = McpTool.__new__(McpTool)
    tool.approval_if = rule
    assert _sensitive(tool, {"element": "Tlačítko Dokončit objednávku", "ref": "e12"})
    assert _sensitive(tool, {"element": "pole Heslo", "text": "x"})
    assert not _sensitive(tool, {"element": "Vyhledávací pole", "text": "ps5"})
    tool.approval_if = "("  # broken rule fails safe
    assert _sensitive(tool, {"element": "cokoli"})


def test_fields_inside_a_list_item_are_checked_inside_the_item(browser):
    asyncio.run(
        atlas.capture_page("obchod.example", "results", "list", "https://www.obchod.example/search.htm?exps={dotaz}", "výsledky")
    )
    report = asyncio.run(
        atlas.save_elements(
            "obchod.example",
            "results",
            [
                {"key": "product-item", "purpose": "karta produktu", "locators": [".box"]},
                {"key": "product-name", "purpose": "název", "within": "product-item", "locators": ["a.name", ".nazev"]},
            ],
        )
    )
    assert "✓ `product-item`" in report and "✓ `product-name`" in report and "nefunkční vynechány: .nazev" in report
    with SessionLocal() as db:
        assert "uvnitř `product-item`" in atlas.describe_site(db, "obchod.example")
    with pytest.raises(atlas.AtlasError, match="nemá uložený lokátor"):
        asyncio.run(
            atlas.save_elements(
                "obchod.example", "results", [{"key": "price", "purpose": "cena", "within": "neni", "locators": [".price"]}]
            )
        )


def test_inspect_shows_real_html(browser):
    out = asyncio.run(atlas.inspect(".box"))
    assert "24×" in out and 'class="name"' in out


def test_result_rows_are_listed_for_the_chat():
    run = AtlasRun(
        status="ok",
        result={
            "message": "Nalezeno 2",
            "data": [
                {"name": "PS5", "price": "12 990,-", "link": "https://www.obchod.example/ps5.htm"},
                {"name": "Ovladač", "price": ""},
            ],
        },
    )
    text = atlas.format_result("obchod-hledani", "Hledání", run)
    assert "• **PS5** · 12 990,- <https://www.obchod.example/ps5.htm>" in text and "• **Ovladač**" in text
