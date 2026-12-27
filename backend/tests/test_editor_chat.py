"""Continue a web chat from a separate native client against a loopback model."""

import base64
import hashlib
import json
import os
import secrets
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from chat_client import connect, send, wait_event
from webui_server import BACKEND, run_server, server_env

MODEL = 'editor-fixture'
CHATS = '/api/v1/chats'
SESSIONS = '/api/v1/auths/sessions'


@contextmanager
def provider():
    release = threading.Event()

    class Model(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'data': [{'id': MODEL, 'object': 'model', 'owned_by': 'fixture'}]}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompt = body['messages'][-1]['content']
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
                uid, rid, _ = send(editor, socket, chat_id, history['currentId'], 'Editor question', model=MODEL)
                assert wait_event(events, chat_id, rid, 'response:completion')['delta'] == 'Editor response'
                playwright.expect(page.get_by_text('Editor response.', exact=True)).to_be_visible(timeout=15000)
                page.reload()
                playwright.expect(page).to_have_url(f'{url}/c/{chat_id}')
                playwright.expect(page.get_by_text('Editor response.', exact=True)).to_be_visible()
                second, partial, runs = send(editor, socket, chat_id, rid, 'Stop here', model=MODEL)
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
