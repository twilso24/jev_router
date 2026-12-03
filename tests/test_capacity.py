import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers.capacity import effective_limits, normalize_limit, quota_key


def test_normalize_limit_zero_and_valid():
    assert normalize_limit(None) == 0
    assert normalize_limit(0) == 0
    assert normalize_limit('3') == 3
    assert normalize_limit(4.9) == 4


def test_normalize_limit_rejects_bad_values():
    for value in ('bad', -1, -2.5, float('inf'), float('nan'), []):
        assert normalize_limit(value) == 0


def test_strictest_shared_quota_preserves_dimensions():
    selected = {'rl_requests': 5, 'rl_input': 3000, 'rl_output': 0}
    peers = [{'rl_requests': 1, 'rl_input': 4000, 'rl_output': 50},
             {'rl_requests': 2, 'rl_input': 2000, 'rl_output': 0}]
    expected = {'rl_requests': 1, 'rl_input': 2000, 'rl_output': 50}
    assert effective_limits(selected, peers) == expected
    assert effective_limits(selected, reversed(peers)) == expected


def test_different_models_do_not_share_quota_identity():
    assert quota_key('p', 'a') != quota_key('p', 'b')
