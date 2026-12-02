"""Registries and plugin loading.

Providers, embedders, tools and orchestration strategies register themselves with the
`register_*` decorators. Built-ins live in app/providers, app/tools and
app/engine/strategies; your own extensions go into the plugins/ directory
(see docs/EXTENDING.md) and are imported at startup.
"""

import importlib
import importlib.util
import logging
import pkgutil
import sys
from typing import TYPE_CHECKING, Any, TypeVar

from .config import get_settings

if TYPE_CHECKING:
    from .embeddings.base import Embedder
    from .engine.strategies.base import Strategy
    from .providers.base import Provider
    from .tools.base import Tool

log = logging.getLogger(__name__)

T = TypeVar("T")

PROVIDERS: dict[str, "Provider"] = {}
TOOLS: dict[str, "Tool"] = {}
STRATEGIES: dict[str, "Strategy"] = {}
EMBEDDERS: dict[str, "Embedder"] = {}


def _register(registry: dict[str, Any], kind: str):
    def deco(cls: type[T]) -> type[T]:
        instance = cls()
        key = instance.id if hasattr(instance, "id") else instance.name  # type: ignore[attr-defined]
        if key in registry:
            log.warning("%s %r registered twice; the later one wins", kind, key)
        registry[key] = instance
        return cls

    return deco


register_provider = _register(PROVIDERS, "provider")
register_tool = _register(TOOLS, "tool")
register_strategy = _register(STRATEGIES, "strategy")
register_embedder = _register(EMBEDDERS, "embedder")

_loaded = False


def load_all() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    for package in ("app.providers", "app.embeddings", "app.tools", "app.engine.strategies"):
        pkg = importlib.import_module(package)
        for mod in pkgutil.iter_modules(pkg.__path__):
            if mod.name not in ("base",):
                importlib.import_module(f"{package}.{mod.name}")
    _load_plugin_dir()


def _load_plugin_dir() -> None:
    plugins_dir = get_settings().plugins_dir
    if not plugins_dir.is_dir():
        return
    for path in sorted(plugins_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        name = f"agent_studio_plugin_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            assert spec and spec.loader
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            log.info("Loaded plugin %s", path.name)
        except Exception:
            log.exception("Failed to load plugin %s", path.name)
