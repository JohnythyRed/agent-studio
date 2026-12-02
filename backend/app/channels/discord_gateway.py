"""Discord over the Gateway: the bot connects OUT to Discord (a websocket), so the app needs no public address.

A Discord channel of the app (kind "discord") switches this on with `config.gateway = true` and lists the Discord
channels that belong to its room in `config.channel_ids` (one Discord channel = one room; several Discord
channels may lead to one room). Plain messages there go to the room exactly like Slack messages (linking with
`link CODE`, guard, run as the linked user, the manager's answer posted back); buttons of approvals and questions
arrive as interactions over the same connection. Messages of bots, and in channels nobody configured, are ignored.
`nová` (or `!nova`) at the start of a message starts a new conversation.

One connection per bot token, shared by all rooms (and buildings) that use the same bot. The manager re-reads the
configuration every minute, so a new channel works without a restart. In the Discord Developer Portal the bot
needs the privileged MESSAGE CONTENT intent.
"""

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from .. import buildings
from ..db import SessionLocal
from ..models import Channel
from .base import Action, Message, channel_secret, http

log = logging.getLogger(__name__)

GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
API = "https://discord.com/api/v10"
# GUILDS | GUILD_MESSAGES | DIRECT_MESSAGES | MESSAGE_CONTENT
INTENTS = 1 | (1 << 9) | (1 << 12) | (1 << 15)
REFRESH_SECONDS = 60
NEW_CONVERSATION = ("nová", "nova", "!nova", "!nová", "/nova")
CONNECT = None  # tests replace the websocket connect function


@dataclass
class Route:
    building: Any
    channel_id: str  # the app's Channel id


@dataclass
class Bot:
    token: str
    routes: dict[str, Route] = field(default_factory=dict)  # Discord channel id -> route
    task: asyncio.Task | None = None
    user_id: str = ""
    connected: bool = False
    last_error: str = ""


def configured() -> dict[str, dict[str, Route]]:
    """Bot token -> {Discord channel id: route} over every building."""
    out: dict[str, dict[str, Route]] = {}
    for b in buildings.all_buildings(include_archived=False):
        with buildings.use(b), SessionLocal() as db:
            for ch in db.scalars(select(Channel).where(Channel.kind == "discord", Channel.enabled.is_(True))):
                cfg = ch.config or {}
                if str(cfg.get("gateway") or "").lower() not in ("1", "true", "yes", "on"):
                    continue
                token = str(channel_secret(ch).get("bot_token") or "")
                ids = cfg.get("channel_ids") or []
                if isinstance(ids, str):
                    ids = [x.strip() for x in ids.replace(";", ",").split(",")]
                if token:
                    routes = out.setdefault(token, {})
                    for cid in ids:
                        if str(cid).strip():
                            routes[str(cid).strip()] = Route(b, ch.id)
    return out


def to_message(data: dict[str, Any], bot_user_id: str) -> Message | None:
    author = data.get("author") or {}
    if author.get("bot") or author.get("id") == bot_user_id or data.get("type") not in (0, 19):
        return None
    text = str(data.get("content") or "").strip()
    if not text:
        return None
    channel = str(data.get("channel_id") or "")
    thread = f"{channel}:{author.get('id', '')}"
    first, _, rest = text.partition(" ")
    if first.lower() in NEW_CONVERSATION:
        thread += f":{int(time.time())}"
        text = rest.strip() or "Ahoj"
    return Message(
        team_id=str(data.get("guild_id") or ""),
        user_id=str(author.get("id", "")),
        user_name=author.get("global_name") or author.get("username") or "",
        text=text,
        reply={"channel_id": channel, "token": "", "message_id": data.get("id")},
        thread_key=thread,
    )


def to_action(data: dict[str, Any]) -> Action | None:
    if data.get("type") != 3:  # message component (button)
        return None
    user = (data.get("member") or {}).get("user") or data.get("user") or {}
    channel = str(data.get("channel_id") or "")
    return Action(
        team_id=str(data.get("guild_id") or ""),
        user_id=str(user.get("id", "")),
        user_name=user.get("global_name") or user.get("username") or "",
        value=str((data.get("data") or {}).get("custom_id") or ""),
        reply={"channel_id": channel, "token": ""},
        thread_key=f"{channel}:{user.get('id', '')}",
    )


class GatewayManager:
    def __init__(self) -> None:
        self.bots: dict[str, Bot] = {}
        self._loop_task: asyncio.Task | None = None

    def status(self) -> list[dict[str, Any]]:
        return [
            {"connected": b.connected, "channels": len(b.routes), "error": b.last_error, "bot_user_id": b.user_id}
            for b in self.bots.values()
        ]

    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._refresh_loop())

    async def stop(self) -> None:
        tasks = [t for t in [self._loop_task, *(b.task for b in self.bots.values())] if t]
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self.bots.clear()
        self._loop_task = None

    async def _refresh_loop(self) -> None:
        while True:
            try:
                self.refresh()
            except Exception:
                log.exception("Discord gateway: reading the configuration failed")
            await asyncio.sleep(REFRESH_SECONDS)

    def refresh(self) -> None:
        wanted = configured()
        for token in list(self.bots):
            if token not in wanted:
                bot = self.bots.pop(token)
                if bot.task:
                    bot.task.cancel()
        for token, routes in wanted.items():
            bot = self.bots.get(token)
            if bot is None:
                bot = self.bots[token] = Bot(token=token)
            bot.routes = routes
            if bot.task is None or bot.task.done():
                bot.task = asyncio.create_task(self._run(bot))

    async def _run(self, bot: Bot) -> None:
        delay = 2.0
        while True:
            try:
                await self._session(bot)
                delay = 2.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # network, invalid session, …
                bot.last_error = str(exc)[:300]
                log.warning("Discord gateway: %s – reconnecting in %.0f s", exc, delay)
            bot.connected = False
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 120)

    async def _session(self, bot: Bot) -> None:
        connect = CONNECT
        if connect is None:
            from websockets.asyncio.client import connect
        async with connect(GATEWAY, max_size=2**23) as ws:
            hello = json.loads(await ws.recv())
            interval = hello["d"]["heartbeat_interval"] / 1000
            seq: list[int | None] = [None]

            async def beat() -> None:
                await asyncio.sleep(interval * random.random())
                while True:
                    await ws.send(json.dumps({"op": 1, "d": seq[0]}))
                    await asyncio.sleep(interval)

            beater = asyncio.create_task(beat())
            try:
                await ws.send(
                    json.dumps(
                        {
                            "op": 2,
                            "d": {
                                "token": bot.token,
                                "intents": INTENTS,
                                "properties": {"os": "linux", "browser": "agent-studio", "device": "agent-studio"},
                            },
                        }
                    )
                )
                async for raw in ws:
                    event = json.loads(raw)
                    if event.get("s") is not None:
                        seq[0] = event["s"]
                    op = event.get("op")
                    if op == 1:
                        await ws.send(json.dumps({"op": 1, "d": seq[0]}))
                    elif op in (7, 9):  # reconnect / invalid session: start again
                        raise ConnectionError(f"Discord asked to reconnect (op {op})")
                    elif op == 0:
                        await self._dispatch(bot, event.get("t"), event.get("d") or {})
            finally:
                beater.cancel()

    async def _dispatch(self, bot: Bot, kind: str | None, data: dict[str, Any]) -> None:

        if kind == "READY":
            bot.user_id = str((data.get("user") or {}).get("id") or "")
            bot.connected, bot.last_error = True, ""
            log.info("Discord gateway connected as %s", (data.get("user") or {}).get("username"))
            return
        route = bot.routes.get(str(data.get("channel_id") or ""))
        if kind == "MESSAGE_CREATE":
            if route is None:
                return
            msg = to_message(data, bot.user_id)
            if msg is not None:
                await _typing(bot.token, msg.reply["channel_id"])
                self._handle(route, msg)
        elif kind == "INTERACTION_CREATE":
            act = to_action(data)
            if act is None:
                return
            # Acknowledge within 3 s, the result comes as a normal message.
            async with http() as client:
                await client.post(f"{API}/interactions/{data['id']}/{data['token']}/callback", json={"type": 6})
            if route is not None:
                self._handle(route, act)

    def _handle(self, route: Route, item: Message | Action) -> None:
        from . import service

        async def go() -> None:
            with buildings.use(route.building):
                await service.handle(route.channel_id, item)

        service.spawn(go())


async def _typing(token: str, channel_id: str) -> None:
    try:
        async with http() as client:
            await client.post(f"{API}/channels/{channel_id}/typing", headers={"Authorization": f"Bot {token}"})
    except Exception:  # only a courtesy
        pass


gateway_manager = GatewayManager()
