"""Exercise native tool discovery and invocation against a loopback MCP server."""

import json
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import httpx
import socketio
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from webui_server import run_server, server_env

MODEL = 'fixture-model'
SERVER = 'server:mcp:weather'
SPECS = f'/api/v1/tools/id/{SERVER}/specs'


@contextmanager
def services(key, calls):
    mcp = MCPServer('weather')

    @mcp.tool(structured_output=False)
    def forecast(city: str) -> str:
        """Return the local forecast."""
        calls.append(city)
        return f'{city} is sunny'

    @mcp.tool()
    def hidden() -> str:
        """Excluded by the connection filter."""
        calls.append('hidden')
        return 'hidden'

    async def models(request):
        return JSONResponse({'data': [{'id': MODEL, 'object': 'model', 'owned_by': 'fixture'}]})

    async def complete(request):
        body = await request.json()
        if not body.get('stream'):
            return JSONResponse({'choices': [{'message': {'role': 'assistant', 'content': 'Fixture'}}]})
        tools = [tool['function']['name'] for tool in body.get('tools', []) if tool['type'] == 'function']
        results = [m['content'] for m in body['messages'] if m['role'] == 'tool']
        if results:
            delta = {'content': 'Pack sunglasses' if 'Oslo is sunny' in str(results) else 'Bad result'}
            if 'not found' in str(results).lower() and 'weather_hidden' in str(results):
                delta = {'content': 'Requested tool unavailable'}
            reason = 'stop'
        elif 'weather_forecast' in tools and 'weather_hidden' not in tools:
            function = {'name': 'weather_forecast', 'arguments': json.dumps({'city': 'Oslo'})}
            if body['messages'][-1]['content'] == 'Use filtered tool':
                function = {'name': 'weather_hidden', 'arguments': '{}'}
            delta = {'tool_calls': [{'index': 0, 'id': 'call_weather', 'type': 'function', 'function': function}]}
            reason = 'tool_calls'
        else:
            delta = {'content': 'Unexpected tools'}
            reason = 'stop'

        def stream():
            for piece, finish in [(delta, None), ({}, reason)]:
                chunk = {'model': MODEL, 'choices': [{'index': 0, 'delta': piece, 'finish_reason': finish}]}
                yield f'data: {json.dumps(chunk)}\n\n'
            yield 'data: [DONE]\n\n'

        return StreamingResponse(stream(), media_type='text/event-stream')

    app = mcp.streamable_http_app(stateless_http=True, json_response=True)
    app.routes.extend([Route('/v1/models', models), Route('/v1/chat/completions', complete, methods=['POST'])])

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


def ask(owner, client, prompt):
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
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        history = owner.get(f'/api/v1/chats/{chat}').raise_for_status().json()['chat']['history']
        reply = history['messages'][mid]
        if reply.get('done'):
            break
        time.sleep(0.2)
    assert reply.get('done'), reply
    return json.dumps(reply['output'])


def test_mcp_chat(tmp_path):
    calls = []
    key = secrets.token_hex(16)
    admin = {'email': 'admin@example.test', 'password': secrets.token_urlsafe(24)}
    with services(key, calls) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': admin['email'],
            'WEBUI_ADMIN_PASSWORD': admin['password'],
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api + '/v1',
            'OPENAI_API_KEY': 'model-key',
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
            assert other.post('/api/v1/auths/signin', json=signup).raise_for_status().json()['role'] == 'user'
            denied = other.get(SPECS)
            assert denied.status_code == 404 and denied.json()['detail'] == 'Tool not found'
            assert not calls
            owner.get('/api/models').raise_for_status()
            client = socketio.Client(reconnection=False)
            client.connect(url, socketio_path='ws/socket.io', transports=['websocket'], auth={'token': token})
            try:
                output = ask(owner, client, 'Weather in Oslo?')
                assert 'Pack sunglasses' in output
                assert calls == ['Oslo']
                denied_output = ask(owner, client, 'Use filtered tool')
                assert 'Requested tool unavailable' in denied_output, denied_output
                assert calls == ['Oslo']
            finally:
                client.disconnect()
