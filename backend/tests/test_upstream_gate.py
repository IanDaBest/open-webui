"""Exercise the actual Actions gate with a simulated GitHub API and no credentials."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / '.github/workflows'
REPO = 'IanDaBest/open-webui'
BASE, HEAD, UPSTREAM = ('a' * 40, 'b' * 40, 'c' * 40)
BRANCH = f'upstream-sync/{UPSTREAM}'


def workflow(name):
    # BaseLoader keeps the GitHub Actions key "on" as a string.
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


GATE = workflow('upstream-candidate.yml')
JOBS = GATE['jobs']


def execute(tmp_path, script, **env):
    return subprocess.run(
        ['bash', '-e', '-o', 'pipefail', '-c', script],
        env={'PATH': os.environ['PATH'], 'GITHUB_STEP_SUMMARY': str(tmp_path / 'summary'), **env},
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    'change',
    [
        'current',
        'foreign',
        'draft',
        'retargeted',
        'new-head',
        'new-base',
        'new-upstream',
        'squash',
        'wrong-parent',
        'workflow-edit',
        'missing-tree',
        'api-error',
        'invalid-name',
    ],
)
def test_pinned_candidate(tmp_path, change):
    pr = {
        'state': 'open',
        'draft': change == 'draft',
        'head': {
            'repo': {'full_name': 'other/fork' if change == 'foreign' else REPO},
            'ref': BRANCH,
            'sha': BASE if change == 'new-head' else HEAD,
        },
        'base': {'repo': {'full_name': REPO}, 'ref': 'dev' if change == 'retargeted' else 'main', 'sha': BASE},
    }
    parents = [BASE, UPSTREAM]
    if change == 'squash':
        parents.pop()
    if change == 'wrong-parent':
        parents.reverse()
    tree = [{'name': 'workflows', 'type': 'dir', 'sha': 'd' * 40}]
    responses = {
        f'repos/{REPO}/pulls/7': pr,
        f'repos/{REPO}/git/commits/{HEAD}': {'parents': [{'sha': sha} for sha in parents]},
        f'repos/{REPO}/contents/.github?ref={BASE}': tree,
        f'repos/{REPO}/contents/.github?ref={HEAD}': tree,
        'repos/open-webui/open-webui/branches/main': {
            'commit': {'sha': BASE if change == 'new-upstream' else UPSTREAM}
        },
        f'repos/{REPO}/branches/main': {'commit': {'sha': HEAD if change == 'new-base' else BASE}},
    }
    if change == 'workflow-edit':
        responses[f'repos/{REPO}/contents/.github?ref={HEAD}'] = [{**tree[0], 'sha': 'e' * 40}]
    if change == 'missing-tree':
        responses[f'repos/{REPO}/contents/.github?ref={HEAD}'] = []
    if change == 'api-error':
        del responses[f'repos/{REPO}/pulls/7']

    mock = """
    gh() {
      [[ "$1" == api ]] || return 1
      jq -e --arg path "$2" '.[$path]' <<< "$RESPONSES" | jq -er "${4:-.}"
    }
    """
    check = JOBS['verify']['steps'][0]
    assert JOBS['result']['steps'][-1] == check
    run = execute(
        tmp_path,
        mock + check['run'],
        RESPONSES=json.dumps(responses),
        GITHUB_REPOSITORY=REPO,
        GITHUB_HEAD_REF='upstream-sync/latest' if change == 'invalid-name' else BRANCH,
        PR='7',
        BASE=BASE,
        HEAD=HEAD,
    )
    assert (run.returncode == 0) == (change == 'current'), run.stderr
    if change == 'current':
        summary = (tmp_path / 'summary').read_text()
        assert all(sha in summary for sha in (BASE, UPSTREAM, HEAD))


@pytest.mark.parametrize('status', ['success', 'failure', 'cancelled', 'skipped', ''])
@pytest.mark.parametrize('job', ['verify', 'frontend', 'backend'])
def test_result_requires_every_job(tmp_path, status, job):
    result = JOBS['result']
    assert 'always()' in result['if']
    assert set(result['needs']) == {'verify', 'frontend', 'backend'}
    outcomes = {name.upper(): 'success' for name in result['needs']}
    outcomes[job.upper()] = status
    run = execute(tmp_path, result['steps'][0]['run'], **outcomes)
    assert (run.returncode == 0) == (status == 'success')


def test_candidate_checkout_and_publication_guards():
    assert GATE['permissions'] == {'contents': 'read'}
    assert set(GATE['on']['pull_request']) == {'branches', 'types'}
    for name in ('frontend', 'backend'):
        caller = JOBS[name]
        assert caller['needs'] == 'verify' and 'secrets' not in caller
        assert caller['with']['sync_candidate'] == '${{ github.event.pull_request.head.sha }}'
        suite = workflow(Path(caller['uses']).name)
        assert suite['permissions'] == {'contents': 'read'}
        for job in suite['jobs'].values():
            checkout = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@'))
            assert checkout['with']['ref'] == '${{ inputs.sync_candidate }}'
            assert checkout['with']['persist-credentials'] == 'false'
    assert set(workflow('release.yml')['on']) == {'workflow_dispatch'}
    docker = workflow('docker.yaml')['on']
    assert set(docker) == {'workflow_dispatch', 'push'}
    assert docker['push'] == {'branches': ['dev'], 'tags': ['v*']}
    assert workflow('release-pypi.yml')['on'] == {'push': {'branches': ['pypi-release']}}
