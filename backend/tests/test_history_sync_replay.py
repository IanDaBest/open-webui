"""Exercise the text-only sync pilot through its CLI using two isolated databases."""

import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

PILOT = Path(__file__).resolve().parents[2] / 'scripts/history-sync-pilot.py'


def cli(path, *args, payload=None, error=None):
    result = subprocess.run(
        [sys.executable, PILOT, path, *args],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if error:
        assert result.returncode == 1
        assert error in result.stderr
        return None
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout) if result.stdout else None


@pytest.fixture
def paired(tmp_path):
    chat, first_id, second_id = (str(uuid4()) for _ in range(3))
    first, second = tmp_path / 'first.db', tmp_path / 'second.db'
    cli(first, 'init', chat, first_id, second_id)
    cli(second, 'init', chat, second_id, first_id)
    return first, second


def test_two_stores_retain_offline_branches_and_delete_without_resurrection(paired):
    first, second = paired
    root, left, right = (str(uuid4()) for _ in range(3))
    cli(first, 'append', root, 'Start')
    assert cli(second, 'apply', payload=cli(first, 'pull')) == 1

    cli(first, 'append', left, 'Offline reply', '--parent', root)
    cli(second, 'append', right, 'Concurrent reply', '--parent', root)
    cli(second, 'delete', root)
    feed_from_first = cli(first, 'pull', '--after', str(cli(second, 'cursor')))
    feed_from_second = cli(second, 'pull', '--after', str(cli(first, 'cursor')))
    assert len(feed_from_first['operations']) == 1
    assert len(feed_from_second['operations']) == 2

    # Each command reopens the database. Repeat both exchanges after the writes.
    for _ in range(2):
        assert cli(first, 'apply', payload=feed_from_second) == 2
        assert cli(second, 'apply', payload=feed_from_first) == 2
    assert cli(second, 'apply', payload=cli(first, 'pull')) == 2
    assert cli(first, 'messages') == cli(second, 'messages')
    assert {entry['message']: entry['parent'] for entry in cli(second, 'messages')} == {left: root, right: root}
    assert cli(first, 'pull', '--after', str(cli(second, 'cursor')))['operations'] == []


def test_conflict_and_gap_do_not_advance_cursor(paired):
    first, second = paired
    root, reply = (str(uuid4()) for _ in range(2))
    cli(first, 'append', root, 'Start')
    cli(first, 'append', reply, 'Retry me', '--parent', root)
    feed = cli(first, 'pull')
    altered = {**feed, 'operations': [feed['operations'][0], {**feed['operations'][1], 'sequence': 3}]}
    cli(second, 'apply', payload=altered, error='Sequence gap')
    assert cli(second, 'cursor') == 0
    assert cli(second, 'messages') == []
    assert cli(second, 'apply', payload=feed) == 2

    altered['operations'][1].update(sequence=2, body='Different body')
    cli(second, 'apply', payload=altered, error='Conflicting operation ID')
    assert cli(second, 'messages') == cli(first, 'messages')


def test_out_of_scope_feed_is_rejected(paired):
    first, second = paired
    cli(first, 'append', str(uuid4()), 'Stay in this chat')
    feed = cli(first, 'pull')
    for field in ('chat', 'source', 'target'):
        cli(second, 'apply', payload={**feed, field: str(uuid4())}, error='does not match')
    assert cli(second, 'cursor') == 0
    assert cli(second, 'messages') == []


def test_delete_before_append_hides_late_message_and_rejects_cycle(paired):
    first, second = paired
    root, reply = (str(uuid4()) for _ in range(2))
    cli(second, 'delete', root)
    assert cli(first, 'apply', payload=cli(second, 'pull')) == 1
    cli(first, 'append', reply, 'Child of deleted node', '--parent', root)
    cli(first, 'append', root, 'Cycle', '--parent', reply, error='Parent cycle')
    cli(first, 'append', root, 'Late original')
    assert cli(second, 'apply', payload=cli(first, 'pull')) == 2
    assert (
        cli(first, 'messages')
        == cli(second, 'messages')
        == [{'message': reply, 'body': 'Child of deleted node', 'parent': root}]
    )
