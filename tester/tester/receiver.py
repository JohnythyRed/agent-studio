"""Receives webhooks from Agent Studio during callback scenarios (POST /hooks/{inbox})."""

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Delivery:
    headers: dict[str, str]
    body: bytes
    received: float

    @property
    def json(self) -> dict[str, Any]:
        return json.loads(self.body)

    def verify(self, secret: str, max_age: int = 300) -> bool:
        """Checks X-AgentStudio-Signature = sha256=HMAC(secret, "<timestamp>.<body>") and the timestamp age."""
        ts = self.headers.get("x-agentstudio-timestamp", "")
        sig = self.headers.get("x-agentstudio-signature", "")
        if not ts.isdigit() or abs(time.time() - int(ts)) > max_age:
            return False
        expected = "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + self.body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)


@dataclass
class Inbox:
    key: str
    deliveries: list[Delivery] = field(default_factory=list)
    event: asyncio.Event = field(default_factory=asyncio.Event)

    async def wait(self, predicate=lambda d: True, timeout: float = 30) -> Delivery:
        deadline = time.monotonic() + timeout
        while True:
            for d in self.deliveries:
                if predicate(d):
                    return d
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("No matching webhook arrived")
            self.event.clear()
            try:
                await asyncio.wait_for(self.event.wait(), remaining)
            except TimeoutError:
                pass


class Receiver:
    def __init__(self) -> None:
        self.inboxes: dict[str, Inbox] = {}

    def new_inbox(self) -> Inbox:
        inbox = Inbox(secrets.token_urlsafe(12))
        self.inboxes[inbox.key] = inbox
        return inbox

    def close(self, inbox: Inbox) -> None:
        self.inboxes.pop(inbox.key, None)

    def deliver(self, key: str, headers: dict[str, str], body: bytes) -> bool:
        inbox = self.inboxes.get(key)
        if inbox is None:
            return False
        inbox.deliveries.append(Delivery({k.lower(): v for k, v in headers.items()}, body, time.time()))
        inbox.event.set()
        return True


receiver = Receiver()
