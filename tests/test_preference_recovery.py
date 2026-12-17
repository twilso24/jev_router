import asyncio, sys

# /a0 stays AFTER the temporary namespace root (set by conftest) so
# usr.plugins.jev_router resolves to this checkout, not the installed copy.
if "/a0" not in sys.path:
    sys.path.append("/a0")

import pytest

from usr.plugins.jev_router.helpers import preference_store as store


def test_storage_status_active_and_retained(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    rule = store.Rule('conversation', 'chat', 'exclude', 'provider:x', 200)
    db.apply('one', 0, [rule], now=1)

    active = store.storage_status()
    assert active == {
        'state': 'active', 'records': 1, 'retained': False,
        'delete_on_uninstall': False,
        'size_bytes': active['size_bytes'],
    }
    assert active['size_bytes'] > 0
    assert 'owner' not in active and 'provider:x' not in str(active)

    assert store.remove_if_confirmed() is False
    retained = store.storage_status()
    assert retained['state'] == 'retained'
    assert retained['records'] == 1
    assert retained['retained'] is True
    with pytest.raises(PermissionError):
        db.snapshot({'conversation': 'chat'}, now=2)


def test_storage_status_absent_without_creating_database(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    assert store.storage_status() == {
        'state': 'absent', 'records': 0, 'retained': False,
        'delete_on_uninstall': False, 'size_bytes': 0,
    }
    assert not (tmp_path / 'private').exists()


def test_controls(tmp_path, monkeypatch):
    from usr.plugins.jev_router.api.routing_storage import RoutingStorage
    from helpers import plugins
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    cfg = {}
    monkeypatch.setattr(plugins, 'get_plugin_config', lambda *a, **kw: cfg)
    assert RoutingStorage.requires_auth() and RoutingStorage.requires_csrf()
    assert RoutingStorage.get_methods() == ['POST']
    handler = RoutingStorage(None, None)
    def call(action='status', **kw):
        return asyncio.run(handler.process(dict(action=action, **kw), None))
    assert call()['state'] == 'absent'
    db = store.provision()
    store.remove_if_confirmed()
    v = call()['version']
    assert not call('restore', version=v)['ok']
    assert not call('delete', version=v, confirmed=1)['ok']
    assert call()['retained']
    assert not call('restore', version=v, confirmed=True)['retained']
    assert not call('delete', version=v, confirmed=True)['ok']
    assert call('schedule', version=call()['version'], confirmed=True)['delete_on_uninstall']
    assert not call('keep', version=call()['version'])['delete_on_uninstall']
    cfg['single_owner_preferences'] = True
    assert not call('delete', version=call()['version'], confirmed=True)['ok']
    cfg.clear()
    store.remove_if_confirmed()
    assert call('delete', version=call()['version'], confirmed=True)['state'] == 'absent'
    assert not db.path.exists()


def test_recovery_ui():
    from pathlib import Path
    ui = (Path(__file__).resolve().parents[1] / 'webui/config.html').read_text()
    for label in ['Restore preferences','Keep inactive','Permanently delete','Remember routing preferences','Keep on uninstall']:
        assert label in ui


def test_storage_http_protection(tmp_path):
    import subprocess
    subprocess.run([sys.executable, '-B', __file__, str(tmp_path)], cwd='/a0', check=True, timeout=45)


def _http_probe(tmp_path, monkeypatch):
    from flask import Flask
    from helpers import api, login, plugins
    import secrets
    from threading import Lock

    app = Flask(__name__)
    app.secret_key = secrets.token_bytes(32)
    app.add_url_rule("/", "serve_index", lambda: "")
    app.add_url_rule('/login', 'login_handler', lambda: '')
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    monkeypatch.setattr(login, 'get_credentials_hash', lambda: 'fixture')
    monkeypatch.setattr(plugins, 'get_plugin_config', lambda *a, **kw: {})
    api.register_api_route(app, Lock())
    client = app.test_client()
    path = '/api/plugins/jev_router/routing_storage'
    db = store.provision()
    payload = dict(action='delete', version=store.storage_status(versioned=True)['version'], confirmed=True)
    assert client.post(path, json=payload).status_code == 302
    with client.session_transaction() as session:
        session.update(authentication='fixture', csrf_token='test-session')
    assert client.post(path, json=payload).status_code == 403
    assert client.post(path, json=payload, headers={'X-CSRF-Token':'wrong'}).status_code == 403
    headers = {'X-CSRF-Token':'test-session'}
    assert client.post(path, json={'action':'status'}, headers=headers).get_json()['state'] == 'active'
    assert client.get(path, json=payload, headers=headers).status_code == 405
    assert db.path.exists()
    assert client.post(path, json=payload, headers=headers).get_json()['state'] == 'absent'
    assert not db.path.exists()


if __name__ == '__main__':
    from pathlib import Path
    with pytest.MonkeyPatch.context() as patch:
        _http_probe(Path(sys.argv[1]), patch)
