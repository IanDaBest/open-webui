// Called by the loopback integration fixture. Never write tokens or chat bodies to stdout.
const assert = require('node:assert/strict');
const client = require('./client');
const [origin, chatId] = process.argv.slice(2);
async function exercise() {
	const session = await client.signIn(origin, (url) => {
		console.log(url);
		return true;
	});
	try {
		assert.ok((await client.list(session)).some((row) => row.id === chatId));
		const history = async () => client.branch((await client.load(session, chatId)).chat.history);
		const before = await history();
		assert.equal(before.at(-1).role, 'assistant');
		for (const [prompt, expected] of [
			['Editor question', 'Editor response'],
			['Stop here', 'Partial response']
		]) {
			const parent = (await history()).at(-1);
			const stop = { requested: false };
			let streamed = '';
			const reply = await client.send(
				session,
				chatId,
				parent.id,
				parent.model,
				prompt,
				(delta) => {
					streamed += delta;
					if (prompt === 'Stop here') stop.requested = true;
				},
				stop
			);
			assert.ok(streamed.includes(expected));
			assert.ok(JSON.stringify(reply.output).includes(expected));
			const after = await history();
			assert.equal(after.at(-1).id, reply.id);
			assert.equal(after.at(-2).parentId, parent.id);
		}
		assert.equal((await history()).length, before.length + 4);
	} finally {
		await client.revoke(session);
	}
	await assert.rejects(client.list(session));
}
exercise().catch((error) => {
	console.error(error.message);
	process.exitCode = 1;
});
