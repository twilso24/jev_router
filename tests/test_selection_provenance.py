"""D2: initialization-time profile selections retain their automatic origin."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

if '/a0' not in sys.path:
    sys.path.insert(0, '/a0')

from usr.plugins.jev_router.helpers import dynamic_switch as ds
from usr.plugins.jev_router.helpers.profile_catalog import snapshot

ROOT = Path(__file__).resolve().parents[1]
END_HOOK = ROOT / 'extensions/python/_functions/initialize/initialize_agent/end/_10_jev_preselect.py'
INIT_HOOK = ROOT / 'extensions/python/agent_init/_05_jev_selection.py'


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Context:
    def __init__(self):
        self.data = {}

    def get_data(self, key, recursive=True):
        return self.data.get(key)

    def set_data(self, key, value, recursive=True):
        self.data[key] = value


def _catalog():
    return snapshot(
        [SimpleNamespace(name=n, enabled=True, description=n)
         for n in ('default', 'developer')],
        scope=None, default='default', capabilities={'developer': ['coding']})


def _data(profile='developer'):
    return {
        'args': (), 'kwargs': {'override_settings': {'agent_profile': profile}},
        'result': SimpleNamespace(profile=profile, additional={}),
        'exception': None,
    }


def _stage(data):
    ds.stage_pending_selection(
        data, 'preselected', 'developer',
        ('context_text_fallback', 'abc123', 'best_effort_context_text'),
        _catalog())


def test_initialize_provenance_reaches_main_context():
    data = _data()
    _stage(data)
    end = _load(END_HOOK, 'jev_selection_end_test')
    end.JevPreselectProvenance(agent=None).execute(data=data)

    context = Context()
    agent = SimpleNamespace(number=0, config=data['result'], context=context)
    init = _load(INIT_HOOK, 'jev_selection_init_test')
    init.JevSelectionOrigin(agent=agent).execute()

    selection = context.get_data(ds.SELECTION_KEY)
    assert selection == {
        'origin': 'preselected', 'profile': 'developer', 'delivery': 'abc123',
        'delivery_source': 'context_text_fallback',
        'revision': _catalog().revision,
    }
    assert not ds.selection_locked(selection, 'developer')
    assert '_jev_profile_selection' not in agent.config.additional


def test_provenance_dropped_on_profile_mismatch_and_subordinate():
    mismatch = _data(profile='researcher')
    _stage(mismatch)
    end = _load(END_HOOK, 'jev_selection_end_mismatch_test')
    end.JevPreselectProvenance(agent=None).execute(data=mismatch)
    assert '_jev_profile_selection' not in mismatch['result'].additional

    data = _data()
    _stage(data)
    end.JevPreselectProvenance(agent=None).execute(data=data)
    context = Context()
    agent = SimpleNamespace(number=1, config=data['result'], context=context)
    init = _load(INIT_HOOK, 'jev_selection_subordinate_test')
    init.JevSelectionOrigin(agent=agent).execute()
    assert context.get_data(ds.SELECTION_KEY) is None
    assert '_jev_profile_selection' not in agent.config.additional


def test_claim_does_not_replace_restored_selection():
    data = _data()
    _stage(data)
    end = _load(END_HOOK, 'jev_selection_end_restore_test')
    end.JevPreselectProvenance(agent=None).execute(data=data)
    restored = {
        'origin': 'manual', 'profile': 'developer', 'delivery': 'user-1',
        'delivery_source': 'user_profile_set', 'revision': 'catalog-1',
    }
    context = Context()
    context.set_data(ds.SELECTION_KEY, restored)
    agent = SimpleNamespace(number=0, config=data['result'], context=context)
    init = _load(INIT_HOOK, 'jev_selection_restore_test')
    init.JevSelectionOrigin(agent=agent).execute()
    assert context.get_data(ds.SELECTION_KEY) == restored
    assert ds.selection_locked(restored, 'developer')
