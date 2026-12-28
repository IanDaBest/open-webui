"""Exercise issue-only delivery with synthetic observations and a mock GitHub transport."""

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest

from webui_server import BACKEND

sys.path.insert(0, str(BACKEND))
from open_webui.utils.issue_reports import Finding, IssueReports

REPO = 'example/workspace'
KEY = 'synthetic-credential'
BUG = Finding.HISTORY_LOSS
BLOCKER = Finding.OPENAI_TIMEOUT


@pytest.fixture
def queue(tmp_path):
    return IssueReports(tmp_path / 'reports.db', REPO, lambda origin, repo: repo == REPO)


def record(queue, finding=BUG, *, origin=None, private=False, sensitive=False, recovered=False):
    origin = origin or uuid4()
    queue.record(origin, finding, recovered=recovered, private=private, sensitive=sensitive)
    return origin


def deliver(queue, handler):
    queue.deliver(KEY, transport=httpx.MockTransport(handler))


def test_window_and_distinct_turns(queue):
    now = 100000
    queue.clock = lambda: now
    first = record(queue, BLOCKER)
    now += 86400
    for _ in range(3):
        record(queue, BLOCKER, origin=first)
    record(queue, Finding.OLLAMA_TIMEOUT)
    record(queue, BLOCKER, recovered=True)
    second = record(queue, BLOCKER)
    third = record(queue, BLOCKER)
    assert queue.status(third, BLOCKER) is None
    deliver(queue, lambda req: pytest.fail('No eligible report'))
    now += 86399
    fourth = record(queue, BLOCKER)
    for origin in [second, third, fourth]:
        assert queue.status(origin, BLOCKER) == 'Report pending'
    # Once qualified, the report survives an extended outage.
    now += 86401

    def github(request):
        if request.method == 'GET':
            return httpx.Response(200, json=[])
        assert '[Recurring blocker]' in json.loads(request.content)['title']
        return httpx.Response(201, json={'number': 8})

    deliver(queue, github)
    assert queue.status(record(queue, BLOCKER), BLOCKER) == f'https://github.com/{REPO}/issues/8'


def test_deny_sensitive_private_expected_and_revoked(queue):
    for option in [{'sensitive': True}, {'private': True}]:
        assert queue.status(record(queue, **option), BUG) is None
    record(queue, Finding.EXPECTED)
    with pytest.raises(ValueError):
        record(queue, 'raw logs and credentials')
    deliver(queue, lambda req: pytest.fail('Excluded events must stay local'))
    origin = record(queue)

    def revoke(request):
        assert request.method == 'GET'
        queue.can_report = lambda *_: False
        return httpx.Response(200, json=[])

    deliver(queue, revoke)
    assert queue.status(origin, BUG) is None
    deliver(queue, lambda req: pytest.fail('Permission revoked'))


def test_recovered_bug_and_ambiguous_response(queue):
    origin = record(queue, recovered=True)
    assert queue.status(origin, BUG) == 'Report pending'
    posted = []
    issues = []

    def github(request):
        assert request.url.host == 'api.github.com'
        assert request.url.path == f'/repos/{REPO}/issues'
        assert request.headers['authorization'] == f'Bearer {KEY}'
        if request.method == 'GET':
            assert request.url.params['state'] == 'all'
            return httpx.Response(200, json=issues)
        assert request.method == 'POST'
        payload = json.loads(request.content)
        assert set(payload) == {'title', 'body'}
        assert payload['title'].startswith('[Verified bug]')
        assert BUG.marker in payload['body']
        assert all(secret not in request.content.decode() for secret in [KEY, origin.hex, str(origin)])
        posted.append(payload)
        raise httpx.ReadTimeout('unknown write outcome')

    deliver(queue, github)
    reopened = IssueReports(queue.path, REPO.upper(), queue.can_report)
    second = record(reopened)
    deliver(reopened, github)
    assert reopened.status(second, BUG) == 'Report pending'
    issues.append({'number': 12, 'body': posted[0]['body']})
    deliver(reopened, github)
    assert len(posted) == 1
    assert reopened.status(origin, BUG) == reopened.status(second, BUG) == f'https://github.com/{REPO}/issues/12'
    deliver(reopened, lambda req: pytest.fail('Already linked'))
    assert KEY.encode() not in queue.path.read_bytes()


def test_existing_issue_on_later_page(queue):
    origin = record(queue, Finding.SYNC_REGRESSION)

    def github(request):
        assert request.method == 'GET'
        item = {'number': 41, 'body': Finding.SYNC_REGRESSION.marker}
        if request.url.params['page'] == '1':
            return httpx.Response(200, json=[{**item, 'pull_request': {}}] * 100)
        return httpx.Response(200, json=[{**item, 'number': 42, 'state': 'closed'}])

    deliver(queue, github)
    assert queue.status(origin, Finding.SYNC_REGRESSION) == f'https://github.com/{REPO}/issues/42'


@pytest.mark.parametrize('failure', [httpx.ConnectError('offline'), 403, 429, 502, httpx.WriteTimeout('unknown'), 201])
def test_retry_only_when_write_is_known_to_have_failed(queue, failure):
    origin = record(queue)
    attempts = []

    def github(request):
        if request.method == 'GET':
            return httpx.Response(200, json=[])
        attempts.append(request.method)
        if len(attempts) == 1:
            if isinstance(failure, Exception):
                raise failure
            return httpx.Response(failure, content=b'invalid response')
        return httpx.Response(201, json={'number': 17})

    deliver(queue, github)
    deliver(queue, github)
    retry = isinstance(failure, httpx.ConnectError) or failure in (403, 429)
    assert len(attempts) == (2 if retry else 1)
    assert queue.status(origin, BUG) == (f'https://github.com/{REPO}/issues/17' if retry else 'Report pending')


def test_two_workers_share_a_claim(queue):
    origin = record(queue)
    barrier = threading.Barrier(2, timeout=5)
    posts = []

    def github(request):
        if request.method == 'GET':
            barrier.wait()
            return httpx.Response(200, json=[])
        posts.append(request.method)
        return httpx.Response(201, json={'number': 31})

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(deliver, queue, github) for _ in range(2)]
        for worker in workers:
            worker.result()
    assert posts == ['POST']
    assert queue.status(origin, BUG) == f'https://github.com/{REPO}/issues/31'


def test_outage_during_lookup_cannot_create_an_issue(queue):
    origin = record(queue)
    for response in [httpx.Response(503), httpx.Response(200, json=[{'number': 1}]), httpx.Response(200, json={})]:

        def lookup(request):
            assert request.method == 'GET'
            return response

        deliver(queue, lookup)
        assert queue.status(origin, BUG) == 'Report pending'
    deliver(queue, lambda request: httpx.Response(200, json=[{'body': BUG.marker, 'number': 3}]))
    assert queue.status(origin, BUG) == f'https://github.com/{REPO}/issues/3'


def test_revocation_breaks_the_qualifying_window(queue):
    origins = [record(queue, BLOCKER) for _ in range(3)]
    queue.can_report = lambda origin, repo: origin != origins[0]
    deliver(queue, lambda request: pytest.fail('Only two eligible observations'))
    assert queue.status(origins[0], BLOCKER) is None
    record(queue, BLOCKER)
    deliver(queue, lambda request: httpx.Response(200, json=[{'body': BLOCKER.marker, 'number': 17}]))
    assert queue.status(origins[1], BLOCKER) == f'https://github.com/{REPO}/issues/17'


def test_changing_destination_does_not_move_reports(queue):
    origin = record(queue)
    other = IssueReports(queue.path, 'example/other', lambda *_: True)
    assert other.status(origin, BUG) is None
    deliver(other, lambda request: pytest.fail('No grant to move pending reports'))
