"""Continue a web chat from a separate native client against a loopback model."""

import base64
import hashlib
import json
import os
import queue
import secrets
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
import socketio

from webui_server import BACKEND, run_server, server_env

MODEL = 'editor-fixture'
SECOND_MODEL = 'editor-second-fixture'
CHATS = '/api/v1/chats'
SESSIONS = '/api/v1/auths/sessions'


@contextmanager
def provider(received=None):
    release = threading.Event()

    class Model(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        'data': [
                            {'id': model, 'object': 'model', 'owned_by': 'fixture'} for model in (MODEL, SECOND_MODEL)
                        ]
                    }
                ).encode()
            )

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if received is not None:
                received.append(body)
            prompt = body['messages'][-1]['content']
            if any(message.get('content') == 'Race continuation' for message in body['messages']):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                if any(message.get('role') == 'assistant' for message in body['messages']):
                    delta = {'choices': [{'index': 0, 'delta': {'content': ' Continued'}}]}
                    self.wfile.write(f'data: {json.dumps(delta)}\n\n'.encode())
                    release.wait(20)
                else:
                    delta = {'choices': [{'index': 0, 'delta': {'content': 'Partial checkpoint'}}]}
                    error = {'error': {'code': 'rate_limit_exceeded', 'message': 'Provider stream failed'}}
                    for frame in (delta, error):
                        self.wfile.write(f'data: {json.dumps(frame)}\n\n'.encode())
                self.wfile.write(b'data: [DONE]\n\n')
                return
            if prompt in ('Retry after delay', 'Retry after date', 'Malformed retry time'):
                retry_after = {
                    'Retry after delay': '120',
                    'Retry after date': 'Fri, 01 Jan 2100 00:00:00 GMT',
                    'Malformed retry time': '-1',
                }[prompt]
                self.send_response(429)
                self.send_header('Retry-After', retry_after)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                error = {'message': 'Provider rate limit'}
                if prompt == 'Retry after date':
                    error['code'] = 'insufficient_quota'
                self.wfile.write(json.dumps({'error': error}).encode())
                return
            if prompt in ('Stream rate limit', 'Stream quota limit', 'Stream unrelated error'):
                code = {
                    'Stream rate limit': 'rate_limit_exceeded',
                    'Stream quota limit': 'insufficient_quota',
                    'Stream unrelated error': 'service_unavailable',
                }[prompt]
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                delta = {'choices': [{'index': 0, 'delta': {'content': 'Before the error'}}]}
                self.wfile.write(f'data: {json.dumps(delta)}\n\n'.encode())
                error = {'error': {'code': code, 'message': 'Provider stream failed', 'provider_model_id': 'untrusted'}}
                self.wfile.write(f'data: {json.dumps(error)}\n\n'.encode())
                self.wfile.write(b'data: [DONE]\n\n')
                return
            if prompt == 'Editor question':
                prior = [message['content'] for message in body['messages'][:-1]]
                if 'Browser question' not in prior or 'Browser response.' not in prior:
                    self.send_error(400, 'Missing browser context')
                    return
            answer = {
                'Browser question': 'Browser response',
                'Editor question': 'Editor response',
                'Stop here': 'Partial response',
            }.get(str(prompt), 'Fixture')
            self.send_response(200)
            if not body.get('stream'):
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(
                    json.dumps({'choices': [{'message': {'role': 'assistant', 'content': 'Fixture'}}]}).encode()
                )
                return
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for word in [answer, '.'] if prompt == 'Stop here' else [answer, '.', '']:
                chunk = {
                    'model': MODEL,
                    'choices': [{'index': 0, 'delta': {'content': word}, 'finish_reason': None if word else 'stop'}],
                }
                self.wfile.write(f'data: {json.dumps(chunk)}\n\n'.encode())
            if prompt == 'Stop here':
                release.wait(30)
                return
            self.wfile.write(b'data: [DONE]\n\n')

    with ThreadingHTTPServer(('127.0.0.1', 0), Model) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1'
        finally:
            release.set()
            server.shutdown()
            thread.join()


def authorize(editor, page):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    redirect = 'http://127.0.0.1:54321/callback'
    state = secrets.token_hex(16)
    req = {'name': 'Editor fixture', 'state': state, 'redirect_uri': redirect, 'code_challenge': challenge}
    sid = editor.post(f'{SESSIONS}/requests', json=req).raise_for_status().json()['session_id']
    approved = page.request.post(f'{SESSIONS}/{sid}/authorize')
    assert approved.ok, approved.text()
    params = parse_qs(urlsplit(approved.json()['redirect_uri']).query)
    assert params['state'] == [state]
    exchange = {'session_id': sid, 'code': params['code'][0], 'code_verifier': verifier, 'redirect_uri': redirect}
    return editor.post(f'{SESSIONS}/exchange', json=exchange).raise_for_status().json()['token']


def send(editor, socket, chat_id, parent, text, *, model=MODEL):
    user_id, reply_id = str(uuid4()), str(uuid4())
    message = {
        'id': user_id,
        'role': 'user',
        'content': text,
        'parentId': parent,
        'childrenIds': [reply_id],
        'models': [model],
        'timestamp': int(time.time()),
    }
    payload = {
        'chat_id': chat_id,
        'session_id': socket.get_sid(),
        'model': model,
        'stream': True,
        'id': reply_id,
        'user_message': message,
        'parent_id': parent,
        'messages': [{'role': 'user', 'content': text}],
    }
    result = editor.post('/api/chat/completions', json=payload).raise_for_status().json()
    assert result['chat_id'] == chat_id and result['run_ids']
    return user_id, reply_id, result['run_ids']


@contextmanager
def connect(url, token):
    socket = socketio.Client(reconnection=False)
    events = queue.Queue()
    socket.on('events', events.put)
    socket.connect(url, socketio_path='ws/socket.io', transports=['websocket'], auth={'token': token})
    try:
        yield socket, events
    finally:
        socket.disconnect()


def wait_event(events, chat_id, reply_id, kind):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            item = events.get(timeout=0.5)
        except queue.Empty:
            continue
        if item.get('chat_id') != chat_id or item.get('message_id') != reply_id:
            continue
        event = item['data']
        data = event.get('data') or {}
        if event['type'] == kind and (
            kind != 'response:completion' or data.get('type') == 'response.output_text.delta'
        ):
            return data
    pytest.fail(f'Missing {kind} for {reply_id}')


def test_editor_chat(tmp_path):
    if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
        from playwright import sync_api as playwright
    else:
        playwright = pytest.importorskip('playwright.sync_api')
        if not (BACKEND.parent / 'build' / 'index.html').is_file():
            pytest.skip('Build the frontend first')
    email = 'owner@example.test'
    password = secrets.token_urlsafe(24)
    with provider() as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': email,
            'WEBUI_ADMIN_PASSWORD': password,
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'DEFAULT_MODELS': MODEL,
        }
        with (
            run_server(tmp_path, env) as url,
            playwright.sync_playwright() as runner,
            httpx.Client(base_url=url, trust_env=False, timeout=15) as editor,
        ):
            browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(base_url=url, locale='en-US')
            page.goto('/auth')
            page.get_by_placeholder('Enter Your Email').fill(email)
            page.get_by_placeholder('Enter Your Password').fill(password)
            page.get_by_role('button', name='Sign in', exact=True).click()
            page.locator('#chat-input').wait_for()
            page.keyboard.press('Escape')
            page.locator('#chat-input').fill('Browser question')
            page.locator('#chat-input').press('Enter')
            playwright.expect(page.get_by_text('Browser response.', exact=True)).to_be_visible(timeout=15000)
            chat_id = urlsplit(page.url).path.split('/')[-1]
            token = authorize(editor, page)
            headers = {'Authorization': f'Bearer {token}'}
            editor.headers.update(headers)
            assert chat_id in [row['id'] for row in editor.get(f'{CHATS}/list').raise_for_status().json()]
            path = f'{CHATS}/{chat_id}'
            history = editor.get(path).raise_for_status().json()['chat']['history']
            with connect(url, token) as (socket, events):
                uid, rid, _ = send(editor, socket, chat_id, history['currentId'], 'Editor question')
                assert wait_event(events, chat_id, rid, 'response:completion')['delta'] == 'Editor response'
                playwright.expect(page.get_by_text('Editor response.', exact=True)).to_be_visible(timeout=15000)
                page.reload()
                playwright.expect(page).to_have_url(f'{url}/c/{chat_id}')
                playwright.expect(page.get_by_text('Editor response.', exact=True)).to_be_visible()
                second, partial, runs = send(editor, socket, chat_id, rid, 'Stop here')
                assert wait_event(events, chat_id, partial, 'response:completion')['delta'] == 'Partial response'

            with (
                connect(url, token) as (_, events),
                httpx.Client(base_url=url, trust_env=False, headers=headers) as fresh,
            ):
                assert fresh.get(f'{path}/runs').raise_for_status().json()['run_ids'] == runs
                assert fresh.post(f'{path}/runs/cancel').raise_for_status().json()['status']
                wait_event(events, chat_id, partial, 'chat:runs:cancel')
                assert not fresh.get(f'{path}/runs').raise_for_status().json()['run_ids']
                saved = fresh.get(path).raise_for_status().json()['chat']['history']
                messages = saved['messages']
                assert saved['currentId'] == partial
                assert set(messages) == set(history['messages']) | {uid, rid, second, partial}
                assert messages[uid]['parentId'] == history['currentId']
                assert messages[rid]['parentId'] == uid
                assert messages[second]['parentId'] == rid
                assert messages[partial]['parentId'] == second
                assert messages[partial]['done']
                assert 'Partial response' in json.dumps(messages[partial]['output'])
            browser.close()


def test_provider_retry_time_survives_reconnect(tmp_path):
    credentials = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    received = []
    with provider(received) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': credentials['email'],
            'WEBUI_ADMIN_PASSWORD': credentials['password'],
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'OPENAI_API_CONFIGS': json.dumps({'0': {'quota_pool': 'fixture-subscription'}}),
            'DEFAULT_MODELS': MODEL,
        }
        with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False, timeout=15) as client:
            token = client.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()['token']
            client.headers['Authorization'] = f'Bearer {token}'
            router_id = 'editor-router-fixture'
            client.post(
                '/api/v1/configs/router_models',
                json={
                    'ROUTER_MODELS': [
                        {'id': router_id, 'name': 'Editor router', 'meta': {'routes': [{'model_id': MODEL}]}}
                    ]
                },
            ).raise_for_status()
            models = client.get('/api/models', params={'refresh': True}).raise_for_status().json()['data']
            assert router_id in {model['id'] for model in models}
            expected = {}
            with connect(url, token) as (socket, events):
                for text in ('Retry after delay', 'Retry after date', 'Malformed retry time'):
                    model = router_id if text == 'Retry after date' else MODEL
                    chat_id = (
                        client.post(f'{CHATS}/new', json={'chat': {'models': [model]}}).raise_for_status().json()['id']
                    )
                    started = time.time()
                    _, reply_id, _ = send(client, socket, chat_id, None, text, model=model)
                    data = wait_event(events, chat_id, reply_id, 'chat:message:error')
                    assert data['done']
                    error = data['error']
                    assert error['content'] == 'Provider rate limit'
                    assert error['provider_model_id'] == MODEL
                    assert error['provider_limit'] == (
                        'quota_exhausted' if text == 'Retry after date' else 'rate_limit'
                    )
                    if text == 'Retry after delay':
                        assert 'provider_quota_pool' not in error
                        assert started + 120 <= error['retry_at'] <= time.time() + 121
                        continuation = {
                            'model': MODEL,
                            'messages': [],
                            'stream': True,
                            'chat_id': chat_id,
                            'id': reply_id,
                            'assistant_message_id': reply_id,
                        }
                        for session in ({}, {'session_id': socket.get_sid()}):
                            blocked = client.post('/api/chat/completions', json=continuation | session)
                            assert blocked.status_code == 429
                            detail = blocked.json()['detail']
                            assert detail['code'] == 'reply_provider_cooldown'
                            assert detail['retry_at'] == error['retry_at']
                        client.post(
                            '/api/chat/completions',
                            json=continuation | {'model': SECOND_MODEL, 'session_id': socket.get_sid()},
                        ).raise_for_status()
                        second_error = wait_event(events, chat_id, reply_id, 'chat:message:error')['error']
                        assert second_error['provider_model_id'] == SECOND_MODEL

                        # The new provider error must not discard the first model's deadline.
                        with httpx.Client(base_url=url, trust_env=False, headers=client.headers) as fresh:
                            blocked = fresh.post('/api/chat/completions', json=continuation)
                            assert blocked.status_code == 429
                            assert blocked.json()['detail']['retry_at'] == error['retry_at']
                        error = second_error
                    elif text == 'Retry after date':
                        assert error['retry_at'] == 4102444800
                        assert error['provider_quota_pool'] == 'fixture-subscription'
                        continuation = {
                            'model': router_id,
                            'messages': [],
                            'stream': True,
                            'chat_id': chat_id,
                            'id': reply_id,
                            'assistant_message_id': reply_id,
                        }
                        client.post(
                            '/api/chat/completions', json=continuation | {'session_id': socket.get_sid()}
                        ).raise_for_status()
                        routed_limit = wait_event(events, chat_id, reply_id, 'chat:message:error')
                        assert routed_limit['done']
                        assert routed_limit['error'] == error

                        blocked = client.post('/api/chat/completions', json=continuation)
                        assert blocked.status_code == 429
                        assert blocked.json()['detail']['code'] == 'reply_provider_cooldown'
                        assert blocked.json()['detail']['retry_at'] == error['retry_at']
                        same_pool = client.post('/api/chat/completions', json=continuation | {'model': SECOND_MODEL})
                        assert same_pool.status_code == 429
                        assert same_pool.json()['detail']['code'] == 'reply_provider_cooldown'
                        assert same_pool.json()['detail']['retry_at'] == error['retry_at']
                    else:
                        assert 'retry_at' not in error
                    expected[chat_id, reply_id] = error
            with httpx.Client(base_url=url, trust_env=False, headers=client.headers) as fresh:
                for (chat_id, reply_id), error in expected.items():
                    history = fresh.get(f'{CHATS}/{chat_id}').raise_for_status().json()['chat']['history']
                    assert history['messages'][reply_id]['error'] == error
            assert [item['model'] for item in received if item['messages'][-1]['content'] == 'Retry after delay'] == [
                MODEL,
                SECOND_MODEL,
            ]
            for text in ('Retry after date', 'Malformed retry time'):
                assert sum(item['messages'][-1]['content'] == text for item in received) == 1


def test_stream_limit_classification_preserves_partial_reply(tmp_path):
    credentials = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    received = []
    with provider(received) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': credentials['email'],
            'WEBUI_ADMIN_PASSWORD': credentials['password'],
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'DEFAULT_MODELS': MODEL,
        }
        with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False, timeout=15) as client:
            token = client.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()['token']
            client.headers['Authorization'] = f'Bearer {token}'
            for prompt, expected in (
                ('Stream rate limit', 'rate_limit'),
                ('Stream quota limit', 'quota_exhausted'),
                ('Stream unrelated error', None),
            ):
                chat_id = (
                    client.post(f'{CHATS}/new', json={'chat': {'models': [MODEL]}}).raise_for_status().json()['id']
                )
                with connect(url, token) as (socket, events):
                    _, reply_id, _ = send(client, socket, chat_id, None, prompt)
                    assert wait_event(events, chat_id, reply_id, 'response:completion')['delta'] == 'Before the error'
                    for _ in range(10):
                        data = wait_event(events, chat_id, reply_id, 'chat:completion')
                        if data.get('error'):
                            assert data['error']['message'] == 'Provider stream failed'
                            assert data['error'].get('provider_limit') == expected
                            assert data['error'].get('provider_model_id') == (MODEL if expected else None)
                            break
                    else:
                        pytest.fail('Stream error was not emitted')
                path = f'{CHATS}/{chat_id}'
                for _ in range(30):
                    messages = client.get(path).raise_for_status().json()['chat']['history']['messages']
                    reply = messages[reply_id]
                    if reply.get('done'):
                        break
                    time.sleep(0.1)
                assert reply['done']
                assert 'Before the error' in json.dumps(reply['output'])
                assert reply['error']['content']['message'] == 'Provider stream failed'
                assert reply['error'].get('provider_limit') == expected
                assert reply['error'].get('provider_model_id') == (MODEL if expected else None)
                assert sum(item['messages'][-1]['content'] == prompt for item in received) == 1


@pytest.mark.parametrize('interrupted', [False, True])
def test_only_one_client_can_continue_a_failed_reply(tmp_path, interrupted):
    credentials = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    received = []
    with provider(received) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': credentials['email'],
            'WEBUI_ADMIN_PASSWORD': credentials['password'],
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'DEFAULT_MODELS': MODEL,
        }
        with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False, timeout=15) as owner:
            token = owner.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()['token']
            owner.headers['Authorization'] = f'Bearer {token}'
            chat_id = owner.post(f'{CHATS}/new', json={'chat': {'models': [MODEL]}}).raise_for_status().json()['id']
            path = f'{CHATS}/{chat_id}'
            with connect(url, token) as (first, events), connect(url, token) as (second, _):
                _, reply_id, _ = send(owner, first, chat_id, None, 'Race continuation')
                for _ in range(10):
                    data = wait_event(events, chat_id, reply_id, 'chat:completion')
                    if data.get('done'):
                        break
                else:
                    pytest.fail('Failed reply did not finish')
                messages = owner.get(path).raise_for_status().json()['chat']['history']['messages']
                assert messages[reply_id]['error']['provider_limit'] == 'rate_limit'
                if interrupted:
                    # Model a previous worker that stopped without finalizing the saved row.
                    with closing(sqlite3.connect(tmp_path / 'webui.db')) as db, db:
                        db.execute('UPDATE chat_message SET done = 0 WHERE id = ?', (f'{chat_id}-{reply_id}',))
                    deadline = time.monotonic() + 10
                    while owner.get(f'{path}/runs').raise_for_status().json()['run_ids']:
                        assert time.monotonic() < deadline
                        time.sleep(0.1)

                future_models = ['future-turn-model', MODEL]
                owner.post(path, json={'chat': {'models': future_models}}).raise_for_status()

                def resume(socket):
                    with httpx.Client(base_url=url, trust_env=False, headers=owner.headers, timeout=10) as client:
                        return client.post(
                            '/api/chat/completions',
                            json={
                                'model': MODEL,
                                'messages': [],
                                'stream': True,
                                'chat_id': chat_id,
                                'session_id': socket.get_sid(),
                                'id': reply_id,
                                'assistant_message_id': reply_id,
                            },
                        )

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(resume, (first, second)))
                assert sorted(result.status_code for result in results) == [200, 409]
                blocked = next(result for result in results if result.status_code == 409)
                assert blocked.json()['detail']['code'] == 'reply_in_progress'
                try:
                    # Both sockets subscribe to the same saved chat. The continuation
                    # may emit a leading snapshot before the first text delta.
                    assert wait_event(events, chat_id, reply_id, 'response:completion')['delta'] == ' Continued'
                    assert len(received) == 2
                    assert 'Partial checkpoint' in json.dumps(received[1]['messages'])
                    assert owner.get(path).raise_for_status().json()['chat']['models'] == future_models
                finally:
                    owner.post(f'{path}/runs/cancel').raise_for_status()
