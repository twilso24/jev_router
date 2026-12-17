import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSION = 'shadow-integration-session'

JOURNEY = r'''
import atexit
import hashlib
import json
import sqlite3
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

ns = Path(sys.argv[3])
plugin_root = ns / 'usr' / 'plugins' / 'jev_router'
sys.path.insert(0, '/a0')
sys.path.insert(0, str(ns))
from flask import Flask
from helpers import files, login, plugins
from helpers.api import register_api_route

tmp = Path(sys.argv[1])
stage = sys.argv[2]
session_id = 'shadow-integration-session'
original_get_abs_path = files.get_abs_path
installed_root = Path('/a0/usr/plugins/jev_router')
data_root = Path('/a0/usr/jev_router')

def isolated_abs_path(*parts):
    p = Path(original_get_abs_path(*parts))
    if p == Path('/a0/tmp'):
        return str(tmp)
    if p == data_root or data_root in p.parents:
        return str(tmp / 'usr' / 'jev_router' / p.relative_to(data_root))
    try:
        return str(plugin_root / p.relative_to(installed_root))
    except ValueError:
        return str(p)

files.get_abs_path = isolated_abs_path
from usr.plugins.jev_router import hooks
from usr.plugins.jev_router.helpers import shadow_worker
atexit.register(shadow_worker.shutdown)

# Test-only authentication values. Never read or persist real credentials.
auth_hash = hashlib.sha256(b'jev-offline-test-only').hexdigest()
login.get_credentials_hash = lambda: auth_hash
from agent import AgentContext
agent = NS(context=NS(id=session_id, get_data=lambda _key: None), config=NS(profile=None))
AgentContext.get = staticmethod(lambda key: NS(agent0=agent) if key == session_id else None)

app = Flask('jev-shadow-integration')
app.secret_key = 'offline-test-session-key'
app.add_url_rule('/login', 'login_handler', lambda: 'login')
app.add_url_rule('/', 'serve_index', lambda: 'index')
register_api_route(app, threading.Lock())
client = app.test_client()
path = '/api/plugins/jev_router/routing_shadow'

def report(historical=True, context=session_id):
    with client.session_transaction() as state:
        state['authentication'] = auth_hash
        state['csrf_token'] = 'offline-csrf-token'
    response = client.post(path, json={'context': context, 'limit': 200,
                                      'historical': historical},
                           headers={'X-CSRF-Token': 'offline-csrf-token'})
    assert response.status_code == 200, response.data
    return response.get_json()

def comparisons():
    db = tmp / 'jev_router_shadow.db'
    if not db.exists():
        return 0
    with sqlite3.connect(db) as connection:
        return connection.execute('SELECT count(*) FROM comparisons').fetchone()[0]

def save(settings):
    # Real framework hook dispatch and installation config persistence.
    plugins.save_plugin_config('jev_router', '', '', settings)

if stage == 'legacy':
    hooks.restore_shadow()
    assert shadow_worker._worker is None
    assert comparisons() == 0

elif stage == 'opt-in':
    settings = plugins.get_plugin_config('jev_router') or {}
    settings.update(enabled=True, obs_shadow_enabled=True, shadow_collection=True,
                    shadow_fraction=1, shadow_capacity=64,
                    shadow_orders={'light': ['id:beta']})
    save(settings)
    assert shadow_worker._worker is not None
    saved = plugins.get_plugin_config('jev_router') or {}
    assert saved['shadow_collection'] is True
    assert saved['shadow_fraction'] == 1
    assert saved['shadow_capacity'] == 64
    assert saved['shadow_orders'] == {'light': ['id:beta']}
    # Use the production submission boundary; no provider or inference is called.
    result = NS(band='light', entry=NS(preset_id='alpha'),
                shadow_ids=('id:alpha', 'id:beta'))
    shadow_worker.submit(saved, session_id, result, {'policy': 'integration-v1'})
    shadow_worker._worker.queue.join()
    assert comparisons() == 1
    # Real dispatcher enforces authentication before CSRF, then scopes the chat.
    assert client.post(path, json={}).status_code == 302
    with client.session_transaction() as state:
        state['authentication'] = auth_hash
        state['csrf_token'] = 'offline-csrf-token'
    assert client.post(path, json={}).status_code == 403
    assert client.post(path, json={}, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
    assert report(context='another-chat') == {'ok': False, 'error': 'scope_unavailable'}
    current = report(historical=False)
    assert current['disabled'] is False
    assert current['summary'] == {'valid_pairs': 1, 'disagreements': 1,
                                  'disagreement_rate': 1.0, 'skipped': 0}
    assert current['latest'] == {'actual': 'id:alpha', 'predicted': 'id:beta', 'band': 'light'}
    print(json.dumps({'stage': stage, 'comparisons': comparisons(), 'report': current['summary']}))

elif stage == 'restart':
    # Fresh interpreter: only persisted settings and SQLite history survive.
    assert comparisons() == 1
    hooks.restore_shadow()
    assert shadow_worker._worker is not None
    before = comparisons()
    current = report(historical=False)
    assert current['summary']['valid_pairs'] == 1
    assert comparisons() == before == 1
    print(json.dumps({'stage': stage, 'restored': True, 'comparisons': before}))

elif stage == 'disable':
    hooks.restore_shadow()
    assert shadow_worker._worker is not None
    settings = plugins.get_plugin_config('jev_router') or {}
    settings['shadow_collection'] = False
    save(settings)
    assert shadow_worker._worker is None
    # Late submission cannot resurrect a retired worker or append history.
    result = NS(band='light', entry=NS(preset_id='alpha'),
                shadow_ids=('id:alpha', 'id:beta'))
    shadow_worker.submit(settings, session_id, result, {'policy': 'integration-v1'})
    assert comparisons() == 1
    current = report(historical=False)
    assert current['disabled'] is True
    assert current['summary']['valid_pairs'] == 0
    historical = report(historical=True)
    assert historical['disabled'] is True
    assert historical['summary']['valid_pairs'] == 1
    print(json.dumps({'stage': stage, 'disabled': True, 'history_preserved': True}))

elif stage == 'restart-disabled':
    hooks.restore_shadow()
    assert shadow_worker._worker is None
    assert comparisons() == 1
    historical = report(historical=True)
    assert historical['disabled'] is True
    assert historical['summary']['valid_pairs'] == 1
    print(json.dumps({'stage': stage, 'restored_disabled': True, 'history_preserved': True}))

elif stage == 'cleanup':
    # Never consult the just-saved config during test cleanup.
    shadow_worker.shutdown()
else:
    raise AssertionError(stage)
'''


def test_shadow_installed_lifecycle(tmp_path):
    script = tmp_path / 'journey.py'
    script.write_text(textwrap.dedent(JOURNEY), encoding='utf-8')
    # The journey runs against a private copy of the checkout reached through a
    # temporary namespace root, so config writes, SQLite history and worker
    # state stay inside tmp_path. Neither the checkout nor the installed plugin
    # copy supplies settings for this test.
    ns = tmp_path / 'probe-ns'
    plugin = ns / 'usr' / 'plugins' / 'jev_router'
    plugin.parent.mkdir(parents=True)
    shutil.copytree(ROOT, plugin,
                    ignore=shutil.ignore_patterns('.git', '__pycache__', '.pytest_cache'))
    config = plugin / 'config.json'
    assert 'shadow_collection' not in json.loads(config.read_text())
    checkout_config = ROOT / 'config.json'
    checkout_before = checkout_config.read_bytes()
    installed = Path('/a0/usr/plugins/jev_router/config.json')
    installed_before = installed.read_bytes() if installed.is_file() else None
    data = tmp_path / 'relocated-tmp'
    data.mkdir()

    def run(stage):
        completed = subprocess.run(
            [sys.executable, '-B', str(script), str(data), stage, str(ns)],
            cwd='/a0', capture_output=True, text=True, timeout=30,
            env={**os.environ,
                 'PYTHONPATH': f"{ns}:/a0:" + os.getenv('PYTHONPATH', ''),
                 'JEV_ROUTER_DEBUG_LOG': str(tmp_path / 'journey-debug.log')})
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return completed.stdout.strip()

    try:
        # A legacy installation must not opt itself in during restoration.
        run('legacy')
        run('opt-in')
        assert json.loads(config.read_text())['shadow_collection'] is True
        run('restart')
        run('disable')
        assert json.loads(config.read_text())['shadow_collection'] is False
        run('restart-disabled')
        assert (data / 'jev_router_shadow.db').is_file()
    finally:
        # A separate cleanup process prevents a failed assertion leaking a worker
        # or opt-in state into the rest of the offline suite.
        subprocess.run([sys.executable, '-B', str(script), str(data), 'cleanup', str(ns)],
                       cwd='/a0', capture_output=True, text=True, timeout=30, check=True)
    # Isolation proof: live settings files were never modified.
    assert checkout_config.read_bytes() == checkout_before
    if installed_before is not None:
        assert installed.read_bytes() == installed_before