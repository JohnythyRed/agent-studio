"""Microsoft Teams through the Bot Framework.

Incoming activities carry a JWT from the Bot Framework: it is verified against Microsoft's published
keys (issuer https://api.botframework.com, audience = the bot's app id, and its serviceUrl claim must
match the activity – so replies only ever go to Microsoft's service). Replies use an app token
(client credentials) and Adaptive Cards for buttons.
"""

import json
import re
import time
from typing import Any

import httpx
import jwt

from .base import Action, Adapter, Button, ChannelError, Message, Parsed, VerifyError, http

OPENID = "https://login.botframework.com/v1/.well-known/openidconfiguration"
ISSUER = "https://api.botframework.com"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SCOPE = "https://api.botframework.com/.default"

_jwks: dict[str, Any] = {"at": 0.0, "keys": {}}
_tokens: dict[str, tuple[str, float]] = {}


async def signing_keys() -> dict[str, Any]:
    if time.time() - _jwks["at"] < 24 * 3600 and _jwks["keys"]:
        return _jwks["keys"]
    try:
        async with http() as client:
            meta = (await client.get(OPENID)).json()
            keys = (await client.get(meta["jwks_uri"])).json().get("keys", [])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        # Without Microsoft's keys nothing can be verified: refuse rather than fail.
        raise VerifyError(f"cannot fetch the Bot Framework keys: {exc}") from exc
    _jwks["keys"] = {k["kid"]: jwt.PyJWK(k) for k in keys if k.get("kid")}
    _jwks["at"] = time.time()
    return _jwks["keys"]


class TeamsAdapter(Adapter):
    kind = "teams"
    max_len = 20000

    async def verify(self, headers: dict[str, str], activity: dict[str, Any]) -> None:
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise VerifyError("missing token")
        token = auth[7:]
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            key = (await signing_keys()).get(kid)
            if key is None and time.time() - _jwks["at"] > 300:
                _jwks["at"] = 0  # keys rotated: fetch again (at most every 5 minutes)
                key = (await signing_keys()).get(kid)
            if key is None:
                raise VerifyError("unknown signing key")
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=str(self.config.get("app_id") or ""),
                issuer=ISSUER,
                leeway=300,
            )
        except jwt.PyJWTError as exc:
            raise VerifyError(f"bad token: {exc}") from exc
        if claims.get("serviceurl", "").rstrip("/") != str(activity.get("serviceUrl", "")).rstrip("/"):
            raise VerifyError("serviceUrl does not match the token")

    async def parse(self, path: str, headers: dict[str, str], body: bytes) -> Parsed:
        activity = json.loads(body or b"{}")
        await self.verify(headers, activity)
        if activity.get("type") != "message":
            return Parsed()
        sender = activity.get("from") or {}
        conv = activity.get("conversation") or {}
        tenant = ((activity.get("channelData") or {}).get("tenant") or {}).get("id") or conv.get("tenantId", "")
        reply = {
            "service_url": activity.get("serviceUrl", ""),
            "conversation_id": conv.get("id", ""),
            "activity_id": activity.get("id", ""),
            # A one-to-one chat with the bot: notifications may go there later.
            "personal": conv.get("conversationType") == "personal",
        }
        user_id = sender.get("aadObjectId") or sender.get("id", "")
        name = sender.get("name") or user_id
        thread = conv.get("id", "")
        if isinstance(activity.get("value"), dict) and activity["value"].get("action"):
            return Parsed(
                items=[
                    Action(
                        team_id=tenant,
                        user_id=user_id,
                        user_name=name,
                        value=str(activity["value"]["action"]),
                        reply=reply,
                        thread_key=thread,
                    )
                ]
            )
        text = re.sub(r"<at>.*?</at>", "", activity.get("text") or "").strip()
        text = re.sub(r"<[^>]+>", "", text).strip()  # Teams sends some text as HTML
        if not text:
            return Parsed()
        return Parsed(
            items=[Message(team_id=tenant, user_id=user_id, user_name=name, text=text, reply=reply, thread_key=thread)]
        )

    async def _token(self) -> str:
        app_id, password = str(self.config.get("app_id") or ""), str(self.secret.get("app_password") or "")
        if not app_id or not password:
            raise ChannelError("Enter the bot's app id and password")
        cached = _tokens.get(app_id)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        tenant = str(self.config.get("tenant_id") or "botframework.com")
        async with http() as client:
            resp = await client.post(
                TOKEN_URL.format(tenant=tenant),
                data={
                    "grant_type": "client_credentials",
                    "client_id": app_id,
                    "client_secret": password,
                    "scope": SCOPE,
                },
            )
        if resp.status_code != 200:
            raise ChannelError(f"Teams: cannot get a token ({resp.status_code})")
        data = resp.json()
        _tokens[app_id] = (data["access_token"], time.time() + int(data.get("expires_in", 3600)))
        return data["access_token"]

    async def send(self, reply: dict[str, Any], text: str, buttons: list[Button] | None = None) -> dict[str, Any]:
        token = await self._token()
        base = reply["service_url"].rstrip("/")
        url = f"{base}/v3/conversations/{reply['conversation_id']}/activities"
        if reply.get("activity_id"):
            url += f"/{reply['activity_id']}"
        for i, part in enumerate(self.chunks(text)):
            body: dict[str, Any] = {"type": "message", "text": part, "textFormat": "markdown"}
            if buttons and i == len(self.chunks(text)) - 1:
                body = {
                    "type": "message",
                    "attachments": [
                        {
                            "contentType": "application/vnd.microsoft.card.adaptive",
                            "content": {
                                "type": "AdaptiveCard",
                                "version": "1.4",
                                "body": [{"type": "TextBlock", "text": part, "wrap": True}],
                                "actions": [
                                    {"type": "Action.Submit", "title": b.label, "data": {"action": b.value}}
                                    for b in buttons
                                ],
                            },
                        }
                    ],
                }
            async with http() as client:
                resp = await client.post(url, json=body, headers={"Authorization": f"Bearer {token}"})
            if resp.status_code >= 300:
                raise ChannelError(f"Teams: HTTP {resp.status_code} {resp.text[:200]}")
        return reply

    async def send_direct(self, external_user_id: str, text: str, ref: dict[str, Any] | None = None) -> None:
        # The Bot Framework can only write into a conversation it knows: the user's personal chat with the bot.
        if not ref or not ref.get("personal"):
            raise ChannelError("Teams: write to the bot once in a personal chat to get notifications there")
        await self.send({**ref, "activity_id": ""}, text)

    async def post_to_channel(self, text: str) -> None:
        target = self.config.get("post_to_ref")
        if not target:
            raise ChannelError("Write to the bot once in the Teams channel for summaries, then pick it")
        await self.send({**target, "activity_id": ""}, text)
