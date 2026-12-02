"""Discord over the Gateway: messages in configured channels reach the right room, without a public address."""

import asyncio
import json

from app.channels import discord_gateway as gw
from app.channels import service

from .conftest import make_room


class FakeWS:
    def __init__(self, events):
        self.events = [json.dumps(e) for e in events]
        self.sent = []

    async def recv(self):
        return self.events.pop(0)

    async def send(self, data):
        self.sent.append(json.loads(data))

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.events:
            await asyncio.sleep(0.05)
            raise ConnectionError("closed")
        return self.events.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def test_channel_config_and_routing(client, monkeypatch):
    room = make_room(client, name="Výzkum Discord")
    bad = client.post(
        f"/api/rooms/{room['id']}/channels",
        json={"kind": "discord", "config": {"gateway": "true"}, "secret": {"bot_token": "x.y.z"}},
    )
    assert bad.status_code == 400 and "channel_ids" in bad.text
    r = client.post(
        f"/api/rooms/{room['id']}/channels",
        json={
            "kind": "discord",
            "name": "#vyzkum",
            "config": {"gateway": "true", "channel_ids": "111, 222"},
            "secret": {"bot_token": "bot.token.1"},
        },
    )
    assert r.status_code == 201, r.text
    ch = r.json()
    assert ch["config"]["gateway"] == "true" and ch["config"]["channel_ids"] == "111,222"
    # the old slash-command mode still needs the application id and public key
    assert (
        client.post(
            f"/api/rooms/{room['id']}/channels", json={"kind": "discord", "config": {}, "secret": {}}
        ).status_code
        == 400
    )

    routes = gw.configured()["bot.token.1"]
    assert set(routes) >= {"111", "222"} and routes["111"].channel_id == ch["id"]

    handled = []

    async def fake_handle(channel_id, item):
        handled.append((channel_id, item))

    async def no_typing(token, channel_id):
        return None

    ws = FakeWS(
        [
            {"op": 10, "d": {"heartbeat_interval": 45000}},
            {"op": 0, "s": 1, "t": "READY", "d": {"user": {"id": "999", "username": "studio"}}},
            {
                "op": 0,
                "s": 2,
                "t": "MESSAGE_CREATE",
                "d": {
                    "type": 0,
                    "id": "m1",
                    "channel_id": "111",
                    "guild_id": "g",
                    "content": "Shrň mi novinky o Rustu",
                    "author": {"id": "u1", "username": "jan"},
                },
            },
            {
                "op": 0,
                "s": 3,
                "t": "MESSAGE_CREATE",
                "d": {"type": 0, "channel_id": "111", "content": "bot", "author": {"id": "b2", "bot": True}},
            },
            {
                "op": 0,
                "s": 4,
                "t": "MESSAGE_CREATE",
                "d": {"type": 0, "channel_id": "333", "content": "jinde", "author": {"id": "u1"}},
            },
            {
                "op": 0,
                "s": 5,
                "t": "MESSAGE_CREATE",
                "d": {"type": 0, "channel_id": "222", "content": "nová Ahoj", "author": {"id": "u1"}},
            },
        ]
    )
    monkeypatch.setattr(gw, "CONNECT", lambda url, **kw: ws)
    monkeypatch.setattr(gw, "_typing", no_typing)
    monkeypatch.setattr(service, "handle", fake_handle)

    async def main():
        m = gw.GatewayManager()
        bot = gw.Bot(token="bot.token.1", routes=routes)
        try:
            await m._session(bot)
        except ConnectionError:
            pass
        await asyncio.sleep(0.1)
        return bot

    bot = asyncio.run(main())
    assert ws.sent[0]["op"] == 2 and ws.sent[0]["d"]["intents"] & (1 << 15)
    assert bot.user_id == "999"
    texts = [(c, m.text, m.thread_key) for c, m in handled]
    assert texts[0] == (ch["id"], "Shrň mi novinky o Rustu", "111:u1")
    assert len(texts) == 2 and texts[1][1] == "Ahoj" and texts[1][2].startswith("222:u1:")
