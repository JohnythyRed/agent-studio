from .conftest import make_room, make_user, rule


def test_publish_and_install_across_buildings(client):
    b = client.post("/api/alpha/buildings", json={"name": "Pobočka katalog"}).json()
    base = b["prefix"]

    # In the main building: a template, a prompt and a custom tool with a secret.
    room = make_room(client, name="Katalogový tým")
    tpl = client.post("/api/templates", json={"room_id": room["id"], "name": "Tým pro katalog"}).json()
    cat = client.post("/api/prompts/categories", json={"name": "Obchod"}).json()
    snip = client.post(
        "/api/prompts/snippets", json={"category_id": cat["id"], "name": "Tón e-mailu", "content": "Piš vlídně."}
    ).json()
    tool_body = {
        "name": "catalog_lookup",
        "kind": "http",
        "params": [{"name": "id", "type": "string", "required": True}],
        "config": {
            "method": "GET",
            "url": "https://api.example.com/items/{{id}}",
            "headers": [{"name": "Authorization", "value": "Bearer {{secret.token}}"}],
        },
        "secrets": {"token": "TOPSECRET123"},
    }
    r = client.post("/api/custom-tools", json=tool_body)
    assert r.status_code == 201, r.text
    tool = r.json()

    # Only alpha administrators publish.
    _, member = make_user(client, [rule("templates", "edit"), rule("prompts", "edit"), rule("custom_tools", "edit")])
    assert member.post("/api/catalog", json={"kind": "template", "source_id": tpl["id"]}).status_code == 403
    items = {}
    for kind, sid in (("template", tpl["id"]), ("prompt", snip["id"]), ("custom_tool", tool["id"])):
        r = client.post("/api/catalog", json={"kind": kind, "source_id": sid})
        assert r.status_code == 201, r.text
        items[kind] = r.json()
    assert "TOPSECRET" not in str(items["custom_tool"])
    assert items["custom_tool"]["summary"]["secret_names"] == ["token"]
    assert items["template"]["source_building_name"] and items["template"]["version"] == 1
    # Publishing the same thing again changes nothing; a change is a new version.
    assert client.post("/api/catalog", json={"kind": "prompt", "source_id": snip["id"]}).json()["version"] == 1
    client.put(
        f"/api/prompts/snippets/{snip['id']}",
        json={"category_id": cat["id"], "name": "Tón e-mailu", "content": "Piš vlídně a stručně."},
    )
    assert client.post("/api/catalog", json={"kind": "prompt", "source_id": snip["id"]}).json()["version"] == 2

    # The other building sees the catalog and copies items in.
    listed = client.get(f"{base}/api/catalog").json()
    assert {i["kind"] for i in listed} >= {"template", "prompt", "custom_tool"}
    got = client.post(f"{base}/api/catalog/{items['template']['id']}/install").json()
    assert any(t["id"] == got["id"] for t in client.get(f"{base}/api/templates").json())
    got = client.post(f"{base}/api/catalog/{items['prompt']['id']}/install").json()
    snippets = client.get(f"{base}/api/prompts").json()["prompts"]
    copied = next(s for s in snippets if s["id"] == got["id"])
    assert copied["content"] == "Piš vlídně a stručně."
    got = client.post(f"{base}/api/catalog/{items['custom_tool']['id']}/install").json()
    assert got["secret_names"] == ["token"]
    copy = client.get(f"{base}/api/custom-tools/{got['id']}").json()
    assert copy["enabled"] is False and copy["allow_private"] is False and copy["name"] == "catalog_lookup"
    # A second copy gets its own name.
    again = client.post(f"{base}/api/catalog/{items['custom_tool']['id']}/install").json()
    assert again["name"] == "catalog_lookup_2"

    # Copying needs the area's edit right; viewers only see.
    _, viewer = make_user(client, [rule("prompts", "view")])
    seen = viewer.get("/api/catalog").json()
    assert [i["kind"] for i in seen] == ["prompt"] and seen[0]["can_install"] is False
    assert viewer.post(f"/api/catalog/{items['prompt']['id']}/install").status_code == 403
    assert viewer.get(f"/api/catalog/{items['template']['id']}").status_code == 404

    assert member.delete(f"/api/catalog/{items['prompt']['id']}").status_code == 403
    assert client.delete(f"/api/catalog/{items['prompt']['id']}").status_code == 204
    assert all(i["id"] != items["prompt"]["id"] for i in client.get("/api/catalog").json())
    audit = client.get("/api/alpha/audit").json()
    assert any(e["action"] == "catalog:publish" for e in audit)
