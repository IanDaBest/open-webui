import { expect, it } from 'vitest';
import {
	activeModelCooldowns,
	chatModelIds,
	executionLabel,
	modelUnavailable,
	rankLocalContinuationModels
} from './chatModels';

const cloud = { id: 'cloud', connection_type: 'external' };
const local = { id: 'desktop', connection_type: 'local' };

it('retains an offline selection until the user switches or the model returns', () => {
	expect(chatModelIds([cloud], ['desktop'], ['cloud'])).toEqual(['desktop']);
	expect(modelUnavailable([cloud], 'desktop')).toBe(true);
	expect(modelUnavailable([cloud, local], 'desktop')).toBe(false);
	expect(chatModelIds([cloud], [], ['cloud'])).toEqual(['cloud']);
});

it('preserves missing comparison slots and skips unavailable implicit defaults', () => {
	const catalog = [{ ...local, available: false }, cloud];
	expect(chatModelIds(catalog, ['desktop', 'cloud'])).toEqual(['desktop', 'cloud']);
	expect(chatModelIds(catalog)).toEqual(['cloud']);
	expect(modelUnavailable(catalog, 'desktop')).toBe(true);
	expect(executionLabel(catalog[0])).toBe('Unavailable');
	expect(modelUnavailable([], 'agent:machine:model')).toBe(false);
});

it('uses connection metadata, including Ollama remote execution', () => {
	expect(executionLabel(local)).toBe('Local');
	expect(executionLabel(cloud)).toBe('Remote');
	expect(executionLabel({ ...local, ollama: { remote_model: 'hosted' } })).toBe('Remote');
	expect(executionLabel({ id: 'router' })).toBe('Location unknown');
});

it('distinguishes a local fallback from an unavailable or remote model', () => {
	const fallback = { ...local, local_fallback: true };
	expect(modelUnavailable([fallback], fallback.id)).toBe(false);
	expect(executionLabel(fallback)).toBe('Local fallback');
	expect(executionLabel({ ...fallback, available: false })).toBe('Unavailable');
	expect(executionLabel({ ...cloud, local_fallback: true })).toBe('Remote');
});

it('expires per-model retry deadlines and ignores unstructured provider errors', () => {
	const limit = (model: string, retryAt: number) => ({
		provider_model_id: model,
		provider_limit: 'rate_limit',
		retry_at: retryAt
	});
	const history = [
		limit('first', 10),
		limit('second', 12),
		{ ...limit('unknown', 80), provider_limit: null }
	];
	expect([...activeModelCooldowns(limit('second', 15), history, 9000)]).toEqual([
		['first', 10000],
		['second', 15000]
	]);
	expect([...activeModelCooldowns(limit('second', 15), history, 10000)]).toEqual([
		['second', 15000]
	]);
	expect(activeModelCooldowns(limit('second', 15), history, 15000).size).toBe(0);
});

it('orders local continuation choices by context fit, vision, and configured preference', () => {
	const vision = { meta: { capabilities: { vision: true } } };
	const candidates = [
		{ id: 'small', context_length: 1000, info: vision },
		{ id: 'unknown', info: vision },
		{ id: 'text-only', context_length: 8192, info: { meta: { capabilities: { vision: false } } } },
		{ id: 'default-vision', openai: { context_length: 8192 }, info: vision },
		{ id: 'unverified-vision', context_length: 8192 },
		{ id: 'preferred-vision', context_length: 8192, info: vision }
	];
	const ranked = rankLocalContinuationModels(candidates, {
		hasImages: true,
		estimatedTokens: 2000,
		preferredIds: ['small', 'unverified-vision', 'preferred-vision']
	});
	expect(ranked.map(({ id }) => id)).toEqual([
		'preferred-vision',
		'default-vision',
		'unverified-vision',
		'unknown',
		'small'
	]);
});
