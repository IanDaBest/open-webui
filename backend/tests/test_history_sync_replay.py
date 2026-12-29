"""Offline replay fixture for the text-only portion of the two-store sync pilot."""

from contextlib import closing
from dataclasses import asdict, dataclass
import json
import sqlite3

import pytest


@dataclass(frozen=True)
class Operation:
    sequence: int
    message: str
    parent: str | None = None
    text: str | None = None  # A missing body represents a permanent deletion.


def open_store(path):
    db = sqlite3.connect(path)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS operation (
            replica TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            message TEXT NOT NULL,
            text TEXT,
            payload TEXT NOT NULL,
            PRIMARY KEY (replica, sequence)
        )
        """
    )
    return db


def recorded_cursor(db, replica):
    return db.execute('SELECT COALESCE(MAX(sequence), 0) FROM operation WHERE replica = ?', (replica,)).fetchone()[0]


def replay(db, replica, operations):
    """Rebuild a local store from the ordered feed for an already selected chat."""
    with db:
        cursor = recorded_cursor(db, replica)
        for op in operations:
            payload = json.dumps(asdict(op), sort_keys=True)
            if op.sequence <= cursor:
                saved = db.execute(
                    'SELECT payload FROM operation WHERE replica = ? AND sequence = ?',
                    (replica, op.sequence),
                ).fetchone()
                if saved != (payload,):
                    raise ValueError('Conflicting operation ID')
                continue
            if op.sequence != cursor + 1:
                raise ValueError('Sequence gap')
            if op.text is not None and op.parent is not None:
                linked = db.execute('SELECT 1 FROM operation WHERE message = ?', (op.parent,)).fetchone()
                if not linked:
                    raise ValueError('Missing parent')
            db.execute(
                'INSERT INTO operation VALUES (?, ?, ?, ?, ?)',
                (replica, op.sequence, op.message, op.text, payload),
            )
            cursor = op.sequence
    return cursor


def visible_messages(db):
    """List surviving nodes and their parent links without traversing deleted paths."""
    rows = db.execute('SELECT message, text, payload FROM operation ORDER BY replica, sequence').fetchall()
    deleted = {message for message, body, _ in rows if body is None}
    available = {message: (body, json.loads(payload)['parent']) for message, body, payload in rows if body is not None}
    return {message: pair for message, pair in available.items() if message not in deleted}


def test_two_stores_retain_offline_branches_and_delete_without_resurrection(tmp_path):
    first, second = tmp_path / 'first.db', tmp_path / 'second.db'
    root = Operation(1, 'root', text='Start')
    left = Operation(2, 'offline', parent='root', text='Offline reply')
    right = Operation(1, 'remote', parent='root', text='Concurrent reply')
    removal = Operation(2, 'root')
    with closing(open_store(first)) as a, closing(open_store(second)) as b:
        assert replay(a, 'first', [root, left]) == 2
        assert replay(b, 'first', [root]) == 1
        assert replay(b, 'second', [right, removal]) == 2
        assert replay(a, 'second', [right, removal]) == 2
        assert replay(b, 'first', [root, left]) == 2

    with closing(open_store(first)) as a, closing(open_store(second)) as b:
        assert recorded_cursor(a, 'second') == recorded_cursor(b, 'first') == 2
        assert replay(a, 'second', [right, removal]) == 2
        assert replay(b, 'first', [root, left]) == 2
        assert (
            visible_messages(a)
            == visible_messages(b)
            == {
                'offline': ('Offline reply', 'root'),
                'remote': ('Concurrent reply', 'root'),
            }
        )
        for db in (a, b):
            assert db.execute('SELECT COUNT(*) FROM operation').fetchone() == (4,)


def test_interrupted_batch_commits_neither_messages_nor_cursor(tmp_path):
    initial = Operation(1, 'root', text='Start')
    next_turn = Operation(2, 'reply', parent='root', text='Retry me')
    with closing(open_store(tmp_path / 'receiver.db')) as db:
        with pytest.raises(ValueError, match='Sequence gap'):
            replay(db, 'sender', [initial, Operation(3, 'invalid')])
        assert recorded_cursor(db, 'sender') == 0
        assert not visible_messages(db)
        assert replay(db, 'sender', [initial, next_turn]) == 2
        with pytest.raises(ValueError, match='Conflicting operation ID'):
            replay(db, 'sender', [Operation(2, 'reply', parent='root', text='Different body')])
        assert visible_messages(db)['reply'] == ('Retry me', 'root')
