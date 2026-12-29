"""Restart and recover the single-instance SQLite and local upload configuration."""

from contextlib import closing
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
from uuid import uuid4

import httpx

from webui_server import BACKEND, run_server, server_env

CHATS = '/api/v1/chats'
FILES = '/api/v1/files'


def sign_in(client, credentials):
    return client.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()['id']


def check_restored_database(volume, scratch):
    # Import migration scripts in a separate environment. Some initialize the app database.
    heads = subprocess.run(
        [sys.executable, '-m', 'alembic', 'heads'],
        cwd=BACKEND / 'open_webui',
        env=server_env(scratch),
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    expected = {line.split()[0] for line in heads.stdout.splitlines() if '(head)' in line}
    assert expected
    with closing(sqlite3.connect((volume / 'webui.db').as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        assert {row[0] for row in db.execute('SELECT version_num FROM alembic_version')} == expected


def check_mobile_session(url, credentials, chat_id, message, content):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True, locale='en-US')
        page.goto(f'{url}/auth?redirect=%2Fc%2F{chat_id}')
        page.get_by_placeholder('Enter Your Email').fill(credentials['email'])
        page.get_by_placeholder('Enter Your Password').fill(credentials['password'])
        page.get_by_role('button', name='Sign in', exact=True).tap()
        expect(page).to_have_url(f'{url}/c/{chat_id}', timeout=15000)
        expect(page.get_by_text(message['content'], exact=True)).to_be_visible(timeout=15000)
        attachment = message['files'][0]
        expect(page.get_by_text(attachment['name'], exact=True)).to_be_visible()
        response = page.request.get(f'{url}{FILES}/{attachment["id"]}/content')
        assert response.ok and response.body() == content
        browser.close()


def test_restart_and_cold_backup(tmp_path):
    volume = tmp_path / 'data'
    volume.mkdir()
    backup = tmp_path / 'backup'
    credentials = {'email': 'backup@example.test', 'password': secrets.token_urlsafe(24)}
    other = {'email': 'other@example.test', 'password': secrets.token_urlsafe(24)}
    admin = {'email': 'admin@example.test', 'password': secrets.token_urlsafe(24)}
    env = server_env(volume) | {'STORAGE_PROVIDER': 'local'}
    bootstrap = env | {'WEBUI_ADMIN_EMAIL': admin['email'], 'WEBUI_ADMIN_PASSWORD': admin['password']}
    content = secrets.token_bytes(1024)
    message_id = str(uuid4())

    # Keep the fixture's server log outside the data volume. Bootstrap the account only once.
    with run_server(tmp_path, bootstrap) as url, httpx.Client(base_url=url, trust_env=False) as client:
        with httpx.Client(base_url=url, trust_env=False) as setup:
            sign_in(setup, admin)
            for name, account in [('Owner', credentials), ('Other', other)]:
                setup.post('/api/v1/auths/add', json=account | {'name': name, 'role': 'user'}).raise_for_status()
        owner = sign_in(client, credentials)
        file = (
            client.post(f'{FILES}/?process=false', files={'file': ('example.bin', content, 'application/octet-stream')})
            .raise_for_status()
            .json()
        )
        attachment = {'type': 'file', 'id': file['id'], 'name': file['filename']}
        message = {
            'id': message_id,
            'role': 'user',
            'parentId': None,
            'childrenIds': [],
            'content': 'Keep this attachment with the conversation.',
            'files': [attachment],
            'timestamp': 1776000000,
        }
        chat = {
            'title': 'Restart fixture',
            'history': {'currentId': message_id, 'messages': {message_id: message}},
        }
        chat_id = client.post(f'{CHATS}/new', json={'chat': chat}).raise_for_status().json()['id']

    def verify(client):
        assert sign_in(client, credentials) == owner
        record = client.get(f'{CHATS}/{chat_id}').raise_for_status().json()
        assert record['user_id'] == owner
        history = record['chat']['history']
        assert history['currentId'] == message_id
        saved = history['messages'][message_id]
        assert saved['content'] == message['content']
        assert saved['files'] == [attachment]
        file_id = saved['files'][0]['id']
        assert client.get(f'{FILES}/{file_id}/content').raise_for_status().content == content

    # Copy the whole stopped volume so SQLite and its associated files have one recovery point.
    shutil.copytree(volume, backup)
    with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False) as client:
        verify(client)
        later = client.post(f'{CHATS}/new', json={'chat': {'title': 'After backup'}}).raise_for_status().json()['id']
        assert client.get(f'{CHATS}/{later}').raise_for_status().json()['id'] == later

    # Local uploads store absolute paths. Restore to the same mount path with the original volume detached.
    volume.rename(tmp_path / 'detached')
    shutil.copytree(backup, volume)
    scratch = tmp_path / 'migration-check'
    scratch.mkdir()
    check_restored_database(volume, scratch)
    with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False) as client:
        verify(client)
        assert client.get(f'{CHATS}/{later}').status_code in (401, 404)
        archive = client.get(f'{CHATS}/all').raise_for_status()
        ids = {json.loads(line)['id'] for line in archive.iter_lines()}
        assert chat_id in ids and later not in ids

        with httpx.Client(base_url=url, trust_env=False) as visitor:
            assert sign_in(visitor, other) != owner
            assert visitor.get(f'{CHATS}/{chat_id}').status_code in (401, 403, 404)
            assert visitor.get(f'{FILES}/{file["id"]}/content').status_code == 404
        if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
            check_mobile_session(url, credentials, chat_id, message, content)
