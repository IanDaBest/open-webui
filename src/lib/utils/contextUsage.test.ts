import { expect, it } from 'vitest';
import { hasContextImageAttachments } from './contextUsage';

it('checks image attachments only in the retained continuation context', () => {
	const oldImage = { id: 'old', files: [{ type: 'image' }] };
	const compacted = { id: 'checkpoint', contextSummary: 'Summary of the older turn' };
	const currentImage = { id: 'current', files: [{ type: 'file', content_type: 'image/png' }] };

	expect(hasContextImageAttachments([oldImage])).toBe(true);
	expect(hasContextImageAttachments([oldImage, compacted])).toBe(false);
	expect(hasContextImageAttachments([oldImage, compacted, currentImage])).toBe(true);
});
