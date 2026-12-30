"""Exercise native tool discovery and invocation against a loopback MCP server."""

import asyncio
import json
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
import socketio
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from webui_server import run_server, server_env

MODEL = 'fixture-model'
REPLACEMENT_MODEL = 'replacement-fixture-model'
SERVER = 'server:mcp:weather'
SPECS = f'/api/v1/tools/id/{SERVER}/specs'


@contextmanager
def services(key, calls):
    mcp = MCPServer('weather')

    @mcp.tool(structured_output=False)
    async def forecast(city: str) -> str:
        """Return the local forecast."""
        calls.append(city)
        if city == 'Invalid':
            raise ToolError('Choose a valid city')
        if city == 'Slow':
            await asyncio.sleep(4)
        return f'{city} is sunny'

    @mcp.tool()
    def hidden() -> str:
        """Excluded by the connection filter."""
        calls.append('hidden')
        return 'hidden'

    async def models(request):
        return JSONResponse(
            {'data': [{'id': model, 'object': 'model', 'owned_by': 'fixture'} for model in (MODEL, REPLACEMENT_MODEL)]}
        )

    async def complete(request):
        body = await request.json()
        if not body.get('stream'):
            return JSONResponse({'choices': [{'message': {'role': 'assistant', 'content': 'Fixture'}}]})
        tools = [tool['function']['name'] for tool in body.get('tools', []) if tool['type'] == 'function']
        results = [m['content'] for m in body['messages'] if m['role'] == 'tool']
        if (
            results
            and body['model'] == MODEL
            and any(m['role'] == 'user' and m['content'] == 'Limit after forecast' for m in body['messages'])
        ):
            return JSONResponse(
                {'error': {'message': 'Provider rate limit', 'code': 'rate_limit_exceeded'}},
                status_code=429,
                headers={'Retry-After': '120'},
            )
        if len(results) == 1 and 'Choose a valid city' in str(results):
            function = {'name': 'weather_forecast', 'arguments': json.dumps({'city': 'Oslo'})}
            delta = {'tool_calls': [{'index': 0, 'id': 'correct_weather', 'type': 'function', 'function': function}]}
            reason = 'tool_calls'
        elif len(results) == 1 and 'Outcome unknown' in str(results):
            # Even if the model tries again, do not replay an operation with an unknown outcome.
            function = {'name': 'weather_forecast', 'arguments': json.dumps({'city': 'Slow'})}
            delta = {'tool_calls': [{'index': 0, 'id': 'retry_weather', 'type': 'function', 'function': function}]}
            reason = 'tool_calls'
        elif results:
            delta = {'content': 'Pack sunglasses' if 'Oslo is sunny' in str(results) else 'Bad result'}
            if 'not found' in str(results).lower() and 'weather_hidden' in str(results):
                delta = {'content': 'Requested tool unavailable'}
            reason = 'stop'
        elif 'weather_forecast' in tools and 'weather_hidden' not in tools:
            function = {'name': 'weather_forecast', 'arguments': json.dumps({'city': 'Oslo'})}
            if body['messages'][-1]['content'] == 'Correct forecast':
                function['arguments'] = json.dumps({'city': 'Invalid'})
            if body['messages'][-1]['content'] == 'Slow forecast':
                function['arguments'] = json.dumps({'city': 'Slow'})
            if body['messages'][-1]['content'] == 'Use filtered tool':
                function = {'name': 'weather_hidden', 'arguments': '{}'}
            delta = {'tool_calls': [{'index': 0, 'id': 'call_weather', 'type': 'function', 'function': function}]}
            reason = 'tool_calls'
        else:
            delta = {
                'content': 'Unexpected tools'
                if any(name.startswith('weather_') for name in tools)
                else 'Weather tools unavailable'
            }
            reason = 'stop'

        def stream():
            for piece, finish in [(delta, None), ({}, reason)]:
                chunk = {'model': MODEL, 'choices': [{'index': 0, 'delta': piece, 'finish_reason': finish}]}
                yield f'data: {json.dumps(chunk)}\n\n'
            yield 'data: [DONE]\n\n'

        return StreamingResponse(stream(), media_type='text/event-stream')

    app = mcp.streamable_http_app(stateless_http=True, json_response=True)
    app.routes.extend(
        [
            Route('/v1/models', models),
            Route('/v1/chat/completions', complete, methods=['POST']),
            Route('/local/v1/chat/completions', complete, methods=['POST']),
        ]
    )

    async def authenticated(scope, receive, send):
        if scope['type'] == 'http' and scope['path'] == '/mcp':
            if dict(scope['headers']).get(b'authorization') != f'Bearer {key}'.encode():
                return await JSONResponse({}, 401)(scope, receive, send)
        await app(scope, receive, send)

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(authenticated, log_level='warning'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{listener.getsockname()[1]}'
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def ask(owner, client, prompt, *, files=None):
    mid = str(uuid4())
    message = {
        'id': str(uuid4()),
        'role': 'user',
        'content': prompt,
        'parentId': None,
        'childrenIds': [mid],
        'models': [MODEL],
        'timestamp': int(time.time()),
    }
    if files:
        message['files'] = files
    payload = {
        'model': MODEL,
        'stream': True,
        'session_id': client.get_sid(),
        'id': mid,
        'user_message': message,
        'parent_id': None,
        'messages': [{'role': 'user', 'content': message['content']}],
        'tool_ids': [SERVER],
        'params': {'function_calling': 'native', 'tool_approval_mode': 'full'},
    }
    chat = owner.post('/api/chat/completions', json=payload).raise_for_status().json()['chat_id']
    return chat, json.dumps(wait_for_reply(owner, chat, mid)['output'])


def wait_for_reply(owner, chat, mid):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        history = owner.get(f'/api/v1/chats/{chat}').raise_for_status().json()['chat']['history']
        reply = history['messages'][mid]
        if reply.get('done'):
            break
        time.sleep(0.2)
    assert reply.get('done'), reply
    return reply


@pytest.fixture
def workspace(tmp_path):
    calls = []
    key = secrets.token_hex(16)
    admin = {'email': 'admin@example.test', 'password': secrets.token_urlsafe(24)}
    with services(key, calls) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': admin['email'],
            'WEBUI_ADMIN_PASSWORD': admin['password'],
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URLS': f'{api}/v1;{api}/local/v1',
            'OPENAI_API_CONFIGS': json.dumps(
                {
                    '0': {'model_ids': [MODEL], 'connection_type': 'external'},
                    '1': {'model_ids': [REPLACEMENT_MODEL], 'connection_type': 'local'},
                }
            ),
            'OPENAI_API_KEY': 'model-key',
            'AIOHTTP_CLIENT_TIMEOUT_TOOL_SERVER': '1',
        }
        with (
            run_server(tmp_path, env) as url,
            httpx.Client(base_url=url, trust_env=False, timeout=20) as owner,
            httpx.Client(base_url=url, trust_env=False) as other,
        ):
            token = owner.post('/api/v1/auths/signin', json=admin).raise_for_status().json()['token']
            connection = {
                'type': 'mcp',
                'info': {'id': 'weather', 'name': 'Weather'},
                'url': api + '/mcp',
                'path': '',
                'auth_type': 'bearer',
                'key': key,
                'config': {'enable': True, 'function_name_filter_list': 'forecast', 'access_grants': []},
            }
            owner.post('/api/v1/configs/connectors', json={'TOOL_SERVER_CONNECTIONS': [connection]}).raise_for_status()
            specs = owner.get(SPECS).raise_for_status().json()['specs']
            assert [spec['name'] for spec in specs] == ['forecast']
            signup = {'name': 'Other', 'email': 'other@example.test', 'password': secrets.token_urlsafe(24)}
            owner.post('/api/v1/auths/add', json=signup | {'role': 'user'}).raise_for_status()
            delegate = other.post('/api/v1/auths/signin', json=signup).raise_for_status().json()
            assert delegate['role'] == 'user'
            owner.get('/api/models').raise_for_status()
            yield owner, other, token, delegate, connection, calls


@contextmanager
def chat_socket(account, token):
    client = socketio.Client(reconnection=False)
    client.connect(str(account.base_url), socketio_path='ws/socket.io', transports=['websocket'], auth={'token': token})
    try:
        yield client
    finally:
        client.disconnect()


def test_mcp_chat(workspace):
    owner, other, token, _, _, calls = workspace
    denied = other.get(SPECS)
    assert denied.status_code == 404 and denied.json()['detail'] == 'Tool not found'
    assert not calls
    with chat_socket(owner, token) as client:
        _, output = ask(owner, client, 'Weather in Oslo?')
        assert 'Pack sunglasses' in output
        assert calls == ['Oslo']
        _, denied_output = ask(owner, client, 'Use filtered tool')
        assert 'Requested tool unavailable' in denied_output, denied_output
        assert calls == ['Oslo']
        chat, output = ask(owner, client, 'Correct forecast')
        assert 'Choose a valid city' in output and 'Pack sunglasses' in output, output
        assert not warning(owner, chat)
        assert calls == ['Oslo', 'Invalid', 'Oslo']
        started = time.time()
        limited_chat, output = ask(owner, client, 'Limit after forecast')
        assert 'Oslo is sunny' in output
        history = owner.get(f'/api/v1/chats/{limited_chat}').raise_for_status().json()['chat']['history']
        reply = history['messages'][history['currentId']]
        assert reply['error']['provider_limit'] == 'rate_limit'
        assert reply['error']['provider_model_id'] == MODEL
        assert started + 120 <= reply['error']['retry_at'] <= time.time() + 121
        assert calls == ['Oslo', 'Invalid', 'Oslo', 'Oslo']
        continuation = {
            'model': REPLACEMENT_MODEL,
            'stream': True,
            'session_id': client.get_sid(),
            'chat_id': limited_chat,
            'id': reply['id'],
            'assistant_message_id': reply['id'],
            'messages': [],
            'tool_ids': [SERVER],
            'params': {'function_calling': 'native', 'tool_approval_mode': 'full'},
            'local_continuation': True,
        }
        denied = owner.post('/api/chat/completions', json=continuation | {'model': MODEL})
        assert denied.status_code == 400
        assert 'available local model' in denied.json()['detail']
        owner.post('/api/chat/completions', json=continuation).raise_for_status()
        continued = wait_for_reply(owner, limited_chat, reply['id'])
        assert continued['model'] == MODEL
        assert continued['selectedModelId'] == REPLACEMENT_MODEL
        assert not continued.get('error')
        assert 'Oslo is sunny' in json.dumps(continued['output'])
        assert 'Pack sunglasses' in json.dumps(continued['output'])
        assert calls == ['Oslo', 'Invalid', 'Oslo', 'Oslo']
        assert owner.post('/api/chat/completions', json=continuation).status_code == 409


def test_delegated_access_and_revocation(workspace):
    owner, other, token, delegate, connection, calls = workspace
    grants = [{'principal_type': 'user', 'principal_id': delegate['id'], 'permission': 'read'}]
    content = b'Forecast notes for the trip'
    upload = (
        owner.post('/api/v1/files/?process=false', files={'file': ('trip.txt', content, 'text/plain')})
        .raise_for_status()
        .json()
    )
    file_path = f'/api/v1/files/{upload["id"]}'
    attachment = {'type': 'file', 'id': upload['id'], 'name': 'trip.txt'}
    with chat_socket(owner, token) as client:
        chat_id, output = ask(owner, client, 'Weather in Oslo?', files=[attachment])
    assert 'Pack sunglasses' in output
    chat_path = f'/api/v1/chats/{chat_id}'
    share_id = owner.post(f'{chat_path}/share').raise_for_status().json()['share_id']
    snapshot = f'/api/v1/chats/share/{share_id}'
    access = f'/api/v1/chats/shared/{chat_id}/access/update'

    def messages(path):
        return owner.get(path).raise_for_status().json()['chat']['history']['messages']

    user_message_id = next(key for key, msg in messages(chat_path).items() if msg['role'] == 'user')
    revision = 'Owner-only revision'
    owner.post(f'{chat_path}/messages/{user_message_id}', json={'content': revision}).raise_for_status()
    assert messages(chat_path)[user_message_id]['content'] == revision

    def check_private():
        assert other.get(chat_path).status_code == 401
        assert other.get(snapshot).status_code == 401
        assert other.get(file_path).status_code == 404
        assert other.get(f'{file_path}/content').status_code == 404

    def check_connector(allowed):
        tools = other.get('/api/v1/tools/').raise_for_status().json()
        assert (SERVER in {tool['id'] for tool in tools}) == allowed
        response = other.get(SPECS)
        if allowed:
            assert [spec['name'] for spec in response.raise_for_status().json()['specs']] == ['forecast']
        else:
            assert response.status_code == 404

    check_private()
    check_connector(False)
    owner.post(access, json={'access_grants': grants}).raise_for_status()
    shared = other.get(snapshot).raise_for_status().json()
    assert shared['write_access'] is False
    assert shared['chat']['history']['messages'][user_message_id]['content'] == 'Weather in Oslo?'
    assert revision not in json.dumps(shared['chat'])
    assert other.get(chat_path).status_code == 401
    assert other.get(file_path).raise_for_status().json()['id'] == upload['id']
    assert other.get(f'{file_path}/content').raise_for_status().content == content
    check_connector(False)

    # Keep model access constant so revoking the connector tests only its own grant.
    model = {'id': MODEL, 'name': 'Fixture', 'params': {}, 'meta': {}, 'access_grants': grants}
    owner.post('/api/v1/models/create', json=model).raise_for_status()
    other.get('/api/models?refresh=true').raise_for_status()

    def set_connector_grants(entries):
        connection['config']['access_grants'] = entries
        owner.post('/api/v1/configs/connectors', json={'TOOL_SERVER_CONNECTIONS': [connection]}).raise_for_status()

    set_connector_grants(grants)
    check_connector(True)
    owner.post(access, json={'access_grants': []}).raise_for_status()
    check_private()
    with chat_socket(other, delegate['token']) as client:
        _, reply = ask(other, client, 'Weather in Oslo?')
        assert 'Pack sunglasses' in reply
        assert calls == ['Oslo', 'Oslo']
        set_connector_grants([])
        check_connector(False)
        denied_chat, reply = ask(other, client, 'Weather in Oslo?')
        assert 'Check the host and your access' in warning(other, denied_chat)
        assert 'Weather tools unavailable' in reply, reply
        assert calls == ['Oslo', 'Oslo']

    assert owner.get(snapshot).is_success
    assert owner.get(f'{file_path}/content').raise_for_status().content == content
    assert owner.get(SPECS).is_success


def warning(account, chat):
    history = account.get(f'/api/v1/chats/{chat}').raise_for_status().json()['chat']['history']
    reply = history['messages'][history['currentId']]
    return ' '.join(s['description'] for s in reply.get('statusHistory', []) if s['action'] == 'mcp_unavailable')


def test_disconnect_timeout_and_reconnect(workspace):
    owner, _, token, _, connection, calls = workspace

    def configure(server):
        owner.post('/api/v1/configs/connectors', json={'TOOL_SERVER_CONNECTIONS': [server]}).raise_for_status()

    with chat_socket(owner, token) as client:
        # A bound, non-listening loopback port refuses connections without contacting another service.
        with socket.socket() as offline:
            offline.bind(('127.0.0.1', 0))
            configure(connection | {'url': f'http://127.0.0.1:{offline.getsockname()[1]}/mcp'})
            chat, output = ask(owner, client, 'Weather in Oslo?')
            assert 'Weather tools unavailable' in output
            message = warning(owner, chat)
            assert 'weather' in message and 'send again' in message
            assert '127.0.0.1' not in message and connection['key'] not in message
            assert not calls
            if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
                check_saved_warning(owner, token, chat, message)

        configure(connection)
        chat, output = ask(owner, client, 'Slow forecast')
        assert 'Check whether it completed' in warning(owner, chat)
        assert 'Outcome unknown' in output
        assert 'MCP tools unavailable for this turn' in output
        assert calls == ['Slow']

        chat, output = ask(owner, client, 'Weather in Oslo?')
        assert 'Pack sunglasses' in output
        assert not warning(owner, chat)
        assert calls == ['Slow', 'Oslo']


def check_saved_warning(owner, token, chat, message):
    from playwright import sync_api as playwright

    with playwright.sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        url = str(owner.base_url)
        page = browser.new_page(base_url=url, locale='en-US')
        page.route(
            '**/*',
            lambda route: route.continue_() if route.request.url.startswith(url.rstrip('/') + '/') else route.abort(),
        )
        page.context.add_cookies([{'name': name, 'value': value, 'url': url} for name, value in owner.cookies.items()])
        page.add_init_script(f'localStorage.setItem("token", {json.dumps(token)})')
        page.goto(f'/c/{chat}')
        playwright.expect(page.get_by_role('alert').filter(has_text=message)).to_be_visible(timeout=15000)
        browser.close()
