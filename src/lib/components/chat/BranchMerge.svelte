<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { getOutputText } from './Messages/structuredOutput';
	import Modal from '$lib/components/common/Modal.svelte';
	import { getMergeSources, mergeChatBranches } from '$lib/apis/chats';

	export let history: { currentId: string | null; messages: Record<string, any> };
	export let chatId: string;
	export let owner: string;
	export let onSaved: (saved: any) => Promise<unknown> | undefined;
	const i18n = getContext('i18n');

	// Only the primary parent lists the merge as a child. Both heads are consumed.
	function choices({ messages, currentId }: typeof history) {
		const active = currentId && messages[currentId];
		if (!active || active.role !== 'assistant' || !active.done || active.error) return [];
		const used = new Set<string>();
		for (const item of Object.values(messages)) {
			if (item.parentId) used.add(item.parentId);
			if (Array.isArray(item.mergeParents))
				for (const link of item.mergeParents) used.add(link?.id);
		}
		if (used.has(active.id)) return [];
		const roots = new Map<string, string>();
		function root(item: any) {
			const seen = new Set<string>();
			while (item && !roots.has(item.id)) {
				if (
					seen.has(item.id) ||
					item.error ||
					item.done === false ||
					(item.user_id && item.user_id !== owner)
				)
					return;
				seen.add(item.id);
				if (!item.parentId) break;
				item = messages[item.parentId];
			}
			if (!item) return;
			const id = roots.get(item.id) ?? item.id;
			for (const mid of seen) roots.set(mid, id);
			return id;
		}
		const common = root(active);
		return common
			? Object.values(messages).filter(
					(m) =>
						m.id !== currentId &&
						m.role === 'assistant' &&
						m.done &&
						!used.has(m.id) &&
						root(m) === common
				)
			: [];
	}
	$: active = history.messages[history.currentId ?? ''];
	$: alternatives = choices(history);
	let show = false;
	let busy = false;
	let failed = false;
	let first = '';
	let second = '';
	let prompt = '';
	let source = 0;
	let path: { id: string; role: string; content: string }[] = [];
	function open() {
		first = active.id;
		second = '';
		prompt = '';
		source = 0;
		failed = false;
		show = true;
	}
	async function save() {
		if (
			busy ||
			first !== active?.id ||
			!alternatives.some((m) => m.id === second) ||
			!prompt.trim()
		)
			return;
		busy = true;
		try {
			const saved = await mergeChatBranches(
				localStorage.token,
				chatId,
				[first, second],
				prompt.trim()
			);
			await onSaved(saved);
			show = false;
		} catch {
			failed = true;
		} finally {
			busy = false;
		}
	}
	let request: AbortController | undefined;
	onDestroy(() => request?.abort());
	function close() {
		if (busy && !source) return;
		request?.abort();
		busy = false;
		show = false;
	}
	async function visit(index: number) {
		open();
		source = index + 1;
		busy = true;
		path = [];
		const controller = new AbortController();
		request = controller;
		try {
			const paths = await getMergeSources(localStorage.token, chatId, first, controller.signal);
			if (!controller.signal.aborted) path = paths[index];
		} catch {
			if (!controller.signal.aborted) failed = true;
		} finally {
			if (!controller.signal.aborted) busy = false;
		}
	}
	const label = (m: any) =>
		String(getOutputText(m.output ?? []) || m.content || '').slice(0, 100) + ' · ' + m.id;
</script>

{#if active?.mergeParents}
	<div class="flex flex-wrap items-center justify-center gap-3 p-2 text-sm">
		<span>{$i18n.t('Saved merge · Read only')}</span>
		{#each [0, 1] as index}
			<button class="underline" on:click={() => visit(index)}
				>{$i18n.t('View source {{number}}', { number: index + 1 })}</button
			>
		{/each}
	</div>
{:else if alternatives.length}
	<div class="flex justify-center">
		<button
			class="rounded-lg px-3 py-1 text-sm hover:bg-base-100 dark:hover:bg-base-800"
			on:click={open}>{$i18n.t('Merge branches')}</button
		>
	</div>
{/if}

{#if show}
	<Modal
		bind:show
		size="md"
		ariaLabel={source ? $i18n.t('Source path') : $i18n.t('Merge branches')}
		onRequestClose={close}
	>
		<div class="space-y-4 p-4">
			<div class="flex items-center justify-between">
				<h2 class="font-semibold">
					{source ? $i18n.t('Source {{number}}', { number: source }) : $i18n.t('Merge branches')}
				</h2>
				<button aria-disabled={busy && !source} on:click={close}>{$i18n.t('Close')}</button>
			</div>
			{#if failed || first !== active?.id || (!source && second && !alternatives.some((m) => m.id === second))}
				<p role="alert">
					{$i18n.t(
						'The branches may have changed or become unavailable. Reload the chat before trying again.'
					)}
				</p>
			{:else if source}
				{#if busy}<p>{$i18n.t('Loading...')}</p>{/if}
				<ol class="max-h-[60vh] space-y-4 overflow-y-auto">
					{#each path as item}
						<li>
							<div class="break-all text-xs text-base-500">{item.role} · {item.id}</div>
							<p class="whitespace-pre-wrap break-words">{item.content}</p>
						</li>
					{/each}
				</ol>
			{:else}
				<form class="space-y-4" on:submit|preventDefault={save}>
					<p class="text-sm">
						{$i18n.t(
							'Save a read-only merge without sending anything to a model. The original messages will be locked against edits and deletion.'
						)}
					</p>
					<div>
						<div>{$i18n.t('Current branch')}</div>
						<p class="break-all text-sm">{label(active)}</p>
					</div>
					<label class="block"
						>{$i18n.t('Second branch')}
						<select
							class="block w-full rounded-lg bg-base-100 p-2 dark:bg-base-800"
							bind:value={second}
							disabled={busy}
							required
						>
							<option value="" disabled>{$i18n.t('Select a reply')}</option>
							{#each alternatives as item}
								<option value={item.id}>{label(item)}</option>
							{/each}
						</select></label
					>
					<label class="block"
						>{$i18n.t('Merge prompt')}
						<textarea
							class="block w-full rounded-lg bg-base-100 p-2 dark:bg-base-800"
							bind:value={prompt}
							disabled={busy}
							required
						></textarea></label
					>
					<button
						type="submit"
						class="rounded-lg bg-base-900 px-4 py-2 text-white disabled:opacity-50 dark:bg-white dark:text-black"
						disabled={busy || !prompt.trim() || !alternatives.some((m) => m.id === second)}
						>{$i18n.t('Save merge')}</button
					>
				</form>
			{/if}
		</div>
	</Modal>
{/if}
