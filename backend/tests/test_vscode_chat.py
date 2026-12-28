"""Exercise the VS Code client with a browser-created chat and real loopback authorization."""

import os
import secrets
import subprocess
from urllib.parse import urlsplit

import pytest

from test_editor_chat import MODEL, provider
from webui_server import BACKEND, run_server, server_env


def test_vscode_chat(tmp_path):
    if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
        from playwright import sync_api as playwright
    else:
        playwright = pytest.importorskip('playwright.sync_api')
        if not (BACKEND.parent / 'build' / 'index.html').is_file():
            pytest.skip('Build the frontend first')
    received = []
    with provider(received) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': 'editor@example.test',
            'WEBUI_ADMIN_PASSWORD': secrets.token_urlsafe(24),
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'DEFAULT_MODELS': MODEL,
        }
        with run_server(tmp_path, env) as url, playwright.sync_playwright() as runner:
            browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_context(base_url=url, locale='en-US').new_page()
            page.goto('/auth')
            page.get_by_placeholder('Enter Your Email').fill(env['WEBUI_ADMIN_EMAIL'])
            page.get_by_placeholder('Enter Your Password').fill(env['WEBUI_ADMIN_PASSWORD'])
            page.get_by_role('button', name='Sign in', exact=True).click()
            box = page.locator('#chat-input')
            box.wait_for()
            page.keyboard.press('Escape')
            box.fill('Browser question')
            box.press('Enter')
            playwright.expect(page.get_by_text('Browser response.', exact=True)).to_be_visible(timeout=15000)
            chat_id = urlsplit(page.url).path.split('/')[-1]
            system = 'Use short sentences for the editor fixture.'
            params = {
                'system': system,
                'temperature': 0,
                'max_tokens': 120,
                'stop': 'END, DONE',
                'custom_params': {'seed': 42},
            }
            saved = page.request.post(f'/api/v1/chats/{chat_id}', data={'chat': {'params': params}})
            assert saved.ok
            with subprocess.Popen(
                ['node', 'exercise.js', url, chat_id],
                cwd=BACKEND.parent / 'extensions/vscode',
                stdout=subprocess.PIPE,
                text=True,
            ) as editor:
                try:
                    login = editor.stdout.readline().strip()
                    assert login.startswith(url + '/auth/sessions/')
                    browser_page = page.context.new_page()
                    browser_page.goto(login)
                    playwright.expect(browser_page.get_by_text('Return to VS Code', exact=False)).to_be_visible(
                        timeout=15000
                    )
                    assert editor.wait(timeout=45) == 0
                finally:
                    if editor.poll() is None:
                        editor.kill()
            for prompt in ('Editor question', 'Stop here'):
                [call] = [body for body in received if body.get('stream') and body['messages'][-1]['content'] == prompt]
                first = call['messages'][0]
                assert first['role'] == 'system' and system in first['content']
                assert call['temperature'] == 0 and call['max_tokens'] == 120
                assert call['stop'] == ['END', 'DONE'] and call['seed'] == 42
            page.reload()
            playwright.expect(page).to_have_url(f'{url}/c/{chat_id}')
            for text in ['Editor response.', 'Partial response']:
                playwright.expect(page.get_by_text(text, exact=False)).to_be_visible(timeout=15000)
            browser.close()
