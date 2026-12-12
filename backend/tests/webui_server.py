"""Isolated offline Uvicorn server shared by backend integration tests."""

import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]


def server_env(data_dir):
    database = data_dir / 'webui.db'
    return {
        'PATH': os.environ.get('PATH', os.defpath),
        'PYTHONPATH': str(BACKEND),
        'PYTHON_DOTENV_DISABLED': '1',
        'DATA_DIR': str(data_dir),
        'DATABASE_URL': f'sqlite:///{database}',
        'STATIC_DIR': str(data_dir / 'static'),
        'FRONTEND_BUILD_DIR': str(BACKEND.parent / 'build'),
        'WEBUI_SECRET_KEY': secrets.token_urlsafe(32),
        'OFFLINE_MODE': 'true',
        'RAG_EMBEDDING_MODEL': '',
        'ENABLE_OLLAMA_API': 'false',
        'ENABLE_OPENAI_API': 'false',
        'ENABLE_VERSION_UPDATE_CHECK': 'false',
    }


@contextmanager
def run_server(data_dir, env):
    log_path = data_dir / 'server.log'
    with socket.socket() as listener, log_path.open('w') as log:
        listener.bind(('127.0.0.1', 0))
        base_url = f'http://127.0.0.1:{listener.getsockname()[1]}'
        fd = listener.fileno()
        with subprocess.Popen(
            [sys.executable, '-m', 'uvicorn', 'open_webui.main:app', '--fd', str(fd)],
            cwd=BACKEND,
            env=env,
            pass_fds=(fd,),
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as server:
            listener.close()
            try:
                with httpx.Client(base_url=base_url, trust_env=False) as probe:
                    deadline = time.monotonic() + 90
                    while server.poll() is None and time.monotonic() < deadline:
                        try:
                            if probe.get('/ready').is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.2)
                    else:
                        pytest.fail(f'Open WebUI failed to start:\n{log_path.read_text()}')
                yield base_url
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        server.kill()
