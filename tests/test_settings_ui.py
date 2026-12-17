"""Settings UI wiring: plugin.yaml sections + config.html bindings."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

if '/a0' not in sys.path:
    sys.path.insert(0, '/a0')

from usr.plugins.jev_router.api.routing_session import RoutingSession
from helpers import plugins

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _read(p):
    return Path(p).read_text(encoding='utf-8')


def test_plugin_yaml_declares_settings_section():
    text = _read(PLUGIN_ROOT / 'plugin.yaml')
    assert 'settings_sections' in text
    assert 'external' in text

def test_plugin_yaml_enables_scope_config():
    text = _read(PLUGIN_ROOT / 'plugin.yaml')
    assert 'per_project_config: true' in text
    assert 'per_agent_config: true' in text

def test_config_html_exists():
    assert (PLUGIN_ROOT / 'webui' / 'config.html').exists()


def test_config_html_shows_key_onboarding_notice():
    """Fresh install with no key: the UI tells the user how to activate routing."""
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'Data &amp; Status' in html
    assert '$store.jevKeyStatus' in html
    assert 'jev_api_key' in html
    assert 'TYPESAFE_API_KEY' in html
    assert 'disable the plugin' in html
    js = _read(PLUGIN_ROOT / 'webui' / 'key-status-store.js')
    assert 'plugins/jev_router/routing_key_status' in js
    assert 'Routing is inactive' in js or 'TYPESAFE_API_KEY' in js

def test_config_html_binds_required_fields():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    for key in ['jev_api_key', 'jev_model', 'jev_timeout', 'jev_timeout_s',
                'enabled', 'delegation_threshold', 'delegation_mode',
                'chat_preselect', 'breaker_threshold', 'breaker_cooldown_hours',
                'dynamic_switch_enabled', 'dynamic_switch_threshold',
                'dynamic_switch_consecutive', 'dynamic_switch_cooldown_seconds']:
        assert f'config.{key}' in html, key

def test_config_json_has_setting_keys():
    cfg = json.loads(_read(PLUGIN_ROOT / 'config.json'))
    for key in ['jev_api_key', 'jev_model', 'jev_timeout', 'jev_timeout_s',
                'dynamic_switch_enabled', 'dynamic_switch_threshold',
                'dynamic_switch_consecutive', 'dynamic_switch_cooldown_seconds']:
        assert key in cfg, key




def test_config_html_fit_settings():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'config.fit_enabled' in html, 'fit toggle must be in settings UI'
    assert 'config.fit_min_confidence' in html, 'fit confidence floor must be in settings UI'


def test_config_json_has_fit_defaults():
    data = json.loads(_read(PLUGIN_ROOT / 'config.json'))
    assert isinstance(data.get('fit_enabled'), bool)
    assert 0 < float(data.get('fit_min_confidence')) <= 1

def test_config_json_has_no_dial_key():
    """Dial removal: legacy performance_dial key must not ship in config.json."""
    data = json.loads(_read(PLUGIN_ROOT / 'config.json'))
    assert 'performance_dial' not in data


def test_config_html_has_no_dial_binding():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'config.performance_dial' not in html
    assert 'jev-dial' not in html


def test_config_html_wraps_advanced_knobs():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'jev-advanced' in html, 'expert knobs must live in an advanced details block'
    # primary controls stay outside the advanced block
    adv_start = html.index('jev-advanced')
    assert html.index('config.jev_api_key') < adv_start
    assert html.index('config.enabled') < adv_start

def test_config_json_has_auto_exec_schema():
    # Schema check only: values in the live config.json are user settings and may change.
    data = json.loads(_read(PLUGIN_ROOT / 'config.json'))
    assert isinstance(data.get('delegation_auto_execute'), bool)
    assert 0 < float(data.get('delegation_auto_execute_floor')) <= 1

def test_config_html_binds_auto_exec():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'config.delegation_auto_execute' in html
    assert 'config.delegation_auto_execute_floor' in html


def test_config_html_binds_observability_settings():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    for key in ['obs_fallback_enabled', 'obs_session_enabled', 'obs_shadow_enabled']:
        assert f'config.{key}' in html, key


def _model_field_block():
    """The whole jev-model field: label, description and bound control."""
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    return html.split('for="jev-model"', 1)[1][:600]


def test_model_field_explains_blank_is_effective_only():
    """T1/R3.5: blank must read as the effective fallback, not saved intent."""
    block = _model_field_block()
    lowered = block.lower()
    assert 'blank' in lowered, 'field must state that blank is the fallback'
    assert 'jev-latest' in block, 'field must name the fallback ID'
    assert 'not saved' in lowered or 'not written' in lowered, (
        'field must say the fallback is not persisted as intent')


def test_model_field_keeps_configured_value_separate_from_effective():
    block = _model_field_block()
    assert 'x-model="config.jev_model"' in block, (
        'the bound value is configured intent, never the resolved fallback')


def test_config_json_has_observability_defaults():
    data = json.loads(_read(PLUGIN_ROOT / 'config.json'))
    for key in ['obs_fallback_enabled', 'obs_session_enabled', 'obs_shadow_enabled']:
        assert key in data, key
        assert isinstance(data.get(key), bool)
        assert data.get(key) is True


def test_config_html_fallback_label_distinguishes_attribution_collection():
    """T7: labels must distinguish collection (fallback attribution) from views."""
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    block = html.split('for="jev-obs-fallback"', 1)[1][:700]
    lowered = block.lower()
    assert 'attribution' in lowered or 'fallback_from_preset' in block, block
    assert 'historical' in lowered or 'real-call' in lowered or 'breaker' in lowered, block


def test_config_html_session_label_is_derived_view_only():
    """T7: obs_session must describe a derived view, not data collection."""
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    block = html.split('for="jev-obs-session"', 1)[1][:700]
    lowered = block.lower()
    assert 'derived' in lowered, block
    assert 'view' in lowered, block
    assert 'stops collection' not in lowered and 'no longer collect' not in lowered, block


def test_shadow_controls_require_separate_consent():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    for key in ('shadow_collection', 'shadow_fraction', 'shadow_capacity', 'shadow_orders'):
        assert 'config.' + key in html
    assert 'Currently no routing path' not in html
    panel = _read(PLUGIN_ROOT / 'webui' / 'jev-router-panel.html')
    for word in ('routing_shadow', 'disagreement_rate', 'No data', 'historical'):
        assert word in panel


def test_routing_session_preserves_auth_and_csrf():
    assert RoutingSession.requires_auth() is True
    assert RoutingSession.requires_csrf() is True
    assert 'POST' in RoutingSession.get_methods()


def test_routing_session_disabled_reports_disabled_not_empty(monkeypatch):
    monkeypatch.setattr(plugins, 'get_plugin_config', lambda *a, **k: {'obs_session_enabled': False})
    handler = RoutingSession(SimpleNamespace(), SimpleNamespace())
    request = SimpleNamespace(agent=SimpleNamespace())
    out = asyncio.run(handler.process({}, request))
    assert out['ok'] is True
    assert out['sessions'] == []
    assert out.get('disabled') is True
    # unavailable key is not present when disabled (disabled takes precedence)


def test_routing_session_unavailable_reports_unavailable_flag(monkeypatch):
    from usr.plugins.jev_router.helpers import webui_data
    monkeypatch.setattr(plugins, 'get_plugin_config', lambda *a, **k: {'obs_session_enabled': True})
    monkeypatch.setattr(webui_data, 'session_aggregates',
                        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError('db gone')))
    handler = RoutingSession(SimpleNamespace(), SimpleNamespace())
    request = SimpleNamespace(agent=SimpleNamespace())
    out = asyncio.run(handler.process({}, request))
    assert out['ok'] is False
    assert 'error' in out
    assert out['sessions'] == []




def test_config_html_switching_is_independent_with_effective_text():
    html = _read(PLUGIN_ROOT / 'webui' / 'config.html')
    assert 'Requires delegation mode auto' not in html
    assert 'Independent of delegation mode' in html
    # effective value shown next to the toggle (Alpine x-text on the live config)
    assert 'id="jev-dyn-effective"' in html
    assert "config.dynamic_switch_enabled" in html
    assert 'switching on' in html.lower() or 'switching off' in html.lower()


def test_switch_label_matches_runtime():
    import html
    import re
    import subprocess
    from usr.plugins.jev_router.helpers.dynamic_switch import should_dynamic_switch

    template = _read(PLUGIN_ROOT / 'webui/config.html')
    expr = html.unescape(re.search(r'id="jev-dyn-effective"[^>]*x-text="([^"]+)"', template)[1])
    base = dict(enabled=True, dynamic_switch_enabled=True)
    rows = [base, {}, base | dict(delegation_mode='AUTO')]
    for version in [None, 1]:
        for mode in ['advise', 'auto']:
            cfg = dict(base, delegation_mode=mode, switch_policy_version=version)
            rows.extend([cfg, dict(cfg, enabled=False), dict(cfg, dynamic_switch_enabled=False),
                         dict(cfg, dynamic_switch_threshold='bad')])
    js = 'const rows = ' + json.dumps(rows) + ';console.log(JSON.stringify(rows.map(config => (' + expr + '))))'
    labels = json.loads(subprocess.check_output(['node', '-e', js], text=True))
    assert labels == ['Switching on' if should_dynamic_switch(c) else 'Switching off' for c in rows]
