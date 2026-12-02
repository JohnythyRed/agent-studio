"""Discord: slash commands and buttons through the Interactions endpoint (no gateway connection needed).

Requests are verified with the application's public key (Ed25519 over timestamp + body). Commands
are answered with a deferred response and then follow-up messages through the interaction's webhook;
after 15 minutes (the token's lifetime) the bot posts into the channel with its bot token.
Commands: /agent zprava, /ukol text, /souhrn, /propojit kod (registered from the channel settings).
"""

import json
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .base import Action, Adapter, Button, ChannelError, Message, Parsed, VerifyError, http

API = "https://discord.com/api/v10"
TOKEN_SECONDS = 14 * 60
STYLES = {"primary": 1, "default": 2, "danger": 4}

COMMANDS = [
    {
        "name": "agent",
        "description": "Napiš týmu / Message the team",
        "options": [
            {"type": 3, "name": "zprava", "description": "Zadání / message", "required": True},
            {"type": 5, "name": "nova", "description": "Začít novou konverzaci / start a new conversation"},
        ],
    },
    {
        "name": "ukol",
        "description": "Přidat úkol na tabuli / Add a task",
        "options": [{"type": 3, "name": "text", "description": "Úkol / task", "required": True}],
    },
    {"name": "souhrn", "description": "Souhrn úkolů pokoje / Task summary"},
    {
        "name": "propojit",
        "description": "Propojit účet s Agent Studiem / Link your account",
        "options": [{"type": 3, "name": "kod", "description": "Kód z Agent Studia", "required": True}],
    },
]


class DiscordAdapter(Adapter):
    kind = "discord"
    max_len = 1900

    def verify(self, headers: dict[str, str], body: bytes) -> None:
        key = str(self.config.get("public_key") or "")
        sig, ts = headers.get("x-signature-ed25519", ""), headers.get("x-signature-timestamp", "")
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(bytes.fromhex(sig), ts.encode() + body)
        except (ValueError, InvalidSignature) as exc:
            raise VerifyError("bad signature") from exc

    async def parse(self, path: str, headers: dict[str, str], body: bytes) -> Parsed:
        self.verify(headers, body)
        data = json.loads(body or b"{}")
        kind = data.get("type")
        if kind == 1:  # PING
            return Parsed(response={"type": 1})
        user = (data.get("member") or {}).get("user") or data.get("user") or {}
        channel = data.get("channel_id", "")
        reply = {
            "application_id": data.get("application_id", ""),
            "token": data.get("token", ""),
            "token_at": time.time(),
            "channel_id": channel,
        }
        team = data.get("guild_id") or ""
        name = user.get("global_name") or user.get("username") or user.get("id", "")
        if kind == 2:
            cmd = (data.get("data") or {}).get("name", "")
            options = {o["name"]: o.get("value") for o in (data.get("data") or {}).get("options") or []}
            text = str(options.get("zprava") or options.get("text") or options.get("kod") or "")
            if cmd == "propojit":
                text = f"link {text}"
            elif cmd == "ukol":
                text = f"úkol: {text}"
            elif cmd == "souhrn":
                text = "souhrn"
            thread = f"{channel}:{user.get('id', '')}"
            if options.get("nova"):
                thread += f":{int(time.time())}"
            msg = Message(
                team_id=team,
                user_id=user.get("id", ""),
                user_name=name,
                text=text,
                reply=reply,
                thread_key=thread,
                command=cmd,
            )
            return Parsed(response={"type": 5}, items=[msg])  # "thinking…", answered by follow-ups
        if kind == 3:
            value = str((data.get("data") or {}).get("custom_id") or "")
            act = Action(
                team_id=team,
                user_id=user.get("id", ""),
                user_name=name,
                value=value,
                reply=reply,
                thread_key=f"{channel}:{user.get('id', '')}",
            )
            return Parsed(response={"type": 6}, items=[act])  # acknowledged; results come as follow-ups
        return Parsed()

    def _components(self, buttons: list[Button] | None) -> list[dict[str, Any]]:
        if not buttons:
            return []
        return [
            {
                "type": 1,
                "components": [
                    {"type": 2, "style": STYLES.get(b.style, 2), "label": b.label[:80], "custom_id": b.value[:100]}
                    for b in buttons[:5]
                ],
            }
        ]

    async def _bot_post(self, channel_id: str, body: dict[str, Any]) -> dict[str, Any]:
        token = str(self.secret.get("bot_token") or "")
        if not token:
            raise ChannelError("The Discord bot token is missing (needed for messages after 15 minutes)")
        async with http() as client:
            resp = await client.post(
                f"{API}/channels/{channel_id}/messages", json=body, headers={"Authorization": f"Bot {token}"}
            )
        if resp.status_code >= 300:
            raise ChannelError(f"Discord: HTTP {resp.status_code} {resp.text[:200]}")
        return resp.json()

    async def send(self, reply: dict[str, Any], text: str, buttons: list[Button] | None = None) -> dict[str, Any]:
        parts = self.chunks(text)
        fresh = reply.get("token") and time.time() - float(reply.get("token_at") or 0) < TOKEN_SECONDS
        for i, part in enumerate(parts):
            body: dict[str, Any] = {"content": part, "allowed_mentions": {"parse": []}}
            if i == len(parts) - 1 and buttons:
                body["components"] = self._components(buttons)
            if fresh:
                async with http() as client:
                    resp = await client.post(f"{API}/webhooks/{reply['application_id']}/{reply['token']}", json=body)
                if resp.status_code >= 300:
                    raise ChannelError(f"Discord: HTTP {resp.status_code} {resp.text[:200]}")
            else:
                await self._bot_post(reply["channel_id"], body)
        return reply

    async def send_direct(self, external_user_id: str, text: str, ref: dict[str, Any] | None = None) -> None:
        token = str(self.secret.get("bot_token") or "")
        if not token:
            raise ChannelError("The Discord bot token is missing")
        async with http() as client:
            resp = await client.post(
                f"{API}/users/@me/channels",
                json={"recipient_id": external_user_id},
                headers={"Authorization": f"Bot {token}"},
            )
        if resp.status_code >= 300:
            raise ChannelError(f"Discord: HTTP {resp.status_code} {resp.text[:200]}")
        dm = resp.json()["id"]
        for part in self.chunks(text):
            await self._bot_post(dm, {"content": part, "allowed_mentions": {"parse": []}})

    async def post_to_channel(self, text: str) -> None:
        target = str(self.config.get("post_to") or "")
        if not target:
            raise ChannelError("Set the Discord channel id for summaries")
        for part in self.chunks(text):
            await self._bot_post(target, {"content": part, "allowed_mentions": {"parse": []}})

    async def register_commands(self) -> int:
        app_id, token = str(self.config.get("application_id") or ""), str(self.secret.get("bot_token") or "")
        if not app_id or not token:
            raise ChannelError("Enter the application id and bot token first")
        guild = str(self.config.get("guild_id") or "")
        url = f"{API}/applications/{app_id}/" + (f"guilds/{guild}/commands" if guild else "commands")
        async with http() as client:
            resp = await client.put(url, json=COMMANDS, headers={"Authorization": f"Bot {token}"})
        if resp.status_code >= 300:
            raise ChannelError(f"Discord: HTTP {resp.status_code} {resp.text[:300]}")
        return len(resp.json())
