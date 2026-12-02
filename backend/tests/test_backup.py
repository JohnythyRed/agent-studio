import io
import json
import zipfile
from datetime import UTC, datetime

import pytest

from app import backup
from app.config import get_settings

from .conftest import make_room, make_user, rule


def test_key_encryption_roundtrip():
    blob = backup.encrypt_key("tajny-klic", "heslo-12345")
    assert "tajny-klic" not in blob
    assert backup.decrypt_key(blob, "heslo-12345") == "tajny-klic"
    with pytest.raises(backup.BackupError, match="Wrong password"):
        backup.decrypt_key(blob, "spatne-heslo")


def _rewrite_manifest(src, dst, **changes):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "manifest.json":
                data = json.dumps({**json.loads(data), **changes}).encode()
            zout.writestr(item, data)


def test_backup_and_restore(client):
    kept = make_room(client, name="Před zálohou", strategy="single", lead={"name": "Bot"})
    tpl_dir = get_settings().data_dir / "templates"
    tpl_dir.mkdir(exist_ok=True)
    (tpl_dir / "zaloha-test.json").write_text("{}")

    r = client.post("/api/backups", json={"include_workspaces": False})
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["same_key"] and not made["has_key"] and made["counts"]["rooms"] >= 1
    with zipfile.ZipFile(backup.backup_path(made["name"])) as z:
        names = z.namelist()
    assert "agent_studio.db" in names and "templates/zaloha-test.json" in names
    assert "secret.key" not in names and "secret.key.enc" not in names
    assert not any(n.startswith("workspaces/") for n in names)

    listing = client.get("/api/backups").json()
    assert made["name"] in [b["name"] for b in listing["items"]]
    download = client.get(f"/api/backups/{made['name']}")
    assert download.status_code == 200 and download.content[:2] == b"PK"

    # Changes after the backup disappear with the restore.
    later = make_room(client, name="Po záloze", strategy="single", lead={"name": "Bot"})
    (tpl_dir / "zaloha-test.json").unlink()
    r = client.post(f"/api/backups/{made['name']}/restore", json={})
    assert r.status_code == 200, r.text
    assert r.json()["safety_backup"].endswith("-pre-restore.zip")
    rooms = {room["id"] for room in client.get("/api/rooms").json()}
    assert kept["id"] in rooms and later["id"] not in rooms
    assert (tpl_dir / "zaloha-test.json").exists()

    # The safety backup brings the later state back.
    safety = r.json()["safety_backup"]
    assert client.post(f"/api/backups/{safety}/restore", json={}).status_code == 200
    assert later["id"] in {room["id"] for room in client.get("/api/rooms").json()}

    # Upload: only real backups are accepted.
    bad = client.post("/api/backups/upload", files={"file": ("x.zip", b"not a zip", "application/zip")})
    assert bad.status_code == 400
    up = client.post("/api/backups/upload", files={"file": ("b.zip", download.content, "application/zip")})
    assert up.status_code == 201 and up.json()["name"].endswith("-uploaded.zip")
    assert client.delete(f"/api/backups/{up.json()['name']}").status_code == 204
    assert client.get("/api/backups/..%2Fsecret.key").status_code == 404


def test_restore_checks_the_key(client):
    folder = backup.backups_dir()
    plain = client.post("/api/backups", json={"include_workspaces": False}).json()
    foreign = folder / "agent-studio-foreign.zip"
    _rewrite_manifest(folder / plain["name"], foreign, key_fingerprint="0" * 16)
    r = client.post(f"/api/backups/{foreign.name}/restore", json={})
    assert r.status_code == 400 and "different encryption key" in r.json()["detail"]

    assert client.post("/api/backups", json={"password": "short"}).status_code == 422
    with_key = client.post("/api/backups", json={"include_workspaces": False, "password": "heslo-zalohy"}).json()
    assert with_key["has_key"]
    keyed = folder / "agent-studio-foreign-key.zip"
    _rewrite_manifest(folder / with_key["name"], keyed, key_fingerprint="0" * 16)
    r = client.post(f"/api/backups/{keyed.name}/restore", json={})
    assert r.status_code == 400 and "password" in r.json()["detail"]
    r = client.post(f"/api/backups/{keyed.name}/restore", json={"password": "spatne-heslo"})
    assert r.status_code == 400 and "Wrong password" in r.json()["detail"]
    r = client.post(f"/api/backups/{keyed.name}/restore", json={"password": "heslo-zalohy"})
    assert r.status_code == 200 and r.json()["key_replaced"]

    newer = folder / "agent-studio-newer.zip"
    _rewrite_manifest(folder / plain["name"], newer, revision="9999")
    r = client.post(f"/api/backups/{newer.name}/restore", json={})
    assert r.status_code == 400 and "newer" in r.json()["detail"]


def test_only_admins(client):
    _, editor = make_user(client, [rule("settings", "edit"), rule("rooms", "edit")])
    assert editor.get("/api/backups").status_code == 403
    assert editor.post("/api/backups", json={}).status_code == 403


def test_auto_backup(client):
    r = client.put("/api/backups/auto", json={"enabled": True, "hour": 2, "keep": 2, "timezone": "UTC"})
    assert r.status_code == 200 and r.json()["enabled"]
    assert client.put("/api/backups/auto", json={"enabled": True, "timezone": "Mars/Base"}).status_code == 400
    before = datetime(2026, 5, 1, 1, 0, tzinfo=UTC)
    first = backup.maybe_auto_backup(before)  # nothing made yet today → yesterday's slot is due
    assert first and first.endswith("-auto.zip")
    assert backup.maybe_auto_backup(before) is None
    assert backup.maybe_auto_backup(datetime(2026, 5, 1, 2, 30, tzinfo=UTC))
    assert backup.maybe_auto_backup(datetime(2026, 5, 2, 2, 30, tzinfo=UTC))
    autos = [b for b in client.get("/api/backups").json()["items"] if b["kind"] == "auto"]
    assert len(autos) == 2  # keep = 2
    client.put("/api/backups/auto", json={"enabled": False})
    assert backup.maybe_auto_backup(datetime(2026, 5, 9, 3, 0, tzinfo=UTC)) is None


def test_backup_includes_workspaces(client):
    ws = get_settings().workspaces_dir / "zaloha-room"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "vystup.txt").write_text("obsah")
    made = client.post("/api/backups", json={}).json()
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/backups/{made['name']}").content)) as z:
        assert z.read("workspaces/zaloha-room/vystup.txt") == b"obsah"
