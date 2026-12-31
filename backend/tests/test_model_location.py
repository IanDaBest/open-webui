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
            if self.path == '/pipeline/v1/models':
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            'data': [
                                {'id': 'pipeline', 'pipeline': {'type': 'pipe'}},
                                {
                                    'id': 'network-filter',
                                    'pipeline': {'type': 'filter', 'pipelines': ['filtered-local'], 'priority': 0},
                                },
                            ]
                        }
                    ).encode()
                )
                return
            models = []
            if self.path.endswith('/api/tags'):
                models = [{'name': 'shared', 'model': 'shared'}]
                if self.path.startswith('/redirect/'):
                    models = [{'name': 'redirected', 'model': 'redirected'}]
                if self.path.startswith('/unspecified/'):
                    models = [
                        {'name': 'unspecified', 'model': 'unspecified'},
                        {'name': 'partly classified', 'model': 'mixed'},
                    ]
                if self.path.startswith('/local/'):
                    models.extend(
                        [
                            {'name': 'desktop', 'model': 'desktop'},
                            {'name': 'filtered-local', 'model': 'filtered-local'},
                            {'name': 'partly classified', 'model': 'mixed'},
                            {'name': 'proxy', 'model': 'proxy', 'remote_model': 'cloud'},
                        ]
                    )
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'models': models}).encode())

        def do_POST(self):
            dispatched.append(self.path)
            if self.path in ('/redirect/api/chat', '/redirect/v1/chat/completions'):
                self.send_response(307)
                self.send_header('Location', '/local/api/chat')
                self.end_headers()
                return
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path == '/embedding/v1/embeddings':
                response = {
                    'data': [{'index': i, 'embedding': [1.0, 0.0]} for i, _ in enumerate(body['input'])],
                }
            elif self.path == '/rerank':
                response = {
                    'results': [{'index': i, 'relevance_score': 0.9} for i, _ in enumerate(body['documents'])],
                }
            elif self.path == '/knowledge/v1/vector_stores/vs_fixture/search':
                response = {'data': [{'content': [{'text': 'Remote knowledge excerpt'}], 'score': 0.9}]}
            elif self.path == '/local/api/chat':
                response = {
                    'model': body['model'],
                    'message': {'role': 'assistant', 'content': 'Local reply'},
                    'done': True,
                }
            else:
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    with ThreadingHTTPServer(('127.0.0.1', 0), Provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', dispatched
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('enabled', [False, True])
def test_custom_model_fallback(tmp_path, endpoints, enabled):
    provider_url, dispatched = endpoints
    credentials = {'email': 'owner@example.test', 'password': secrets.token_urlsafe(24)}
    env = server_env(tmp_path) | {
        'WEBUI_ADMIN_EMAIL': credentials['email'],
        'WEBUI_ADMIN_PASSWORD': credentials['password'],
        'ENABLE_OPENAI_API': 'true',
        'OPENAI_API_BASE_URLS': f'{provider_url}/v1;{provider_url}/redirect/v1;{provider_url}/pipeline/v1',
        'ENABLE_OLLAMA_API': 'true',
        'OLLAMA_BASE_URLS': f'{provider_url}/local;{provider_url}/remote;{provider_url}/unspecified;{provider_url}/redirect',
        'OLLAMA_API_CONFIGS': json.dumps(
            {'0': {'connection_type': 'local'}, '1': {'connection_type': 'external'}, '3': {'connection_type': 'local'}}
        ),
        'OPENAI_API_KEY': 'fixture',
        'OPENAI_API_CONFIGS': json.dumps(
            {
                '0': {'model_ids': ['hosted'], 'connection_type': 'external'},
                '1': {'model_ids': ['redirected-openai'], 'connection_type': 'local'},
                '2': {'connection_type': 'local'},
            }
        ),
        'DEFAULT_MODELS': 'hosted',
        'ENABLE_CUSTOM_MODEL_FALLBACK': str(enabled),
        'ENABLE_WEB_SEARCH': 'true',
        'ENABLE_RETRIEVAL_QUERY_GENERATION': 'false',
        'EMBEDDING_ENGINE': 'openai',
        'EMBEDDING_OPENAI_API_BASE_URL': f'{provider_url}/embedding/v1',
        'EMBEDDING_OPENAI_API_KEY': 'fixture',
        'RAG_EMBEDDING_MODEL': 'embedding-fixture',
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
        assert models['unspecified']['connection_type'] == 'unknown'
        assert models['mixed']['connection_type'] == 'unknown'
        assert not models['mixed']['explicitly_local']
        assert models['proxy']['connection_type'] == 'external'
        assert models['hosted']['connection_type'] == 'external'
        assert models['pipeline']['connection_type'] == 'local' and models['pipeline']['pipeline']
        assert models['desktop']['verified_local'] is True
        assert models['redirected-openai']['verified_local'] is True
        for model_id in ('offline', 'pipeline', 'hosted', 'proxy', 'mixed', 'unspecified'):
            assert models[model_id]['verified_local'] is False
        turn = {'model': 'offline', 'stream': False, 'messages': [{'role': 'user', 'content': 'Stay local'}]}
        settings = client.get('/api/v1/configs/models').raise_for_status().json()

        def select_default(model_id):
            settings['DEFAULT_MODELS'] = model_id
            client.post('/api/v1/configs/models', json=settings).raise_for_status()
            data = client.get('/api/models').raise_for_status().json()['data']
            return next(row for row in data if row['id'] == 'offline')

        blocked = (
            ['hosted,desktop', 'proxy', 'shared', 'missing', 'unspecified', 'mixed', 'pipeline']
            if enabled
            else ['desktop']
        )
        for model_id in blocked:
            assert select_default(model_id)['available'] is False
            result = client.post('/api/chat/completions', json=turn)
            assert result.status_code == 400
            assert result.json()['detail'] == 'Model unavailable. Select another model to continue.'
            assert not dispatched

        if not enabled:
            return

        assert select_default('filtered-local')['local_fallback']
        denied = client.post('/api/chat/completions', json=turn)
        assert denied.status_code == 400
        assert denied.json()['detail'] == 'Local inference cannot use network pipeline filters.'
        assert not dispatched

        for model_id, expected_path in [
            ('redirected', '/redirect/api/chat'),
            ('redirected-openai', '/redirect/v1/chat/completions'),
        ]:
            assert select_default(model_id)['local_fallback']
            result = client.post('/api/chat/completions', json=turn)
            assert result.is_error
            assert dispatched == [expected_path]
            dispatched.clear()

        local = select_default('desktop')
        assert local['available'] and local['local_fallback'] and local['connection_type'] == 'local'
        assert local['verified_local'] is False
        denied_search = client.post(
            '/api/chat/completions',
            json={**turn, 'features': {'web_search': True}, 'params': {'function_calling': 'legacy'}},
        )
        assert denied_search.status_code == 400
        assert denied_search.json()['detail'] == 'Local inference cannot use web search.'
        assert not dispatched

        denied_image = client.post(
            '/api/chat/completions',
            json={
                **turn,
                'messages': [
                    {
                        'role': 'user',
                        'content': [
                            {'type': 'text', 'text': 'Describe the image'},
                            {'type': 'image_url', 'image_url': {'url': 'https://example.invalid/image.png'}},
                        ],
                    }
                ],
            },
        )
        assert denied_image.status_code == 400
        assert (
            denied_image.json()['detail'] == 'Local inference requires inline images or accessible local image files.'
        )
        assert not dispatched

        result = client.post('/api/chat/completions', json=turn)
        assert dispatched == ['/local/api/chat'], result.text
        assert result.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        dispatched.clear()

        attachment = {'type': 'text', 'collection_name': 'fixture-attachment'}
        attachment_turn = {**turn, 'files': [attachment]}
        restricted = client.post('/api/chat/completions', json=attachment_turn)
        assert restricted.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/local/api/chat']
        dispatched.clear()

        ordinary = client.post('/api/chat/completions', json={**attachment_turn, 'model': 'desktop'})
        assert ordinary.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/embedding/v1/embeddings', '/local/api/chat']
        dispatched.clear()

        inline = client.post(
            '/api/chat/completions',
            json={
                **turn,
                'messages': [
                    {
                        'role': 'user',
                        'content': [
                            {'type': 'text', 'text': 'Describe the image'},
                            {
                                'type': 'image_url',
                                'image_url': {
                                    'url': 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
                                },
                            },
                        ],
                    }
                ],
            },
        )
        assert inline.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/local/api/chat']

        collection = (
            client.post(
                '/api/v1/retrieval/process/text',
                json={'name': 'notes', 'content': 'Stay local with the attached notes.'},
            )
            .raise_for_status()
            .json()['collection_name']
        )
        client.post(
            '/api/v1/retrieval/config/update',
            json={
                'ENABLE_RAG_HYBRID_SEARCH': True,
                'HYBRID_BM25_WEIGHT': 1,
                'RAG_RERANKING_ENGINE': 'external',
                'RAG_RERANKING_MODEL': 'reranking-fixture',
                'RAG_EXTERNAL_RERANKER_URL': f'{provider_url}/rerank',
            },
        ).raise_for_status()
        dispatched.clear()

        hybrid_turn = {**turn, 'files': [{'type': 'text', 'collection_name': collection}]}
        restricted = client.post('/api/chat/completions', json=hybrid_turn)
        assert restricted.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/local/api/chat']
        dispatched.clear()

        ordinary = client.post('/api/chat/completions', json={**hybrid_turn, 'model': 'desktop'})
        assert ordinary.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/rerank', '/local/api/chat']

        connection = (
            client.post(
                '/api/v1/knowledge/external/connections',
                json={'name': 'Remote knowledge', 'provider': 'openai', 'endpoint': f'{provider_url}/knowledge/v1'},
            )
            .raise_for_status()
            .json()
        )
        knowledge = (
            client.post(
                '/api/v1/knowledge/external/knowledge/create',
                json={
                    'name': 'Remote knowledge fixture',
                    'connection_id': connection['id'],
                    'source': {'name': 'vs_fixture'},
                },
            )
            .raise_for_status()
            .json()
        )
        dispatched.clear()

        knowledge_turn = {**turn, 'files': [{'type': 'collection', 'id': knowledge['id']}]}
        restricted = client.post('/api/chat/completions', json=knowledge_turn)
        assert restricted.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/local/api/chat']
        dispatched.clear()

        ordinary = client.post('/api/chat/completions', json={**knowledge_turn, 'model': 'desktop'})
        assert ordinary.raise_for_status().json()['choices'][0]['message']['content'] == 'Local reply'
        assert dispatched == ['/knowledge/v1/vector_stores/vs_fixture/search', '/local/api/chat']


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
