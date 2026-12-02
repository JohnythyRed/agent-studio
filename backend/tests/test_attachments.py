import io

from PIL import Image

from app.attachments import load_attachment
from app.config import get_settings
from app.providers import anthropic_provider, gemini_provider, openai_provider
from app.providers.base import Attachment, ChatMessage

from .conftest import finished, make_room, run_message
from .test_knowledge import minimal_pdf


def png(size=(3000, 1500)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_upload_send_and_show(client):
    room = make_room(client, strategy="single", lead={"name": "Viewer"})
    files = [
        ("files", ("foto.png", png(), "image/png")),
        ("files", ("manual.pdf", minimal_pdf(["Warranty is 24 months"]), "application/pdf")),
        ("files", ("../../evil name.md", b"# Notes\n\nHello", "text/markdown")),
    ]
    stored = client.post(f"/api/rooms/{room['id']}/uploads", files=files).json()
    assert [s["mime"] for s in stored] == ["image/png", "application/pdf", "text/markdown"]
    assert all(s["path"].startswith("uploads/") and ".." not in s["path"] for s in stored)

    conv, _, events = run_message(client, room["id"], "Co je na obrázku?", attachments=stored)
    assert finished(events)["status"] == "completed"
    answer = next(e for e in events if e["type"] == "agent_message")["data"]["text"]
    assert "foto.png (image)" in answer and "manual.pdf (pdf)" in answer and "evil name.md (text)" in answer
    task = next(e for e in events if e["type"] == "agent_started")["data"]["task"]
    assert "uploads/" in task  # every agent learns where the files are
    user = client.get(f"/api/conversations/{conv['id']}").json()["messages"][0]
    assert [a["name"] for a in user["attachments"]] == ["foto.png", "manual.pdf", "evil name.md"]

    # Images and PDFs can be shown inline (sandboxed); Markdown/HTML stay downloads.
    r = client.get(f"/api/rooms/{room['id']}/files/{stored[0]['path']}?inline=1")
    assert r.headers["content-disposition"].startswith("inline") and r.headers["content-security-policy"] == "sandbox"
    r = client.get(f"/api/rooms/{room['id']}/files/{stored[2]['path']}?inline=1")
    assert r.headers["content-disposition"].startswith("attachment")


def test_attachments_must_be_in_the_room_workspace(client):
    room = make_room(client, strategy="single")
    conv = client.post(f"/api/rooms/{room['id']}/conversations", json={}).json()
    for path in ("../../secret.key", "uploads/missing.png"):
        body = {"text": "x", "attachments": [{"path": path, "name": "x"}]}
        assert client.post(f"/api/conversations/{conv['id']}/messages", json=body).status_code == 400


def test_large_images_are_shrunk(client):
    ws = get_settings().workspaces_dir / "shrink-test"
    (ws / "uploads").mkdir(parents=True, exist_ok=True)
    (ws / "uploads" / "big.png").write_bytes(png((4000, 2000)))
    a = load_attachment(ws, {"path": "uploads/big.png", "name": "big.png", "mime": "image/png"})
    assert a.kind == "image"
    assert max(Image.open(io.BytesIO(a.data)).size) == 1568


def test_provider_formats():
    msg = ChatMessage(
        role="user",
        text="Look",
        attachments=[
            Attachment(name="a.png", mime="image/png", kind="image", data=b"img"),
            Attachment(name="b.pdf", mime="application/pdf", kind="pdf", data=b"%PDF", text="pdf text"),
            Attachment(name="c.csv", mime="text/csv", kind="text", text="x;y"),
        ],
    )
    blocks = anthropic_provider.to_native([msg])[0]["content"]
    assert [b["type"] for b in blocks] == ["image", "document", "text", "text"]
    assert blocks[-1]["text"] == "Look"

    parts = openai_provider.to_native("", [msg])[0]["content"]
    assert [p["type"] for p in parts] == ["image_url", "text", "text", "text"]
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "pdf text" in parts[1]["text"]  # PDFs go as text to OpenAI-compatible servers

    gparts = gemini_provider.to_native([msg])[0].parts
    assert gparts[0].inline_data.mime_type == "image/png" and gparts[1].inline_data.mime_type == "application/pdf"
    assert gparts[-1].text == "Look"
