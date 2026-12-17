"""Plugin-owned helper hot-reload regressions.

Framework plugin watchdog only admits hooks.py, toggles and extensions/
assets, so edits to a plugin's helpers/*.py never purge usr.plugins in a
running instance. The plugin therefore registers its own watchdog on its
helpers directory.
"""
import threading
from pathlib import Path
from types import SimpleNamespace

from helpers import cache, modules, watchdog
from helpers.watchdog import _WatchRegistry


def _hot():
    from usr.plugins.jev_router.helpers import hot_reload
    return hot_reload


def test_register_watches_plugin_helpers_with_python_pattern(monkeypatch):
    hot = _hot()
    calls = {}
    monkeypatch.setattr(watchdog, "add_watchdog", lambda **kw: calls.update(kw))
    hot.register_watchdog()
    assert calls["id"] == "jev_router_helpers"
    assert len(calls["roots"]) == 1
    assert Path(calls["roots"][0]).name == "helpers"
    assert calls["patterns"] == ["*.py"]
    assert "close_write" in calls["events"] or "modify" in calls["events"]


def test_handler_purges_plugin_modules_only_for_python_helpers(monkeypatch):
    hot = _hot()
    purged, cleared = [], []
    monkeypatch.setattr(modules, "purge_namespace", lambda ns: purged.append(ns) or [])
    monkeypatch.setattr(cache, "clear", lambda area: cleared.append(area))
    handler = hot._make_handler()

    handler([["/a0/usr/plugins/jev_router/helpers/__pycache__/signals.cpython-312.pyc", "close_write"],
             ["/a0/usr/plugins/jev_router/helpers/README.md", "close_write"]])
    assert purged == []

    handler([["/a0/usr/plugins/jev_router/helpers/signals.py", "close_write"]])
    assert "usr.plugins" in purged
    assert any("extensions" in area for area in cleared)


def test_registry_dispatch_of_helper_write_triggers_reload(tmp_path, monkeypatch):
    hot = _hot()
    helpers_dir = tmp_path / "helpers"
    nested = helpers_dir / "nested"
    nested.mkdir(parents=True)
    target = nested / "signals.py"
    target.write_text("")

    purged = []
    fired = threading.Event()

    def purge(ns):
        purged.append(ns)
        fired.set()
        return []

    registry = _WatchRegistry()

    def subscribe(id, patterns, handler, events="all", **kwargs):
        assert id == "jev_router_helpers"
        registry.add(id, [str(helpers_dir)], patterns, None, events, 0, handler)

    monkeypatch.setattr(watchdog, "add_watchdog", subscribe)
    monkeypatch.setattr(modules, "purge_namespace", purge)
    monkeypatch.setattr(cache, "clear", lambda area: None)
    try:
        hot.register_watchdog()
        registry.dispatch(
            str(helpers_dir),
            SimpleNamespace(event_type="closed", src_path=str(target), is_synthetic=False),
        )
        assert fired.wait(3)
        assert "usr.plugins" in purged
    finally:
        registry.clear()


def test_startup_extensions_register_the_watchdog(monkeypatch):
    import importlib.util

    hot = _hot()
    called = []
    monkeypatch.setattr(hot, 'register_watchdog', lambda: called.append(True))
    root = Path(__file__).resolve().parents[1]
    files = [
        root / 'extensions/python/_functions/__main__/init_a0/end/_60_jev_helper_hot_reload.py',
        root / 'extensions/python/_functions/run_ui/init_a0/end/_60_jev_helper_hot_reload.py',
    ]
    for path in files:
        spec = importlib.util.spec_from_file_location(f'test_ext_{path.stem}', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls = [v for v in vars(module).values() if isinstance(v, type) and v.__name__ == 'RegisterJevHelperHotReload'][0]
        cls.__new__(cls).execute()
    assert called == [True, True]


def test_helper_write_purges_loaded_plugin_module(monkeypatch):
    import types
    import sys as _sys
    hot = _hot()
    fake = types.ModuleType('usr.plugins.jev_router.helpers.signals')
    _sys.modules['usr.plugins.jev_router.helpers.signals'] = fake
    monkeypatch.setattr(cache, 'clear', lambda area: None)
    try:
        hot._make_handler()([['/a0/usr/plugins/jev_router/helpers/signals.py', 'close_write']])
        assert 'usr.plugins.jev_router.helpers.signals' not in _sys.modules
    finally:
        _sys.modules.pop('usr.plugins.jev_router.helpers.signals', None)


def test_ensure_watchdog_registers_once_and_swallows_errors(monkeypatch):
    hot = _hot()
    calls = []
    monkeypatch.setattr(hot, '_REGISTERED', False)
    monkeypatch.setattr(hot, 'register_watchdog', lambda: calls.append(1))
    hot.ensure_watchdog(); hot.ensure_watchdog()
    assert calls == [1]
    monkeypatch.setattr(hot, '_REGISTERED', False)
    monkeypatch.setattr(hot, 'register_watchdog', lambda: (_ for _ in ()).throw(RuntimeError('x')))
    hot.ensure_watchdog()  # must not raise
    assert hot._REGISTERED is False
