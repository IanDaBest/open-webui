"""Authenticated chat and streaming helpers for backend integration tests."""

import queue
import time
from contextlib import contextmanager
from uuid import uuid4

import pytest
import socketio


def send(client, socket, chat_id, parent, text, *, model):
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
    result = client.post('/api/chat/completions', json=payload).raise_for_status().json()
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
