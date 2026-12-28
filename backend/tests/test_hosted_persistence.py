"""Restart and recover the single-instance SQLite and local upload configuration."""

import json
import secrets
import shutil
from uuid import uuid4

import httpx

from webui_server import run_server, server_env

CHATS = '/api/v1/chats'
FILES = '/api/v1/files'


def sign_in(client, credentials):
    return client.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()['id']


def test_restart_and_cold_backup(tmp_path):
    volume = tmp_path / 'data'
    volume.mkdir()
    backup = tmp_path / 'backup'
    credentials = {'email': 'backup@example.test', 'password': secrets.token_urlsafe(24)}
    env = server_env(volume) | {'STORAGE_PROVIDER': 'local'}
    bootstrap = env | {'WEBUI_ADMIN_EMAIL': credentials['email'], 'WEBUI_ADMIN_PASSWORD': credentials['password']}
    content = secrets.token_bytes(1024)
    message_id = str(uuid4())

    # Keep the fixture's server log outside the data volume. Bootstrap the account only once.
    with run_server(tmp_path, bootstrap) as url, httpx.Client(base_url=url, trust_env=False) as client:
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
    with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False) as client:
        verify(client)
        assert client.get(f'{CHATS}/{later}').status_code in (401, 404)
        archive = client.get(f'{CHATS}/all').raise_for_status()
        ids = {json.loads(line)['id'] for line in archive.iter_lines()}
        assert chat_id in ids and later not in ids
