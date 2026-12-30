import { expect, it } from 'vitest';
import { hasContextImageAttachments } from './contextUsage';

it('checks image attachments only in the retained continuation context', () => {
	const oldImage = { id: 'old', role: 'user', files: [{ type: 'image' }] };
	const compacted = { id: 'checkpoint', role: 'user', contextSummary: 'Summary of the older turn' };
	const currentImage = {
		id: 'current',
		role: 'user',
		files: [{ type: 'file', content_type: 'image/png' }]
	};
	const generatedImage = { id: 'generated', role: 'assistant', files: [{ type: 'image' }] };

	expect(hasContextImageAttachments([oldImage])).toBe(true);
	expect(hasContextImageAttachments([oldImage, compacted])).toBe(false);
	expect(hasContextImageAttachments([oldImage, compacted, generatedImage])).toBe(false);
	expect(hasContextImageAttachments([oldImage, compacted, currentImage])).toBe(true);
});
