<script lang="ts">
	import { getContext } from 'svelte';

	const i18n = getContext<any>('i18n');
</script>

<details class="text-xs leading-5 text-base-600 dark:text-base-300">
	<summary class="cursor-pointer font-medium">
		{$i18n.t('settings.admin.connections.subscriptions.label')}
	</summary>
	<p class="mt-1">{$i18n.t('settings.admin.connections.subscriptions.description')}</p>
	<ul class="mt-1 list-disc ps-5">
		<li>
			<a
				class="underline"
				href="https://platform.openai.com/api-keys"
				target="_blank"
				rel="noopener noreferrer"
			>
				{$i18n.t('settings.admin.connections.subscriptions.openai')}
			</a>
		</li>
		<li>
			<a
				class="underline"
				href="https://console.anthropic.com/settings/keys"
				target="_blank"
				rel="noopener noreferrer"
			>
				{$i18n.t('settings.admin.connections.subscriptions.anthropic')}
			</a>
		</li>
		<li>
			<a
				class="underline"
				href="https://aistudio.google.com/apikey"
				target="_blank"
				rel="noopener noreferrer"
			>
				{$i18n.t('settings.admin.connections.subscriptions.google')}
			</a>
		</li>
	</ul>
</details>
