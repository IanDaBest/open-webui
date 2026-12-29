"""Exchange synthetic text chat operations between two explicitly paired local SQLite files."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from uuid import UUID


def identifier(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError('Expected a canonical UUID.')
    return value


def initialize(path, chat, replica, peer):
    for value in (chat, replica, peer):
        identifier(value)
    if replica == peer:
        raise ValueError('The two replica IDs must differ.')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE pairing (chat TEXT NOT NULL, replica TEXT NOT NULL, peer TEXT NOT NULL)')
        db.execute('INSERT INTO pairing VALUES (?, ?, ?)', (chat, replica, peer))
        db.execute(
            """
            CREATE TABLE operations (
                replica TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                message TEXT NOT NULL,
                parent TEXT,
                body TEXT,
                PRIMARY KEY (replica, sequence)
            )
            """
        )
        db.execute('CREATE INDEX operation_message ON operations (message)')


def cursor(db, replica):
    return db.execute('SELECT COALESCE(MAX(sequence), 0) FROM operations WHERE replica = ?', (replica,)).fetchone()[0]


def apply_operations(db, replica, operations):
    """Apply an ordered batch in the caller's write transaction."""
    latest = cursor(db, replica)
    for op in operations:
        if not isinstance(op, dict) or op.keys() != {'sequence', 'message', 'parent', 'body'}:
            raise ValueError('Invalid operation.')
        sequence = op['sequence']
        message = identifier(op['message'])
        parent = None if op['parent'] is None else identifier(op['parent'])
        body = op['body']
        if type(sequence) is not int or not 0 < sequence <= 2**63 - 1:
            raise ValueError('Invalid sequence.')
        if body is None:
            if parent is not None:
                raise ValueError('A deletion cannot have a parent.')
        elif not isinstance(body, str):
            raise ValueError('Expected a text message.')
        if sequence <= latest:
            previous = db.execute(
                'SELECT message, parent, body FROM operations WHERE replica = ? AND sequence = ?',
                (replica, sequence),
            ).fetchone()
            if previous != (message, parent, body):
                raise ValueError('Conflicting operation ID.')
            continue
        if sequence != latest + 1:
            raise ValueError('Sequence gap.')
        if body is not None:
            # A tombstone may arrive before the original append. It survives that append.
            if db.execute('SELECT 1 FROM operations WHERE message = ? AND body IS NOT NULL', (message,)).fetchone():
                raise ValueError('Message already exists.')
            if parent == message or (
                parent is not None
                and not db.execute('SELECT 1 FROM operations WHERE message = ?', (parent,)).fetchone()
            ):
                raise ValueError('Invalid parent.')
            # A tombstone can make a parent reference valid before its append arrives.
            # Walk the retained links to catch a cycle when that append is later received.
            ancestor = parent
            while ancestor is not None:
                if ancestor == message:
                    raise ValueError('Parent cycle.')
                row = db.execute(
                    'SELECT parent FROM operations WHERE message = ? AND body IS NOT NULL', (ancestor,)
                ).fetchone()
                ancestor = row[0] if row else None
        db.execute('INSERT INTO operations VALUES (?, ?, ?, ?, ?)', (replica, sequence, message, parent, body))
        latest = sequence
    return latest


def feed(db, chat, replica, peer, after):
    if after < 0 or after > cursor(db, replica):
        raise ValueError('Invalid feed cursor.')
    columns = ('sequence', 'message', 'parent', 'body')
    rows = db.execute(
        'SELECT sequence, message, parent, body FROM operations WHERE replica = ? AND sequence > ? ORDER BY sequence',
        (replica, after),
    )
    return {'chat': chat, 'source': replica, 'target': peer, 'operations': [dict(zip(columns, row)) for row in rows]}


def messages(db):
    """Return retained nodes in feed order. This view does not traverse parent paths."""
    rows = db.execute(
        """
        SELECT m.message, m.parent, m.body
        FROM operations m
        WHERE m.body IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM operations d WHERE d.message = m.message AND d.body IS NULL)
        ORDER BY m.replica, m.sequence
        """
    )
    return [dict(zip(('message', 'parent', 'body'), row)) for row in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    for arg in ('chat', 'replica', 'peer'):
        init.add_argument(arg)
    append = commands.add_parser('append')
    append.add_argument('message')
    append.add_argument('body')
    append.add_argument('--parent')
    commands.add_parser('delete').add_argument('message')
    commands.add_parser('pull').add_argument('--after', type=int, default=0)
    commands.add_parser('apply', help='Read a JSON feed from stdin')
    commands.add_parser('cursor', help='Report the durable cursor for the paired source')
    commands.add_parser('messages')
    args = parser.parse_args()

    try:
        if args.command == 'init':
            initialize(args.database, args.chat, args.replica, args.peer)
            return 0
        with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=rw', uri=True)) as db, db:
            incoming = json.load(sys.stdin) if args.command == 'apply' else None
            if args.command in {'append', 'delete', 'apply'}:
                db.execute('BEGIN IMMEDIATE')
            else:
                db.execute('BEGIN')
            chat, replica, peer = db.execute('SELECT chat, replica, peer FROM pairing').fetchone()
            if args.command == 'apply':
                if (
                    not isinstance(incoming, dict)
                    or (incoming.get('chat'), incoming.get('source'), incoming.get('target')) != (chat, peer, replica)
                    or not isinstance(incoming.get('operations'), list)
                ):
                    raise ValueError('Feed does not match the configured pairing.')
                result = apply_operations(db, peer, incoming['operations'])
            elif args.command in {'append', 'delete'}:
                result = apply_operations(
                    db,
                    replica,
                    [
                        {
                            'sequence': cursor(db, replica) + 1,
                            'message': args.message,
                            'parent': getattr(args, 'parent', None),
                            'body': getattr(args, 'body', None),
                        }
                    ],
                )
            elif args.command == 'pull':
                result = feed(db, chat, replica, peer, args.after)
            elif args.command == 'cursor':
                result = cursor(db, peer)
            else:
                result = messages(db)
    except (ValueError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
