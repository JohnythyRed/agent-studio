"""Single sign-on (OIDC): start -> provider -> callback -> session of the account with the same username."""

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.api import sso
from app.config import get_settings
from app.main import app

CFG = {
    "authorization_endpoint": "https://idp.test/authorize",
    "token_endpoint": "https://idp.test/token",
    "userinfo_endpoint": "https://idp.test/userinfo",
}


class _Resp:
    def __init__(self, data, status=200):
        self._d = data
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx

            raise httpx.HTTPStatusError("err", request=None, response=None)

    def json(self):
        return self._d


@pytest.fixture
def idp(monkeypatch, client):
    """A fake provider; `who["username"]` is what it says the user is."""
    s = get_settings()
    for k, v in {"oidc_issuer": "https://idp.test/app/", "oidc_client_id": "cid", "oidc_client_secret": "sec",
                 "public_url": "https://studio.test"}.items():
        monkeypatch.setattr(s, k, v)

    async def config():
        return CFG

    monkeypatch.setattr(sso, "_config", config)
    who = {"username": "admin", "sent": {}}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None):
            who["sent"] = data
            return _Resp({"access_token": "at"})

        async def get(self, url, headers=None):
            assert headers == {"Authorization": "Bearer at"}
            return _Resp({"preferred_username": who["username"]})

    monkeypatch.setattr(sso.httpx, "AsyncClient", FakeClient)
    return who


def _start(c, next_path="/b/jarvis/chat"):
    r = c.get(f"/api/auth/oidc/start?next={next_path}", follow_redirects=False)
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["redirect_uri"] == ["https://studio.test/api/auth/oidc/callback"]
    assert q["code_challenge_method"] == ["S256"]
    return q["state"][0]


def test_sso_off_by_default(client):
    assert client.get("/api/auth/sso").json()["enabled"] is False


def test_sso_login_sets_session_and_returns(idp):
    with TestClient(app) as c:  # fresh cookie jar: not logged in
        assert c.get("/api/auth/sso").json()["enabled"] is True
        state = _start(c)
        r = c.get(f"/api/auth/oidc/callback?code=abc&state={state}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/b/jarvis/chat"
        assert idp["sent"]["code_verifier"] and idp["sent"]["client_secret"] == "sec"
        assert c.get("/api/auth/status").json()["account"]["username"] == "admin"
        # a state works only once
        r = c.get(f"/api/auth/oidc/callback?code=abc&state={state}", follow_redirects=False)
        assert "sso_error=expired" in r.headers["location"]


def test_sso_unknown_user_gets_no_session(idp):
    idp["username"] = "stranger"
    with TestClient(app) as c:
        state = _start(c, "/")
        r = c.get(f"/api/auth/oidc/callback?code=abc&state={state}", follow_redirects=False)
        assert r.headers["location"] == "/?sso_error=no_account"
        assert c.get("/api/auth/status").json()["authenticated"] is False


def test_sso_never_redirects_off_site(idp):
    with TestClient(app) as c:
        state = _start(c, "//evil.test/x")
        r = c.get(f"/api/auth/oidc/callback?code=abc&state={state}", follow_redirects=False)
        assert r.headers["location"] == "/"
