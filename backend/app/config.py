"""Application settings loaded from environment variables / .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENT_STUDIO_",
        env_file=(ROOT_DIR / ".env",),
        extra="ignore",
    )

    # Root of all data: alpha.db (buildings, accounts), the main building's files and buildings/<id>/ for
    # the others, workspaces/<building id>/<room id>. Env: AGENT_STUDIO_DATA_DIR.
    data_root: Path = Field(ROOT_DIR / "data", validation_alias=AliasChoices("AGENT_STUDIO_DATA_DIR", "data_root"))
    # Extra directory scanned for plugins (tools, providers, strategies).
    plugins_dir: Path = ROOT_DIR / "plugins"
    # Fernet key used to encrypt stored API keys. Generated into data_dir when empty.
    secret_key: str = ""
    # Optional password preset; otherwise it is set on first launch in the UI.
    password: str = ""
    # Built frontend served by FastAPI (production / Docker).
    frontend_dist: Path = ROOT_DIR / "frontend" / "dist"
    # Allowed origins for the Vite dev server.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    session_days: int = 30
    # Hard timeout for the run_python / run_code tools, in seconds.
    python_timeout: int = 60
    # Unix socket of the code sandbox (sandbox/server.py). When set, all agent code runs there instead of
    # a local subprocess. The *_net_ socket is an optional sandbox with internet access.
    sandbox_socket: Path | None = None
    sandbox_net_socket: Path | None = None
    # Folders a knowledge base may sync from (besides <data_dir>/sync). In Docker, mount them in.
    sync_roots: list[Path] = []
    # Chromium for the browser_* tools; empty = the one installed by `playwright install`.
    browser_path: Path | None = None
    # Private SearXNG for web_search (e.g. http://searxng:8080); empty = DuckDuckGo.
    searxng_url: str = ""
    # Small open-data extracts written by the opendata service (ISVZ tenders, MPSV vacancies).
    opendata_dir: str = ""
    # Shared visible browser for the web atlas (stack service "browser"): script runner, its token and the
    # noVNC address Jan opens to log in / solve a CAPTCHA / pay. Empty runner URL = web atlas scripts are off.
    browser_runner_url: str = ""
    browser_runner_token: str = ""
    browser_view_url: str = ""
    # Single sign-on (OpenID Connect, e.g. Authentik): a "Přihlásit přes …" button on the login page.
    # Off while any of issuer / client id / secret / public URL is empty. See api/sso.py.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_label: str = "Authentik"
    # Public address of this app (for the SSO redirect), e.g. https://agent-studio.example.ts.net
    public_url: str = ""

    # Everything below belongs to the building of the current request or task (buildings.py).

    @property
    def data_dir(self) -> Path:
        from .buildings import current

        return current().data_dir(self.data_root)

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'agent_studio.db'}"

    @property
    def sync_dir(self) -> Path:
        return self.data_dir / "sync"

    @property
    def workspaces_root(self) -> Path:
        """All buildings' workspaces (the folder the code sandbox gets)."""
        return self.data_root / "workspaces"

    @property
    def workspaces_dir(self) -> Path:
        from .buildings import current

        path = self.workspaces_root / current().id
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def alpha_url(self) -> str:
        return f"sqlite:///{self.data_root / 'alpha.db'}"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_root.mkdir(parents=True, exist_ok=True)
    settings.workspaces_root.mkdir(parents=True, exist_ok=True)
    return settings
