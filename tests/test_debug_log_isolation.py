"""F7: centralized debug logging is opt-in, lazy, bounded and isolated."""
import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _env(monkeypatch, tmp_path, enabled=False):
    path = tmp_path / "debug.log"
    monkeypatch.setenv("JEV_ROUTER_DEBUG_LOG", str(path))
    monkeypatch.setenv("JEV_ROUTER_DEBUG", "1" if enabled else "0")
    monkeypatch.delenv("JEV_ROUTER_DEBUG_LEVEL", raising=False)
    return path


def test_debug_path_honors_env(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path)
    mod = _load("f7_preselect_path", "helpers/preselect.py")
    assert str(mod.DEBUG_LOG) == str(path)


def test_disabled_helpers_do_not_write_or_build_payloads(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path)
    calls = []
    for name, rel in (
        ("preselect", "helpers/preselect.py"),
        ("signals", "helpers/signals.py"),
        ("jev", "helpers/jev.py"),
    ):
        mod = _load("f7_disabled_" + name, rel)
        def forbidden():
            calls.append(name)
            raise AssertionError("disabled logging built a payload")
        mod._dbg(forbidden)
        mod._dbg("ordinary debug write")
    assert not calls and not path.exists()


def test_route_import_has_no_debug_write(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path)
    mod = _load(
        "f7_route_import",
        "extensions/python/chat_model_call_before/_10_jev_route.py",
    )
    mod._dbg("still disabled")
    assert not path.exists()


def test_enabled_logger_redacts_and_rotates(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path, enabled=True)
    monkeypatch.setenv("JEV_ROUTER_DEBUG_MAX_BYTES", "512")
    log = _load("f7_logger_rotate", "helpers/router_logging.py")
    secret = "sk-test-0123456789abcdef0123456789abcdef"
    log.debug(
        "test",
        lambda: "Authorization: Bearer " + secret + " api_key=" + secret,
    )
    first = path.read_text()
    assert secret not in first and first.count('[redacted]') == 2
    for index in range(12):
        log.debug("test", lambda index=index: "marker-%02d %s" % (index, "x" * 100))
    files = sorted(tmp_path.glob("debug.log*"))
    assert len(files) == 2
    assert all(item.stat().st_size <= 512 for item in files)
    content = "".join(item.read_text() for item in files)
    assert secret not in content
    assert "marker-" in content
    assert "marker-11" in content and "marker-00" not in content


def test_level_is_checked_before_payload(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path, enabled=True)
    monkeypatch.setenv("JEV_ROUTER_DEBUG_LEVEL", "error")
    log = _load("f7_logger_level", "helpers/router_logging.py")
    called = []
    log.debug("test", lambda: called.append("debug") or "debug", level="debug")
    log.debug("test", lambda: called.append("error") or "error", level="error")
    assert called == ["error"]
    assert "error" in path.read_text()


def test_unwritable_destination_and_bad_payload_never_raise(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path, enabled=True)
    path.mkdir()
    log = _load("f7_logger_unwritable", "helpers/router_logging.py")
    log.debug("test", "destination is a directory")
    log.debug("test", lambda: (_ for _ in ()).throw(RuntimeError("bad payload")))
    assert path.is_dir()


def test_single_record_and_quoted_fields(monkeypatch, tmp_path):
    path = _env(monkeypatch, tmp_path, enabled=True)
    log = _load('f7_fields', 'helpers/router_logging.py')
    log.debug('test', 'password="private value"\nnext line')
    assert len(path.read_text().splitlines()) == 1
    assert 'private' not in path.read_text()
