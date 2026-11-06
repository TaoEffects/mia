import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyAppearance } from '../src/lib/appearance.ts';

test('forced theme overrides OS, updates every theme meta, and resets on logout', () => {
	const dataset: Record<string, string> = {};
	const metas = [0, 1].map(() => ({ content: '', media: 'old', removeAttribute() { this.media = ''; } }));
	globalThis.document = { documentElement: { dataset }, querySelectorAll: () => metas } as unknown as Document;
	let systemDark = true;
	globalThis.matchMedia = (() => ({ matches: systemDark })) as typeof matchMedia;
	applyAppearance({ theme: 'light', reduced_motion: true });
	assert.deepEqual(dataset, { theme: 'light', reducedMotion: 'true' });
	assert.ok(metas.every((m) => m.content === '#f3eee4' && m.media === ''));
	systemDark = false;
	applyAppearance({ theme: 'dark', reduced_motion: false });
	assert.ok(metas.every((m) => m.content === '#15120e'));
	applyAppearance();
	assert.deepEqual(dataset, { theme: 'auto', reducedMotion: 'false' });
	assert.ok(metas.every((m) => m.content === '#f3eee4'));
	systemDark = true;
	applyAppearance({ theme: 'auto', reduced_motion: false });
	assert.ok(metas.every((m) => m.content === '#15120e'));
});
