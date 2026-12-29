"""Plan a sync for the registered Open WebUI fork using read-only GitHub calls."""

import argparse
import json
import re
import subprocess
import sys

UPSTREAM = 'open-webui/open-webui'
FORK = 'IanDaBest/open-webui'
BRANCH = 'main'


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', '--method', 'GET', path], text=True))


def validate_sha(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{40}', value):
        raise ValueError('Expected a full lowercase commit SHA.')
    return value


def plan(repo, previous_upstream=None, get=api):
    if repo != FORK:
        raise ValueError('Target is outside the registered fork list.')
    target = get(f'repos/{FORK}')
    source = get(f'repos/{UPSTREAM}')
    if (
        not target.get('fork')
        or target.get('full_name') != FORK
        or (target.get('parent') or {}).get('id') != source.get('id')
        or (target.get('parent') or {}).get('full_name') != UPSTREAM
        or source.get('full_name') != UPSTREAM
        or source.get('default_branch') != BRANCH
        or target.get('default_branch') != BRANCH
    ):
        raise ValueError('Registered repositories, fork parent, or default branches changed.')

    def pin(name):
        return validate_sha(get(f'repos/{name}/branches/{BRANCH}')['commit']['sha'])

    base, upstream = pin(FORK), pin(UPSTREAM)
    if previous_upstream is not None:
        previous_upstream = validate_sha(previous_upstream)
        if previous_upstream != upstream:
            status = get(f'repos/{UPSTREAM}/compare/{previous_upstream}...{upstream}')['status']
            if status != 'ahead':
                raise ValueError('Upstream history no longer descends from the last observed commit.')

    if base == upstream:
        status = 'identical'
    else:
        status = get(f'repos/{FORK}/compare/{upstream}...{base}')['status']
    if status not in {'identical', 'ahead', 'behind', 'diverged'}:
        raise ValueError('GitHub returned an unexpected comparison status.')
    return {
        'target': f'{FORK}:{BRANCH}',
        'source': f'{UPSTREAM}:{BRANCH}',
        'base_sha': base,
        'upstream_sha': upstream,
        'action': 'skip' if status in {'identical', 'ahead'} else 'prepare',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', default=FORK)
    parser.add_argument('--previous-upstream', help='Last observed upstream SHA from trusted controller state')
    args = parser.parse_args()
    try:
        result = plan(args.target, args.previous_upstream)
    except (KeyError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        print(f'Cannot plan upstream sync. {error}', file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
