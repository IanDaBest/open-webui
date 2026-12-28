import { v4 as uuidv4 } from 'uuid';

type Account = 'personal' | 'organizations';

interface OneDriveFileInfo {
	id: string;
	name: string;
	parentReference: { driveId: string };
	'@sharePoint.endpoint': string;
}

async function configure(account: Account) {
	const response = await fetch('/api/config', { credentials: 'include' });
	if (!response.ok) throw new Error('Unable to load OneDrive settings.');
	const { onedrive } = await response.json();
	const personal = account === 'personal';
	const clientId = personal ? onedrive?.client_id_personal : onedrive?.client_id_business;
	if (!clientId) throw new Error('OneDrive is not configured for this account type.');

	if (!personal && !onedrive.sharepoint_url)
		throw new Error('Configure the SharePoint URL before selecting files.');
	const base = personal
		? new URL('https://onedrive.live.com/picker')
		: new URL('https://' + (onedrive.sharepoint_url || '').replace(/^https?:\/\//, ''));
	if (base.username || base.password || base.search || base.hash) {
		throw new Error('Check the configured SharePoint URL.');
	}
	const tenant = personal ? 'consumers' : onedrive.sharepoint_tenant_id || 'organizations';
	const { PublicClientApplication } = await import('@azure/msal-browser');
	const msal = new PublicClientApplication({
		auth: {
			authority: `https://login.microsoftonline.com/${tenant}`,
			clientId,
			redirectUri: window.location.origin
		},
		cache: { cacheLocation: 'memoryStorage' }
	});
	await msal.initialize();

	// Limit delegated reads to this picker session. Never inherit another workspace user's account.
	const scopes = personal ? ['OneDrive.ReadOnly'] : [`${base.origin}/MyFiles.Read`];
	const login = await msal.loginPopup({ scopes, prompt: 'select_account' }).catch(() => {
		throw new Error('OneDrive sign-in did not finish. Allow pop-ups and approve read access.');
	});
	if (!login.account || !login.accessToken)
		throw new Error('Authorize OneDrive read access and try again.');

	const token = async () => {
		const result = await msal.acquireTokenSilent({ account: login.account, scopes }).catch(() => {
			throw new Error('OneDrive access expired. Select the file again to sign in.');
		});
		if (!result.accessToken) throw new Error('OneDrive read access is required.');
		return result.accessToken;
	};
	return { personal, base, initialToken: login.accessToken, token };
}

type Session = Awaited<ReturnType<typeof configure>>;

async function download(item: OneDriveFileInfo, session: Session) {
	const driveId = item?.parentReference?.driveId;
	const endpoint = item?.['@sharePoint.endpoint'];
	if (!item?.name || !item.id || !driveId || !endpoint) {
		throw new Error('Missing OneDrive file details. Select a file and try again.');
	}
	const api = new URL(endpoint);
	const origin = session.personal ? 'https://api.onedrive.com' : session.base.origin;
	if (api.origin !== origin || api.username || api.password || api.search || api.hash) {
		throw new Error('Select a file from the connected OneDrive site.');
	}
	const path = `drives/${encodeURIComponent(driveId)}/items/${encodeURIComponent(item.id)}`;
	const response = await fetch(`${api.href.replace(/\/$/, '')}/${path}`, {
		headers: { Authorization: `Bearer ${await session.token()}` },
		redirect: 'error'
	});
	if (response.status === 401) throw new Error('OneDrive access expired. Sign in again.');
	if (response.status === 403 || response.status === 404) {
		throw new Error('File unavailable. Check the Microsoft account and file permissions.');
	}
	if (!response.ok) throw new Error(`OneDrive file lookup failed (${response.status}).`);
	const metadata = await response.json();
	const url = metadata['@content.downloadUrl'] ?? metadata['@microsoft.graph.downloadUrl'];
	if (metadata.folder || !url || new URL(url).protocol !== 'https:') {
		throw new Error('Choose a downloadable OneDrive file.');
	}
	// This short-lived URL is already authorized. Never forward the picker token or cookies.
	const content = await fetch(url, { credentials: 'omit', referrerPolicy: 'no-referrer' });
	if (!content.ok) throw new Error('Download failed. Check file access and select it again.');
	const blob = await content.blob();
	return new File([blob], item.name, { type: blob.type || 'application/octet-stream' });
}

function selectFiles(session: Session, maxCount?: number): Promise<OneDriveFileInfo[] | null> {
	const channelId = uuidv4();
	const params = {
		sdk: '8.0',
		entry: { oneDrive: session.personal ? { files: {} } : {} },
		authentication: {},
		messaging: { origin: window.location.origin, channelId },
		search: { enabled: true },
		selection: { mode: 'multiple', maximumCount: maxCount },
		typesAndSources: {
			mode: 'files',
			pivots: { oneDrive: true, recent: true, myOrganization: !session.personal }
		},
		commands: { upload: { enabled: false }, createFolder: { enabled: false } }
	};
	const url = new URL(session.base);
	if (!session.personal)
		url.pathname = url.pathname.replace(/\/$/, '') + '/_layouts/15/FilePicker.aspx';
	url.searchParams.set('filePicker', JSON.stringify(params));
	const popup = window.open('', '_blank', 'width=800,height=600');
	if (!popup) throw new Error('Allow pop-ups to open the OneDrive picker.');

	return new Promise((resolve, reject) => {
		let port: MessagePort | undefined;
		const startup = window.setTimeout(() => {
			finish(
				null,
				new Error('OneDrive did not open. Check your account and picker settings, then try again.')
			);
		}, 60000);
		const closed = window.setInterval(() => {
			if (popup.closed) finish(null);
		}, 500);

		function finish(items: OneDriveFileInfo[] | null, error?: Error) {
			window.clearTimeout(startup);
			window.clearInterval(closed);
			window.removeEventListener('message', initialize);
			port?.close();
			popup?.close();
			if (error) reject(error);
			else resolve(items);
		}

		async function handleCommand({ data }: MessageEvent) {
			if (data?.type !== 'command') return;
			const { id, data: command } = data;
			port?.postMessage({ type: 'acknowledge', id });
			const reply = (data: object) => port?.postMessage({ type: 'result', id, data });
			switch (command?.command) {
				case 'authenticate':
					try {
						if (
							!session.personal &&
							command.resource &&
							new URL(command.resource).origin !== url.origin
						) {
							throw new Error('Choose a file from the configured SharePoint site.');
						}
						reply({ result: 'token', token: await session.token() });
					} catch (error) {
						reply({
							result: 'error',
							error: { code: 'tokenError', message: 'Authorization failed' }
						});
						finish(
							null,
							error instanceof Error ? error : new Error('OneDrive authorization failed.')
						);
					}
					break;
				case 'close':
					finish(null);
					break;
				case 'pick':
					if (
						!Array.isArray(command.items) ||
						!command.items.length ||
						(maxCount !== undefined && command.items.length > maxCount)
					) {
						finish(
							null,
							new Error('Invalid OneDrive selection. Check the number of files and try again.')
						);
						return;
					}
					reply({ result: 'success' });
					finish(command.items);
					break;
				default:
					reply({ result: 'error', error: { code: 'unsupportedCommand' } });
			}
		}

		function initialize(event: MessageEvent) {
			if (
				event.source !== popup ||
				event.origin !== url.origin ||
				event.data?.type !== 'initialize' ||
				event.data.channelId !== channelId ||
				!event.ports[0]
			)
				return;
			port?.close();
			window.clearTimeout(startup);
			port = event.ports[0];
			port.onmessage = handleCommand;
			port.postMessage({ type: 'activate' });
		}

		try {
			window.addEventListener('message', initialize);
			const form = popup.document.createElement('form');
			form.action = url.href;
			form.method = 'POST';
			const input = popup.document.createElement('input');
			input.type = 'hidden';
			input.name = 'access_token';
			input.value = session.initialToken;
			form.appendChild(input);
			popup.document.body.appendChild(form);
			form.submit();
		} catch {
			finish(null, new Error('Could not start the OneDrive picker. Allow pop-ups and try again.'));
		}
	});
}

export async function pickAndDownloadFiles(account: Account = 'personal', maxCount?: number) {
	if (maxCount !== undefined && maxCount <= 0)
		throw new Error('Remove an attachment before adding more files.');
	const session = await configure(account);
	const items = await selectFiles(session, maxCount);
	if (!items) return null;
	const files: File[] = [];
	const errors: string[] = [];
	for (const item of items) {
		try {
			files.push(await download(item, session));
		} catch (error) {
			errors.push(
				`${item?.name ?? 'File'}: ${error instanceof Error ? error.message : 'OneDrive download failed.'}`
			);
		}
	}
	return { files, errors };
}
