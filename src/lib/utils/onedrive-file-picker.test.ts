import { afterEach, expect, it, vi } from 'vitest';
import { pickAndDownloadFiles } from './onedrive-file-picker';

const { login, silent } = vi.hoisted(() => ({ login: vi.fn(), silent: vi.fn() }));
vi.mock('@azure/msal-browser', () => ({
	PublicClientApplication: class {
		async initialize() {}
		loginPopup = login;
		acquireTokenSilent = silent;
	}
}));

const item = {
	name: 'Trip.docx',
	id: 'file',
	parentReference: { driveId: 'drive' },
	'@sharePoint.endpoint': 'https://api.onedrive.com/v1.0'
};

afterEach(() => {
	vi.unstubAllGlobals();
	vi.resetAllMocks();
});

function setup(items: unknown[] = [item], command = 'pick') {
	const account = { homeAccountId: 'selected' };
	login.mockResolvedValue({ account, accessToken: 'initial' });
	silent.mockResolvedValue({ accessToken: 'selected-token' });
	const metadata = vi
		.fn()
		.mockResolvedValue(Response.json({ '@content.downloadUrl': 'https://cdn.example/trip' }));
	const content = vi.fn().mockResolvedValue(new Response('bytes'));
	vi.stubGlobal(
		'fetch',
		vi.fn((url: string, options: RequestInit) => {
			if (url === '/api/config')
				return Promise.resolve(
					Response.json({
						onedrive: {
							client_id_personal: 'personal-id',
							client_id_business: 'business-id',
							sharepoint_url: 'https://tenant-my.sharepoint.com'
						}
					})
				);
			return url === 'https://cdn.example/trip' ? content(url, options) : metadata(url, options);
		})
	);

	let initialize: Function;
	const port = {
		close: vi.fn(),
		onmessage: undefined as Function | undefined,
		postMessage(message: { type: string }) {
			if (message.type === 'activate')
				port.onmessage?.({ data: { type: 'command', id: 1, data: { command, items } } });
		}
	};
	const form = {
		action: '',
		appendChild: vi.fn(),
		submit() {
			const url = new URL(form.action);
			const { messaging } = JSON.parse(url.searchParams.get('filePicker')!);
			const event = {
				source: popup,
				ports: [port],
				data: { type: 'initialize', channelId: messaging.channelId }
			};
			initialize({ ...event, origin: 'https://wrong.example' });
			expect(port.onmessage).toBeUndefined();
			initialize({ ...event, origin: url.origin });
		}
	};
	const popup = {
		close: vi.fn(),
		document: {
			createElement: (tag: string) => (tag === 'form' ? form : {}),
			body: { appendChild: vi.fn() }
		}
	};
	vi.stubGlobal('window', {
		location: { origin: 'https://workspace.example' },
		open: vi.fn(() => popup),
		addEventListener: (_: string, handler: Function) => {
			initialize = handler;
		},
		removeEventListener: vi.fn(),
		setTimeout: vi.fn(),
		clearTimeout: vi.fn(),
		setInterval: vi.fn(),
		clearInterval: vi.fn()
	});
	return { account, metadata, content, popup, port };
}

it('requests personal read access and sends the token only on the file lookup', async () => {
	const { account, metadata, content, popup, port } = setup();
	const result = await pickAndDownloadFiles('personal', 1);
	expect(login).toHaveBeenCalledWith({ scopes: ['OneDrive.ReadOnly'], prompt: 'select_account' });
	expect(silent).toHaveBeenCalledWith({ account, scopes: ['OneDrive.ReadOnly'] });
	expect(metadata).toHaveBeenCalledWith('https://api.onedrive.com/v1.0/drives/drive/items/file', {
		headers: { Authorization: 'Bearer selected-token' },
		redirect: 'error'
	});
	expect(content).toHaveBeenCalledWith('https://cdn.example/trip', {
		credentials: 'omit',
		referrerPolicy: 'no-referrer'
	});
	expect(result?.files[0].name).toBe('Trip.docx');
	expect(popup.close).toHaveBeenCalled();
	expect(port.close).toHaveBeenCalled();
});

it('limits work account access to the configured SharePoint origin', async () => {
	const { metadata } = setup([
		{ ...item, '@sharePoint.endpoint': 'https://tenant-my.sharepoint.com/_api/v2.0' },
		item
	]);
	const result = await pickAndDownloadFiles('organizations');
	expect(login).toHaveBeenCalledWith(
		expect.objectContaining({ scopes: ['https://tenant-my.sharepoint.com/MyFiles.Read'] })
	);
	expect(metadata).toHaveBeenCalledTimes(1);
	expect(result?.files).toHaveLength(1);
	expect(result?.errors[0]).toContain('connected OneDrive site');
});

it.each([401, 403, 404])(
	'reports a %i file lookup without leaking the response',
	async (status) => {
		const { metadata, content } = setup();
		metadata.mockResolvedValueOnce(new Response('private details', { status }));
		const result = await pickAndDownloadFiles();
		expect(result?.errors[0]).toContain(status === 401 ? 'Sign in again' : 'permissions');
		expect(result?.errors[0]).not.toContain('private details');
		expect(content).not.toHaveBeenCalled();
	}
);

it('keeps consent errors private and cancels without downloading', async () => {
	const { metadata } = setup([], 'close');
	login.mockRejectedValueOnce(new Error('private'));
	await expect(pickAndDownloadFiles()).rejects.toThrow('approve read access');
	expect(await pickAndDownloadFiles()).toBeNull();
	expect(metadata).not.toHaveBeenCalled();
});

it('checks capacity before consent and again before downloading', async () => {
	const { metadata } = setup([item, item]);
	await expect(pickAndDownloadFiles('personal', 0)).rejects.toThrow('Remove an attachment');
	expect(login).not.toHaveBeenCalled();
	await expect(pickAndDownloadFiles('personal', 1)).rejects.toThrow('number of files');
	expect(metadata).not.toHaveBeenCalled();
});
