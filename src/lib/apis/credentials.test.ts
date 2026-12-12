import { afterEach, expect, it, vi } from 'vitest';
import { userSignIn } from './auths';
import { registerOAuthClient } from './configs';
import { updateOpenAIConfig } from './openai';

vi.mock('$lib/constants', () => ({
	WEBUI_API_BASE_URL: '/api/v1',
	OPENAI_API_BASE_URL: '/openai'
}));

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

it('reports credential validation failures without printing echoed inputs', async () => {
	const secret = 'synthetic-credential';
	const error = vi.spyOn(console, 'error').mockImplementation(() => {});
	vi.stubGlobal('fetch', async () =>
		Response.json({ detail: 'Invalid settings', input: secret }, { status: 422 })
	);

	await expect(userSignIn('owner@example.test', secret)).rejects.toBe('Invalid settings');
	await expect(
		registerOAuthClient('', {
			url: 'https://tool.example.test',
			client_id: 'fixture',
			client_secret: secret
		})
	).rejects.toBe('Invalid settings');
	await expect(
		updateOpenAIConfig('', {
			ENABLE_OPENAI_API: false,
			OPENAI_API_BASE_URLS: ['https://model.example.test'],
			OPENAI_API_KEYS: [secret],
			OPENAI_API_CONFIGS: {}
		})
	).rejects.toBe('Invalid settings');
	expect(JSON.stringify(error.mock.calls)).not.toContain(secret);
});
