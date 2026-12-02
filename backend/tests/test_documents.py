import asyncio
from pathlib import Path

from app.documents import preview
from app.tools.base import ToolContext, ToolError
from app.tools.documents import CreateDocument, CreateSpreadsheet

from .conftest import finished, make_room, run_message

MD = "# Zpráva\n\nŽluťoučký **kůň**.\n\n- jedna\n- dvě\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"


def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(workspace=tmp_path, run_id="r", agent_id="a", agent_name="A", span="s")


def test_create_documents_and_preview(tmp_path):
    c = ctx(tmp_path)
    for name in ("out/report.docx", "out/report.pdf", "out/report.html", "out/report.md"):
        asyncio.run(CreateDocument().run({"path": name, "content": MD, "title": "Zpráva"}, c))
        assert (tmp_path / name).stat().st_size > 0
    assert (tmp_path / "out/report.pdf").read_bytes().startswith(b"%PDF")
    docx = preview(tmp_path / "out/report.docx")
    assert docx["kind"] == "markdown" and "Žluťoučký" in docx["content"]
    assert preview(tmp_path / "out/report.pdf")["kind"] == "pdf"
    assert "<table>" in preview(tmp_path / "out/report.html")["content"]

    rows = [["Produkt", "Cena"], ["Káva", "120"], ["Čaj", "80,5"]]
    asyncio.run(CreateSpreadsheet().run({"path": "t.xlsx", "sheets": [{"name": "Ceník", "rows": rows}]}, c))
    asyncio.run(CreateSpreadsheet().run({"path": "t.csv", "sheets": [{"rows": rows}]}, c))
    xlsx = preview(tmp_path / "t.xlsx")
    assert xlsx["kind"] == "table" and xlsx["sheets"][0]["name"] == "Ceník"
    assert xlsx["sheets"][0]["rows"][2] == ["Čaj", "80.5"]  # stored as a number
    assert preview(tmp_path / "t.csv")["sheets"][0]["rows"][1] == ["Káva", "120"]


def test_document_tools_reject_bad_paths(tmp_path):
    c = ctx(tmp_path)
    for path in ("../escape.docx", "report.exe"):
        try:
            asyncio.run(CreateDocument().run({"path": path, "content": "x"}, c))
        except ToolError:
            continue
        raise AssertionError(path)


def test_run_lists_created_files_and_preview_endpoint(client):
    room = make_room(client, strategy="single", lead={"name": "Writer", "tools": [{"name": "create_document"}]})
    _, run_id, events = run_message(client, room["id"], "Sepiš report")
    done = finished(events)
    assert done["status"] == "completed"
    assert [f["path"] for f in done["files"]] == ["demo-report.docx"]
    assert client.get(f"/api/runs/{run_id}").json()["run"]["files"][0]["path"] == "demo-report.docx"

    p = client.get(f"/api/rooms/{room['id']}/preview/demo-report.docx").json()
    assert p["kind"] == "markdown" and "Demo report" in p["content"]
    assert client.get(f"/api/rooms/{room['id']}/preview/../../secret.key").status_code in (400, 404)
    assert client.get(f"/api/rooms/{room['id']}/preview/missing.txt").status_code == 404
