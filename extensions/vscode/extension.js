const vscode = require('vscode');
const client = require('./client');
const key = 'openWebUI.session';

function render(item) {
	if (typeof item.content === 'string' && item.content) return item.content;
	return (
		(item.output ?? [])
			.filter((part) => part.type === 'message')
			.flatMap((part) => part.content ?? [])
			.map((block) => block.text ?? '')
			.join('') || '[No text]'
	);
}

function activate(context) {
	const ui = vscode.window;
	const output = ui.createOutputChannel('Open WebUI');
	context.subscriptions.push(output);
	let busy = false;
	function command(name, action) {
		context.subscriptions.push(
			vscode.commands.registerCommand('openWebUI.' + name, async () => {
				if (busy) return ui.showInformationMessage('Finish the current Open WebUI action first.');
				busy = true;
				try {
					const saved = await context.secrets.get(key);
					await action(saved ? JSON.parse(saved) : null);
				} catch (error) {
					ui.showErrorMessage('Open WebUI: ' + error.message);
				} finally {
					busy = false;
				}
			})
		);
	}
	command('signIn', async (session) => {
		if (session) throw new Error('Sign out before switching accounts.');
		const url = await ui.showInputBox({
			prompt: 'Open WebUI workspace origin',
			placeHolder: 'https://chat.example.org',
			ignoreFocusOut: true
		});
		if (!url) return;
		const credentials = await client.signIn(url, (link) =>
			vscode.env.openExternal(vscode.Uri.parse(link))
		);
		await context.secrets.store(key, JSON.stringify(credentials));
		ui.showInformationMessage('Signed in to ' + credentials.origin);
	});
	command('signOut', async (session) => {
		output.clear();
		if (!session) return;
		await context.secrets.delete(key);
		try {
			await client.revoke(session);
		} catch {
			throw new Error('Signed out locally. Revoke the VS Code session in the web app.');
		}
		ui.showInformationMessage('Signed out of Open WebUI.');
	});
	command('chat', async (session) => {
		if (!session) throw new Error('Run Open WebUI: Sign In first.');
		const choice = await ui.showQuickPick(
			(await client.list(session)).map((chat) => ({
				label: chat.title || 'Untitled',
				description: chat.id,
				id: chat.id
			})),
			{ title: session.origin + ' — Recent chats' }
		);
		if (!choice) return;
		const { chat } = await client.load(session, choice.id);
		const messages = client.branch(chat.history);
		output.clear();
		output.show(true);
		for (const item of messages) output.appendLine(item.role + ': ' + render(item) + '\n');
		const tip = messages.at(-1);
		if (!tip || tip.role !== 'assistant' || tip.done === false)
			throw new Error('Continue only from a completed assistant reply.');
		const model = tip.model || chat.models?.[0];
		if (!model) throw new Error('Choose a model in the web app first.');
		const text = await ui.showInputBox({
			title: choice.label,
			prompt: 'Send to ' + model + ' via ' + session.origin + ' (typed text only)',
			ignoreFocusOut: true
		});
		if (!text?.trim()) return;
		output.appendLine('user: ' + text);
		output.append('assistant: ');
		await ui.withProgress(
			{
				location: vscode.ProgressLocation.Notification,
				title: 'Open WebUI — Cancel to stop all runs in this chat',
				cancellable: true
			},
			async (_, cancel) => {
				const stop = { requested: false };
				const subscription = cancel.onCancellationRequested(() => {
					stop.requested = true;
				});
				let streamed = '';
				try {
					const reply = await client.send(
						session,
						choice.id,
						tip.id,
						model,
						text,
						(delta) => {
							streamed += delta;
							output.append(delta);
						},
						stop
					);
					if (reply && render(reply) !== streamed)
						output.appendLine('\nSaved reply: ' + render(reply));
					if (reply?.error) throw new Error('Generation failed. Check the chat in the web app.');
				} finally {
					subscription.dispose();
					output.appendLine('');
				}
			}
		);
	});
}
module.exports = { activate };
