from app.db import SessionLocal
from app.engine.runner import build_runtime
from app.models import Agent

from .conftest import make_room, make_user, rule


def test_prompt_library(client):
    lib = client.get("/api/prompts").json()
    cats = {c["id"]: c for c in lib["categories"]}
    assert cats["general"]["universal"] and "developer" in cats
    style = client.post(
        "/api/prompts/snippets", json={"category_id": "general", "name": "Tón firmy", "content": "Piš vlídně."}
    ).json()
    tests = client.post(
        "/api/prompts/snippets", json={"category_id": "developer", "name": "Testy", "content": "Vždy napiš testy."}
    ).json()
    sales = client.post(
        "/api/prompts/snippets", json={"category_id": "marketing", "name": "Kampaně", "content": "Mysli na publikum."}
    ).json()
    room = make_room(client, name="Promptový")
    agent = room["lead"]
    body = {**agent, "prompt_categories": ["developer"], "prompts": [style["id"], tests["id"]]}
    r = client.put(f"/api/agents/{agent['id']}", json=body)
    assert r.status_code == 200, r.text
    # A prompt of another kind of agent cannot be given.
    bad = client.put(f"/api/agents/{agent['id']}", json={**body, "prompts": [sales["id"]]})
    assert bad.status_code == 400 and "not for this kind" in bad.json()["detail"]

    def system():
        with SessionLocal() as db:
            return build_runtime(db, db.get(Agent, agent["id"]), None).system_prompt

    assert "Piš vlídně." in system() and "Vždy napiš testy." in system()
    # Editing the prompt changes every agent's next run; versions are kept.
    upd = client.put(f"/api/prompts/snippets/{tests['id']}", json={**tests, "content": "Testy pokryjí okraje."})
    assert upd.json()["version"] == 2 and upd.json()["used_by"][0]["agent_id"] == agent["id"]
    assert "Testy pokryjí okraje." in system()
    versions = client.get(f"/api/prompts/snippets/{tests['id']}/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    # Export / import keeps the prompts by name.
    exported = client.get(f"/api/rooms/{room['id']}/export").json()
    assert exported["agents"][0]["prompts"][1] == {"category": "Vývojář", "prompt": "Testy"}
    copy = client.post("/api/rooms/import", json={"data": exported, "name": "Promptový kopie"}).json()
    lead = client.get(f"/api/agents/{copy['room']['lead_agent_id']}").json()
    assert lead["prompts"] == [style["id"], tests["id"]]
    # Duplicates and permissions.
    dup = client.post("/api/prompts/snippets", json={"category_id": "developer", "name": "testy", "content": ""})
    assert dup.status_code == 409
    _, viewer = make_user(client, [rule("rooms", "view")])
    assert viewer.get("/api/prompts").status_code == 403
    _, editor = make_user(client, [rule("rooms", "edit", [room["id"]])])
    assert editor.get("/api/prompts").status_code == 200
    assert editor.post("/api/prompts/snippets", json={"category_id": "general", "name": "x"}).status_code == 403
    # Deleting a prompt removes it from agents.
    assert client.delete(f"/api/prompts/snippets/{tests['id']}").status_code == 204
    assert client.get(f"/api/agents/{agent['id']}").json()["prompts"] == [style["id"]]
