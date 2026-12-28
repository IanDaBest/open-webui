"""Exercise native Ollama and OpenAI-compatible streaming in the same workspace."""

import json
import secrets
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from chat_client import connect, send, wait_event
from webui_server import run_server, server_env

LOCAL = 'fixture:latest'
REMOTE = 'fixture-cloud'
KEY = 'synthetic-cloud-key'
CHATS = '/api/v1/chats'


@contextmanager
def provider(model, calls):
    local = model == LOCAL
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def authorized(self):
            return self.headers.get('Authorization') == (None if local else f'Bearer {KEY}')

        def do_GET(self):
            if not self.authorized():
                self.send_error(401)
                return
            if local and self.path == '/api/tags':
                body = {'models': [{'model': model, 'name': model, 'digest': 'fixture'}]}
            elif local and self.path == '/api/ps':
                body = {'models': []}
            elif not local and self.path == '/v1/models':
                body = {'data': [{'id': model, 'object': 'model', 'owned_by': 'fixture'}]}
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompts = [m['content'] for m in body['messages'] if m['role'] == 'user']
            calls.append((self.path, body['model'], prompts))
            if not self.authorized():
                self.send_error(401)
                return
            if not body.get('stream') or self.path != ('/api/chat' if local else '/v1/chat/completions'):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-ndjson' if local else 'text/event-stream')
            self.end_headers()
            for index, text in enumerate([model, ' replied.', '']):
                if local:
                    chunk = {'model': model, 'message': {'role': 'assistant', 'content': text}, 'done': not text}
                    wire = json.dumps(chunk) + '\n'
                else:
                    choice = {'index': 0, 'delta': {'content': text}, 'finish_reason': None if text else 'stop'}
                    wire = f'data: {json.dumps({"model": model, "choices": [choice]})}\n\n'
                self.wfile.write(wire.encode())
                self.wfile.flush()
                # The client must see the first delta before we finish the answer.
                if index == 0 and not release.wait(30):
                    return
            if not local:
                self.wfile.write(b'data: [DONE]\n\n')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', release
        finally:
            release.set()
            server.shutdown()
            thread.join()


def test_provider_streams(tmp_path):
    calls = []
    admin = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    with provider(LOCAL, calls) as (ollama, local_gate), provider(REMOTE, calls) as (cloud, cloud_gate):
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': admin['email'],
            'WEBUI_ADMIN_PASSWORD': admin['password'],
            'ENABLE_OLLAMA_API': 'true',
            'OLLAMA_BASE_URL': ollama,
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': cloud + '/v1',
            'OPENAI_API_KEY': KEY,
        }
        with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False, timeout=20) as client:
            token = client.post('/api/v1/auths/signin', json=admin).raise_for_status().json()['token']
            catalog = client.get('/api/models?refresh=true').raise_for_status().json()['data']
            models = {m['id']: (m['owned_by'], m['connection_type']) for m in catalog}
            assert models[LOCAL] == ('ollama', 'local')
            assert models[REMOTE] == ('openai', 'external')
            with connect(url, token) as (socket, events):
                for model, gate in [(LOCAL, local_gate), (REMOTE, cloud_gate)]:
                    chat = {'title': model, 'models': [model], 'history': {'messages': {}, 'currentId': None}}
                    chat_id = client.post(f'{CHATS}/new', json={'chat': chat}).raise_for_status().json()['id']
                    _, rid, _ = send(client, socket, chat_id, None, f'Hello {model}', model=model)
                    first = wait_event(events, chat_id, rid, 'response:completion')
                    assert first['delta'] == model
                    gate.set()
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        history = client.get(f'{CHATS}/{chat_id}').raise_for_status().json()['chat']['history']
                        reply = history['messages'][rid]
                        if reply.get('done'):
                            break
                        time.sleep(0.1)
                    assert reply.get('done') and reply['model'] == model
                    assert reply['content'] == f'{model} replied.'
    assert calls == [
        ('/api/chat', LOCAL, [f'Hello {LOCAL}']),
        ('/v1/chat/completions', REMOTE, [f'Hello {REMOTE}']),
    ]
