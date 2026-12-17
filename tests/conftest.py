# Per-file import isolation for the combined pytest run.
#
# Root cause of cross-file pollution: the framework's /a0/helpers is a
# NAMESPACE package (no __init__.py) while the plugin's helpers/ is a
# REGULAR package. A regular package shadows a namespace package across
# every sys.path entry regardless of order, so once the project root is on
# sys.path, every fresh `import helpers` binds the plugin package and
# `from helpers.extension import Extension` fails. `python -m pytest` puts
# the CWD (project root) on sys.path at startup — that alone reproduces the
# historic combined-run failures.
#
# Fix: give each test file its own import environment, mirroring standalone
# (fresh-process) semantics inside one run. We wrap the module-level
# _pytest.python.importtestmodule that default Module._getobj calls (pytest
# 9): reset polluted namespaces + sys.path to a clean baseline before each
# file's import, then snapshot the environment the file produced; a setup
# hook reapplies that snapshot per test. The baseline sys.path EXCLUDES the
# project root (helper test files re-insert it themselves; extension files
# insert /a0), so the framework namespace package stays reachable. Only
# test-fought namespaces (helpers*, usr*, plugins*, python*) are managed —
# pytest/stdlib machinery is never evicted and fixtures like tmp_path keep
# working.
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("JEV_ROUTER_DEBUG_LOG", "/tmp/jev_router_test_debug.log")
# Keep the TypeSafe 'key was configured' marker out of the live install.
_STATE_DIR = Path(tempfile.mkdtemp(prefix="jev-test-state-"))
os.environ.setdefault("JEV_ROUTER_STATE_DIR", str(_STATE_DIR))
atexit.register(shutil.rmtree, _STATE_DIR, ignore_errors=True)

import pytest
import _pytest.python as _pp


def _polluted(name: str) -> bool:
    """Namespaces test files fight over: `helpers` (plugin regular pkg vs
    framework namespace pkg), `usr`/`plugins`/`python` (stubbed modules)."""
    return name.split('.', 1)[0] in {'helpers', 'usr', 'plugins', 'python', 'typesafe_sdk'}


_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# sys.path minus the project root: `python -m pytest` adds CWD there and the
# plugin's regular `helpers` package would otherwise shadow /a0/helpers for
# every later import in the process. Files re-add what they need.
#
# `usr.plugins.jev_router` must resolve to THIS checkout, never the installed
# copy at /a0/usr/plugins/jev_router. A temporary namespace root mirrors
# usr/plugins/jev_router -> project root without putting the project root
# itself on sys.path (which would reintroduce the helpers shadowing).
_NS_ROOT = Path(tempfile.mkdtemp(prefix="jev-test-ns-"))
(_NS_ROOT / "usr" / "plugins").mkdir(parents=True)
(_NS_ROOT / "usr" / "plugins" / "jev_router").symlink_to(_PROJECT_ROOT, target_is_directory=True)
atexit.register(shutil.rmtree, _NS_ROOT, ignore_errors=True)

# The tests directory itself stays on the baseline path so sibling test
# modules (e.g. `from test_telemetry_db_path import ...`) resolve even after
# the per-file reset removes what pytest prepended.
_TESTS_DIR = str(_PROJECT_ROOT / "tests")
BASE_PATH = [str(_NS_ROOT), "/a0", _TESTS_DIR] + [
    p for p in sys.path
    if p and Path(p).resolve() != _PROJECT_ROOT and p not in ("/a0", _TESTS_DIR)
]
BASE_MODS = {k: v for k, v in sys.modules.items() if _polluted(k)}


def _apply(mods: dict, path: list) -> None:
    for k in [k for k in sys.modules if _polluted(k) and k not in mods]:
        del sys.modules[k]
    sys.modules.update(mods)
    sys.path[:] = list(path)


_SNAPSHOTS: dict = {}
_ORIG_IMPORT = _pp.importtestmodule


def _isolated_importtestmodule(path, config):
    _apply(dict(BASE_MODS), BASE_PATH)
    mod = _ORIG_IMPORT(path, config)
    _SNAPSHOTS[str(path)] = (
        {k: v for k, v in sys.modules.items() if _polluted(k)},
        list(sys.path))
    return mod


_pp.importtestmodule = _isolated_importtestmodule


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    yield  # regular fixture setup first; env lands right before call phase
    snap = _SNAPSHOTS.get(str(getattr(item, 'path', '')))
    if snap is not None:
        _apply(snap[0], snap[1])


@pytest.fixture(autouse=True)
def _isolated_key_state(tmp_path, monkeypatch):
    """Give every test its own TypeSafe configured-key marker dir."""
    monkeypatch.setenv('JEV_ROUTER_STATE_DIR', str(tmp_path / 'jev-key-state'))


def pytest_sessionfinish(session, exitstatus):
    # Leave the interpreter as we found it.
    _apply(dict(BASE_MODS), BASE_PATH)
