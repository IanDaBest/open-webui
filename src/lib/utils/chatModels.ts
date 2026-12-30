type CatalogModel = {
	id: string;
	connection_type?: string;
	available?: boolean;
	local_fallback?: boolean;
	context_length?: unknown;
	openai?: { context_length?: unknown };
	ollama?: { remote_host?: string; remote_model?: string };
	info?: { meta?: { hidden?: boolean; capabilities?: object } };
};

export function modelContextWindow(
	model: Pick<CatalogModel, 'id' | 'context_length' | 'openai'> | undefined
): number | null {
	const value = (model?.openai ?? model)?.context_length;
	return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null;
}

export function rankLocalContinuationModels<T extends CatalogModel>(
	models: T[],
	{
		hasImages,
		estimatedTokens,
		preferredIds
	}: {
		hasImages: boolean;
		estimatedTokens: number;
		preferredIds: string[];
	}
): T[] {
	const preferences = new Map(preferredIds.map((id, index) => [id, index]));
	return models
		.flatMap((model, index) => {
			const capabilities = model.info?.meta?.capabilities as { vision?: boolean } | undefined;
			if (hasImages && capabilities?.vision === false) return [];
			const contextWindow = modelContextWindow(model);
			return [
				{
					model,
					index,
					contextFit: contextWindow === null ? 1 : contextWindow > estimatedTokens ? 0 : 2,
					visionFit: hasImages && capabilities?.vision !== true ? 1 : 0
				}
			];
		})
		.sort(
			(a, b) =>
				a.contextFit - b.contextFit ||
				a.visionFit - b.visionFit ||
				(preferences.get(a.model.id) ?? preferredIds.length) -
					(preferences.get(b.model.id) ?? preferredIds.length) ||
				a.index - b.index
		)
		.map(({ model }) => model);
}

// A missing preference must survive a catalog refresh. Otherwise a different
// provider can become the target of a queued prompt without a selection.
export function chatModelIds(
	models: CatalogModel[],
	...preferences: (string[] | null | undefined)[]
): string[] {
	for (const preference of preferences) {
		const ids = [...new Set((preference ?? []).filter(Boolean))];
		if (ids.length) return ids;
	}
	const first = models.find((model) => !model.info?.meta?.hidden && model.available !== false);
	return first ? [first.id] : [];
}

export function modelUnavailable(models: CatalogModel[], id: string): boolean {
	if (!id || id.startsWith('agent:')) return false;
	const model = models.find((entry) => entry.id === id);
	return !model || model.available === false;
}

export function activeModelCooldowns(error: unknown, history: unknown, now: number) {
	const deadlines = new Map<string, number>();
	for (const entry of [...(Array.isArray(history) ? history : []), error]) {
		if (
			entry &&
			['rate_limit', 'quota_exhausted'].includes(entry.provider_limit) &&
			typeof entry.provider_model_id === 'string' &&
			entry.provider_model_id &&
			Number.isInteger(entry.retry_at) &&
			entry.retry_at * 1000 > now
		) {
			deadlines.set(entry.provider_model_id, entry.retry_at * 1000);
		}
	}
	return deadlines;
}

// Register the selector's dynamic labels with i18next-parser.
// t('Local')
// t('Remote')
// t('Unavailable')
// t('Location unknown')
// t('Local fallback')
export function executionLabel(model: CatalogModel) {
	if (model.available === false) return 'Unavailable';
	if (model.ollama?.remote_host || model.ollama?.remote_model) return 'Remote';
	if (model.connection_type === 'local') return model.local_fallback ? 'Local fallback' : 'Local';
	if (model.connection_type === 'external') return 'Remote';
	return 'Location unknown';
}
