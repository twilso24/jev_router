# Task 4 (TDD): policy resolver + routing log - RED first.
# helpers/policy.py and helpers/telemetry.py do not exist yet.
# Run: /opt/venv-a0/bin/python tests/test_policy.py
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import policy, telemetry
from helpers.pool import PoolEntry
from helpers.signals import Signals


def _sig(cls='coding', comp=1.5, vis=0.05, dele=0.5):
    return Signals(task_class=cls, task_class_confidence=0.9,
                   complexity=comp, vision_needed=vis, delegate_worthy=dele)


def _entries():
    return [
        PoolEntry('Default', 'chat', 'zai_coding', 'glm-5.3-flash', vision=True),
        PoolEntry('Efficiency', 'chat', 'a0_venice', 'deepseek-v4-1-flash', vision=True),
        PoolEntry('Power', 'chat', 'zai_coding', 'glm-5.3', vision=False),
    ]


def test_band_boundaries():
    assert policy.complexity_band(0.0) == 'light'
    assert policy.complexity_band(0.66) == 'light'
    assert policy.complexity_band(0.67) == 'medium'
    assert policy.complexity_band(1.33) == 'medium'
    assert policy.complexity_band(1.34) == 'heavy'
    assert policy.complexity_band(2.0) == 'heavy'


def test_map_lookup_coding_heavy_power():
    d = policy.resolve(_sig(comp=1.8), _entries())
    assert d.entry.preset_name == 'Power'
    assert d.band == 'heavy'
    assert 'coding' in d.reason and 'heavy' in d.reason


def test_chat_light_routes_efficiency():
    d = policy.resolve(_sig(cls='chat', comp=0.2), _entries())
    assert d.entry.preset_name == 'Efficiency'


def test_vision_hard_filter():
    # vision_needed high; Power (vision=False) is the heavy target -> must NOT be used
    d = policy.resolve(_sig(comp=1.8, vis=0.9), _entries())
    assert d.entry.vision is True
    assert d.compromise is True
    assert 'vision' in d.reason.lower()


def test_wanted_preset_unavailable_falls_back_deterministically():
    # only Efficiency left (Default/Power filtered out upstream)
    d = policy.resolve(_sig(comp=1.8), [_entries()[1]])
    assert d.entry.preset_name == 'Efficiency'
    assert 'unavailable' in d.reason


def test_empty_pool_returns_none_entry_with_reason():
    d = policy.resolve(_sig(), [])
    assert d.entry is None
    assert 'empty' in d.reason.lower()


def test_telemetry_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / 'telemetry.db'
        conn = telemetry.init_db(db)
        d = policy.resolve(_sig(), _entries())
        telemetry.record_decision(conn, d, signals=_sig(), msg_digest='abc123')
        rows = telemetry.last_decisions(conn, 5)
        assert len(rows) == 1
        r = rows[0]
        assert r['target'] == 'Power'
        assert r['msg_digest'] == 'abc123'
        assert r['band'] == 'heavy'
        assert r['reason']
        conn.close()




SIX = ['Default', 'Efficiency', 'Power', 'Local', 'Unhinged', 'Fast']


def _six_entries():
    return [
        PoolEntry('Default', 'chat', 'zai_coding', 'glm-5.3-flash', vision=True),
        PoolEntry('Efficiency', 'chat', 'a0_venice', 'deepseek-v4-1-flash', vision=True),
        PoolEntry('Power', 'chat', 'zai_coding', 'glm-5.3', vision=False),
        PoolEntry('Local', 'chat', 'lm_studio', 'qwen3.8-27b', vision=False),
        PoolEntry('Unhinged', 'chat', 'a0_venice', 'qwen-3-6-plus', vision=False),
        PoolEntry('Fast', 'chat', 'a0_venice', 'mercury-2-5', vision=False),
    ]


def test_default_band_orders_cover_all_six():
    for band, order in policy.DEFAULT_BAND_ORDERS.items():
        assert sorted(order) == sorted(SIX), (band, order)
        assert len(set(order)) == len(order), band
    assert policy.DEFAULT_BAND_ORDERS['light'][0] == 'Fast'
    assert policy.DEFAULT_BAND_ORDERS['medium'][0] == 'Default'
    assert policy.DEFAULT_BAND_ORDERS['heavy'][0] == 'Power'


def test_all_six_are_first_class_winners():
    entries = _six_entries()
    by = {e.preset_name: e for e in entries}
    d = policy.resolve(_sig(cls='chat', comp=0.2), entries)
    assert d.entry is by['Fast']
    d = policy.resolve(_sig(comp=1.0), entries)
    assert d.entry is by['Default']
    d = policy.resolve(_sig(comp=1.8), entries)
    assert d.entry is by['Power']
    # Preferred winner removed -> next in band order wins (first-class chain).
    rest = [e for e in entries if e.preset_name != 'Power']
    d = policy.resolve(_sig(comp=1.8), rest)
    assert d.entry.preset_name == 'Unhinged', d.reason


def test_band_orders_from_yaml_override_defaults():
    import yaml
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'rp.yaml'
        f.write_text(yaml.safe_dump({'band_orders': {
            'light': ['Unhinged', 'Fast'],
            'heavy': ['Local', 'Power'],
        }}))
        orders = policy.load_band_orders(f)
        assert orders['light'][0] == 'Unhinged'
        assert orders['heavy'][0] == 'Local'
        # missing band filled from defaults
        assert orders['medium'][0] == 'Default'
        d = policy.resolve(_sig(cls='chat', comp=0.2), _six_entries(),
                           band_orders=orders)
        assert d.entry.preset_name == 'Unhinged'
        d = policy.resolve(_sig(comp=1.8), _six_entries(), band_orders=orders)
        assert d.entry.preset_name == 'Local'


def test_band_orders_invalid_yaml_falls_back():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'rp.yaml'
        f.write_text('band_orders: [ this is: not: valid structure !!!')
        orders = policy.load_band_orders(f)
        assert orders['light'] == policy.DEFAULT_BAND_ORDERS['light']
        f2 = Path(td) / 'rp2.yaml'
        f2.write_text('band_orders:\n  light: 42\n')
        orders = policy.load_band_orders(f2)
        assert orders['light'] == policy.DEFAULT_BAND_ORDERS['light']




def test_boost_preferred_reorders_within_band():
    entries = _six_entries()
    orders = {b: list(o) for b, o in policy.DEFAULT_BAND_ORDERS.items()}
    boosted = policy.boost_preferred(orders, entries, ['lm_studio'])
    assert boosted['light'] == ['Local', 'Fast', 'Efficiency', 'Default',
                                'Unhinged', 'Power']
    assert boosted['medium'] == ['Local', 'Default', 'Power', 'Unhinged',
                                 'Efficiency', 'Fast']
    assert boosted['heavy'] == ['Local', 'Power', 'Unhinged', 'Default',
                                'Efficiency', 'Fast']


def test_boost_preferred_stable_for_multiple_providers():
    entries = _six_entries()
    orders = {b: list(o) for b, o in policy.DEFAULT_BAND_ORDERS.items()}
    boosted = policy.boost_preferred(orders, entries,
                                     ['lm_studio', 'a0_venice'])
    assert boosted['light'] == ['Fast', 'Efficiency', 'Unhinged', 'Local',
                                'Default', 'Power']


def test_boost_preferred_noop_without_match():
    entries = _six_entries()
    orders = {b: list(o) for b, o in policy.DEFAULT_BAND_ORDERS.items()}
    boosted = policy.boost_preferred(orders, entries, ['nope'])
    assert boosted == orders




# --- Fit-aware routing (T2): resolve honors a validated preset fit ---


def _fsig(cls='coding', comp=1.5, vis=0.05, dele=0.5,
          fit=None, fit_conf=0.0, prof=None):
    return Signals(task_class=cls, task_class_confidence=0.9,
                   complexity=comp, vision_needed=vis, delegate_worthy=dele,
                   preset_fit=fit, preset_fit_confidence=fit_conf,
                   profile_match=prof)


def test_fit_confident_in_band_selects_fit_preset():
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.9), _entries())
    assert d.entry.preset_name == 'Efficiency', d.reason
    assert d.fit_used is True
    assert '[fit]' in d.reason, d.reason
    assert d.wanted == 'Power'  # wanted stays the band head


def test_fit_low_confidence_keeps_legacy_decision():
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.5), _entries())
    assert d.entry.preset_name == 'Power'
    assert d.fit_used is False
    assert '[fit]' not in d.reason


def test_fit_not_in_band_order_ignored():
    orders = {'heavy': ['Power', 'Default']}
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.9), _entries(),
                       band_orders=orders)
    assert d.entry.preset_name == 'Power'
    assert d.fit_used is False


def test_fit_not_in_pool_ignored():
    d = policy.resolve(_fsig(fit='Ghost', fit_conf=0.99), _entries())
    assert d.entry.preset_name == 'Power'
    assert d.fit_used is False


def test_fit_vision_incapable_ignored():
    d = policy.resolve(_fsig(comp=1.8, vis=0.9, fit='Power', fit_conf=0.9),
                       _entries())
    assert d.entry.vision is True  # legacy vision deviation path
    assert d.fit_used is False


def test_fit_disabled_by_flag_uses_legacy():
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.9), _entries(),
                       honor_fit=False)
    assert d.entry.preset_name == 'Power'
    assert d.fit_used is False


def test_fit_custom_confidence_floor():
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.85), _entries(),
                       fit_min_confidence=0.9)
    assert d.entry.preset_name == 'Power'
    d = policy.resolve(_fsig(fit='Efficiency', fit_conf=0.95), _entries(),
                       fit_min_confidence=0.9)
    assert d.entry.preset_name == 'Efficiency'
    assert d.fit_used is True


def test_fit_absent_reason_equals_legacy():
    d = policy.resolve(_fsig(), _entries())
    legacy = policy.resolve(_fsig(), _entries(), honor_fit=False)
    assert d.entry.preset_name == legacy.entry.preset_name
    assert d.reason == legacy.reason


def test_decision_fit_used_defaults_false():
    d = policy.Decision(None, 'light', 'x')
    assert d.fit_used is False


# --- S1 (TDD) RED: Decision.rule + Decision.reason_human on every path ---

def test_band_hit_sets_rule_and_human_reason():
    d = policy.resolve(_sig(comp=1.8), _entries())
    assert d.rule == 'band'
    assert 'Power' in d.reason_human
    assert 'heavy' in d.reason_human.lower()
    assert '[' not in d.reason_human and ']' not in d.reason_human


def test_fit_hit_sets_rule_and_human_reason():
    sig = _sig(comp=1.8)
    sig.preset_fit = 'Efficiency'
    sig.preset_fit_confidence = 0.9
    d = policy.resolve(sig, _entries())
    assert d.rule == 'fit'
    assert 'Efficiency' in d.reason_human
    assert '[' not in d.reason_human


def test_vision_filter_sets_rule_and_human_reason():
    d = policy.resolve(_sig(comp=1.8, vis=0.9), _entries())
    assert d.rule == 'vision-filter'
    assert d.compromise is True
    assert 'vision' in d.reason_human.lower()


def test_preferred_unavailable_sets_fallback_rule():
    # Pool has only 'Power': no light-band name (or alias) matches until
    # 'Power' itself appears deep in the order -> fallback semantics.
    entries = [PoolEntry('Power', 'chat', 'zai_coding', 'glm-5.3', vision=True)]
    d = policy.resolve(_sig(cls='chat', comp=0.2), entries)
    assert d.rule == 'band-fallback'
    assert d.entry.preset_name == 'Power'
    assert 'unavailable' in d.reason_human.lower()


def test_empty_pool_sets_empty_rule():
    d = policy.resolve(_sig(), [])
    assert d.rule == 'empty'
    assert d.entry is None
    assert d.reason_human


# --- RED: dynamic routing guard-rails - preset name normalization,
# aliases, and band-order validation (bug: Default-only collapse) ---

def _messy_entries():
    # Mirrors the live pool: user-renameable preset names that do not
    # literally match the first-class band-order names.
    return [
        PoolEntry('Default', 'chat', 'kilo_code_gateway', 'nemotron-ultra', vision=True),
        PoolEntry('Efficient', 'chat', 'nvidia_nim', 'glm-5.3-flash', vision=True),
        PoolEntry('High Power', 'chat', 'nvidia_nim', 'kimi-k3', vision=False),
    ]


def test_alias_light_band_picks_efficient_not_default():
    # light order starts with Fast/Efficiency; pool only has 'Efficient'
    d = policy.resolve(_sig(cls='chat', comp=0.2), _messy_entries())
    assert d.entry.preset_name == 'Efficient', d.reason
    assert d.band == 'light'


def test_alias_heavy_band_picks_high_power_not_default():
    # heavy order starts with Power; pool only has 'High Power'
    d = policy.resolve(_sig(comp=1.8), _messy_entries())
    assert d.entry.preset_name == 'High Power', d.reason
    assert d.band == 'heavy'


def test_alias_follows_band_order_position():
    # A unique Fast alias still outranks a later exact Default.
    entries = _messy_entries()
    orders = {'light': ['Fast', 'Default']}
    d = policy.resolve(_sig(cls='chat', comp=0.2), entries, band_orders=orders)
    assert d.entry.preset_name == 'Efficient', d.reason


def test_ambiguous_fast_skips_to_exact_efficiency_in_default_order():
    entries = _messy_entries() + [
        PoolEntry('Efficiency', 'chat', 'a0_venice', 'deepseek-v4', vision=True),
    ]
    for pool in (entries, entries[::-1]):
        d = policy.resolve(_sig(cls='chat', comp=0.2), pool)
        assert d.entry is entries[-1]
        assert d.rule == 'band-fallback'


def test_alias_case_and_spacing_normalized():
    entries = [
        PoolEntry('default', 'chat', 'p', 'm', vision=True),
        PoolEntry('HIGH-POWER', 'chat', 'p', 'm', vision=True),
    ]
    d = policy.resolve(_sig(comp=1.8), entries)
    assert d.entry.preset_name == 'HIGH-POWER', d.reason


def test_alias_medium_band_still_prefers_default():
    d = policy.resolve(_sig(comp=1.0), _messy_entries())
    assert d.entry.preset_name == 'Default', d.reason


def test_alias_applies_to_jev_fit_pick():
    sig = _sig(comp=1.8)
    sig.preset_fit = 'Power'  # Jev names the first-class alias
    sig.preset_fit_confidence = 0.9
    d = policy.resolve(sig, _messy_entries())
    assert d.entry.preset_name == 'High Power', d.reason
    assert d.rule == 'fit'


def test_validate_band_orders_reports_missing_names():
    orders = {
        'light': ['Fast', 'Default'],
        'medium': ['Default'],
        'heavy': ['Power', 'Unhinged'],
    }
    missing = policy.validate_band_orders(orders, ['Default', 'Efficient'])
    # 'Fast' resolves via alias to 'Efficient' -> nothing missing in light
    assert 'light' not in missing, missing
    assert 'medium' not in missing, missing
    # 'Power' resolves via alias to 'Efficient'? No - Power aliases to
    # High Power only, so against this pool it is missing; Unhinged too.
    assert missing['heavy'] == ['Power', 'Unhinged'], missing


def test_validate_band_orders_all_present_or_aliasable():
    orders = {
        'light': ['Fast', 'Default'],
        'medium': ['Default'],
        'heavy': ['Power'],
    }
    missing = policy.validate_band_orders(
        orders, ['Default', 'Efficient', 'High Power'])
    assert missing == {}, missing


def test_collision_exact_and_fallback():
    from helpers.router import _candidates_in_band
    entries = [PoolEntry(n, 'chat', 'p', n) for n in ('High Power', 'High-Power', 'High_Power')]
    orders = {'heavy': ['High_Power', 'High-Power', 'High Power']}
    assert policy.resolve(_sig(comp=1.8), entries, band_orders=orders).entry is entries[2]
    assert _candidates_in_band(entries, orders, 'heavy') == entries[::-1]
    sig = _fsig(comp=1.8, fit='High-Power', fit_conf=.99)
    assert policy.resolve(sig, entries, band_orders=orders, honor_fit=True).entry is entries[1]


def test_collision_ambiguous_alias():
    names = ['Efficient', 'Efficiency', 'High Power', 'High-Power', 'Default']
    orders = {'heavy': ['Fast', 'Power', 'HIGHPOWER', 'Default']}
    assert policy.validate_band_orders(orders, names) == {'heavy': orders['heavy'][:-1]}
    entries = [PoolEntry(n, 'chat', 'p', n) for n in names]
    assert policy.resolve(_sig(comp=1.8), entries, band_orders=orders).entry is entries[-1]


def test_band_id_survives_rename_and_name_reuse(tmp_path):
    from helpers.pool import load_pool, pool_fingerprint
    from helpers.router import _candidates_in_band
    path = tmp_path / 'presets.yaml'
    orders = {'heavy': ['id:alpha', 'Default']}
    def catalog(name, other):
        path.write_text(f'- name: Default\n  chat: {{provider: p, name: d}}\n'
                        f'- name: Original\n  routing: {{preset_id: {other}}}\n  chat: {{provider: p, name: b}}\n'
                        f'- name: {name}\n  routing: {{preset_id: alpha}}\n  chat: {{provider: p, name: a}}\n')
        return load_pool(path).entries
    entries = catalog('Renamed', 'beta')
    assert policy.resolve(_sig(comp=1.8), entries, band_orders=orders).entry is entries[2]
    assert _candidates_in_band(entries, orders, 'heavy')[:2] == [entries[2], entries[0]]
    assert policy.validate_band_orders(orders, entries) == {}
    duplicate = catalog('Renamed', 'alpha')
    assert pool_fingerprint(entries) != pool_fingerprint(duplicate)
    assert policy.validate_band_orders(orders, duplicate[:2]) == {'heavy': ['id:alpha']}
    assert pool_fingerprint(entries) != pool_fingerprint(catalog('Renamed', 'gamma'))
    assert policy.validate_band_orders(orders, duplicate) == {'heavy': ['id:alpha']}
    assert policy.resolve(_sig(comp=1.8), duplicate, band_orders=orders).entry is duplicate[0]
    assert policy.validate_band_orders(orders, ['id:alpha', 'Default']) == {}


def test_pool_preset_names_prefers_stable_id(tmp_path):
    from helpers import webui_data
    p = tmp_path / 'presets.yaml'
    p.write_text(chr(10).join(['- name: Renamed','  routing: {preset_id: alpha}','  chat: {provider: p, name: m}','- name: Plain','  chat: {provider: p, name: n}','']))
    assert webui_data.pool_preset_names(p) == ['id:alpha', 'Plain']


def test_validate_band_orders_accepts_pool_id_names():
    orders = {'heavy': ['id:alpha', 'Plain']}
    assert policy.validate_band_orders(orders, ['id:alpha', 'Plain']) == {}
