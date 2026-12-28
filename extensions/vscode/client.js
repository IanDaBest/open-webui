const http = require('node:http');
const { randomBytes, randomUUID, createHash } = require('node:crypto');
const { once } = require('node:events');
const { setTimeout: delay } = require('node:timers/promises');
const { io } = require('socket.io-client');

const sessions = '/api/v1/auths/sessions';
const chats = '/api/v1/chats';

function workspace(value) {
	const url = new URL(value);
	if (
		url.username ||
		url.password ||
		url.pathname !== '/' ||
		url.search ||
		url.hash ||
		!(
			url.protocol === 'https:' ||
			(url.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname))
		)
	) {
		throw new Error('Enter an HTTPS workspace origin or a loopback development server.');
	}
	return url.origin;
}

async function request({ origin, token }, path, body, method = body ? 'POST' : 'GET') {
	const response = await fetch(workspace(origin) + path, {
		method,
		redirect: 'error',
		signal: AbortSignal.timeout(30000),
		headers: {
			...(token && { Authorization: 'Bearer ' + token }),
			...(body && { 'Content-Type': 'application/json' })
		},
		body: JSON.stringify(body)
	});
	if (!response.ok)
		throw new Error(
			response.status === 401
				? 'Access denied or expired. Sign in again.'
				: 'Workspace returned HTTP ' + response.status + '. Reopen the chat before retrying.'
		);
	return response.json();
}

async function signIn(value, openBrowser) {
	const origin = workspace(value);
	const verifier = randomBytes(32).toString('base64url');
	const state = randomBytes(32).toString('base64url');
	const server = http.createServer();
	try {
		server.listen(0, '127.0.0.1');
		await once(server, 'listening');
		const host = '127.0.0.1:' + server.address().port;
		const redirect_uri = 'http://' + host + '/callback';
		const { session_id } = await request({ origin }, sessions + '/requests', {
			name: 'VS Code',
			state,
			redirect_uri,
			code_challenge: createHash('sha256').update(verifier).digest('base64url')
		});
		let timer;
		const callback = new Promise((resolve, reject) => {
			timer = setTimeout(() => reject(new Error('Sign-in timed out.')), 120000);
			server.on('request', (req, res) => {
				res.setHeader('Cache-Control', 'no-store');
				res.setHeader('Content-Type', 'text/plain');
				const params = new URLSearchParams(req.url.split('?')[1]);
				if (
					req.method !== 'GET' ||
					req.headers.host !== host ||
					!req.url.startsWith('/callback?') ||
					params.get('state') !== state ||
					!params.get('code')
				) {
					res.writeHead(400).end('Invalid callback.');
					return;
				}
				res.end('Return to VS Code to check sign-in.');
				resolve(params.get('code'));
			});
		});
		try {
			const launch = Promise.resolve(
				openBrowser(origin + '/auth/sessions/' + encodeURIComponent(session_id))
			);
			const [code] = await Promise.all([
				callback,
				launch.then((ok) => {
					if (!ok) throw new Error('Browser could not open.');
					return ok;
				})
			]);
			const { token } = await request({ origin }, sessions + '/exchange', {
				session_id,
				redirect_uri,
				code,
				code_verifier: verifier
			});
			if (!token) throw new Error('No session received.');
			return { origin, token, session_id };
		} finally {
			clearTimeout(timer);
		}
	} finally {
		server.close();
		server.closeAllConnections();
	}
}

const pathFor = (id) => chats + '/' + encodeURIComponent(id);
const list = (session) => request(session, chats + '/list');
const load = (session, id) => request(session, pathFor(id));
const revoke = (session) =>
	request(session, sessions + '/' + encodeURIComponent(session.session_id), undefined, 'DELETE');

function branch(history) {
	const result = [],
		seen = new Set();
	let id = history.currentId;
	while (id != null) {
		const item = history.messages[id];
		if (!item || seen.has(id) || item.mergeParents)
			throw new Error('Open this merged or incomplete history in the web app.');
		seen.add(id);
		result.push(item);
		id = item.parentId;
	}
	return result.reverse();
}

function generationParams(saved) {
	// Keep saved tool permissions. Omission can grant full access on the server.
	const controls = new Set(['system', 'stream_response', 'model_controls']);
	const params = Object.fromEntries(
		Object.entries(saved ?? {}).filter(([key, value]) => value !== null && !controls.has(key))
	);
	params.tool_approval_mode ??= 'ask';
	if (params.stop) {
		const tokens = Array.isArray(params.stop)
			? params.stop
			: params.stop.split(',').map((s) => s.trim());
		params.stop = tokens.filter(Boolean).map((token) => {
			try {
				return decodeURIComponent(JSON.parse(`"${token.replace(/"/g, '\\"')}"`));
			} catch {
				return token;
			}
		});
	}
	return params;
}

function paused(reply) {
	return (
		reply?.done === false &&
		reply.output?.some(
			(item) =>
				item.type === 'function_call' &&
				['pending', 'queued', 'requires_approval'].includes(item.status)
		)
	);
}

function canCancel(history, id, accepted, runs) {
	if (runs.length) return runs.some((run) => accepted.includes(run));
	// With no runs, the endpoint finalizes every unfinished assistant turn.
	return (
		history.currentId === id &&
		paused(history.messages[id]) &&
		!Object.entries(history.messages).some(
			([key, m]) => key !== id && m.role === 'assistant' && m.done === false
		)
	);
}

async function send(session, chatId, parent, model, text, append, stop) {
	const path = pathFor(chatId);
	const id = randomUUID();
	const socket = io(workspace(session.origin), {
		autoConnect: false,
		forceNew: true,
		reconnection: false,
		transports: ['websocket'],
		path: '/ws/socket.io',
		auth: { token: session.token }
	});
	socket.on('events', (event) => {
		const data = event?.data;
		if (
			event?.chat_id === chatId &&
			event.message_id === id &&
			data?.type === 'response:completion' &&
			data.data?.type === 'response.output_text.delta' &&
			typeof data.data.delta === 'string'
		)
			append(data.data.delta);
	});
	try {
		await new Promise((resolve, reject) => {
			socket.once('connect', resolve);
			socket.once('connect_error', () => reject(new Error('Cannot connect to workspace events.')));
			socket.connect();
		});
		const current = await load(session, chatId);
		if (current.chat.history.currentId !== parent || !socket.connected)
			throw new Error('Chat or connection changed. Reopen the chat.');
		if (stop.requested) return;
		const user_message = {
			id: randomUUID(),
			role: 'user',
			content: text,
			parentId: parent,
			childrenIds: [id],
			models: [model],
			timestamp: Math.floor(Date.now() / 1000)
		};
		const system = current.chat.params?.system;
		const accepted = await request(session, '/api/chat/completions', {
			chat_id: chatId,
			params: generationParams(current.chat.params),
			session_id: socket.id,
			model,
			stream: true,
			id,
			user_message,
			parent_id: parent,
			messages: [
				...(system ? [{ role: 'system', content: system }] : []),
				{ role: 'user', content: text }
			]
		});
		if (accepted.chat_id !== chatId || !accepted.run_ids?.length)
			throw new Error('Check saved history before retrying.');
		// Saved history remains authoritative when events are missed. Never replay a POST.
		let cancelled = false;
		for (let attempt = 0; attempt < 600; attempt++) {
			const { history } = (await load(session, chatId)).chat;
			const reply = history.messages[id];
			if (reply?.done) return reply;
			if (stop.requested && !cancelled) {
				const { run_ids } = await request(session, path + '/runs');
				if (canCancel(history, id, accepted.run_ids, run_ids)) {
					await request(session, path + '/runs/cancel', {});
					cancelled = true;
					await delay(500);
					continue;
				}
			}
			if (paused(reply))
				throw new Error('Reply paused. Open this chat in the web app to respond or stop it.');
			await delay(1000);
		}
		throw new Error('Stopped monitoring. Check the web app for active runs.');
	} finally {
		socket.disconnect();
	}
}

module.exports = {
	workspace,
	signIn,
	list,
	load,
	branch,
	send,
	revoke,
	generationParams,
	paused,
	canCancel
};
