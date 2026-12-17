"""Reload this plugin's Python helpers when they change on disk.

Agent Zero's plugin watchdog admits only hooks.py, toggle files and
``extensions/`` assets, so editing a plugin's ``helpers/*.py`` in a running
instance never purges ``usr.plugins`` and requests keep executing the old
module. The plugin therefore registers its own watchdog on its helpers
directory.

This lives inside the plugin (``usr/``) because only ``/a0/usr`` is durable
across image updates and restores; framework-image edits are not preserved.

The framework's path matcher treats ``**`` as a single segment, so the watch
pattern is a basename glob (``*.py``) and the handler filters the remaining
path shapes. The watched root is the real scope gate.

Framework modules are resolved lazily by name: this plugin's ``helpers``
package shadows the framework namespace package once the project root is
importable, so a module-level ``from helpers ...`` could bind the wrong
package.
"""
from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path

WATCHDOG_ID = "jev_router_helpers"
PLUGIN_NAMESPACE = "usr.plugins"
CACHE_AREAS = ("*(plugins)*", "*(extensions)*", "*(api)*")
_REGISTERED = False


def _events() -> list[str]:
    return [
        "create",
        "move",
        "delete",
        "close_write" if sys.platform.startswith("linux") else "modify",
    ]


def _is_helper_python(path: str) -> bool:
    normalized = str(path).replace("\\", "/")
    if not normalized.endswith(".py"):
        return False
    parts = normalized.split("/")
    if "__pycache__" in parts:
        return False
    return "helpers" in parts[:-1]


def _purge_plugin_modules() -> None:
    try:
        modules = import_module("helpers.modules")
        modules.purge_namespace(PLUGIN_NAMESPACE)
    except Exception:
        pass
    try:
        cache = import_module("helpers.cache")
        for area in CACHE_AREAS:
            try:
                cache.clear(area)
            except Exception:
                pass
    except Exception:
        pass


def _make_handler():
    def on_helper_change(events) -> None:
        if not any(_is_helper_python(path) for path, _event in events):
            return
        _purge_plugin_modules()

    return on_helper_change


def register_watchdog() -> None:
    watchdog = import_module("helpers.watchdog")
    helpers_dir = Path(__file__).resolve().parent
    watchdog.add_watchdog(
        id=WATCHDOG_ID,
        roots=[str(helpers_dir)],
        patterns=["*.py"],
        events=_events(),
        handler=_make_handler(),
    )


def ensure_watchdog() -> None:
    """Register once per loaded module; safe to call on every request."""
    global _REGISTERED
    if _REGISTERED:
        return
    try:
        register_watchdog()
    except Exception:
        return
    _REGISTERED = True
