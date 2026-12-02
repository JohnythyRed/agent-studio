"""What adapters return and what the service gives them."""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..models import Channel
from ..security import decrypt_secret

# Tests swap in an httpx.MockTransport; None = the network.
TRANSPORT: httpx.AsyncBaseTransport | None = None


def http(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=20, **kw)


class ChannelError(Exception):
    pass


class VerifyError(ChannelError):
    """The request is not from the platform (bad or missing signature)."""


@dataclass
class Message:
    """A message for the bot."""

    team_id: str
    user_id: str  # the platform's user id
    user_name: str
    text: str
    # Where a reply goes (platform specific: channel + thread, interaction token, conversation …).
    reply: dict[str, Any]
    # Messages in one thread share a conversation (per user).
    thread_key: str
    command: str | None = None  # Discord slash commands: "agent", "ukol", "souhrn", "propojit"


@dataclass
class Action:
    """A button pressed in a message the bot sent: value = "approve:<run>:<id>" etc."""

    team_id: str
    user_id: str
    user_name: str
    value: str
    reply: dict[str, Any]
    thread_key: str = ""


@dataclass
class Parsed:
    """What a webhook request carried: an immediate HTTP answer and/or things to process in the background."""

    response: Any = None
    status: int = 200
    items: list[Message | Action] = field(default_factory=list)


@dataclass
class Button:
    label: str
    value: str
    style: str = "primary"  # primary | danger | default


def channel_secret(channel: Channel) -> dict[str, Any]:
    if not channel.secret:
        return {}
    try:
        return json.loads(decrypt_secret(channel.secret))
    except ValueError:
        return {}


class Adapter:
    kind: str = ""
    max_len: int = 3500
    # Settings shown in the UI: (key, secret?, required?)
    fields: tuple[tuple[str, bool, bool], ...] = ()

    def __init__(self, channel: Channel) -> None:
        self.channel = channel
        self.config = channel.config or {}
        self.secret = channel_secret(channel)

    async def parse(self, path: str, headers: dict[str, str], body: bytes) -> Parsed:
        raise NotImplementedError

    async def send(self, reply: dict[str, Any], text: str, buttons: list[Button] | None = None) -> dict[str, Any]:
        """Posts a message; returns the reference of the posted message."""
        raise NotImplementedError

    async def post_to_channel(self, text: str) -> None:
        """A message to the channel's summary destination (config.post_to)."""
        raise NotImplementedError

    async def send_direct(self, external_user_id: str, text: str, ref: dict[str, Any] | None = None) -> None:
        """A private message to a linked user (notifications). `ref` = where the user last wrote to the bot."""
        raise ChannelError(f"{self.kind}: direct messages are not supported")

    def chunks(self, text: str) -> list[str]:
        out, rest = [], text.strip() or "…"
        while len(rest) > self.max_len:
            cut = rest.rfind("\n", 0, self.max_len)
            cut = cut if cut > self.max_len // 2 else self.max_len
            out.append(rest[:cut])
            rest = rest[cut:].lstrip()
        out.append(rest)
        return out
