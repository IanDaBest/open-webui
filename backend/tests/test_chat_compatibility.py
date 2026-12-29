"""SQLite upgrade compatibility using synthetic data and the existing chat entry points.

For the browser case, build the frontend and install the project's pinned Playwright
package and its Chromium browser. Set PLAYWRIGHT_CHROMIUM_EXECUTABLE to use a local Chromium.
Set REQUIRE_BROWSER_TESTS=1 to fail if the browser prerequisites are missing.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing

import bcrypt
import httpx
import pytest

from webui_server import BACKEND, run_server, server_env

# Last revision with share snapshots stored as chat rows owned by shared-<chat id>.
LEGACY_REVISION = 'e1f2a3b4c5d6'
TIMESTAMP = 1776000000
UPDATED_AT = TIMESTAMP + 60
OWNER = 'fixture-owner'
READER = 'fixture-reader'
OWNER_EMAIL = 'owner@example.test'
READER_EMAIL = 'reader@example.test'
PASSWORD = 'Synthetic fixture password'
SHARE_TOKEN = 'old-share-token'
CHATS = '/api/v1/chats'
TAG = 'astronomy'
VARIABLES = {'topic': 'Mars'}
BRANCHED_METADATA = {
    'pinned': True,
    'archived': True,
    'variables': VARIABLES,
    'created_at': TIMESTAMP,
    'updated_at': UPDATED_AT,
}


def message(id, role, content, parent=None, children=()):
    return {
        'id': id,
        'role': role,
        'content': content,
        'parentId': parent,
        'childrenIds': list(children),
        'timestamp': TIMESTAMP,
        **({'done': True} if role == 'assistant' else {}),
    }


def chat(title, current, *messages, **fields):
    return {
        'title': title,
        'models': ['fixture-model'],
        'history': {'currentId': current, 'messages': {item['id']: item for item in messages}},
        **fields,
    }


ROOT = message('question', 'user', 'Name a moon of Mars.', children=('first',))
FIRST = message('first', 'assistant', 'Phobos.', parent='question')
ALTERNATE = message('alternate', 'assistant', 'Deimos.', parent='question')
LINEAR = chat('Single-parent chat', 'first', ROOT, FIRST)
BRANCHED = chat(
    'Chat with alternate replies', 'first', {**ROOT, 'childrenIds': ['alternate', 'first']}, FIRST, ALTERNATE
)
SAVED_CLONE = {
    **BRANCHED,
    'title': f'Clone of {BRANCHED["title"]}',
    'originalChatId': 'branched',
    'branchPointMessageId': 'first',
}
FORK = chat(
    f'{BRANCHED["title"]} (fork)',
    'alternate',
    {**ROOT, 'childrenIds': ['alternate']},
    ALTERNATE,
    originalChatId='branched',
    branchPointMessageId='alternate',
)
SNAPSHOT = chat('Shared before an edit', 'first', ROOT, {**FIRST, 'content': 'One example is Phobos.'})
LEGACY_LIST = {
    'title': 'Saved as a message list',
    'models': LINEAR['models'],
    'messages': [
        {key: ROOT[key] for key in ('role', 'content', 'timestamp')},
        {key: FIRST[key] for key in ('id', 'role', 'content', 'timestamp', 'done')},
    ],
}
LEGACY_IMPORT = {
    'title': 'Legacy list import',
    'models': LINEAR['models'],
    'messages': [
        {key: value for key, value in item.items() if key not in ('parentId', 'childrenIds')} for item in (ROOT, FIRST)
    ],
}


def seed_legacy_database(path):
    with closing(sqlite3.connect(path)) as db, db:
        password_hash = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt()).decode()
        for user_id, name, email, role in (
            (OWNER, 'Fixture Owner', OWNER_EMAIL, 'admin'),
            (READER, 'Fixture Reader', READER_EMAIL, 'user'),
        ):
            db.execute(
                'INSERT INTO user (id, name, email, role, created_at, updated_at, last_active_at, settings) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    user_id,
                    name,
                    email,
                    role,
                    TIMESTAMP,
                    TIMESTAMP,
                    TIMESTAMP,
                    json.dumps({'ui': {'showChangelog': False}}),
                ),
            )
            db.execute(
                'INSERT INTO auth (id, email, password, active) VALUES (?, ?, ?, 1)', (user_id, email, password_hash)
            )
        for id, owner, data, share_id in (
            ('linear', OWNER, LINEAR, None),
            ('branched', OWNER, BRANCHED, SHARE_TOKEN),
            ('saved-clone', OWNER, SAVED_CLONE, None),
            ('legacy-list', OWNER, LEGACY_LIST, None),
            ('share-source', OWNER, LINEAR, None),
            (SHARE_TOKEN, 'shared-branched', SNAPSHOT, None),
        ):
            db.execute(
                'INSERT INTO chat (id, user_id, title, chat, created_at, updated_at, share_id, archived, pinned, meta) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, '{}')",
                (id, owner, data['title'], json.dumps(data), TIMESTAMP, TIMESTAMP, share_id),
            )
        db.execute('INSERT INTO tag (id, name, user_id) VALUES (?, ?, ?)', (TAG, TAG, OWNER))
        db.execute(
            'UPDATE chat SET pinned = 1, archived = 1, updated_at = ?, meta = ? WHERE id = ?',
            (UPDATED_AT, json.dumps({'tags': [TAG]}), 'branched'),
        )
        # A list entry without an id can still have an indexed row with a stable id.
        db.executemany(
            'INSERT INTO chat_message (id, chat_id, user_id, role, parent_id, content, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [
                (
                    'linear-first',
                    'linear',
                    OWNER,
                    'assistant',
                    'question',
                    json.dumps('Old indexed reply.'),
                    TIMESTAMP,
                    TIMESTAMP,
                ),
                (
                    'legacy-list-question',
                    'legacy-list',
                    OWNER,
                    'user',
                    None,
                    json.dumps(ROOT['content']),
                    TIMESTAMP,
                    TIMESTAMP,
                ),
                (
                    'legacy-list-first',
                    'legacy-list',
                    OWNER,
                    'assistant',
                    'question',
                    json.dumps(FIRST['content']),
                    TIMESTAMP + 1,
                    TIMESTAMP + 1,
                ),
            ],
        )


def legacy_workspace(data_dir):
    database = data_dir / 'webui.db'
    env = server_env(data_dir)
    subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', LEGACY_REVISION],
        cwd=BACKEND / 'open_webui',
        env=env,
        check=True,
        timeout=60,
    )
    seed_legacy_database(database)
    return env


@pytest.fixture(scope='module')
def chat_server(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp('chat-compatibility')
    env = legacy_workspace(data_dir)

    with run_server(data_dir, env) as url:
        yield url


@pytest.fixture(scope='module')
def anonymous(chat_server):
    with httpx.Client(base_url=chat_server, trust_env=False) as client:
        yield client


def sign_in(client, email, user_id):
    user = read_json(client.post('/api/v1/auths/signin', json={'email': email, 'password': PASSWORD}))
    assert user['id'] == user_id
    client.headers['Authorization'] = f'Bearer {user["token"]}'


@pytest.fixture(scope='module')
def owner(chat_server):
    with httpx.Client(base_url=chat_server, trust_env=False) as client:
        sign_in(client, OWNER_EMAIL, OWNER)
        yield client


@pytest.fixture(scope='module')
def reader(chat_server):
    with httpx.Client(base_url=chat_server, trust_env=False) as client:
        sign_in(client, READER_EMAIL, READER)
        yield client


def read_json(response):
    assert response.status_code == 200, response.text
    return response.json()


def assert_chat(actual, expected):
    assert actual['title'] == expected['title']
    record = actual['chat']
    for key in expected.keys() - {'history'}:
        assert record[key] == expected[key]
    actual_history = record['history']
    expected_history = expected['history']
    assert actual_history['currentId'] == expected_history['currentId']
    assert actual_history['messages'].keys() == expected_history['messages'].keys()
    for id, expected_message in expected_history['messages'].items():
        actual_message = actual_history['messages'][id]
        for key, value in expected_message.items():
            assert actual_message.get(key) == value, (id, key)


@pytest.mark.parametrize(
    ('id', 'expected'),
    [('linear', LINEAR), ('saved-clone', SAVED_CLONE), ('legacy-list', {**LINEAR, 'title': LEGACY_LIST['title']})],
)
def test_reopen_legacy_chat(owner, id, expected):
    opened = read_json(owner.get(f'{CHATS}/{id}'))
    assert opened['id'] == id
    assert opened['user_id'] == OWNER
    assert opened['created_at'] == TIMESTAMP
    assert opened['current_message_id'] == expected['history']['currentId']
    assert_chat(opened, expected)


def test_fork_alternate_reply_after_upgrade(owner):
    forked = read_json(owner.post(f'{CHATS}/branched/fork', json={'message_id': 'alternate'}))
    assert forked['id'] != 'branched'
    assert forked['meta']['forked_from'] == 'branched'
    assert forked['meta']['forked_from_message_id'] == 'alternate'
    assert_chat(read_json(owner.get(f'{CHATS}/{forked["id"]}')), FORK)
    assert_chat(read_json(owner.get(f'{CHATS}/branched')), BRANCHED)


def test_import_legacy_message_list(owner):
    [imported] = read_json(owner.post(f'{CHATS}/import', json={'chats': [{'chat': LEGACY_IMPORT}]}))
    opened = read_json(owner.get(f'{CHATS}/{imported["id"]}'))
    assert opened['user_id'] == OWNER
    assert_chat(opened, {**LINEAR, 'title': LEGACY_IMPORT['title']})


def assert_branched_metadata(record):
    assert {key: record[key] for key in BRANCHED_METADATA} == BRANCHED_METADATA
    assert record['meta']['tags'] == [TAG]


def test_export_and_reimport_upgraded_history(owner):
    # The legacy schema predates chat variables. Add one through the current chat API.
    read_json(owner.post(f'{CHATS}/branched', json={'chat': {}, 'variables': VARIABLES}))
    response = owner.get(f'{CHATS}/all')
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == 'application/x-ndjson'
    exported = {row['id']: row for row in map(json.loads, response.iter_lines())}
    assert SHARE_TOKEN not in exported
    for id, expected in [('linear', LINEAR), ('branched', BRANCHED), ('saved-clone', SAVED_CLONE)]:
        assert_chat(exported[id], expected)
        assert exported[id]['created_at'] == TIMESTAMP
    assert_branched_metadata(exported['branched'])

    # The Data Controls import sends chat history and selected metadata from the export.
    fields = ('chat', 'meta', 'variables', 'pinned', 'archived', 'folder_id', 'created_at', 'updated_at')
    import_record = {key: exported['branched'][key] for key in fields}
    [imported] = read_json(owner.post(f'{CHATS}/import', json={'chats': [import_record]}))
    assert imported['id'] != 'branched'
    assert imported['share_id'] is None
    reopened = read_json(owner.get(f'{CHATS}/{imported["id"]}'))
    assert_chat(reopened, BRANCHED)
    assert_branched_metadata(reopened)


def test_legacy_share_opens_and_refreshes_with_same_token(owner, reader, anonymous):
    path = f'{CHATS}/share/{SHARE_TOKEN}'
    assert anonymous.get(path).status_code == 401
    snapshot = read_json(reader.get(path))
    assert snapshot['share_id'] == SHARE_TOKEN
    assert snapshot['write_access'] is False
    assert_chat(snapshot, SNAPSHOT)

    refreshed = read_json(owner.post(f'{CHATS}/branched/share'))
    assert refreshed['share_id'] == SHARE_TOKEN
    assert anonymous.get(path).status_code == 401
    snapshot = read_json(reader.get(path))
    assert snapshot['share_id'] == SHARE_TOKEN
    assert snapshot['write_access'] is False
    assert_chat(snapshot, BRANCHED)


def test_create_shared_snapshot_from_upgraded_chat(owner, anonymous):
    source = f'{CHATS}/share-source'
    shared = read_json(owner.post(f'{source}/share'))
    token = shared['share_id']
    assert token and token != 'share-source'
    read_json(
        owner.post(
            f'{CHATS}/shared/share-source/access/update',
            json={'access_grants': [{'principal_type': 'anyone', 'principal_id': '*', 'permission': 'read'}]},
        )
    )
    edited = {**FIRST, 'content': 'Phobos is the larger Martian moon.'}
    updated = chat(LINEAR['title'], 'first', ROOT, edited)
    read_json(owner.post(f'{source}/messages/first', json={'content': edited['content']}))
    assert_chat(read_json(owner.get(source)), updated)

    path = f'{CHATS}/share/{token}'
    snapshot = read_json(anonymous.get(path))
    assert snapshot['write_access'] is False
    assert_chat(snapshot, LINEAR)

    refreshed = read_json(owner.post(f'{source}/share'))
    assert refreshed['share_id'] == token
    assert_chat(read_json(anonymous.get(path)), updated)


def upload_chat_file(page, settings, archive):
    with page.expect_response(f'**{CHATS}/import') as import_response:
        with page.expect_file_chooser() as chooser:
            settings.get_by_role('button', name='Import Chats', exact=True).click()
        chooser.value.set_files(archive)
    assert import_response.value.ok, import_response.value.text()
    return import_response.value.json()


def test_upgraded_chat_in_browser(chat_server, owner, tmp_path):
    require_browser = os.getenv('REQUIRE_BROWSER_TESTS') == '1'
    if require_browser:
        from playwright import sync_api as playwright
    else:
        playwright = pytest.importorskip('playwright.sync_api')
    if not (BACKEND.parent / 'build' / 'index.html').is_file():
        message = 'Run npm run build to exercise the browser entry points'
        if require_browser:
            pytest.fail(message)
        pytest.skip(message)

    # Keep this case independent of the API export test.
    read_json(owner.post(f'{CHATS}/branched', json={'chat': {}, 'variables': VARIABLES}))

    with playwright.sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        page = browser.new_page(locale='en-US', accept_downloads=True)
        expect = playwright.expect

        page.goto(f'{chat_server}/auth?redirect=%2Fc%2Fbranched')
        page.get_by_placeholder('Enter Your Email').fill(OWNER_EMAIL)
        page.get_by_placeholder('Enter Your Password').fill(PASSWORD)
        page.get_by_role('button', name='Sign in', exact=True).click()
        expect(page).to_have_url(f'{chat_server}/c/branched')
        expect(page.get_by_text(FIRST['content'], exact=True)).to_be_visible()
        page.get_by_role('button', name='Previous message').click()
        expect(page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()

        with page.expect_response(f'{chat_server}{CHATS}/branched/fork') as fork_response:
            page.get_by_role('button', name='Fork chat', exact=True).click()
        assert fork_response.value.ok
        forked = fork_response.value.json()
        fork_url = f'{chat_server}/c/{forked["id"]}'
        expect(page).to_have_url(fork_url)
        expect(page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()
        expect(page.get_by_text(FIRST['content'], exact=True)).to_have_count(0)

        page.goto(f'{fork_url}?settings=data_controls')
        settings = page.get_by_role('dialog', name='Settings')
        settings.get_by_role('tab', name='Data Controls', exact=True).click()
        with page.expect_download() as download:
            settings.get_by_role('button', name='Export Chats', exact=True).click()
        archive = tmp_path / download.value.suggested_filename
        download.value.save_as(archive)
        exported = {row['id']: row for row in json.loads(archive.read_text())}
        assert_branched_metadata(exported['branched'])

        imported = dict(zip(exported, upload_chat_file(page, settings, archive), strict=True))
        for source_id, expected in (('branched', BRANCHED), ('saved-clone', SAVED_CLONE), (forked['id'], FORK)):
            assert_chat(exported[source_id], expected)
            imported_id = imported[source_id]['id']
            assert imported_id not in exported
            reopened = read_json(owner.get(f'{CHATS}/{imported_id}'))
            assert_chat(reopened, expected)
            if source_id == 'branched':
                assert_branched_metadata(reopened)

        legacy_archive = tmp_path / 'legacy-chats.json'
        legacy_archive.write_text(json.dumps([LEGACY_IMPORT]))
        [legacy_imported] = upload_chat_file(page, settings, legacy_archive)
        reopened = read_json(owner.get(f'{CHATS}/{legacy_imported["id"]}'))
        assert_chat(reopened, {**LINEAR, 'title': LEGACY_IMPORT['title']})

        page.goto(f'{chat_server}/c/{imported[forked["id"]]["id"]}')
        expect(page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()
        expect(page.get_by_text(FIRST['content'], exact=True)).to_have_count(0)

        page.get_by_role('button', name='Chat actions', exact=True).click()
        page.get_by_role('menuitem', name='Share', exact=True).click()
        share = page.get_by_role('dialog', name='Share Chat')
        share.get_by_role('button', name='Copy Link', exact=True).click()
        link = share.locator('a[href^="/s/"]')
        expect(link).to_be_visible()
        with page.expect_popup() as popup:
            link.click()
        shared_page = popup.value
        expect(shared_page).to_have_url(f'{chat_server}{link.get_attribute("href")}')
        expect(shared_page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()
        expect(shared_page.get_by_text(FIRST['content'], exact=True)).to_have_count(0)
        # Use a fresh graph so the export and migration fixtures stay editable.
        chat_id = read_json(owner.post(f'{CHATS}/new', json={'chat': BRANCHED}))['id']
        page.goto(f'{chat_server}/c/{chat_id}')
        page.get_by_role('button', name='Previous message').click()
        expect(page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()
        page.get_by_role('button', name='Merge branches', exact=True).click()
        page.get_by_label('Second branch').select_option('first')
        page.get_by_label('Merge prompt').fill('Compare the moons.')
        page.route(f'**/chats/{chat_id}/merge', lambda route: route.fulfill(status=409), times=1)
        page.get_by_role('button', name='Save merge').click()
        dialog = page.get_by_role('dialog', name='Merge branches')
        expect(dialog.get_by_role('alert')).to_contain_text('Reload the chat')
        dialog.get_by_role('button', name='Close', exact=True).click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_text(ALTERNATE['content'], exact=True)).to_be_visible()
        page.get_by_role('button', name='Merge branches', exact=True).click()
        page.get_by_label('Second branch').select_option('first')
        page.get_by_label('Merge prompt').fill('Compare the moons.')
        page.get_by_role('button', name='Save merge').click()
        expect(page.get_by_text('Compare the moons.', exact=True)).to_be_visible()
        for reload in (False, True):
            if reload:
                page.reload()
            expect(page.get_by_role('button', name='View source 1')).to_be_visible()
            expect(page.locator('#message-input-container')).to_have_js_property('inert', True)
            expect(page.get_by_role('button', name='Stop', exact=True, include_hidden=True)).to_have_count(0)
        # Hold a source read open so keyboard dismissal cannot race a fast response.
        pending = []
        page.route(f'**/chats/{chat_id}/merge/*/sources', lambda route: pending.append(route), times=1)
        page.get_by_role('button', name='View source 1').click()
        dialog = page.get_by_role('dialog', name='Source path')
        expect(dialog.get_by_role('button', name='Close', exact=True)).to_be_focused()
        page.keyboard.press('Escape')
        expect(dialog).to_have_count(0)
        assert len(pending) == 1
        pending[0].abort()
        for index, tip in enumerate([ALTERNATE, FIRST], 1):
            page.get_by_role('button', name=f'View source {index}').click()
            dialog = page.get_by_role('dialog', name='Source path')
            expect(dialog.get_by_text(ROOT['content'], exact=True)).to_be_visible()
            expect(dialog.get_by_text(tip['content'], exact=True)).to_be_visible()
            dialog.get_by_role('button', name='Close', exact=True).click()
            expect(dialog).to_have_count(0)
        browser.close()


def test_merge_and_legacy_save(owner, reader):
    path = f'{CHATS}/{read_json(owner.post(f"{CHATS}/new", json={"chat": BRANCHED}))["id"]}'
    merge = {'parent_ids': ['alternate', 'first'], 'prompt': 'Compare the answers.'}
    before = read_json(owner.get(path))['chat']['history']
    assert reader.post(f'{path}/merge', json=merge).status_code == 404
    for ids in [['first', 'first'], ['alternate', 'missing'], ['question', 'alternate']]:
        assert owner.post(f'{path}/merge', json={**merge, 'parent_ids': ids}).status_code == 409
    assert read_json(owner.get(path))['chat']['history'] == before

    result = read_json(owner.post(f'{path}/merge', json=merge))['chat']['history']
    assert read_json(owner.get(path))['chat']['history'] == result
    messages = result['messages']
    mid = result['currentId']
    turn = messages[mid]
    sources = f'{path}/merge/{mid}/sources'
    assert reader.get(sources).status_code == 404
    assert owner.get(f'{path}/merge/first/sources').status_code == 409
    paths = read_json(owner.get(sources))
    assert [[m['id'] for m in branch] for branch in paths] == [['question', 'alternate'], ['question', 'first']]
    assert paths[1][-1] == {'id': 'first', 'role': 'assistant', 'content': FIRST['content']}
    assert turn['role'] == 'user' and turn['content'] == merge['prompt']
    assert turn['parentId'] == 'alternate'
    assert messages['alternate']['childrenIds'] == [mid]
    assert messages['first']['childrenIds'] == []
    assert turn['mergeParents'] == [
        {'id': head, 'revision': messages[head]['mergeRevision']} for head in merge['parent_ids']
    ]
    assert owner.post(f'{path}/merge', json=merge).status_code == 409
    assert owner.post(f'{path}/messages/question', json={'content': 'Changed'}).status_code == 409
    assert owner.delete(f'{path}/messages/first').status_code == 409
    assert read_json(owner.get(path))['chat']['history'] == result

    forged = json.loads(json.dumps(result))
    forged['messages'][mid]['mergeParents'][1]['id'] = mid
    assert owner.post(path, json={'chat': {'history': forged}}).status_code == 409
    assert read_json(owner.get(path))['chat']['history'] == result

    legacy = json.loads(json.dumps(result))
    for item in legacy['messages'].values():
        item.pop('mergeRevision', None)
        item.pop('mergeParents', None)
    saved = read_json(owner.post(path, json={'chat': {'history': legacy}}))
    assert saved['chat']['history']['messages'][mid]['mergeParents'] == turn['mergeParents']
    assert read_json(owner.get(path))['chat']['history']['messages'][mid]['mergeParents'] == turn['mergeParents']


@pytest.mark.parametrize(
    'change', [{'done': False}, {'parentId': None}, {'parentId': 'missing'}, {'files': [{'id': 'deleted'}]}]
)
def test_invalid_merge_rolls_back(owner, change):
    source = chat('Invalid heads', 'first', ROOT, FIRST, {**ALTERNATE, **change})
    path = f'{CHATS}/{read_json(owner.post(f"{CHATS}/new", json={"chat": source}))["id"]}'
    before = read_json(owner.get(path))['chat']['history']
    response = owner.post(f'{path}/merge', json={'parent_ids': ['first', 'alternate'], 'prompt': 'Compare'})
    assert response.status_code == 409
    assert read_json(owner.get(path))['chat']['history'] == before


def test_merge_rejects_cyclic_ancestry(owner):
    loop = message('loop', 'user', 'cycle', parent='question')
    source = chat('Cycle', 'first', {**ROOT, 'parentId': 'loop'}, loop, FIRST, ALTERNATE)
    created = read_json(owner.post(f'{CHATS}/new', json={'chat': source}))
    path = f'{CHATS}/{created["id"]}'
    before = read_json(owner.get(path))['chat']['history']
    assert (
        owner.post(f'{path}/merge', json={'parent_ids': ['first', 'alternate'], 'prompt': 'Compare'}).status_code == 409
    )
    assert read_json(owner.get(path))['chat']['history'] == before


def test_concurrent_merge_uses_heads_once(owner):
    from concurrent.futures import ThreadPoolExecutor

    created = read_json(owner.post(f'{CHATS}/new', json={'chat': BRANCHED}))
    path = f'{CHATS}/{created["id"]}'
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [
            pool.submit(owner.post, f'{path}/merge', json={'parent_ids': ['first', 'alternate'], 'prompt': 'Compare'})
            for _ in range(2)
        ]
    assert sorted(request.result().status_code for request in requests) == [200, 409]
    history = read_json(owner.get(path))['chat']['history']
    assert len(history['messages']) == 4
    assert history['messages'][history['currentId']]['parentId'] == 'first'


def merge_graph(history):
    # API responses may enrich user messages with author profiles that exports omit.
    fields = ('id', 'role', 'content', 'parentId', 'childrenIds', 'mergeRevision', 'mergeParents', 'timestamp', 'files')
    return history['currentId'], {
        key: {field: item.get(field) for field in fields} for key, item in history['messages'].items()
    }


def test_migrated_merge_graph_after_restart(tmp_path):
    # Isolate this database from browser import tests. Server-issued pins cannot be imported into another chat.
    env = legacy_workspace(tmp_path)
    path = f'{CHATS}/journey'
    journey = chat(
        'Day trip',
        'rail-answer',
        message('start', 'user', 'Suggest a day trip.', children=['city']),
        message('city', 'assistant', 'From where?', 'start', ['rail', 'bike']),
        message('rail', 'user', 'Paris by rail', 'city', ['rail-answer']),
        message('rail-answer', 'assistant', 'Rouen', 'rail'),
        message('bike', 'user', 'Paris by bike', 'city', ['bike-answer']),
        message('bike-answer', 'assistant', 'Versailles', 'bike'),
    )
    with closing(sqlite3.connect(tmp_path / 'webui.db')) as db, db:
        db.execute(
            'INSERT INTO chat (id, user_id, title, chat, created_at, updated_at, archived, pinned, meta) '
            "VALUES (?, ?, ?, ?, ?, ?, 0, 0, '{}')",
            ('journey', OWNER, journey['title'], json.dumps(journey), TIMESTAMP, UPDATED_AT),
        )

    with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False) as owner:
        sign_in(owner, OWNER_EMAIL, OWNER)
        assert_chat(read_json(owner.get(path)), journey)
        # Choose the second sibling first. Neither timestamps nor child order determines merge order.
        heads = ['bike-answer', 'rail-answer']
        prompt = 'Compare the travel times.'
        merged = read_json(owner.post(f'{path}/merge', json={'parent_ids': heads, 'prompt': prompt}))
        graph = merged['chat']['history']
        mid = graph['currentId']
        nodes = graph['messages']
        originals = journey['history']['messages']
        assert set(nodes) == set(originals) | {mid}
        assert len({nodes[key]['mergeRevision'] for key in originals}) == len(originals)
        for key, source in originals.items():
            for field, value in source.items():
                assert nodes[key].get(field) == ([mid] if key == heads[0] and field == 'childrenIds' else value)
        assert nodes[mid]['parentId'] == heads[0]
        assert nodes[mid]['content'] == prompt
        assert nodes[mid]['mergeParents'] == [{'id': key, 'revision': nodes[key]['mergeRevision']} for key in heads]

    with (
        run_server(tmp_path, env) as url,
        httpx.Client(base_url=url, trust_env=False) as owner,
        httpx.Client(base_url=url, trust_env=False) as reader,
    ):
        sign_in(owner, OWNER_EMAIL, OWNER)
        sign_in(reader, READER_EMAIL, READER)
        reopened = read_json(owner.get(path))
        assert reopened['chat']['history'] == graph
        assert reopened['current_message_id'] == mid
        archive = owner.get(f'{CHATS}/all').raise_for_status()
        exported = next(row for row in map(json.loads, archive.iter_lines()) if row['id'] == 'journey')
        assert merge_graph(exported['chat']['history']) == merge_graph(graph)
        assert reader.get(path).status_code == 401
        private_export = reader.get(f'{CHATS}/all').raise_for_status()
        assert all(row['id'] != 'journey' for row in map(json.loads, private_export.iter_lines()))
        for value in ['Rouen', 'Versailles', nodes[heads[1]]['mergeRevision']]:
            assert value not in private_export.text

        share = read_json(owner.post(f'{path}/share'))['share_id']
        snapshot = f'{CHATS}/share/{share}'
        access = f'{CHATS}/shared/journey/access/update'
        assert reader.get(snapshot).status_code == 401
        grants = [{'principal_type': 'user', 'principal_id': READER, 'permission': 'read'}]
        read_json(owner.post(access, json={'access_grants': grants}))
        shared = read_json(reader.get(snapshot))
        assert shared['write_access'] is False
        assert merge_graph(shared['chat']['history']) == merge_graph(graph)
        read_json(owner.post(access, json={'access_grants': []}))
        denied = reader.get(snapshot)
        assert denied.status_code in (401, 403, 404)
        assert 'Rouen' not in denied.text and 'Versailles' not in denied.text
        assert read_json(owner.get(path))['chat']['history'] == graph


def test_secondary_branch_cannot_grant_access_to_another_owners_file(owner, reader):
    upload = read_json(
        owner.post('/api/v1/files/?process=false', files={'file': ('private.txt', b'Private source', 'text/plain')})
    )
    attachment = {'type': 'file', 'id': upload['id'], 'name': 'private.txt'}
    data = chat(
        'Restricted source',
        'first',
        {**ROOT, 'childrenIds': ['first', 'alternate']},
        FIRST,
        {**ALTERNATE, 'files': [attachment]},
    )
    record = read_json(reader.post(f'{CHATS}/new', json={'chat': data}))
    path = f'{CHATS}/{record["id"]}'
    before = read_json(reader.get(path))['chat']['history']
    assert before['messages']['alternate']['files'] == [attachment]
    response = reader.post(f'{path}/merge', json={'parent_ids': ['first', 'alternate'], 'prompt': 'Compare'})
    assert response.status_code == 409
    assert upload['id'] not in response.text and 'Private source' not in response.text
    assert read_json(reader.get(path))['chat']['history'] == before
    assert reader.get(f'/api/v1/files/{upload["id"]}/content').status_code == 404


def test_recheck_source_attachment_when_opening_saved_merge(owner):
    file = read_json(
        owner.post('/api/v1/files/?process=false', files={'file': ('source.txt', b'Source', 'text/plain')})
    )
    data = chat(
        'Pinned source',
        'first',
        {**ROOT, 'childrenIds': ['first', 'alternate']},
        FIRST,
        {**ALTERNATE, 'files': [{'type': 'file', 'id': file['id'], 'name': 'source.txt'}]},
    )
    record = read_json(owner.post(f'{CHATS}/new', json={'chat': data}))
    path = f'{CHATS}/{record["id"]}/merge'
    result = read_json(owner.post(path, json={'parent_ids': ['first', 'alternate'], 'prompt': 'Compare'}))
    sources = f'{path}/{result["chat"]["history"]["currentId"]}/sources'
    assert read_json(owner.get(sources))[1][-1]['content'] == ALTERNATE['content']
    owner.delete(f'/api/v1/files/{file["id"]}').raise_for_status()
    denied = owner.get(sources)
    assert denied.status_code == 409
    assert ALTERNATE['content'] not in denied.text and file['id'] not in denied.text
