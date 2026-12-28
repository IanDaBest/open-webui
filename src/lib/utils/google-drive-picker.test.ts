import { afterEach, expect, it, vi } from 'vitest';

const doc = {
	id: 'abc_123-Z',
	name: 'Trip plan',
	mimeType: 'application/vnd.google-apps.document'
};

afterEach(() => {
	vi.unstubAllGlobals();
	vi.resetModules();
});

async function setup(documents = [doc], action = 'picked') {
	const download = vi.fn(async (_url: URL, _options: RequestInit) => new Response('train at noon'));
	vi.stubGlobal('fetch', (url: URL | string, options: RequestInit) =>
		url === '/api/config'
			? Promise.resolve(
					Response.json({
						google_drive: { client_id: '456-test.apps.googleusercontent.com', api_key: 'test' }
					})
				)
			: download(url as URL, options)
	);
	vi.stubGlobal('gapi', { load: (_name: string, ready: () => void) => ready() });
	const auth = vi.fn((config) => ({
		requestAccessToken: () => config.callback({ access_token: 'selection-token' })
	}));
	const view = {
		setMode: vi.fn().mockReturnThis(),
		setIncludeFolders: vi.fn().mockReturnThis(),
		setSelectFolderEnabled: vi.fn().mockReturnThis(),
		setMimeTypes: vi.fn().mockReturnThis()
	};
	const picker = {
		enableFeature: vi.fn().mockReturnThis(),
		addView: vi.fn().mockReturnThis(),
		setOAuthToken: vi.fn().mockReturnThis(),
		setDeveloperKey: vi.fn().mockReturnThis(),
		setAppId: vi.fn().mockReturnThis(),
		setMaxItems: vi.fn().mockReturnThis(),
		setCallback: vi.fn().mockReturnThis(),
		build: () => ({
			setVisible: () => picker.setCallback.mock.calls.at(-1)?.[0]({ action, documents })
		})
	};
	vi.stubGlobal('google', {
		accounts: { oauth2: { initTokenClient: auth } },
		picker: {
			PickerBuilder: vi.fn(() => picker),
			DocsView: vi.fn(() => view),
			DocsViewMode: { LIST: 'list' },
			Feature: { NAV_HIDDEN: 'nav', MULTISELECT_ENABLED: 'multi' },
			Response: { ACTION: 'action', DOCUMENTS: 'documents' },
			Action: { PICKED: 'picked', CANCEL: 'cancel', ERROR: 'error' },
			Document: { ID: 'id', NAME: 'name', MIME_TYPE: 'mimeType' }
		}
	});
	const { createPicker } = await import('./google-drive-picker');
	return { createPicker, auth, picker, view, download };
}

it('requests only drive.file and exports a native document as a text attachment', async () => {
	const { createPicker, auth, picker, view, download } = await setup();
	const result = await createPicker(2);
	expect(auth).toHaveBeenCalledWith(
		expect.objectContaining({
			scope: 'https://www.googleapis.com/auth/drive.file',
			include_granted_scopes: false
		})
	);
	expect(picker.setAppId).toHaveBeenCalledWith('456');
	expect(picker.setMaxItems).toHaveBeenCalledWith(2);
	expect(view.setMimeTypes.mock.calls[0][0].split(',')).toContain(doc.mimeType);
	const [url, options] = download.mock.calls[0];
	expect(String(url)).toBe(
		'https://www.googleapis.com/drive/v3/files/abc_123-Z/export?mimeType=text%2Fplain'
	);
	expect(options.headers).toEqual({ Authorization: 'Bearer selection-token' });
	expect(result?.errors).toEqual([]);
	expect(result?.files[0]).toMatchObject({ name: 'Trip plan.txt', type: 'text/plain' });
	expect(await result?.files[0].text()).toBe('train at noon');
});

it('keeps supported downloads and rejects unknown types before fetching', async () => {
	const { createPicker, download } = await setup([
		{ ...doc, name: 'Report.pdf', mimeType: 'application/pdf' },
		{ ...doc, name: 'Drawing', mimeType: 'application/vnd.google-apps.drawing' },
		{ ...doc, id: '../other' }
	]);
	const result = await createPicker();
	expect(download).toHaveBeenCalledTimes(1);
	expect(String(download.mock.calls[0][0])).toBe(
		'https://www.googleapis.com/drive/v3/files/abc_123-Z?alt=media'
	);
	expect(result?.files.map((file) => file.name)).toEqual(['Report.pdf']);
	expect(result?.errors[0]).toContain('Drawing: Unsupported file type');
	expect(result?.errors[1]).toContain('details missing');
});

it.each([401, 403, 404])(
	'reports %i without exposing response content and requests fresh authorization',
	async (status) => {
		const { createPicker, auth, download } = await setup();
		download.mockResolvedValueOnce(new Response('sensitive details', { status }));
		const result = await createPicker();
		expect(result?.files).toEqual([]);
		expect(result?.errors[0]).toContain(status === 401 ? 'authorization expired' : 'permission');
		expect(result?.errors[0]).not.toContain('sensitive details');
		expect((await createPicker())?.files).toHaveLength(1);
		expect(auth).toHaveBeenCalledTimes(2);
	}
);

it('does not download anything after denied consent or cancellation', async () => {
	const { createPicker, auth, download } = await setup([doc], 'cancel');
	auth.mockImplementationOnce((config) => ({
		requestAccessToken: () => config.callback({ error: 'access_denied' })
	}));
	await expect(createPicker()).rejects.toThrow('access was denied');
	expect(await createPicker()).toBeNull();
	expect(download).not.toHaveBeenCalled();
});

it('rejects a selection over the remaining limit before downloading', async () => {
	const { createPicker, download } = await setup([doc, doc]);
	await expect(createPicker(1)).rejects.toThrow('Select fewer files');
	expect(download).not.toHaveBeenCalled();
});
