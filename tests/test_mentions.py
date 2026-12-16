# P2 (TDD): chat-mention dials - RED first. helpers/mentions.py missing yet.
import sys
from pathlib import Path
from datetime import datetime, UTC
import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from helpers import mentions

ALIASES = {'zai': 'zai_coding', 'venice': 'a0_venice'}
PROVIDERS = ['zai_coding', 'a0_venice', 'openrouter', 'lm_studio']


def test_exclude_stop_using():
    m = mentions.parse('stop using zai for this task', PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['zai_coding'], m
    assert m.ttl_hours == 0


def test_exclude_do_not_and_alias():
    m = mentions.parse('do not use venice here', PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['a0_venice'], m


def test_exclude_no_more_with_today_ttl():
    m = mentions.parse('no more openrouter today', PROVIDERS, now=datetime(2026, 3, 6, 23, 45, tzinfo=UTC))
    assert m.exclude == ['openrouter'], m
    assert m.ttl_hours == .25


def test_tonight_ttl():
    m = mentions.parse('stop using zai tonight', PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['zai_coding']
    assert m.ttl_hours == 0 and m.clarify


def test_explicit_hours_ttl():
    m = mentions.parse('drop zai for 2 hours please', PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['zai_coding']
    assert m.ttl_hours == 2


def test_prefer_use():
    m = mentions.parse('use zai for this one', PROVIDERS, aliases=ALIASES)
    assert m.prefer == ['zai_coding'], m
    assert m.exclude == []


def test_prefer_switch_to():
    m = mentions.parse('switch to venice for this', PROVIDERS, aliases=ALIASES)
    assert m.prefer == ['a0_venice'], m


def test_free_dial():
    m = mentions.parse('use free models for this one', PROVIDERS, aliases=ALIASES)
    assert m.free is True
    assert m.exclude == []


def test_no_mentions():
    m = mentions.parse('hello world, how are you?', PROVIDERS, aliases=ALIASES)
    assert m.exclude == [] and m.prefer == [] and m.free is False
    assert m.ttl_hours == 0


def test_unknown_provider_ignored():
    m = mentions.parse('stop using nonexistent_provider now', PROVIDERS, aliases=ALIASES)
    assert m.exclude == []


def test_session_remember_and_expiry():
    mentions.remember('s1', ['zai_coding'], ttl_hours=1, now=1000.0)
    assert mentions.session_excludes('s1', now=1500.0) == ['zai_coding']
    assert mentions.session_excludes('s1', now=5000.0) == []  # pruned


def test_session_multiple_providers_merged():
    mentions.remember('s2', ['zai_coding'], ttl_hours=1, now=100.0)
    mentions.remember('s2', ['openrouter'], ttl_hours=2, now=150.0)
    assert mentions.session_excludes('s2', now=200.0) == ['openrouter', 'zai_coding']




def test_exclude_with_the_article():
    m = mentions.parse('stop using the zai now', PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['zai_coding'], m


def test_prefer_with_the_article():
    m = mentions.parse('use the venice provider here', PROVIDERS, aliases=ALIASES)
    assert m.prefer == ['a0_venice'], m


# --- quoted / non-authored content must not fire dials (regression) ---

def test_quoted_policy_comment_lines_no_dial():
    text = (
        '# Chat mentions (per message, highest precedence below the WebUI):\n'
        '#   stop using zai | do not use venice | no more openrouter | drop lm_studio\n'
        '#   use zai | switch to venice | use free models')
    m = mentions.parse(text, PROVIDERS, aliases=ALIASES)
    assert m.exclude == [] and m.prefer == [] and m.free is False, m


def test_yaml_dump_lines_no_dial():
    text = (
        'exclude:\n'
        '- lm_studio\n'
        '- a0_venice')
    m = mentions.parse(text, PROVIDERS, aliases=ALIASES)
    assert m.exclude == [] and m.prefer == [], m


def test_fenced_block_no_dial():
    text = (
        'What does the routing policy say?\n'
        '~~~yaml\n'
        'exclude:\n'
        '- lm_studio\n'
        '~~~\n'
        'Thanks')
    m = mentions.parse(text, PROVIDERS, aliases=ALIASES)
    assert m.exclude == [] and m.prefer == [] and m.free is False, m


def test_inline_backticks_no_dial():
    m = mentions.parse('check the `stop using zai` line in the file', PROVIDERS, aliases=ALIASES)
    assert m.exclude == [], m


def test_blockquote_tool_marker_no_dial():
    text = (
        '> tool result:\n'
        '> stop using zai | no more openrouter')
    m = mentions.parse(text, PROVIDERS, aliases=ALIASES)
    assert m.exclude == [], m


def test_real_dial_survives_after_quoted_lines():
    text = (
        'Policy says `use free models` in comments, but I insist:\n'
        'stop using zai for 2 hours')
    m = mentions.parse(text, PROVIDERS, aliases=ALIASES)
    assert m.exclude == ['zai_coding'], m
    assert m.ttl_hours == 2


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    failed = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except Exception as exc:
            failed += 1
            print(f'FAIL {t.__name__}: {type(exc).__name__}: {exc}')
    print(f'--- {len(tests) - failed}/{len(tests)} passed')
    sys.exit(1 if failed else 0)


def test_civil_time_and_elapsed_time():
    from helpers import temporal
    now = datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert temporal.day_end(now, 'America/New_York') == datetime(2026, 3, 9, 4, tzinfo=UTC)
    assert temporal.elapsed(now, 86400) == datetime(2026, 3, 9, 5, tzinfo=UTC)
    for wall in (datetime(2026,3,8,2,30), datetime(2026,11,1,1,30)):
        with pytest.raises(ValueError):
            temporal.instant(wall, 'America/New_York')
    with pytest.raises(ValueError):
        temporal.day_end(now, 'Invalid/Zone')
    with pytest.raises(ValueError):
        temporal.day_end(datetime(2026,3,6), 'UTC')


def test_unresolved_day_needs_zone():
    result = mentions.parse('exclude openrouter today', PROVIDERS, aliases=ALIASES)
    assert result.clarify and not result.ttl_hours
    assert not mentions.parse('discuss today', PROVIDERS, aliases=ALIASES).clarify


def test_only_registered_aliases_resolve():
    providers = ['alpha_coding', 'beta_coding']
    assert not mentions.parse('use coding', providers).prefer
    assert not mentions.parse('use alpha', providers).prefer
    assert mentions.parse('use Sky', providers, aliases={'Sky':'beta_coding'}).prefer == ['beta_coding']
    assert mentions.parse('use Sky', providers, aliases={'Sky':'beta_coding','sky':'alpha_coding'}).clarify
    assert mentions.parse('use Sky', providers, aliases={'Sky':'missing'}).clarify


def test_named_periods_follow_local_weekdays():
    from helpers import temporal
    periods = {'night': {'window':'22:00-06:00', 'days':['fri'], 'timezone':'America/New_York'}}
    for day, end_hour in [(7,11),(14,10)]:
        start = datetime(2026,3,day,7,tzinfo=UTC)
        assert temporal.period_end(start, periods['night'], 'UTC', None) == datetime(2026,3,day,end_hour,tzinfo=UTC)
    for start in (datetime(2026,3,6,7,tzinfo=UTC), datetime(2026,3,7,11,tzinfo=UTC)):
        with pytest.raises(ValueError):
            temporal.period_end(start, periods['night'], 'UTC', None)
    with pytest.raises(ValueError):
        temporal.period_end(datetime(2026,3,8,6,tzinfo=UTC), {'window':'00:00-02:30'}, 'America/New_York', None)
