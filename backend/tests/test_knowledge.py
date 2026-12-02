import time
import zlib

from app.knowledge.extract import extract
from app.knowledge.service import fts_query
from app.models import KBChunk, UsageRecord

from .conftest import finished, make_room, run_message

CONTRACT = """# Nájemní smlouva

Smlouva mezi firmou Alfa s.r.o. a panem Novákem o nájmu kanceláře v Brně.

## Článek 8 Ukončení nájmu

Výpovědní lhůta činí 2 měsíce a začíná běžet prvním dnem měsíce po doručení výpovědi.

## Článek 9 Kauce

Nájemce složí kauci ve výši tří měsíčních nájmů.
"""

RECIPES = "# Recepty\n\nBábovka: mouka, cukr, vejce, kakao. Pečeme 50 minut při 170 °C.\n"


def minimal_pdf(pages: list[str]) -> bytes:
    """A tiny valid PDF with one line of Helvetica text per page."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        content_id = len(objects)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    assert zlib  # keep the import obvious for readers: streams are left uncompressed on purpose
    return out


def make_kb(client, kind="vector", **kw):
    body = {"name": f"KB {kind} {time.time()}", "kind": kind, **kw}
    if kind in ("vector", "memory") and "embedding" not in kw:
        body["embedding"] = {"provider": "mock", "model": "demo-embed"}
    r = client.post("/api/kb", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, kb_id, files):
    r = client.post(f"/api/kb/{kb_id}/documents", files=[("files", f) for f in files])
    assert r.status_code == 201, r.text
    return r.json()


def wait_ready(client, kb_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        docs = client.get(f"/api/kb/{kb_id}/documents").json()
        if docs and all(d["status"] in ("ready", "error") for d in docs):
            return docs
        time.sleep(0.1)
    raise AssertionError(f"indexing did not finish: {docs}")


def test_fts_query_is_tolerant():
    assert fts_query("výpovědní lhůta?") == '"výpověd"* OR "lhůta"'
    assert fts_query("!!") is None


def test_extract_formats(tmp_path):
    import docx

    d = docx.Document()
    d.add_heading("Ceník", level=1)
    d.add_paragraph("Konzultace stojí 1500 Kč za hodinu.")
    d.save(tmp_path / "c.docx")
    text = extract(tmp_path / "c.docx", "c.docx")[0].text
    assert "# Ceník" in text and "1500 Kč" in text

    (tmp_path / "p.html").write_text("<h2>Kontakt</h2><p>Volejte</p><script>x()</script>")
    assert extract(tmp_path / "p.html", "p.html")[0].text.startswith("## Kontakt")

    (tmp_path / "t.csv").write_text("jmeno;mesto\nAlfa;Brno\nBeta;Praha\n")
    assert extract(tmp_path / "t.csv", "t.csv")[0].text == "jmeno: Alfa; mesto: Brno\n\njmeno: Beta; mesto: Praha"

    (tmp_path / "d.pdf").write_bytes(minimal_pdf(["First page text", "Second page text"]))
    pages = extract(tmp_path / "d.pdf", "d.pdf")
    assert [p.page for p in pages] == [1, 2] and "Second page" in pages[1].text


def test_rag_space_indexes_and_searches(client):
    kb = make_kb(client, "vector", chunking={"size": 300, "overlap": 50})
    result = upload(
        client,
        kb["id"],
        [
            ("smlouva.md", CONTRACT.encode(), "text/markdown"),
            ("recepty.txt", RECIPES.encode(), "text/plain"),
            (
                "manual.pdf",
                minimal_pdf(["Reset the router by holding the button", "Warranty is 24 months"]),
                "application/pdf",
            ),
            ("virus.exe", b"MZ", "application/octet-stream"),
        ],
    )
    assert [r["status"] for r in result] == ["queued", "queued", "queued", "rejected"]
    # The same file again is recognised.
    assert upload(client, kb["id"], [("copy.md", CONTRACT.encode(), "text/markdown")])[0]["status"] == "duplicate"

    docs = wait_ready(client, kb["id"])
    assert all(d["status"] == "ready" for d in docs), docs
    pdf = next(d for d in docs if d["filename"] == "manual.pdf")
    assert pdf["pages"] == 2

    hits = client.post(f"/api/kb/{kb['id']}/search", json={"query": "jaká je výpovědní lhůta", "top_k": 3}).json()
    assert hits[0]["filename"] == "smlouva.md"
    assert "2 měsíce" in hits[0]["text"]
    assert hits[0]["meta"]["heading"] == "Nájemní smlouva › Článek 8 Ukončení nájmu"
    assert set(hits[0]["sources"]) == {"keyword", "semantic"}

    page_hit = client.post(f"/api/kb/{kb['id']}/search", json={"query": "warranty months"}).json()[0]
    assert page_hit["filename"] == "manual.pdf" and page_hit["meta"]["page"] == 2

    info = client.get(f"/api/kb/{kb['id']}").json()
    assert info["documents"] == 3 and info["stale"] == 0 and info["chunks"] >= 4

    # Changing the embedding model makes the index stale until it is rebuilt.
    body = {
        **{k: info[k] for k in ("name", "description", "kind", "chunking", "contextual")},
        "embedding": {"provider": "mock", "model": "demo-embed-v2"},
    }
    assert client.put(f"/api/kb/{kb['id']}", json=body).status_code == 200
    assert client.get(f"/api/kb/{kb['id']}").json()["stale"] == 3
    assert client.post(f"/api/kb/{kb['id']}/reindex").json() == {"documents": 3}
    wait_ready(client, kb["id"])
    assert client.get(f"/api/kb/{kb['id']}").json()["stale"] == 0


def test_documents_kb_keyword_search_and_reading(client):
    kb = make_kb(client, "documents")
    assert kb["embedding"] == {}
    doc_id = upload(client, kb["id"], [("smlouva.md", CONTRACT.encode(), "text/markdown")])[0]["document_id"]
    wait_ready(client, kb["id"])
    # No accents in the query, inflected form in the text.
    hits = client.post(f"/api/kb/{kb['id']}/search", json={"query": "kauce najemce"}).json()
    assert "kauci" in hits[0]["text"] and hits[0]["sources"] == ["keyword"]

    room = make_room(
        client,
        strategy="single",
        kb_ids=[kb["id"]],
        lead={"name": "Reader", "tools": [{"name": "kb_read"}, {"name": "kb_list"}]},
    )
    from app.plugins import TOOLS
    from app.tools.base import ToolContext

    ctx = ToolContext(workspace=None, run_id="r", agent_id="a", agent_name="Reader", room_id=room["id"])  # type: ignore[arg-type]
    import asyncio

    listing = asyncio.run(TOOLS["kb_list"].run({}, ctx))
    assert f"smlouva.md (id={doc_id}" in listing
    part = asyncio.run(TOOLS["kb_read"].run({"document_id": doc_id, "max_chars": 100, "offset": 0}, ctx))
    assert "characters 0–" in part and "continue with offset=" in part


def test_agent_uses_kb_search_only_in_its_room(client):
    kb = make_kb(client, "vector")
    upload(client, kb["id"], [("smlouva.md", CONTRACT.encode(), "text/markdown")])
    wait_ready(client, kb["id"])
    librarian = {"name": "Librarian", "tools": [{"name": "kb_search"}]}

    with_kb = make_room(client, strategy="single", kb_ids=[kb["id"]], lead=librarian)
    _, _, events = run_message(client, with_kb["id"], "výpovědní lhůta")
    result = next(e for e in events if e["type"] == "tool_result")
    assert not result["data"]["is_error"] and "smlouva.md" in result["data"]["content"]
    assert finished(events)["status"] == "completed"

    without_kb = make_room(client, strategy="single", lead=librarian)
    _, _, events = run_message(client, without_kb["id"], "výpovědní lhůta")
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["data"]["is_error"] and "No knowledge base" in result["data"]["content"]


def test_contextual_chunks_are_generated_and_billed(client):
    kb = make_kb(
        client,
        "vector",
        contextual={"enabled": True, "provider": "mock", "model": "demo"},
    )
    upload(client, kb["id"], [("smlouva.md", CONTRACT.encode(), "text/markdown")])
    docs = wait_ready(client, kb["id"])
    assert docs[0]["status"] == "ready", docs
    detail = client.get(f"/api/kb/{kb['id']}/documents/{docs[0]['id']}").json()
    assert all(c["context"] for c in detail["chunks"])

    from app.db import SessionLocal

    with SessionLocal() as db:
        kinds = {u.kind for u in db.query(UsageRecord).filter(UsageRecord.kb_id == kb["id"])}
    assert kinds == {"contextual", "embedding"}


def test_memory_is_separate_and_optional(client):
    memory = make_kb(client, "memory")
    docs_kb = make_kb(client, "documents")
    assert client.post(f"/api/kb/{memory['id']}/documents", files=[("files", ("a.md", b"x"))]).status_code == 400

    rememberer = {"name": "Rememberer", "tools": [{"name": "memory_save"}]}
    room = make_room(client, strategy="single", kb_ids=[memory["id"], docs_kb["id"]], lead=rememberer)
    _, _, events = run_message(client, room["id"], "Preferuji odpovědi v bodech")
    saved = next(e for e in events if e["type"] == "tool_result")
    assert "Saved as memory=" in saved["data"]["content"]

    memories = client.get(f"/api/kb/{memory['id']}/memories").json()
    assert len(memories) == 1 and memories[0]["meta"]["agent"] == "Rememberer"
    assert memories[0]["meta"]["tags"] == ["demo"]

    # The memory is searchable from a later conversation by an agent with memory_search…
    recaller = {"name": "Recaller", "tools": [{"name": "memory_search"}]}
    room2 = make_room(client, strategy="single", kb_ids=[memory["id"]], lead=recaller)
    _, _, events = run_message(client, room2["id"], "odpovědi v bodech")
    found = next(e for e in events if e["type"] == "tool_result")
    assert "Preferuji odpovědi v bodech" in found["data"]["content"]

    # …but kb_search never sees memories, and a room without a memory base cannot remember.
    kb_agent = {"name": "Docs only", "tools": [{"name": "kb_search"}]}
    room3 = make_room(client, strategy="single", kb_ids=[memory["id"]], lead=kb_agent)
    _, _, events = run_message(client, room3["id"], "odpovědi v bodech")
    assert "No knowledge base" in next(e for e in events if e["type"] == "tool_result")["data"]["content"]
    room4 = make_room(client, strategy="single", lead=rememberer)
    _, _, events = run_message(client, room4["id"], "cokoli")
    assert "no memory base" in next(e for e in events if e["type"] == "tool_result")["data"]["content"]

    # Manual editing through the API.
    mid = memories[0]["id"]
    r = client.put(f"/api/kb/{memory['id']}/memories/{mid}", json={"content": "Odpovídat v bodech, CZK", "tags": []})
    assert r.status_code == 200 and r.json()["content"] == "Odpovídat v bodech, CZK"
    assert client.delete(f"/api/kb/{memory['id']}/memories/{mid}").status_code == 204
    from app.db import SessionLocal

    with SessionLocal() as db:
        assert db.get(KBChunk, mid) is None


def test_kb_validation(client):
    assert client.post("/api/kb", json={"name": "x", "kind": "vector"}).status_code == 400
    bad = {"name": "x", "kind": "vector", "embedding": {"provider": "nope", "model": "m"}}
    assert client.post("/api/kb", json=bad).status_code == 400
    kb = make_kb(client, "documents")
    body = {"name": "x", "kind": "vector", "embedding": {"provider": "mock", "model": "demo-embed"}}
    assert client.put(f"/api/kb/{kb['id']}", json=body).status_code == 400  # kind is fixed
    assert client.post("/api/rooms", json={"name": "r", "kb_ids": ["missing"]}).status_code == 400


def test_vector_search_without_sqlite_vec(client, monkeypatch):
    from app import db as db_module
    from app.knowledge import vectors

    kb = make_kb(client, "vector")
    upload(client, kb["id"], [("smlouva.md", CONTRACT.encode(), "text/markdown")])
    wait_ready(client, kb["id"])
    with db_module.SessionLocal() as db:
        query = [1.0] + [0.0] * 255
        native = vectors.nearest(db, kb["id"], "mock:demo-embed", query, 3)
        monkeypatch.setattr(db_module, "VECTOR_EXTENSION", False)
        fallback = vectors.nearest(db, kb["id"], "mock:demo-embed", query, 3)
    assert [c for c, _ in native] == [c for c, _ in fallback]
    assert all(abs(a - b) < 1e-5 for (_, a), (_, b) in zip(native, fallback, strict=True))
