"""A disconnected preset must not dispatch to the configured remote default."""

import json
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from webui_server import BACKEND, run_server, server_env


@pytest.fixture
def endpoints():
    dispatched = []

    class Provider(BaseHTTPRequestHandler):
        def do_GET(self):
            models = []
            if self.path.endswith('/api/tags'):
                models = [{'name': 'shared', 'model': 'shared'}]
                if self.path.startswith('/local/'):
                    models.extend(
                        [
                            {'name': 'desktop', 'model': 'desktop'},
                            {'name': 'proxy', 'model': 'proxy', 'remote_model': 'cloud'},
                        ]
                    )
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'models': models}).encode())

        def do_POST(self):
            dispatched.append(self.path)
            self.send_error(503)

    with ThreadingHTTPServer(('127.0.0.1', 0), Provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', dispatched
        finally:
            server.shutdown()
            thread.join()


def test_missing_base_requires_remote_selection(tmp_path, endpoints):
    url, dispatched = endpoints
    credentials = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    env = server_env(tmp_path) | {
        'WEBUI_ADMIN_EMAIL': credentials['email'],
        'WEBUI_ADMIN_PASSWORD': credentials['password'],
        'ENABLE_OPENAI_API': 'true',
        'OPENAI_API_BASE_URL': f'{url}/v1',
        'ENABLE_OLLAMA_API': 'true',
        'OLLAMA_BASE_URLS': f'{url}/local;{url}/remote',
        'OLLAMA_API_CONFIGS': json.dumps({'0': {'connection_type': 'local'}, '1': {'connection_type': 'external'}}),
        'OPENAI_API_KEY': 'fixture',
        'OPENAI_API_CONFIGS': json.dumps({'0': {'model_ids': ['hosted'], 'connection_type': 'external'}}),
        'DEFAULT_MODELS': 'hosted',
        'ENABLE_CUSTOM_MODEL_FALLBACK': 'true',
    }
    with run_server(tmp_path, env) as url, httpx.Client(base_url=url, trust_env=False) as client:
        client.post('/api/v1/auths/signin', json=credentials).raise_for_status()
        preset = {'id': 'offline', 'name': 'Offline', 'base_model_id': 'missing', 'meta': {}, 'params': {}}
        client.post('/api/v1/models/create', json=preset).raise_for_status()
        catalog = client.get('/api/models?refresh=true').raise_for_status().json()['data']
        models = {model['id']: model for model in catalog}
        assert models['offline']['available'] is False
        assert models['desktop']['connection_type'] == 'local'
        assert models['shared']['connection_type'] == 'external'
        assert models['proxy']['connection_type'] == 'external'
        assert models['hosted']['connection_type'] == 'external'
        result = client.post(
            '/api/chat/completions', json={'model': 'offline', 'messages': [{'role': 'user', 'content': 'Stay local'}]}
        )
        assert result.status_code == 400
        assert result.json()['detail'] == 'Model unavailable. Select another model to continue.'
        assert not dispatched


def test_disconnect_keeps_selection(tmp_path):
    if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
        from playwright.sync_api import sync_playwright, expect
    else:
        playwright = pytest.importorskip('playwright.sync_api')
        if not (BACKEND.parent / 'build' / 'index.html').is_file():
            pytest.skip('Build the frontend first')
        sync_playwright, expect = playwright.sync_playwright, playwright.expect
    pw = secrets.token_urlsafe(24)
    env = server_env(tmp_path) | {
        'WEBUI_ADMIN_EMAIL': 'owner@example.test',
        'WEBUI_ADMIN_PASSWORD': pw,
        'DEFAULT_MODELS': 'desktop',
    }
    with run_server(tmp_path, env) as url, sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        page = browser.new_page(base_url=url, locale='en-US')
        catalog = [
            {'id': 'desktop', 'name': 'Desktop', 'owned_by': 'ollama', 'connection_type': 'local'},
            {'id': 'hosted', 'name': 'Hosted', 'owned_by': 'openai', 'connection_type': 'external'},
        ]
        sent = []
        page.route(re.compile(r'/api/models(\?.*)?$'), lambda route: route.fulfill(json={'data': catalog}))
        page.on('request', lambda req: sent.append(req.url) if req.url.endswith('/api/chat/completions') else None)
        page.goto('/auth')
        page.get_by_placeholder('Enter Your Email').fill('owner@example.test')
        page.get_by_placeholder('Enter Your Password').fill(pw)
        page.get_by_role('button', name='Sign in', exact=True).click()
        box = page.locator('#chat-input')
        box.wait_for()
        page.keyboard.press('Escape')
        trigger = page.locator('#model-selector-model-button').first
        expect(trigger).to_contain_text('Local')
        catalog.pop(0)
        trigger.hover()
        expect(trigger).to_contain_text('Unavailable')
        box.fill('Only for desktop')
        box.press('Enter')
        expect(page.get_by_text('Model unavailable. Select another model to continue.', exact=True)).to_be_visible()
        assert not sent
        trigger.click()
        page.get_by_text('Hosted', exact=True).first.click()
        expect(trigger).to_contain_text('Remote')
        assert not sent
        browser.close()
