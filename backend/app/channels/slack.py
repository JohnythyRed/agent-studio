"""Slack: Events API (mentions of the bot and direct messages) and interactive buttons.

Requests are verified with the app's signing secret (v0 HMAC-SHA256 over "v0:<timestamp>:<body>",
at most 5 minutes old). Replies go to the message's thread through chat.postMessage.
"""

import hashlib
import hmac
import json
import re
import time
from typing import Any
from urllib.parse import parse_qs

from .base import Action, Adapter, Button, ChannelError, Message, Parsed, VerifyError, http

API = "https://slack.com/api"
MAX_AGE = 300


def to_mrkdwn(text: str) -> str:
    """Markdown → Slack's mrkdwn (bold, headings, links)."""
    text = re.sub(r"^#{1,6}\s+(.+)$", r"*\1*", text, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"<\2|\1>", text)
    return text


class SlackAdapter(Adapter):
    kind = "slack"
    max_len = 3000

    def verify(self, headers: dict[str, str], body: bytes) -> None:
        secret = str(self.secret.get("signing_secret") or "")
        ts = headers.get("x-slack-request-timestamp", "")
        sig = headers.get("x-slack-signature", "")
        if not secret or not ts.isdigit() or abs(time.time() - int(ts)) > MAX_AGE:
            raise VerifyError("missing or old signature")
        expected = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise VerifyError("bad signature")

    async def parse(self, path: str, headers: dict[str, str], body: bytes) -> Parsed:
        self.verify(headers, body)
        if headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
            payload = json.loads((parse_qs(body.decode()).get("payload") or ["{}"])[0])
            return self._interaction(payload)
        data = json.loads(body or b"{}")
        if data.get("type") == "url_verification":
            return Parsed(response={"challenge": data.get("challenge", "")})
        if headers.get("x-slack-retry-num"):
            return Parsed()  # Slack retries when we were slow; the first delivery is being handled
        if data.get("type") != "event_callback":
            return Parsed()
        event = data.get("event") or {}
        if event.get("bot_id") or event.get("subtype"):
            return Parsed()  # our own messages, edits, joins …
        is_dm = event.get("channel_type") == "im"
        if event.get("type") not in ("app_mention", "message") or (event.get("type") == "message" and not is_dm):
            return Parsed()
        text = re.sub(r"<@[A-Z0-9]+>", "", event.get("text") or "").strip()
        thread = event.get("thread_ts") or event.get("ts")
        channel = event.get("channel", "")
        return Parsed(
            items=[
                Message(
                    team_id=data.get("team_id", ""),
                    user_id=event.get("user", ""),
                    user_name=event.get("user", ""),
                    text=text,
                    reply={"channel": channel, "thread_ts": thread},
                    thread_key=f"{channel}:{thread}",
                )
            ]
        )

    def _interaction(self, payload: dict[str, Any]) -> Parsed:
        if payload.get("type") != "block_actions" or not payload.get("actions"):
            return Parsed()
        container = payload.get("container") or {}
        channel = (payload.get("channel") or {}).get("id") or container.get("channel_id", "")
        message = payload.get("message") or {}
        thread = message.get("thread_ts") or container.get("thread_ts") or message.get("ts")
        user = payload.get("user") or {}
        return Parsed(
            items=[
                Action(
                    team_id=(payload.get("team") or {}).get("id", ""),
                    user_id=user.get("id", ""),
                    user_name=user.get("username") or user.get("name") or user.get("id", ""),
                    value=str(payload["actions"][0].get("value") or ""),
                    reply={"channel": channel, "thread_ts": thread},
                    thread_key=f"{channel}:{thread}",
                )
            ]
        )

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        token = str(self.secret.get("bot_token") or "")
        if not token:
            raise ChannelError("The Slack bot token is missing")
        async with http() as client:
            resp = await client.post(f"{API}/chat.postMessage", json=body, headers={"Authorization": f"Bearer {token}"})
        data = resp.json() if resp.content else {}
        if not data.get("ok"):
            raise ChannelError(f"Slack: {data.get('error') or resp.status_code}")
        return data

    async def send(self, reply: dict[str, Any], text: str, buttons: list[Button] | None = None) -> dict[str, Any]:
        last: dict[str, Any] = {}
        parts = self.chunks(to_mrkdwn(text))
        for i, part in enumerate(parts):
            body: dict[str, Any] = {"channel": reply["channel"], "text": part, "mrkdwn": True}
            if reply.get("thread_ts"):
                body["thread_ts"] = reply["thread_ts"]
            if buttons and i == len(parts) - 1:
                body["blocks"] = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": part}},
                    {
                        "type": "actions",
                        "elements": [
                            {
                                "type": "button",
                                "text": {"type": "plain_text", "text": b.label[:75]},
                                "value": b.value,
                                "action_id": f"as_{i}_{n}",
                                **({"style": b.style} if b.style in ("primary", "danger") else {}),
                            }
                            for n, b in enumerate(buttons)
                        ],
                    },
                ]
            last = await self._post(body)
        return {"channel": reply["channel"], "thread_ts": reply.get("thread_ts") or last.get("ts")}

    async def send_direct(self, external_user_id: str, text: str, ref: dict[str, Any] | None = None) -> None:
        # Posting to a user id lands in the app's direct messages with them.
        await self.send({"channel": external_user_id}, text)

    async def post_to_channel(self, text: str) -> None:
        target = str(self.config.get("post_to") or "")
        if not target:
            raise ChannelError("Set the Slack channel for summaries (its id, e.g. C0123…)")
        await self.send({"channel": target}, text)
