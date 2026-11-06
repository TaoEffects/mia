// api.saveSettings sends changes one after the other (lot 2 review, L2-R1, screen side).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { api } from '../src/lib/api.ts';

test('two quick changes: the second leaves after the first answer, answers come back in order', async () => {
	const log: string[] = [];
	let n = 0;
	globalThis.fetch = (async (_url: string, init: RequestInit) => {
		const i = ++n;
		log.push(`send ${i}`);
		await new Promise((r) => setTimeout(r, i === 1 ? 30 : 1)); // the first answer is the slow one
		log.push(`answer ${i}`);
		return new Response(JSON.stringify({ step: i, body: JSON.parse(init.body as string) }), { status: 200 });
	}) as typeof fetch;
	const seen: number[] = [];
	await Promise.all([
		api.saveSettings({ features: { web: false } }).then((r) => seen.push((r as unknown as { step: number }).step)),
		api.saveSettings({ features: { images: false } }).then((r) => seen.push((r as unknown as { step: number }).step)),
	]);
	assert.deepEqual(log, ['send 1', 'answer 1', 'send 2', 'answer 2']);
	assert.deepEqual(seen, [1, 2]); // the latest state arrives last
});

test('a refused change does not block the next one', async () => {
	let n = 0;
	globalThis.fetch = (async () => {
		n++;
		return n === 1 ? new Response('no', { status: 403 }) : new Response('{"ok":1}', { status: 200 });
	}) as typeof fetch;
	await assert.rejects(api.saveSettings({ features: { reflexion: true } }));
	assert.deepEqual(await api.saveSettings({ icons_only: true }), { ok: 1 });
});

test('profile changes share the settings queue and send only the selected photo bytes', async () => {
	const sent: { url: string; method: string; body: unknown }[] = [];
	let finish: (() => void) | undefined;
	globalThis.fetch = (async (url: string, init: RequestInit) => {
		assert.equal((init.headers as Record<string, string>)['X-Mia'], '1');
		assert.equal(init.credentials, 'same-origin');
		sent.push({ url, method: init.method!, body: init.body });
		if (sent.length === 1) await new Promise<void>((r) => { finish = r; });
		return new Response('{}');
	}) as typeof fetch;
	const file = new File(['pixels'], 'photo.png', { type: 'image/png' });
	const upload = api.savePhoto(file);
	const change = api.saveSettings({ theme: 'dark' });
	const remove = api.deletePhoto();
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(sent.length, 1);
	assert.equal(sent[0].body, file);
	finish!();
	await Promise.all([upload, change, remove]);
	assert.deepEqual(sent.map(({ url, method }) => [url, method]), [
		['/api/settings/photo', 'PUT'], ['/api/settings', 'PUT'], ['/api/settings/photo', 'DELETE'],
	]);
});
