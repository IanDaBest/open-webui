"""Use the chat menu and local ingestion stack with a simulated Drive selection."""

import json
import os
import secrets

import pytest

from test_editor_chat import MODEL, provider
from webui_server import BACKEND, run_server, server_env

PICKER = """
window.gapi = {load: (_, ready) => ready()};
window.google = {
    accounts: {oauth2: {initTokenClient: config => ({
        requestAccessToken: () => config.callback({access_token: 'fixture-drive-token'})
    })}},
    picker: {
        Feature: {}, DocsViewMode: {}, Action: {PICKED: 'picked'},
        Response: {ACTION:'action', DOCUMENTS:'docs'},
        Document: {ID:'id', NAME:'name', MIME_TYPE:'type'},
        DocsView: class {
            setMode(){return this}
            setIncludeFolders(){return this}
            setSelectFolderEnabled(){return this}
            setMimeTypes(){return this}
        },
        PickerBuilder: class {
            enableFeature(){return this}
            addView(){return this}
            setOAuthToken(){return this}
            setDeveloperKey(){return this}
            setAppId(){return this}
            setMaxItems(){return this}
            setCallback(callback){this.callback = callback; return this}
            build(){return this}
            setVisible(){
                this.callback({action:'picked', docs:[
                    {id:'doc-1', name:'Trip plan', type:'application/vnd.google-apps.document'}
                ]});
            }
        }
    }
};
"""


def test_drive_document_in_chat(tmp_path):
    if os.getenv('REQUIRE_BROWSER_TESTS') == '1':
        from playwright import sync_api as playwright
    else:
        playwright = pytest.importorskip('playwright.sync_api')
        if not (BACKEND.parent / 'build' / 'index.html').is_file():
            pytest.skip('Build the frontend first')

    received = []
    text = 'The train departs at 12:17 from platform eleven.'
    with provider(received) as api:
        env = server_env(tmp_path) | {
            'WEBUI_ADMIN_EMAIL': 'drive@example.test',
            'WEBUI_ADMIN_PASSWORD': secrets.token_urlsafe(24),
            'ENABLE_OPENAI_API': 'true',
            'OPENAI_API_BASE_URL': api,
            'OPENAI_API_KEY': 'fixture',
            'DEFAULT_MODELS': MODEL,
            'ENABLE_GOOGLE_DRIVE_INTEGRATION': 'true',
            'GOOGLE_DRIVE_CLIENT_ID': '456-example.apps.googleusercontent.com',
            'GOOGLE_DRIVE_API_KEY': 'fixture-key',
            'BYPASS_EMBEDDING_AND_RETRIEVAL': 'true',
        }
        with run_server(tmp_path, env) as url, playwright.sync_playwright() as runner:
            browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(base_url=url, locale='en-US')
            page.add_init_script(PICKER)
            page.route(
                '**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort()
            )
            export = 'https://www.googleapis.com/drive/v3/files/doc-1/export?mimeType=text%2Fplain'
            page.route(export, lambda route: route.fulfill(content_type='text/plain', body=text))
            page.goto('/auth')
            page.get_by_placeholder('Enter Your Email').fill(env['WEBUI_ADMIN_EMAIL'])
            page.get_by_placeholder('Enter Your Password').fill(env['WEBUI_ADMIN_PASSWORD'])
            page.get_by_role('button', name='Sign in', exact=True).click()
            box = page.locator('#chat-input')
            box.wait_for()
            # The fixture cannot invoke native file tools. Use the built-in context injection path.
            settings = page.request.post(
                '/api/v1/users/user/settings/update', data={'ui': {'params': {'function_calling': 'legacy'}}}
            )
            assert settings.ok
            page.reload()
            box.wait_for()
            page.keyboard.press('Escape')
            page.locator('#input-menu-button').click()
            page.get_by_text('Attachments', exact=True).click(timeout=5000)
            with page.expect_response(
                lambda r: '/api/v1/files/' in r.url and r.request.method == 'POST', timeout=15000
            ) as upload:
                page.get_by_text('Google Drive', exact=True).click()
            assert upload.value.ok
            assert upload.value.json()['filename'] == 'Trip plan.txt'
            assert 'fixture-drive-token' not in json.dumps(upload.value.request.headers)
            box.fill('When does the train leave?')
            page.locator('#send-message-button').click(timeout=15000)
            playwright.expect(page.get_by_text('Fixture.', exact=True)).to_be_visible(timeout=20000)
            assert any(text in json.dumps(body['messages']) for body in received if body.get('stream'))
            assert 'fixture-drive-token' not in json.dumps(received)
            browser.close()
