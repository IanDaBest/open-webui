"""Durable, single-installation report delivery. No network work on the turn path."""

import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from enum import Enum
from pathlib import Path
from uuid import UUID

import httpx


class Finding(Enum):
    """Trusted final diagnoses only. The key identifies the failure, never the user."""

    HISTORY_LOSS = ('bug', 'A committed chat message disappeared on reload')
    REPEATED_TOOL = ('bug', 'Recovery repeated a completed tool operation')
    SYNC_REGRESSION = ('bug', 'An upstream candidate failed the history compatibility check')
    OPENAI_TIMEOUT = ('blocker', 'The OpenAI connector repeatedly timed out')
    OLLAMA_TIMEOUT = ('blocker', 'The Ollama connector repeatedly timed out')
    MCP_DISCONNECT = ('blocker', 'The MCP connection repeatedly disconnected')
    EXPECTED = ('local', '')

    @property
    def threshold(self):
        return 3 if self.value[0] == 'blocker' else 1

    @property
    def marker(self):
        return f'<!-- open-webui-report:v1:{self.name} -->'

    def payload(self):
        category, summary = self.value
        label, evidence = {
            'bug': ('Verified bug', 'The diagnostic check confirmed a defect, regardless of recovery outcome.'),
            'blocker': ('Recurring blocker', 'At least three distinct turns failed within 24 hours after recovery.'),
        }[category]
        return {'title': f'[{label}] {summary}', 'body': f'{summary}.\n\n{evidence}\n\n{self.marker}'}


class IssueReports:
    """Use one local database per workspace. All workers for it must share the same file."""

    def __init__(self, path: Path, repository: str, can_report: Callable[[UUID, str], bool], *, clock=time.time):
        if not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', repository) or repository.split('/')[1] in ('.', '..'):
            raise ValueError('Expected GitHub owner/repository')
        self.path = path
        self.repo = repository.lower()
        self.can_report = can_report
        self.clock = clock
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS observations (
                    repo TEXT, code TEXT, origin TEXT, occurred REAL,
                    PRIMARY KEY (repo, code, origin)
                );
                CREATE INDEX IF NOT EXISTS observations_window ON observations(repo,code,occurred);
                CREATE TABLE IF NOT EXISTS reports (
                    repo TEXT, code TEXT, state TEXT, number INTEGER,
                    PRIMARY KEY (repo, code)
                );
            """)

    def record(self, origin: UUID, finding: Finding, *, recovered: bool, private: bool, sensitive: bool):
        """One stable UUID per turn or sync run. Never accept raw diagnostics or user-supplied titles."""
        if not isinstance(finding, Finding) or not isinstance(origin, UUID):
            raise ValueError('Expected a trusted diagnosis and origin ID')
        if private is not False or sensitive is not False or finding is Finding.EXPECTED:
            return
        if finding.threshold > 1 and recovered is not False:
            return
        if not self.can_report(origin, self.repo):
            return
        key = (self.repo, finding.name)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            inserted = db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?)', (*key, origin.hex, now))
            if not inserted.rowcount:
                return
            count = db.execute(
                'SELECT count(*) FROM observations WHERE repo=? AND code=? AND occurred > ? AND occurred <= ?',
                (*key, now - 86400, now),
            ).fetchone()[0]
            if count >= finding.threshold:
                db.execute("INSERT OR IGNORE INTO reports VALUES (?,?,'pending',NULL)", key)

    def status(self, origin: UUID, finding: Finding):
        """For use by the originating record after its own access check."""
        if not self.can_report(origin, self.repo):
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT number FROM reports JOIN observations USING (repo,code)
                   WHERE repo=? AND code=? AND origin=?""",
                (self.repo, finding.name, origin.hex),
            ).fetchone()
        if row is None:
            return None
        return f'https://github.com/{self.repo}/issues/{row[0]}' if row[0] else 'Report pending'

    def _allowed(self, finding):
        # Revalidate a qualifying window, even after an outage or a revoked grant.
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                'SELECT origin, occurred FROM observations WHERE repo=? AND code=? ORDER BY occurred',
                (self.repo, finding.name),
            ).fetchall()
        times = []
        for origin, occurred in rows:
            if self.can_report(UUID(hex=origin), self.repo):
                times.append(occurred)
                if len(times) >= finding.threshold and occurred - times[-finding.threshold] < 86400:
                    return True
        return False

    def _transition(self, finding, previous, state, number=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            return (
                db.execute(
                    'UPDATE reports SET state=?, number=? WHERE repo=? AND code=? AND state=?',
                    (state, number, self.repo, finding.name, previous),
                ).rowcount
                == 1
            )

    def deliver(self, token: str, *, transport=None):
        """Run from a separate worker with a repository-scoped Issues write token."""
        with closing(sqlite3.connect(self.path)) as db:
            jobs = db.execute(
                "SELECT code,state FROM reports WHERE repo=? AND state!='linked'", (self.repo,)
            ).fetchall()
        with httpx.Client(
            base_url=f'https://api.github.com/repos/{self.repo}/',
            headers={'Authorization': f'Bearer {token}'},
            trust_env=False,
            transport=transport,
            timeout=15,
        ) as client:
            for code, state in jobs:
                finding = Finding[code]
                try:
                    self._deliver_one(client, finding, state)
                except (httpx.HTTPError, ValueError):
                    # Leave the durable state intact. Provider responses can contain secrets.
                    continue

    def _deliver_one(self, client, finding, state):
        # List open AND closed issues. Search indexes can lag after a successful POST.
        page = 1
        while True:
            if not self._allowed(finding):
                return
            response = client.get(
                'issues', params={'state': 'all', 'per_page': 100, 'page': page, 'sort': 'created', 'direction': 'asc'}
            )
            response.raise_for_status()
            issues = response.json()
            if not isinstance(issues, list):
                return
            for issue in issues:
                if not isinstance(issue, dict) or type(issue.get('number')) is not int:
                    return
                if issue['number'] <= 0 or ('body' not in issue) or not isinstance(issue['body'], (str, type(None))):
                    return
                if 'pull_request' not in issue and finding.marker in (issue['body'] or ''):
                    if self._allowed(finding):
                        self._transition(finding, state, 'linked', issue['number'])
                    return
            if len(issues) < 100 and 'next' not in response.links:
                break
            page += 1

        # Commit the claim before sending. An interrupted or ambiguous write is
        # reconciliation-only, even if a later listing still shows no match.
        if state != 'pending' or not self._transition(finding, 'pending', 'uncertain'):
            return
        if not self._allowed(finding):
            self._transition(finding, 'uncertain', 'pending')
            return
        try:
            response = client.post('issues', json=finding.payload())
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # No connection was acquired, so no request body could have been sent.
            self._transition(finding, 'uncertain', 'pending')
            return
        if response.status_code in (400, 401, 403, 404, 422, 429):
            self._transition(finding, 'uncertain', 'pending')
        elif response.status_code == 201:
            result = response.json()
            if (
                isinstance(result, dict)
                and type(result.get('number')) is int
                and result['number'] > 0
                and self._allowed(finding)
            ):
                self._transition(finding, 'uncertain', 'linked', result['number'])
