import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.config import get_settings
from app.knowledge import sync
from app.knowledge.sync import drive_folder_id, parse_feed, parse_sitemap

from .conftest import make_user, rule
from .test_knowledge import make_kb, wait_ready

PAGES = {
    "/docs/index.html": b"<html><body><h1>Index</h1><p>Uvod do dokumentace.</p>"
    b"<a href='a.html'>A</a> <a href='/other/x.html'>X</a></body></html>",
    "/docs/a.html": b"<html><body><h1>Stranka A</h1><p>Reklamace do 30 dnu.</p></body></html>",
    "/docs/b.html": b"<html><body><h1>Stranka B</h1><p>Doprava zdarma.</p></body></html>",
    "/other/x.html": b"<html><body>mimo</body></html>",
    "/sitemap.xml": b"<?xml version='1.0'?><urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
    b"<url><loc>{base}/docs/b.html</loc></url></urlset>",
    "/feed.xml": b"<?xml version='1.0'?><rss version='2.0'><channel><title>Blog</title>"
    b"<item><title>Prvni clanek</title><link>{base}/docs/a.html</link><guid>p1</guid>"
    b"<pubDate>Mon, 01 Jan 2026 10:00:00 GMT</pubDate>"
    b"<description>&lt;p&gt;Novinka jedna&lt;/p&gt;</description></item>"
    b"<item><title>Druhy clanek</title><link>{base}/docs/b.html</link><guid>p2</guid>"
    b"<description>Novinka dva</description></item></channel></rss>",
}


@pytest.fixture(scope="module")
def site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGES.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            body = body.replace(b"{base}", base.encode())
            self.send_response(200)
            kind = "application/xml" if self.path.endswith(".xml") else "text/html; charset=utf-8"
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield base
    server.shutdown()


def wait_synced(client, kb_id, source_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = next(x for x in client.get(f"/api/kb/{kb_id}/sources").json() if x["id"] == source_id)
        if s["status"] in ("ok", "error") and s["last_sync_at"]:
            return s
        time.sleep(0.1)
    raise AssertionError("sync did not finish")


def resync(client, kb_id, source_id):
    before = next(x for x in client.get(f"/api/kb/{kb_id}/sources").json() if x["id"] == source_id)["last_sync_at"]
    assert client.post(f"/api/kb/{kb_id}/sources/{source_id}/sync").status_code == 202
    deadline = time.time() + 15
    while time.time() < deadline:
        s = next(x for x in client.get(f"/api/kb/{kb_id}/sources").json() if x["id"] == source_id)
        if s["status"] != "syncing" and s["last_sync_at"] != before:
            return s
        time.sleep(0.1)
    raise AssertionError("sync did not finish")


def test_parsers():
    pages, nested = parse_sitemap(
        b"<sitemapindex xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
        b"<sitemap><loc>https://x.cz/s1.xml</loc></sitemap></sitemapindex>"
    )
    assert pages == [] and nested == ["https://x.cz/s1.xml"]
    atom = parse_feed(
        b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><id>urn:1</id><title>T</title>"
        b"<link href='https://x.cz/1'/><updated>2026-01-01</updated><summary>S</summary></entry></feed>"
    )
    assert atom == [{"id": "urn:1", "title": "T", "link": "https://x.cz/1", "date": "2026-01-01", "html": "S"}]
    assert drive_folder_id("https://drive.google.com/drive/folders/1AbC-d_E?usp=sharing") == "1AbC-d_E"
    with pytest.raises(sync.SyncError):
        drive_folder_id("'; drop")


def test_folder_sync(client):
    folder = get_settings().sync_dir / "manuals"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "a.md").write_text("# Návod A\n\nZapněte přístroj tlačítkem.")
    (folder / "sub").mkdir(exist_ok=True)
    (folder / "sub" / "b.txt").write_text("Záruka trvá dva roky.")
    (folder / ".skryty.md").write_text("tajné")
    (folder / "program.exe").write_bytes(b"MZ")
    kb = make_kb(client, "vector")

    outside = client.post(f"/api/kb/{kb['id']}/sources", json={"kind": "folder", "config": {"path": "/etc"}})
    assert outside.status_code == 400 and "sync folder" in outside.json()["detail"]
    escape = client.post(f"/api/kb/{kb['id']}/sources", json={"kind": "folder", "config": {"path": "../"}})
    assert escape.status_code == 400

    r = client.post(
        f"/api/kb/{kb['id']}/sources",
        json={"kind": "folder", "name": "Návody", "config": {"path": "manuals"}, "interval_minutes": 60},
    )
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["next_sync_at"]
    s = wait_synced(client, kb["id"], src["id"])
    assert s["status"] == "ok", s
    assert s["stats"]["added"] == 2 and s["documents"] == 2
    docs = wait_ready(client, kb["id"])
    assert sorted(d["filename"] for d in docs) == ["a.md", "sub/b.txt"]
    assert all(d["source_id"] == src["id"] for d in docs)
    hits = client.post(f"/api/kb/{kb['id']}/search", json={"query": "záruka"}).json()
    assert "dva roky" in hits[0]["text"]

    # Unchanged files are skipped, a changed one is re-indexed, a deleted one disappears.
    s = resync(client, kb["id"], src["id"])
    assert s["stats"]["unchanged"] == 2 and s["stats"]["added"] == 0
    time.sleep(0.01)
    (folder / "a.md").write_text("# Návod A\n\nNově se přístroj zapíná gestem.")
    (folder / "sub" / "b.txt").unlink()
    s = resync(client, kb["id"], src["id"])
    assert (s["stats"]["updated"], s["stats"]["removed"], s["documents"]) == (1, 1, 1)
    wait_ready(client, kb["id"])
    hits = client.post(f"/api/kb/{kb['id']}/search", json={"query": "gestem"}).json()
    assert "gestem" in hits[0]["text"]

    # A viewer of the knowledge base cannot change or run sources.
    _, viewer = make_user(client, [rule("knowledge", "view")])
    assert viewer.get(f"/api/kb/{kb['id']}/sources").status_code == 200
    assert viewer.post(f"/api/kb/{kb['id']}/sources/{src['id']}/sync").status_code == 403

    assert client.delete(f"/api/kb/{kb['id']}/sources/{src['id']}?keep_documents=true").status_code == 204
    docs = client.get(f"/api/kb/{kb['id']}/documents").json()
    assert len(docs) == 1 and docs[0]["source_id"] is None


def test_web_and_rss_sync(client, site):
    kb = make_kb(client, "documents")
    r = client.post(
        f"/api/kb/{kb['id']}/sources",
        json={
            "kind": "web",
            "config": {"urls": [f"{site}/docs/index.html"], "sitemap": f"{site}/sitemap.xml", "crawl": True},
        },
    )
    assert r.status_code == 201, r.text
    s = wait_synced(client, kb["id"], r.json()["id"])
    assert s["status"] == "ok", s
    assert s["stats"]["added"] == 3  # index, its link a.html (not /other/), b.html from the sitemap
    assert "allow_private" not in s["config"]
    docs = wait_ready(client, kb["id"])
    assert all(d["status"] == "ready" for d in docs)
    assert sorted(d["source_key"] for d in docs) == [f"{site}/docs/{n}.html" for n in ("a", "b", "index")]

    feed = client.post(f"/api/kb/{kb['id']}/sources", json={"kind": "rss", "config": {"url": f"{site}/feed.xml"}})
    s = wait_synced(client, kb["id"], feed.json()["id"])
    assert s["stats"]["added"] == 2, s
    md = [d for d in wait_ready(client, kb["id"]) if d["source_id"] == s["id"]]
    detail = client.get(f"/api/kb/{kb['id']}/documents/{md[0]['id']}").json()
    assert "Novinka" in detail["text"]

    # Local network addresses are only for people who manage the app.
    _, editor = make_user(client, [rule("knowledge", "edit")])
    denied = editor.post(f"/api/kb/{kb['id']}/sources", json={"kind": "rss", "config": {"url": f"{site}/feed.xml"}})
    assert denied.status_code == 400 and "private" in denied.json()["detail"]


DOC = "application/vnd.google-apps.document"


def test_gdrive_oauth_and_sync(client):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if url.startswith(sync.GOOGLE_TOKEN_URL):
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["client_secret"] == ["tajne"] and form["code"] == ["kod123"]
                return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt-1"})
            assert form["refresh_token"] == ["rt-1"]
            return httpx.Response(200, json={"access_token": "at2"})
        assert request.headers["Authorization"] == "Bearer at2"
        if url.startswith(f"{sync.GOOGLE_DRIVE_API}/files?"):
            q = request.url.params["q"]
            if "'root1' in parents" in q:
                files = [
                    {"id": "d1", "name": "Ceník", "mimeType": DOC, "modifiedTime": "1"},
                    {"id": "f2", "name": "data.csv", "mimeType": "text/csv", "md5Checksum": "abc", "size": "20"},
                    {"id": "img", "name": "foto.jpg", "mimeType": "image/jpeg"},
                    {"id": "sub", "name": "Podsložka", "mimeType": sync.GOOGLE_FOLDER},
                ]
            else:
                files = [{"id": "d3", "name": "Poznámky.md", "mimeType": "text/markdown", "md5Checksum": "x"}]
            return httpx.Response(200, json={"files": files})
        if url.startswith(f"{sync.GOOGLE_DRIVE_API}/files/d1/export"):
            return httpx.Response(200, content="# Ceník\n\nZákladní tarif 199 Kč.".encode())
        if "/files/f2" in url:
            return httpx.Response(200, content=b"produkt,cena\nA,10\n")
        if "/files/d3" in url:
            return httpx.Response(200, content="Poznámka z podsložky".encode())
        return httpx.Response(404)

    sync.TRANSPORT = httpx.MockTransport(handler)
    try:
        kb = make_kb(client, "documents")
        body = {
            "kind": "gdrive",
            "config": {"folder_id": "https://drive.google.com/drive/folders/root1", "client_id": "cid.apps"},
            "client_secret": "tajne",
        }
        src = client.post(f"/api/kb/{kb['id']}/sources", json=body).json()
        assert src["has_client_secret"] and not src["connected"]
        assert src["config"]["folder_id"] == "root1" and "tajne" not in json.dumps(src)

        start = client.get(
            f"/api/kb/{kb['id']}/sources/{src['id']}/oauth/start", params={"origin": "http://localhost:5173"}
        ).json()
        query = parse_qs(urlparse(start["url"]).query)
        assert query["redirect_uri"] == ["http://localhost:5173/api/kb/oauth/google/callback"]
        assert query["access_type"] == ["offline"] and query["client_id"] == ["cid.apps"]

        bad = client.get("/api/kb/oauth/google/callback", params={"state": "x.y", "code": "c"})
        assert bad.status_code == 400
        _, other = make_user(client, [rule("knowledge", "edit")])
        stolen = other.get("/api/kb/oauth/google/callback", params={"state": query["state"][0], "code": "kod123"})
        assert stolen.status_code == 400  # the state belongs to whoever started the flow

        done = client.get(
            "/api/kb/oauth/google/callback",
            params={"state": query["state"][0], "code": "kod123"},
            follow_redirects=False,
        )
        assert done.status_code == 303 and done.headers["location"].endswith("oauth=ok")
        s = wait_synced(client, kb["id"], src["id"])
        assert s["status"] == "ok" and s["connected"], s
        assert s["stats"]["added"] == 3
        docs = wait_ready(client, kb["id"])
        assert sorted(d["filename"] for d in docs) == ["Ceník.md", "Podsložka/Poznámky.md", "data.csv"]

        # Same versions → nothing is downloaded again.
        downloads = len([c for c in calls if "/export" in str(c.url) or "alt=media" in str(c.url)])
        s = resync(client, kb["id"], src["id"])
        assert s["stats"]["unchanged"] == 3
        assert len([c for c in calls if "/export" in str(c.url) or "alt=media" in str(c.url)]) == downloads
    finally:
        sync.TRANSPORT = None
