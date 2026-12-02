import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from app.tools.base import ToolContext, ToolError
from app.tools.browser import BrowserClick, BrowserOpen, BrowserRead, BrowserScreenshot, BrowserType, browser_manager

pytest.importorskip("playwright")

FORM = b"""<html><head><title>Obchod</title></head><body>
<h1>Hledani</h1>
<form action="/search"><input name="q" placeholder="Co hledate"><button>Hledat</button></form>
<a href="/about">O nas</a>
<div id="js"></div><script>document.getElementById('js').innerText = 'Vykresleno skriptem';</script>
</body></html>"""


@pytest.fixture(scope="module")
def site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                body = FORM
            elif url.path == "/search":
                q = parse_qs(url.query).get("q", [""])[0]
                body = f"<html><title>Vysledky</title><body>Nalezeno pro: {q}</body></html>".encode()
            elif url.path == "/about":
                body = b"<html><title>O nas</title><body>" + b"Dlouhy text. " * 3000 + b"</body></html>"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_browser_tools(site, tmp_path):
    ctx = ToolContext(workspace=tmp_path, run_id="run-b", agent_id="agent-b", agent_name="Bot")

    async def scenario():
        # Local addresses are blocked for agents.
        with pytest.raises(ToolError, match="blocked"):
            await BrowserOpen().run({"url": site}, ctx)
        with pytest.raises(ToolError, match="http"):
            await BrowserOpen().run({"url": "file:///etc/passwd"}, ctx)

        browser_manager.allow_private = True
        try:
            page = await BrowserOpen().run({"url": site}, ctx)
        except ToolError as exc:
            if "Cannot start the browser" in str(exc):
                pytest.skip("Chromium is not installed")
            raise
        assert "# Obchod" in page and "Vykresleno skriptem" in page
        assert '[1] textbox "Co hledate"' in page and '[2] button "Hledat"' in page
        assert '[3] link "O nas" -> /about' in page

        result = await BrowserType().run({"ref": 1, "text": "kolo", "submit": True}, ctx)
        assert "# Vysledky" in result and "Nalezeno pro: kolo" in result

        await BrowserOpen().run({"url": "back"}, ctx)
        about = await BrowserClick().run({"ref": 3}, ctx)
        assert "# O nas" in about and "truncated" in about
        rest = await BrowserRead().run({"offset": 12000}, ctx)
        assert "continue with offset 24000" in rest
        assert (await BrowserRead().run({"selector": "title"}, ctx)).strip() in ("O nas", "(no match)")

        saved = await BrowserScreenshot().run({}, ctx)
        assert saved.startswith("Saved browser/shot-1.png")
        assert (tmp_path / "browser" / "shot-1.png").read_bytes()[:4] == b"\x89PNG"
        with pytest.raises(ToolError):
            await BrowserScreenshot().run({"path": "../x.png"}, ctx)

        with pytest.raises(ToolError):
            await BrowserClick().run({"ref": 99}, ctx)
        await browser_manager.close_run("run-b")
        assert not browser_manager._sessions

    async def run():
        try:
            await scenario()
        finally:
            browser_manager.allow_private = False
            await browser_manager.shutdown()

    asyncio.run(run())
