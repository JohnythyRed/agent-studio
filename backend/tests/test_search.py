from app.config import get_settings

from .conftest import make_room, make_user, rule, run_message
from .test_knowledge import make_kb, upload, wait_ready


def test_search_everywhere(client):
    room = make_room(client, name="Hledací", strategy="single", lead={"name": "Rešeršér"})
    run_message(client, room["id"], "Najdi příležitosti v Brně")
    client.post("/api/tasks", json={"room_id": room["id"], "title": "Vyhodnoť příležitost Ostrava"})
    ws = get_settings().workspaces_dir / room["id"]
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "poznamky.md").write_text("Schůzka s klientem Zlín ve čtvrtek.")
    kb = make_kb(client, "documents")
    upload(client, kb["id"], [("smlouva.md", "Smlouva o dílo: dodání do Kolína.".encode(), "text/markdown")])
    wait_ready(client, kb["id"])

    # Without diacritics, any case.
    r = client.get("/api/search", params={"q": "PRILEZITOSTI v brne"}).json()["results"]
    assert r["conversations"] and r["conversations"][0]["room_name"] == "Hledací"
    assert "příležitosti" in r["conversations"][0]["snippet"].lower()
    assert (
        client.get("/api/search", params={"q": "ostrava"}).json()["results"]["tasks"][0]["title"].startswith("Vyhodnoť")
    )
    files = client.get("/api/search", params={"q": "zlin", "types": "files"}).json()["results"]["files"]
    assert files[0]["path"] == "poznamky.md" and "Zlín" in files[0]["snippet"]
    assert client.get("/api/search", params={"q": "poznamky", "types": "files"}).json()["results"]["files"]
    kn = client.get("/api/search", params={"q": "kolína", "types": "knowledge"}).json()["results"]["knowledge"]
    assert kn and kn[0]["title"] == "smlouva.md"
    rooms = client.get("/api/search", params={"q": "rešeršér", "types": "rooms"}).json()["results"]["rooms"]
    assert rooms[0]["kind"] == "agent"

    # Only what the user may see.
    _, viewer = make_user(client, [rule("rooms", "view", [room["id"]])])
    seen = viewer.get("/api/search", params={"q": "příležitosti zlín kolína ostrava"}).json()["results"]
    assert seen["conversations"] == [] and seen["files"] == [] and seen["knowledge"] == []
    assert viewer.get("/api/search", params={"q": "ostrava"}).json()["results"]["tasks"]  # tasks: room view
    _, stranger = make_user(client, [rule("rooms", "edit", ["nothing"])])
    assert stranger.get("/api/search", params={"q": "ostrava"}).json()["total"] == 0


def test_search_time_window_and_sections(client):
    from datetime import UTC, datetime, timedelta

    room = make_room(client, name="Okno", strategy="single", lead={"name": "Manažer"})
    client.post("/api/tasks", json={"room_id": room["id"], "title": "Faktura Hodonín"})
    now = datetime.now(UTC)
    past = {"q": "hodonin", "types": "tasks", "until": (now - timedelta(days=1)).isoformat()}
    assert client.get("/api/search", params=past).json()["results"]["tasks"] == []
    window = {"q": "hodonin", "types": "tasks", "since": (now - timedelta(hours=1)).isoformat()}
    assert client.get("/api/search", params=window).json()["results"]["tasks"]
    # Naive local times (datetime-local inputs) are accepted too.
    naive = {"q": "hodonin", "types": "tasks", "since": "2000-01-01T00:00"}
    assert client.get("/api/search", params=naive).json()["results"]["tasks"]

    # Other sections: users, roles, activity (by the readable label), never secrets of keys.
    users = client.get("/api/search", params={"q": "admin", "types": "users,roles"}).json()["results"]
    assert users["users"] and users["roles"]
    activity = client.get("/api/search", params={"q": "vytvoření pokoje", "types": "activity"}).json()["results"]
    assert any(a["target_name"] == "Okno" for a in activity["activity"])
    client.post("/api/credentials", json={"label": "Klíč Hodonín", "provider": "mock", "secret": "sk-tajne-123"})
    keys = client.get("/api/search", params={"q": "hodonin", "types": "keys"})
    assert keys.json()["results"]["keys"][0]["label"] == "Klíč Hodonín" and "sk-tajne" not in keys.text
    _, stranger = make_user(client, [rule("rooms", "view", [room["id"]])])
    seen = stranger.get("/api/search", params={"q": "hodonin", "types": "keys,users,activity"}).json()["results"]
    assert seen["keys"] == [] and seen["activity"] == []
