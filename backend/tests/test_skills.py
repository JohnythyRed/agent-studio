import asyncio
import io
import zipfile

import httpx

from app import skills as sk
from app.db import SessionLocal
from app.engine.runner import build_runtime
from app.models import Agent, Room
from app.tools.base import ToolContext

from .conftest import make_room, make_user, rule

SKILL_MD = """---
name: haiku-writer
description: "Write a haiku about anything. Use when the user asks for a short poem."
argument-hint: topic
---

Write three lines: 5, 7 and 5 syllables. See [form.md](form.md).
"""


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    return buf.getvalue()


def test_parse_and_zip():
    meta, body = sk.parse_skill_md(SKILL_MD)
    assert meta == {
        "name": "haiku-writer",
        "description": "Write a haiku about anything. Use when the user asks for a short poem.",
        "argument-hint": "topic",
    }
    assert body.startswith("Write three lines")
    data = _zip(
        {
            "repo-main/README.md": "x",
            "repo-main/skills/haiku/SKILL.md": SKILL_MD,
            "repo-main/skills/haiku/form.md": "5-7-5",
            "repo-main/skills/haiku/logo.png": "\x89PNG",
            "repo-main/other/SKILL.md": "---\nname: other\ndescription: d\n---\nbody",
        }
    )
    specs = sk.from_zip(data)
    assert [s.name for s in specs] == ["other", "haiku-writer"]
    haiku = specs[1]
    assert haiku.files == {"form.md": "5-7-5"} and haiku.path == "skills/haiku"
    assert [s.name for s in sk.from_zip(data, "skills")] == ["haiku-writer"]
    assert sk.parse_github("https://github.com/mattpocock/skills/tree/main/skills/engineering") == (
        "mattpocock",
        "skills",
        "main",
        "skills/engineering",
    )
    assert sk.parse_github("mattpocock/skills") == ("mattpocock", "skills", "HEAD", "")


def test_library_import_and_agents(client):
    # The built-in library: Matt Pocock's skills with the Agent Studio notes and the language note.
    lib = client.get("/api/skills/builtin").json()
    names = {s["name"] for s in lib["skills"]}
    assert {"grilling", "to-spec", "to-tickets", "triage", "handoff"} <= names
    assert lib["source"]["author"] == "Matt Pocock"
    grill = client.post("/api/skills/builtin/grilling").json()
    assert "In Agent Studio" in grill["body"] and sk.LANGUAGE_NOTE in grill["body"]
    assert grill["source"]["kind"] == "builtin" and grill["version"] == 1
    assert client.post("/api/skills/builtin/grilling").json()["version"] == 1  # same text: no new version
    assert client.post("/api/skills/builtin/nope").status_code == 404

    # Import from GitHub (archive download, redirect to codeload).
    archive = _zip({"skills-main/haiku/SKILL.md": SKILL_MD, "skills-main/haiku/form.md": "5-7-5"})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": "https://codeload.github.com/acme/skills/zip/HEAD"})
        assert request.url.host == "codeload.github.com"
        return httpx.Response(200, content=archive)

    sk.TRANSPORT = httpx.MockTransport(handler)
    try:
        preview = client.post("/api/skills/import/preview", json={"url": "acme/skills"}).json()
        assert [s["name"] for s in preview["skills"]] == ["haiku-writer"] and not preview["skills"][0]["installed"]
        done = client.post("/api/skills/import", json={"url": "https://github.com/acme/skills"}).json()
        assert done["skills"][0]["created"] and done["skills"][0]["files"] == ["form.md"]
    finally:
        sk.TRANSPORT = None
    haiku_id = done["skills"][0]["id"]
    detail = client.get(f"/api/skills/{haiku_id}").json()
    assert detail["body"].endswith(sk.LANGUAGE_NOTE + "\n") and detail["file_contents"] == {"form.md": "5-7-5"}

    # Upload a SKILL.md; manual edit makes a new version; names are unique.
    up = client.post(
        "/api/skills/upload",
        files={"file": ("SKILL.md", SKILL_MD.replace("haiku-writer", "haiku-two"), "text/markdown")},
    ).json()
    assert up["skills"][0]["name"] == "haiku-two"
    body = {"name": "haiku-two", "description": "Two haikus", "body": "Write two.", "user_invoked": True}
    edited = client.put(f"/api/skills/{up['skills'][0]['id']}", json=body).json()
    assert edited["version"] == 2 and edited["user_invoked"] is True
    assert client.put(f"/api/skills/{haiku_id}", json={**body}).status_code == 409

    # Permissions: viewers of the area see, only editors change.
    _, viewer = make_user(client, [rule("skills", "view")])
    assert viewer.get("/api/skills").status_code == 200
    assert viewer.post("/api/skills/builtin/to-spec").status_code == 403

    # An agent with a skill (and the room's): the prompt lists them, use_skill loads them.
    room = make_room(client, name="Skillový pokoj", strategy="single")
    lead_id = room["lead_agent_id"]
    lead = client.get(f"/api/agents/{lead_id}").json()
    assert client.put(f"/api/agents/{lead_id}", json={**lead, "skills": [haiku_id]}).status_code == 200
    room_body = {k: room[k] for k in ("name", "description", "strategy", "limits", "approvals_enabled", "kb_ids")}
    client.put(f"/api/rooms/{room['id']}", json={**room_body, "config": {"skills": [grill["id"], "missing"]}})
    assert client.get(f"/api/rooms/{room['id']}").json()["config"]["skills"] == [grill["id"]]
    preview = client.get(f"/api/agents/{lead_id}/prompt-preview").json()["text"]
    assert "## Skills" in preview and "- haiku-writer:" in preview and "- grilling:" in preview
    with SessionLocal() as db:
        rt = build_runtime(db, db.get(Agent, lead_id), db.get(Room, room["id"]))
    tool = next(t for t, approval in rt.tools if t.name == "use_skill")
    ctx = ToolContext(workspace=None, run_id="r", agent_id=lead_id, agent_name="x")
    text = asyncio.run(tool.run({"name": "haiku-writer"}, ctx))
    assert text.startswith("# Skill: haiku-writer") and "form.md" in text
    assert asyncio.run(tool.run({"name": "haiku-writer", "file": "form.md"}, ctx)) == "5-7-5"

    # Export keeps skills by name; importing elsewhere re-adds built-in ones and warns about unknown ones.
    export = client.get(f"/api/rooms/{room['id']}/export").json()
    assert export["agents"][0]["skills"] == ["haiku-writer"] and export["room"]["config"]["skills"] == ["grilling"]
    client.delete(f"/api/skills/{grill['id']}")
    created = client.post("/api/rooms/import", json={"data": export, "name": "Skillový pokoj 2"}).json()
    new_cfg = client.get(f"/api/rooms/{created['room']['id']}").json()["config"]
    regrill = next(s for s in client.get("/api/skills").json() if s["name"] == "grilling")
    assert new_cfg["skills"] == [regrill["id"]]
    # Deleting a skill takes it from the agents.
    client.delete(f"/api/skills/{haiku_id}")
    assert client.get(f"/api/agents/{lead_id}").json()["skills"] == []


def test_task_tools_for_tickets(client):
    from app.plugins import TOOLS

    room = make_room(client, name="Tikety", strategy="single")
    ctx = ToolContext(workspace=None, run_id="r", agent_id="a", agent_name="Plánovač", room_id=room["id"])
    first = asyncio.run(TOOLS["task_create"].run({"title": "Schéma", "labels": ["ready-for-agent"]}, ctx))
    first_id = first.split("id ")[1].split(")")[0]
    second = asyncio.run(TOOLS["task_create"].run({"title": "API", "depends_on": [first_id]}, ctx))
    assert "waits for" in second
    tasks = client.get(f"/api/tasks?room_id={room['id']}").json()
    api_task = next(t for t in tasks if t["title"] == "API")
    assert api_task["blocked"] is True
    out = asyncio.run(TOOLS["task_update"].run({"id": first_id, "labels": ["bug", "needs-info"], "comment": "Hi"}, ctx))
    assert "labels" in out
    detail = asyncio.run(TOOLS["task_get"].run({"id": first_id}, ctx))
    assert "bug, needs-info" in detail and "Plánovač: Hi" in detail


def test_idea_to_tasks_template_adds_its_skills(client):
    r = client.post("/api/templates/builtin-idea-to-tasks/rooms", json={"lang": "cs", "name": "Nápady"})
    assert r.status_code == 201, r.text
    room = r.json()["room"]
    assert r.json()["warnings"] == []
    lead = client.get(f"/api/agents/{room['lead_agent_id']}").json()
    names = {s["id"]: s["name"] for s in client.get("/api/skills").json()}
    assert sorted(names[i] for i in lead["skills"]) == ["grilling", "to-spec", "to-tickets"]
    assert {"task_create", "write_file"} <= {t["name"] for t in lead["tools"]}
    preview = client.get(f"/api/agents/{lead['id']}/prompt-preview").json()["text"]
    assert "- to-tickets:" in preview and "(only when the user asks for it)" in preview
