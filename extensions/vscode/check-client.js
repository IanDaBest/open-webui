const test = require('node:test');
const assert = require('node:assert/strict');
const { workspace, branch } = require('./client');

test('restrict workspace endpoints to HTTPS origins or local development', () => {
	assert.equal(workspace('https://chat.example.test/'), 'https://chat.example.test');
	assert.equal(workspace('http://127.0.0.1:8080'), 'http://127.0.0.1:8080');
	for (const value of [
		'http://chat.example.test',
		'https://name@example.test',
		'file:///',
		'https://example.test/path',
		'https://example.test/?key=1'
	]) {
		assert.throws(() => workspace(value));
	}
});

test('read only the selected path and reject invalid or merged ancestry', () => {
	const root = { id: 'root', parentId: null };
	const reply = { id: 'reply', parentId: 'root' };
	const history = {
		currentId: 'reply',
		messages: { root, reply, other: { id: 'other', parentId: 'root' } }
	};
	assert.deepEqual(branch(history), [root, reply]);
	for (const change of [
		{ parentId: 'missing' },
		{ parentId: 'reply' },
		{ mergeParents: [{}, {}] }
	]) {
		history.messages.reply = { ...reply, ...change };
		assert.throws(() => branch(history));
	}
});
