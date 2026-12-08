import assert from 'node:assert/strict';
import { test } from 'node:test';
import { imageFile, shareImage } from '../src/lib/image-preview.ts';

test('prepares the private image bytes and preserves filename and MIME; refuses failed/non-image responses', async () => {
	const original = globalThis.fetch;
	const controller = new AbortController();
	try {
		globalThis.fetch = async (url, options) => {
			assert.equal(url, '/api/files/private-photo');
			assert.equal(options?.signal, controller.signal);
			return new Response('pixels', { headers: { 'Content-Type': 'image/png' } });
		};
		const file = await imageFile({ src: '/api/files/private-photo', name: 'mon dessin.png' }, controller.signal);
		assert.equal(file.name, 'mon dessin.png');
		assert.equal(file.type, 'image/png');
		assert.equal(await file.text(), 'pixels');
		globalThis.fetch = async () => new Response('', { status: 403 });
		await assert.rejects(imageFile({ src: '/api/files/private-photo', name: 'photo.png' }), /unavailable/);
		globalThis.fetch = async () => new Response('<html>connexion</html>', { headers: { 'Content-Type': 'text/html' } });
		await assert.rejects(imageFile({ src: '/api/files/private-photo', name: 'photo.png' }), /not an image/);
	} finally { globalThis.fetch = original; }
});

test('native share runs immediately with a File, never a private URL; cancellation is neutral and unsupported browsers get a fallback', async () => {
	const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
	const file = new File(['pixels'], 'photo.png', { type: 'image/png' });
	let called = false;
	const native = {
		canShare: ({ files }: ShareData) => files?.[0] === file,
		share: async (data: ShareData) => {
			called = true;
			assert.deepEqual(data, { files: [file] });
		},
	};
	const setNavigator = (value: object) => Object.defineProperty(globalThis, 'navigator', { configurable: true, value });
	try {
		setNavigator(native);
		const pending = shareImage(file);
		assert.equal(called, true); // no fetch/await before invoking the OS share sheet
		assert.equal(await pending, 'shared');
		setNavigator({ ...native, share: async () => { throw new DOMException('cancelled', 'AbortError'); } });
		assert.equal(await shareImage(file), 'cancelled');
		setNavigator({ ...native, share: async () => { throw new DOMException('denied', 'NotAllowedError'); } });
		await assert.rejects(shareImage(file), /denied/);
		setNavigator({});
		assert.equal(await shareImage(file), 'unavailable');
		setNavigator({ ...native, canShare: () => false });
		assert.equal(await shareImage(file), 'unavailable');
	} finally {
		if (original) Object.defineProperty(globalThis, 'navigator', original);
		else Reflect.deleteProperty(globalThis, 'navigator');
	}
});
