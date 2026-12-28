"""Use the chat menu and local ingestion stack with a simulated Drive selection."""

import io
import json
import os
import secrets
from urllib.parse import parse_qs

import pytest
from docx import Document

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


MSAL = """
export class PublicClientApplication {
    async initialize() {}
    async loginPopup({scopes, prompt}) {
        if (scopes.join() !== 'OneDrive.ReadOnly' || prompt !== 'select_account') throw Error('Unexpected consent');
        return {account: {homeAccountId:'test'}, accessToken:'fixture-drive-token'};
    }
    async acquireTokenSilent({account}) {
        if (account?.homeAccountId !== 'test') throw Error('Wrong account');
        return {accessToken:'fixture-drive-token'};
    }
}
"""

ONEDRIVE = """
<script>
const {messaging} = JSON.parse(new URL(location.href).searchParams.get('filePicker'));
const channel = new MessageChannel();
channel.port1.onmessage = ({data}) => {
    if (data.type === 'activate') {
        channel.port1.postMessage({type:'command', id:1, data:{command:'authenticate'}});
    }
    if (data.type === 'result' && data.id === 1 && data.data.token === 'fixture-drive-token') {
        channel.port1.postMessage({type:'command', id:2, data:{command:'pick', items:[{
            id:'doc-1', name:'Trip plan.docx', parentReference:{driveId:'drive-1'},
            '@sharePoint.endpoint':'https://api.onedrive.com/v1.0'
        }]}});
    }
};
opener.postMessage({type:'initialize', channelId:messaging.channelId}, messaging.origin, [channel.port2]);
</script>
"""


def simulate_onedrive(context, text):
    # Replace the lazy MSAL module only. The real browser popup and MessageChannel still run.
    chunks = BACKEND.parent / 'build' / '_app' / 'immutable' / 'chunks'
    [msal] = [path for path in chunks.glob('*.js') if ' as PublicClientApplication' in path.read_text()]
    context.route(
        f'**/chunks/{msal.name}', lambda route: route.fulfill(content_type='application/javascript', body=MSAL)
    )

    def picker(route):
        assert route.request.method == 'POST'
        assert parse_qs(route.request.post_data)['access_token'] == ['fixture-drive-token']
        route.fulfill(content_type='text/html', body=ONEDRIVE)

    def metadata(route):
        assert route.request.headers['authorization'] == 'Bearer fixture-drive-token'
        route.fulfill(json={'@content.downloadUrl': 'https://download.example.test/trip'})

    def download(route):
        assert 'authorization' not in route.request.headers
        document = Document()
        document.add_paragraph(text)
        data = io.BytesIO()
        document.save(data)
        route.fulfill(
            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', body=data.getvalue()
        )

    context.route('https://onedrive.live.com/picker**', picker)
    context.route('https://api.onedrive.com/v1.0/drives/drive-1/items/doc-1', metadata)
    context.route('https://download.example.test/trip', download)


@pytest.mark.parametrize('service', ['google', 'onedrive'])
def test_drive_document_in_chat(tmp_path, service):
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
            'ENABLE_GOOGLE_DRIVE_INTEGRATION': str(service == 'google'),
            'ENABLE_ONEDRIVE_INTEGRATION': str(service == 'onedrive'),
            'ONEDRIVE_CLIENT_ID_PERSONAL': 'fixture-client',
            'GOOGLE_DRIVE_CLIENT_ID': '456-example.apps.googleusercontent.com',
            'GOOGLE_DRIVE_API_KEY': 'fixture-key',
            'BYPASS_EMBEDDING_AND_RETRIEVAL': 'true',
        }
        with run_server(tmp_path, env) as url, playwright.sync_playwright() as runner:
            browser = runner.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
            page = browser.new_page(base_url=url, locale='en-US')
            page.context.route(
                '**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort()
            )
            if service == 'onedrive':
                simulate_onedrive(page.context, text)
                filename = 'Trip plan.docx'
            else:
                page.add_init_script(PICKER)
                export = 'https://www.googleapis.com/drive/v3/files/doc-1/export?mimeType=text%2Fplain'
                page.route(export, lambda route: route.fulfill(content_type='text/plain', body=text))
                filename = 'Trip plan.txt'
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
                if service == 'onedrive':
                    page.get_by_text('Microsoft OneDrive', exact=True).click()
                    page.get_by_text('Microsoft OneDrive (personal)', exact=True).click()
                else:
                    page.get_by_text('Google Drive', exact=True).click()
            assert upload.value.ok
            assert upload.value.json()['filename'] == filename
            assert 'fixture-drive-token' not in json.dumps(upload.value.request.headers)
            box.fill('When does the train leave?')
            page.locator('#send-message-button').click(timeout=15000)
            playwright.expect(page.get_by_text('Fixture.', exact=True)).to_be_visible(timeout=20000)
            assert any(text in json.dumps(body['messages']) for body in received if body.get('stream'))
            assert 'fixture-drive-token' not in json.dumps(received)
            browser.close()
