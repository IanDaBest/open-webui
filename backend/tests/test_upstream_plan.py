"""Exercise the read-only upstream planner with simulated GitHub responses."""

from pathlib import Path
import runpy

import pytest

planner = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'scripts/plan-upstream-sync.py'))
FORK = planner['FORK']
UPSTREAM = planner['UPSTREAM']
BASE, TIP, PREVIOUS = 'a' * 40, 'b' * 40, 'c' * 40


@pytest.fixture
def replies():
    return {
        f'repos/{FORK}': {
            'fork': True,
            'full_name': FORK,
            'parent': {'id': 123, 'full_name': UPSTREAM},
            'default_branch': 'main',
        },
        f'repos/{UPSTREAM}': {'id': 123, 'full_name': UPSTREAM, 'default_branch': 'main'},
        f'repos/{FORK}/branches/main': {'commit': {'sha': BASE}},
        f'repos/{UPSTREAM}/branches/main': {'commit': {'sha': TIP}},
        f'repos/{FORK}/compare/{TIP}...{BASE}': {'status': 'ahead'},
        f'repos/{UPSTREAM}/compare/{PREVIOUS}...{TIP}': {'status': 'ahead'},
    }


@pytest.mark.parametrize(('status', 'action'), [('ahead', 'skip'), ('behind', 'prepare'), ('diverged', 'prepare')])
def test_plan_uses_pinned_refs(replies, status, action):
    replies[f'repos/{FORK}/compare/{TIP}...{BASE}']['status'] = status
    assert planner['plan'](FORK, PREVIOUS, get=replies.__getitem__) == {
        'target': f'{FORK}:main',
        'source': f'{UPSTREAM}:main',
        'base_sha': BASE,
        'upstream_sha': TIP,
        'action': action,
    }


def test_identical_refs_need_no_comparison(replies):
    replies[f'repos/{FORK}/branches/main']['commit']['sha'] = TIP
    assert planner['plan'](FORK, get=replies.__getitem__)['action'] == 'skip'


def test_unregistered_target_makes_no_requests():
    with pytest.raises(ValueError, match='registered fork list'):
        planner['plan']('another-user/open-webui', get={}.__getitem__)


@pytest.mark.parametrize('change', [{'parent': {'id': 999, 'full_name': UPSTREAM}}, {'default_branch': 'dev'}])
def test_unexpected_repository_is_rejected(replies, change):
    replies[f'repos/{FORK}'].update(change)
    with pytest.raises(ValueError, match='changed'):
        planner['plan'](FORK, get=replies.__getitem__)


def test_rewritten_upstream_is_rejected(replies):
    replies[f'repos/{UPSTREAM}/compare/{PREVIOUS}...{TIP}']['status'] = 'diverged'
    with pytest.raises(ValueError, match='no longer descends'):
        planner['plan'](FORK, PREVIOUS, get=replies.__getitem__)


def test_invalid_commit_is_rejected(replies):
    replies[f'repos/{UPSTREAM}/branches/main']['commit']['sha'] = 'main'
    with pytest.raises(ValueError, match='full lowercase commit SHA'):
        planner['plan'](FORK, get=replies.__getitem__)
