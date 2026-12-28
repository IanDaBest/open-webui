import { expect, it } from 'vitest';
import { chatModelIds, executionLabel, modelUnavailable } from './chatModels';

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
