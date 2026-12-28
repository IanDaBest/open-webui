// Google Drive Picker API configuration
let API_KEY = '';
let CLIENT_ID = '';

// Function to fetch credentials from backend config
async function getCredentials() {
	const response = await fetch('/api/config');
	if (!response.ok) {
		throw new Error('Failed to fetch Google Drive credentials');
	}
	const config = await response.json();
	API_KEY = config.google_drive?.api_key;
	CLIENT_ID = config.google_drive?.client_id;

	if (!API_KEY || !CLIENT_ID) {
		throw new Error('Google Drive API credentials not configured');
	}
}
const SCOPE = 'https://www.googleapis.com/auth/drive.file';

// Native documents need an export. The attachment pipeline uses the filename extension.
const formats = new Map<string, { type: string; extension: string } | null>([
	['application/pdf', null],
	['text/plain', null],
	['application/vnd.openxmlformats-officedocument.wordprocessingml.document', null],
	['application/vnd.google-apps.document', { type: 'text/plain', extension: '.txt' }],
	['application/vnd.google-apps.spreadsheet', { type: 'text/csv', extension: '.csv' }],
	['application/vnd.google-apps.presentation', { type: 'text/plain', extension: '.txt' }]
]);

let initialized = false;

export const loadGoogleDriveApi = () => {
	return new Promise((resolve, reject) => {
		if (typeof gapi === 'undefined') {
			const script = document.createElement('script');
			script.src = 'https://apis.google.com/js/api.js';
			script.onload = () => {
				gapi.load('picker', () => {
					resolve(true);
				});
			};
			script.onerror = reject;
			document.body.appendChild(script);
		} else {
			gapi.load('picker', () => {
				resolve(true);
			});
		}
	});
};

export const loadGoogleAuthApi = () => {
	return new Promise((resolve, reject) => {
		if (typeof google === 'undefined' || !google.accounts?.oauth2) {
			const script = document.createElement('script');
			script.src = 'https://accounts.google.com/gsi/client';
			script.onload = resolve;
			script.onerror = reject;
			document.body.appendChild(script);
		} else {
			resolve(true);
		}
	});
};

// Keep the token in this selection only, including when workspace accounts change.
const getAuthToken = () =>
	new Promise<string>((resolve, reject) => {
		const tokenClient = google.accounts.oauth2.initTokenClient({
			client_id: CLIENT_ID,
			scope: SCOPE,
			include_granted_scopes: false,
			callback: (response: any) => {
				if (response.access_token && !response.error) {
					resolve(response.access_token);
				} else {
					reject(new Error('Google Drive access was denied. Authorize access to select files.'));
				}
			},
			error_callback: () =>
				reject(new Error('Google sign-in did not finish. Check pop-ups and try again.'))
		});
		tokenClient.requestAccessToken();
	});

const initialize = async () => {
	if (!initialized) {
		await getCredentials();

		await Promise.all([loadGoogleDriveApi(), loadGoogleAuthApi()]);
		initialized = true;
	}
};

const downloadGoogleDriveFile = async (doc: any, token: string): Promise<File> => {
	const id = doc?.[google.picker.Document.ID];
	const name = doc?.[google.picker.Document.NAME];
	const mime = doc?.[google.picker.Document.MIME_TYPE];
	if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(id) || typeof name !== 'string' || !name) {
		throw new Error('Required file details missing.');
	}
	const format = formats.get(mime);
	if (format === undefined) {
		throw new Error(
			'Unsupported file type. Choose PDF, plain text, DOCX, Google Docs, Sheets or Slides.'
		);
	}
	const url = new URL(`https://www.googleapis.com/drive/v3/files/${id}${format ? '/export' : ''}`);
	if (format) url.searchParams.set('mimeType', format.type);
	else url.searchParams.set('alt', 'media');

	const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
	if (response.status === 401)
		throw new Error('Google Drive authorization expired. Select the file again.');
	if (response.status === 403 || response.status === 404) {
		throw new Error(
			'File unavailable. Check your Google account and permission to download this file.'
		);
	}
	if (!response.ok) throw new Error(`Google Drive download failed (${response.status}).`);

	const blob = await response.blob();
	const filename =
		format && !name.toLowerCase().endsWith(format.extension) ? name + format.extension : name;
	return new File([blob], filename, { type: format?.type ?? mime });
};

export const createPicker = async (
	maxCount?: number
): Promise<{ files: File[]; errors: string[] } | null> => {
	await initialize();
	const token = await getAuthToken();
	return new Promise((resolve, reject) => {
		const pickerBuilder = new google.picker.PickerBuilder()
			.enableFeature(google.picker.Feature.NAV_HIDDEN)
			.enableFeature(google.picker.Feature.MULTISELECT_ENABLED)
			.addView(
				new google.picker.DocsView()
					.setMode(google.picker.DocsViewMode.LIST)
					.setIncludeFolders(false)
					.setSelectFolderEnabled(false)
					.setMimeTypes([...formats.keys()].join(','))
			)
			.setOAuthToken(token)
			.setDeveloperKey(API_KEY)
			// drive.file only grants access to picked files when the picker knows the project number
			.setAppId(CLIENT_ID.split('-')[0])
			.setCallback(async (data: any) => {
				if (data[google.picker.Response.ACTION] === google.picker.Action.PICKED) {
					const files: File[] = [];
					const errors: string[] = [];

					const documents = data[google.picker.Response.DOCUMENTS];
					if (
						!Array.isArray(documents) ||
						(maxCount !== undefined && documents.length > maxCount)
					) {
						reject(new Error('Invalid Google Drive selection. Select fewer files and try again.'));
						return;
					}
					for (const doc of documents) {
						try {
							files.push(await downloadGoogleDriveFile(doc, token));
						} catch (error) {
							errors.push(
								`${doc?.[google.picker.Document.NAME] ?? 'File'}: ${error instanceof Error ? error.message : error}`
							);
						}
					}

					resolve({ files, errors });
				} else if (data[google.picker.Response.ACTION] === google.picker.Action.CANCEL) {
					resolve(null);
				} else if (data[google.picker.Response.ACTION] === google.picker.Action.ERROR) {
					reject(new Error('Google Drive picker failed. Check your account and try again.'));
				}
			});
		if (maxCount) {
			pickerBuilder.setMaxItems(maxCount);
		}
		pickerBuilder.build().setVisible(true);
	});
};
