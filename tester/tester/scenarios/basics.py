"""Smoke tests and permissions: the API key acts as its user, never more."""

import asyncio

import httpx

from ..framework import Skipped, T, group, scenario

group(
    "smoke",
    {"cs": "Základní kontrola", "en": "Smoke test"},
    {
        "cs": "Aplikace běží, klíč platí, katalog je kompletní.",
        "en": "The app runs, the key works, the catalogue is complete.",
    },
)
group(
    "access",
    {"cs": "Oprávnění API klíče", "en": "API key permissions"},
    {
        "cs": "Klíč smí přesně to, co jeho uživatel: povolené akce projdou, ostatní API odmítne.",
        "en": "The key may do exactly what its user may: allowed actions pass, the rest is refused.",
    },
)


@scenario("smoke", "health", {"cs": "Aplikace odpovídá", "en": "The app answers"})
async def health(t: T):
    data = t.status(await t.api.get("/api/health"), 200)
    t.check(data.get("ok") is True, "health ok")
    t.log(f"version {data.get('version', '?')}")


@scenario("smoke", "me", {"cs": "Klíč patří uživateli", "en": "The key belongs to a user"})
async def me(t: T):
    data = t.status(await t.api.get("/api/auth/me"), 200)
    t.check(data["username"] == t.me["username"], f"acts as {data['username']} ({data['role']['name']})")
    t.check(not data["must_change_password"], "the user does not have to change the password first")
    status = t.status(await t.api.get("/api/auth/status"), 200)
    t.check(status["authenticated"], "auth status sees the token")


@scenario("smoke", "catalogue", {"cs": "Poskytovatelé, nástroje, strategie", "en": "Providers, tools, strategies"})
async def catalogue(t: T):
    meta = t.status(await t.api.get("/api/meta"), 200)
    providers = {p["id"] for p in meta["providers"]}
    t.check("mock" in providers, "the demo provider exists (needed by the other tests)")
    strategies = {s["id"] for s in meta["strategies"]}
    for s in ("single", "manager", "pipeline", "discussion", "workflow"):
        t.check(s in strategies, f"strategy {s}")
    tools = {x["name"] for x in meta["tools"]}
    for name in ("write_file", "run_python", "ask_user", "delegate_to_room", "browser_open", "run_code"):
        t.check(name in tools, f"tool {name}")
    sandbox = t.status(await t.api.get("/api/sandbox"), 200)
    t.log(f"sandbox configured: {sandbox['configured']}")


@scenario("smoke", "bad_token", {"cs": "Neplatný klíč neprojde", "en": "An invalid key is refused"})
async def bad_token(t: T):
    async with httpx.AsyncClient(base_url=t.api.base, timeout=30) as anon:
        r = await anon.get("/api/rooms")
        t.check(r.status_code == 401, f"no key → {r.status_code}")
        r = await anon.get("/api/rooms", headers={"Authorization": "Bearer as_invalid-token"})
        t.check(r.status_code == 401, f"wrong key → {r.status_code}")
        r = await anon.get("/api/rooms", headers={"Authorization": "Basic YWRtaW46YWRtaW4="})
        t.check(r.status_code == 401, f"other auth scheme → {r.status_code}")


# --- permissions ----------------------------------------------------------------------------------


async def _probe(t: T, allowed: bool, resp: httpx.Response, what: str, ok=(200, 201)) -> dict | None:
    if allowed:
        return t.status(resp, *ok, what=f"{what} (allowed)")
    t.check(resp.status_code in (403, 404), f"{what} refused ({resp.status_code}) – the user lacks the permission")
    return None


@scenario(
    "access",
    "create",
    {"cs": "Vytváření podle oprávnění", "en": "Creating by permission"},
    {"cs": "Pokoj, znalostní báze, role a uživatel.", "en": "Room, knowledge base, role and user."},
)
async def create_by_permission(t: T):
    r = await t.api.post("/api/rooms", json={"name": t.name("oprávnění"), "strategy": "single"})
    room = await _probe(t, t.can("rooms", "edit"), r, "create a room")
    if room:
        t.cleanup(lambda: t.api.delete(f"/api/rooms/{room['id']}"))
    r = await t.api.post("/api/kb", json={"name": t.name("oprávnění"), "kind": "documents"})
    kb = await _probe(t, t.can("knowledge", "edit"), r, "create a knowledge base")
    if kb:
        t.cleanup(lambda: t.api.delete(f"/api/kb/{kb['id']}"))
    role_body = {"name": t.name("role"), "rules": [{"area": "rooms", "scope": "all", "level": "view"}]}
    r = await t.api.post("/api/roles", json=role_body)
    role = await _probe(t, t.can("roles", "edit") and t.can("rooms", "view"), r, "create a role")
    if role:
        t.cleanup(lambda: t.api.delete(f"/api/roles/{role['id']}"))
    r = await t.api.post(
        "/api/users", json={"username": "tester-probe-user", "role_id": "reader", "password": "x" * 12}
    )
    if t.can("users", "edit"):
        t.check(r.status_code in (201, 400, 409, 422), f"create a user answered {r.status_code}")
        if r.status_code == 201:
            user = r.json()
            t.cleanup(lambda: t.api.delete(f"/api/users/{user['id']}"))
    else:
        t.check(r.status_code in (403, 404), f"create a user refused ({r.status_code})")


@scenario("access", "read", {"cs": "Čtení podle oprávnění", "en": "Reading by permission"})
async def read_by_permission(t: T):
    # Lists are filtered rather than refused: only what the user may see comes back.
    users = t.status(await t.api.get("/api/users"), 200, what="list users")
    for u in users:
        t.check(u["id"] == t.me["id"] or t.can("users", "view", u["id"]), f"user '{u['username']}' may be seen")
    roles = t.status(await t.api.get("/api/roles"), 200, what="list roles")
    for r in roles:
        allowed = t.can("users", "view") or t.can("roles", "view", r["id"])
        t.check(allowed, f"role '{r['name']}' may be seen")
    data = t.status(await t.api.get("/api/usage"), 200, what="usage")
    expected = "all" if t.can("usage", "view") else "mine"
    t.check(data.get("scope") == expected, f"usage covers '{expected}' spending")
    settings = await t.api.get("/api/settings")
    t.status(settings, 200, 403, what="read settings")
    if settings.status_code == 200:
        r = await t.api.put("/api/settings", json={"language": settings.json()["language"]})
        await _probe(t, t.can("settings", "edit"), r, "change settings")
    rooms = t.status(await t.api.get("/api/rooms"), 200, what="list rooms")
    for room in rooms:
        t.check(t.can("rooms", "view", room["id"]), f"room '{room['name']}' is visible to the user")
    creds = t.status(await t.api.get("/api/credentials"), 200, 403, what="list API keys")
    for c in creds or []:
        t.check("secret" not in c and "key" not in c, f"key '{c.get('label')}' is returned without its secret")


@scenario(
    "access",
    "no_escalation",
    {"cs": "Nejde si přidat víc práv", "en": "No privilege escalation"},
    {
        "cs": "Klíč nesmí vytvořit roli ani uživatele s většími právy, než má sám.",
        "en": "The key cannot create a role or user with more rights than it has.",
    },
)
async def no_escalation(t: T):
    if t.me.get("is_admin"):
        t.skip("The key belongs to an administrator – there is nothing above it to test")
    admin_rules = [{"area": a, "scope": "all", "level": "edit"} for a in ("rooms", "users", "roles", "settings")]
    r = await t.api.post("/api/roles", json={"name": t.name("escalation"), "rules": admin_rules})
    t.check(r.status_code in (400, 403, 404), f"a role with more rights is refused ({r.status_code})")
    if r.status_code == 201:
        await t.api.delete(f"/api/roles/{r.json()['id']}")
    r = await t.api.post("/api/users", json={"username": "tester-escalate", "role_id": "admin", "password": "x" * 12})
    t.check(r.status_code in (400, 403, 404), f"an admin user is refused ({r.status_code})")
    r = await t.api.patch("/api/auth/me", json={"role_id": "admin"})
    me = t.status(await t.api.get("/api/auth/me"), 200)
    t.check(me["role"]["id"] == t.me["role"]["id"], "the own role cannot be changed")


@scenario("access", "tokens", {"cs": "Vlastní API klíče", "en": "Own API keys"})
async def tokens(t: T):
    created = t.status(await t.api.post("/api/me/tokens", json={"name": t.name("dočasný")}), 201, what="new key")
    token = created["token"]
    t.check(token.startswith("as_"), "the key is shown once, with the as_ prefix")
    listed = t.status(await t.api.get("/api/me/tokens"), 200)
    row = next((x for x in listed if x["id"] == created["id"]), None)
    t.check(row is not None and token not in str(row), "the list shows the key without its value")
    async with httpx.AsyncClient(base_url=t.api.base, timeout=30) as other:
        r = await other.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        t.check(r.status_code == 200 and r.json()["id"] == t.me["id"], "the new key acts as the same user")
        t.status(await t.api.delete(f"/api/me/tokens/{created['id']}"), 204, what="revoke key")
        r = await other.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        t.check(r.status_code == 401, "a revoked key stops working at once")


@scenario("access", "audit", {"cs": "Záznam aktivity", "en": "Activity log"})
async def audit_log(t: T):
    created = t.status(await t.api.post("/api/me/tokens", json={"name": t.name("audit")}), 201, what="an action to log")
    await t.api.delete(f"/api/me/tokens/{created['id']}")
    for _ in range(20):
        data = t.status(await t.api.get("/api/audit", params={"source": "api", "action": "/api/me/tokens"}), 200)
        if data["items"]:
            break
        await asyncio.sleep(0.2)
    t.check(data["items"], "the API calls are in the activity log")
    entry = data["items"][0]
    t.check(entry["user_id"] == t.me["id"] and entry["source"] == "api", "recorded as the key's user, source API")
    t.check(created["token"] not in str(data), "the log never contains the secret")
    t.check(data["all_users"] == t.can("audit", "view"), "everyone's entries only with 'audit: view'")
    if not data["all_users"]:
        everyone = t.status(await t.api.get("/api/audit"), 200)
        t.check(all(e["user_id"] == t.me["id"] for e in everyone["items"]), "only own entries are visible")


@scenario("access", "user_tokens", {"cs": "API klíče za jiné uživatele", "en": "API keys for other users"})
async def user_tokens(t: T):
    users = t.status(await t.api.get("/api/users"), 200)
    others = [u for u in users if u["id"] != t.me["id"]]
    if not others:
        raise Skipped("no other user to try with")
    target = next((u for u in others if not u["role"]["is_admin"]), others[0])
    r = await t.api.post(f"/api/users/{target['id']}/tokens", json={"name": t.name("za jiného")})
    allowed = t.me.get("is_admin") or t.can("user_tokens", "edit", target["id"])
    if not allowed:
        t.check(r.status_code in (403, 404), f"refused without the right ({r.status_code})")
        return
    if r.status_code == 403:
        t.check(True, "refused: the user has permissions this key's owner does not have")
        return
    row = t.status(r, 201, what="create a key for another user")
    ok = row["token"].startswith("as_") and row["created_by"] == t.me["id"]
    t.check(ok, "the key is shown once, with its creator")
    t.status(await t.api.delete(f"/api/users/{target['id']}/tokens/{row['id']}"), 204, what="revoke")


@scenario("access", "unique_names", {"cs": "Duplicitní názvy", "en": "Duplicate names"})
async def unique_names(t: T):
    if not t.can("rooms", "edit"):
        raise Skipped("the key may not create rooms")
    room = await t.room("Jedinečný")
    r = await t.api.post("/api/rooms", json={"name": room["name"].upper()})
    t.check(r.status_code == 409, f"a second room with the same name is refused ({r.status_code})")
    body = {"room_id": room["id"], "title": t.name("stejný úkol")}
    first = t.status(await t.api.post("/api/tasks", json=body), 201, what="create task")
    t.cleanup(lambda: t.api.delete(f"/api/tasks/{first['id']}"))
    r = await t.api.post("/api/tasks", json=body)
    t.check(r.status_code == 409, "a second open task with the same title in the room is refused")


@scenario("smoke", "notifications", {"cs": "Centrum upozornění", "en": "Notification center"})
async def notifications(t: T):
    prefs = t.status(await t.api.get("/api/me/notifications"), 200)
    t.check(any(k["id"] == "approval" for k in prefs["kinds"]), "the kinds of notifications are listed")
    before = prefs["prefs"]
    t.cleanup(lambda: t.api.put("/api/me/notifications", json={"prefs": before}))
    changed = t.status(await t.api.put("/api/me/notifications", json={"prefs": {"run_done": []}}), 200)
    t.check(changed["prefs"]["run_done"] == [], "a kind can be switched off")
    r = await t.api.put("/api/me/notifications", json={"prefs": {"run_done": ["pigeon"]}})
    t.check(r.status_code == 400, f"unknown channels are refused ({r.status_code})")
    t.status(await t.api.post("/api/me/notifications/test"), 200, what="test notification")
    inbox = t.status(await t.api.get("/api/notifications", params={"unread": "true"}), 200)
    test = [n for n in inbox["items"] if n["kind"] == "approval"]
    t.check(bool(test) and inbox["unread"] >= 1, "the test notification is in the inbox")
    if test:
        left = t.status(await t.api.post("/api/notifications/read", json={"ids": [test[0]["id"]]}), 200)
        t.check(left["unread"] == inbox["unread"] - 1, "marking it read lowers the count")
        t.status(await t.api.delete(f"/api/notifications/{test[0]['id']}"), 204, what="delete it")


@scenario("smoke", "ui_prefs", {"cs": "Připnuté, nedávné a vlastní menu", "en": "Pinned, recent and own menu"})
async def ui_prefs(t: T):
    before = t.status(await t.api.get("/api/me/ui"), 200)
    keep = {k: before[k] for k in ("nav_order", "nav_hidden", "sort", "room_order")}
    keep["pinned_rooms"] = [r["id"] for r in before["pinned_rooms"]]
    t.cleanup(lambda: t.api.put("/api/me/ui", json=keep))
    rooms = t.status(await t.api.get("/api/rooms"), 200)
    if rooms:
        room = rooms[0]
        got = t.status(await t.api.put("/api/me/ui", json={"pinned_rooms": [room["id"]]}), 200)
        t.check(got["pinned_rooms"][0]["id"] == room["id"], "a room can be pinned")
        t.status(await t.api.post("/api/me/ui/recent", json={"kind": "room", "id": room["id"]}), 200)
        recent = t.status(await t.api.get("/api/me/ui"), 200)["recent"]
        t.check(recent and recent[0]["id"] == room["id"], "opened rooms are remembered")
    bad = await t.api.put("/api/me/ui", json={"sort": {"rooms": "chaos"}})
    t.check(bad.status_code == 400, f"unknown sorting refused ({bad.status_code})")
    got = t.status(await t.api.put("/api/me/ui", json={"nav_hidden": ["/compare"], "sort": {"rooms": "za"}}), 200)
    t.check(got["nav_hidden"] == ["/compare"] and got["sort"]["rooms"] == "za", "menu and sorting are saved")


@scenario(
    "smoke",
    "training",
    {"cs": "Cvičná budova se ostrých budov netýká", "en": "Practice mode stays out of real buildings"},
)
async def training_here(t: T):
    here = t.status(await t.api.get("/api/training/here"), 200)
    t.check(here == {"training": False}, "a regular building is not a practice building")
    r = await t.api.post("/api/training/view-as", json={"role_id": "reader"})
    t.check(r.status_code == 403, f"'view as' works only in your own practice building ({r.status_code})")
