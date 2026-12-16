import asyncio
import hashlib
import json
from usr.plugins.jev_router.helpers import preference_store as store


def test_export(tmp_path, monkeypatch):
    from usr.plugins.jev_router.api.routing_storage import RoutingStorage
    monkeypatch.setattr(store, 'DATA_DIR', tmp_path / 'private')
    db = store.provision()
    db.apply('private-receipt', 0, [
        store.Rule('global', db.owner, 'prefer', 'provider:x', 4102444800),
        store.Rule('conversation', 'private-chat', 'exclude', 'model:y', None),
        store.Rule('conversation', 'private-chat', 'exclude', 'model:old', 20),
    ], now=1)
    old = store.storage_status(versioned=True)
    store.remove_if_confirmed()
    view = store.storage_status(versioned=True)
    handler = RoutingStorage(None, None)
    def call(version, confirmed=True):
        return asyncio.run(handler.process(dict(action='export', version=version, confirmed=confirmed), None))
    assert not call(old['version'])['ok']
    assert not call(view['version'], False)['ok']
    result = call(view['version'])
    assert result['ok'], result
    raw = result['archive']
    assert all(s not in raw for s in (db.owner, 'private-chat', 'private-receipt', 'model:old'))
    data = json.loads(raw)
    digest = data.pop('sha256')
    assert digest == hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    assert data['version'] == 1
    assert [r['target'] for r in data['rules']] == ['provider:x', 'model:y']
    assert store.storage_status(versioned=True) == view and view['retained']
