"""Credential lifecycle checks with temporary SQLite stores and synthetic credentials."""

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from webui_server import BACKEND, run_server, server_env


def test_local_secret_files(tmp_path):
    paths = [
        '.env',
        '.webui_secret_key',
        '.secrets/provider',
        'client_secret_test.json',
        'credentials.json',
        'token.json',
        'config-1768180402121.json',
    ]
    ignored = subprocess.check_output(['git', 'check-ignore', *paths], cwd=BACKEND.parent, text=True)
    assert ignored.splitlines() == paths

    key = tmp_path / '.webui_secret_key'
    env = {'WEBUI_SECRET_KEY_FILE': str(key), 'PATH': f'{os.path.dirname(sys.executable)}:{os.defpath}'}
    result = subprocess.run(
        ['bash', str(BACKEND / 'start.sh'), '--help'], env=env, capture_output=True, check=True, umask=0o022, timeout=30
    )
    generated = key.read_bytes().strip()
    assert generated and generated not in result.stdout + result.stderr
    assert key.stat().st_mode & 0o777 == 0o600


def test_session_and_connection_logs(tmp_path):
    marker = secrets.token_hex(16)
    email = 'admin@example.test'
    password = f'Fixture-{marker}!'
    env = server_env(tmp_path) | {
        'WEBUI_ADMIN_EMAIL': email,
        'WEBUI_ADMIN_PASSWORD': password,
        'AUDIT_LOG_LEVEL': 'REQUEST_RESPONSE',
        'ENABLE_AUDIT_GET_REQUESTS': 'true',
        'ENABLE_AUDIT_ANONYMOUS_REQUESTS': 'true',
        'ENABLE_AUDIT_STDOUT': 'true',
        'LOG_FORMAT': 'json',
    }
    sessions = '/api/v1/auths/sessions'
    with (
        run_server(tmp_path, env) as url,
        httpx.Client(base_url=url, trust_env=False) as owner,
        httpx.Client(base_url=url, trust_env=False) as editor,
    ):
        login = (
            owner.post('/api/v1/auths/signin', json={'email': email, 'password': password}).raise_for_status().json()
        )
        verifier = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        redirect = 'http://127.0.0.1:54321/callback'
        request = {'name': 'Fixture editor', 'state': marker, 'redirect_uri': redirect, 'code_challenge': challenge}
        session_id = editor.post(f'{sessions}/requests', json=request).raise_for_status().json()['session_id']
        callback = owner.post(f'{sessions}/{session_id}/authorize').raise_for_status().json()['redirect_uri']
        params = parse_qs(urlsplit(callback).query)
        assert params['state'] == [marker]
        code = params['code'][0]
        exchange = {'session_id': session_id, 'code': code, 'code_verifier': verifier, 'redirect_uri': redirect}
        issued = editor.post(f'{sessions}/exchange', json=exchange).raise_for_status().json()
        assert editor.post(f'{sessions}/exchange', json=exchange).status_code == 401
        refresh = {'refresh_token': issued['refresh_token']}
        rotated = editor.post(f'{sessions}/refresh', json=refresh).raise_for_status().json()
        assert rotated['refresh_token'] != issued['refresh_token']
        assert editor.post(f'{sessions}/refresh', json=refresh).status_code == 401
        editor.headers['Authorization'] = f'Bearer {rotated["token"]}'
        assert editor.get('/api/v1/auths/').raise_for_status().json()['id'] == login['id']
        owner.delete(f'{sessions}/{issued["session_id"]}').raise_for_status()
        assert editor.get('/api/v1/auths/').status_code == 401
        assert editor.post(f'{sessions}/refresh', json={'refresh_token': rotated['refresh_token']}).status_code == 401

        for key in [f'first-{marker}', f'replacement-{marker}', '']:
            config = {
                'ENABLE_OPENAI_API': False,
                'OPENAI_API_BASE_URLS': ['https://model.example.test/v1'],
                'OPENAI_API_KEYS': [key],
                'OPENAI_API_CONFIGS': {'0': {'headers': {'X-Custom': key}}},
            }
            owner.post('/openai/config/update', json=config).raise_for_status()
            assert owner.get('/openai/config').raise_for_status().json() == config

        # Neither a custom header nor a validation error echoing its input is safe to capture.
        invalid = {'TOOL_SERVER_CONNECTIONS': [{'headers': {'X-Custom': marker}}]}
        assert owner.post('/api/v1/configs/tool_servers', json=invalid).status_code == 422
        owner.get('/oauth/fixture/callback', params={'code': marker, 'state': marker})
        owner.post(f'/api/v1/channels/webhooks/fixture/{marker}')
        # A regular endpoint should keep successful response bodies and drop error responses.
        owner.get('/ready')
        owner.get('/api/v1/users/', params={'page': marker})

    server = (tmp_path / 'server.log').read_text()
    audit = (tmp_path / 'audit.log').read_text()
    for secret in [
        marker,
        code,
        verifier,
        env['WEBUI_SECRET_KEY'],
        login['token'],
        issued['token'],
        issued['refresh_token'],
        rotated['token'],
        rotated['refresh_token'],
    ]:
        assert secret not in server
        assert secret not in audit
    assert 'GET /oauth/fixture/callback HTTP' in server
    entries = [json.loads(line) for line in audit.splitlines()]
    assert any(entry['request_uri'] == '/ready' and entry['response_object'] for entry in entries)
    assert any(
        entry['request_uri'] == '/api/v1/users/'
        and entry['response_status_code'] == 422
        and not entry['response_object']
        for entry in entries
    )
    for path in [
        '/api/v1/auths/signin',
        f'{sessions}/requests',
        f'{sessions}/exchange',
        '/openai/config/update',
        '/api/v1/configs/tool_servers',
        '/oauth/fixture/callback',
        '/api/v1/channels/webhooks/fixture/********',
    ]:
        logged = [entry for entry in entries if entry['request_uri'] == path]
        assert logged, path
        assert all(
            entry['response_status_code'] and not entry['request_object'] and not entry['response_object']
            for entry in logged
        )


@pytest.mark.asyncio
async def test_integration_grant(tmp_path, monkeypatch, caplog):
    monkeypatch.syspath_prepend(str(BACKEND))
    with patch.dict(os.environ, server_env(tmp_path) | {'ENABLE_DB_MIGRATIONS': 'false'}, clear=True):
        from open_webui.internal.db import engine
        from open_webui.models.oauth_sessions import OAuthSession
        from open_webui.utils import oauth
        from open_webui.utils.headers import get_headers_and_cookies

    assert engine.url.database == str(tmp_path / 'webui.db')
    OAuthSession.__table__.create(engine)
    oauth.Config.__table__.create(engine)

    # A model API key uses its own bearer value. The workspace cookie stays local by default.
    model_key = secrets.token_hex(16)
    request = SimpleNamespace(cookies={'token': secrets.token_hex(16)})
    headers, cookies = await get_headers_and_cookies(request, 'https://model.example.test', model_key)
    assert headers['Authorization'] == f'Bearer {model_key}' and not cookies

    manager = oauth.OAuthClientManager(SimpleNamespace(state=SimpleNamespace(redis=None)))
    provider = 'mcp:fixture'
    client = SimpleNamespace(
        client_id='fixture',
        client_secret=secrets.token_hex(16),
        client_kwargs={},
        load_server_metadata=AsyncMock(return_value={'token_endpoint': 'https://issuer.example.test/token'}),
    )
    manager.clients[provider] = {'client': client, 'client_info': None}
    tokens = {'access_token': secrets.token_hex(16), 'refresh_token': secrets.token_hex(16)}
    session = await oauth.OAuthSessions.create_session('owner', provider, tokens)
    assert session
    assert await manager.get_oauth_token('owner', provider) == tokens
    assert await manager.get_oauth_token('other', provider) is None

    http = MagicMock()
    monkeypatch.setattr(oauth.aiohttp, 'ClientSession', http)
    post = MagicMock()
    http.return_value.__aenter__.return_value.post = post
    response = post.return_value.__aenter__.return_value
    response.status = 200
    new_access = secrets.token_hex(16)
    response.json = AsyncMock(return_value={'access_token': new_access, 'expires_in': 3600})
    renewed = await manager.get_oauth_token('owner', provider, force_refresh=True)
    assert renewed['access_token'] == new_access
    assert renewed['refresh_token'] == tokens['refresh_token']
    assert post.call_args.kwargs['data']['client_secret'] == client.client_secret
    assert post.call_args.kwargs['data']['refresh_token'] == tokens['refresh_token']
    assert (await oauth.OAuthSessions.get_session_by_id(session.id)).token == renewed
    with closing(sqlite3.connect(tmp_path / 'webui.db')) as db:
        (stored,) = db.execute('SELECT token FROM oauth_session WHERE id = ?', (session.id,)).fetchone()
        assert new_access not in stored and tokens['refresh_token'] not in stored

    response.status = 503
    response.raise_for_status = MagicMock(side_effect=oauth.aiohttp.ClientError(client.client_secret))
    assert await manager.get_oauth_token('owner', provider, force_refresh=True) is None
    assert (await oauth.OAuthSessions.get_session_by_id(session.id)).token == renewed

    response.status = 400
    response.text = AsyncMock(return_value=f'invalid_grant: {tokens["refresh_token"]}')
    assert await manager.get_oauth_token('owner', provider, force_refresh=True) is None
    assert await oauth.OAuthSessions.get_session_by_id(session.id) is None
    assert 'HTTP 400' in caplog.text
    for secret in [*tokens.values(), new_access, client.client_secret, model_key]:
        assert secret not in caplog.text
