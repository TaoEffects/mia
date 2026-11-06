import assert from 'node:assert/strict';
import { test } from 'node:test';
import { copyText } from '../src/lib/clipboard.ts';

test('copies exact markdown source, with HTTP fallback and cleanup even on refusal', async () => {
	const original = Object.getOwnPropertyDescriptors(globalThis);
	const source = '**bonjour**\n[un lien](https://example.org) <texte>';
	let copied = '';
	let attached = false;
	let restored = false;
	class Element { focus() { restored = true; } }
	const active = new Element();
	const field = { value: '', readOnly: false, style: { cssText: '' }, focus() {}, select() {}, setSelectionRange() {}, remove() { attached = false; } };
	let allowed = true;
	const documentMock = {
		activeElement: active, getSelection: () => null,
		createElement: () => field,
		body: { appendChild() { attached = true; } },
		execCommand(command: string) { assert.equal(command, 'copy'); assert.equal(attached, true); copied = field.value; return allowed; },
	};
	try {
		Object.defineProperty(globalThis, 'HTMLElement', { configurable: true, value: Element });
		Object.defineProperty(globalThis, 'document', { configurable: true, value: documentMock });
		Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { writeText: async (text: string) => { copied = text; } } } });
		await copyText(source);
		assert.equal(copied, source);
		assert.equal(field.value, ''); // secure API did not need a textarea
		Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {} });
		await copyText(source);
		assert.equal(copied, source);
		assert.equal(attached, false);
		assert.equal(restored, true);
		Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { writeText: async () => { throw Error('denied'); } } } });
		await copyText('fallback after denial');
		assert.equal(copied, 'fallback after denial');
		allowed = false;
		await assert.rejects(copyText(source), /copy refused/);
		assert.equal(attached, false);
	} finally {
		for (const key of ['navigator', 'document', 'HTMLElement']) {
			if (original[key]) Object.defineProperty(globalThis, key, original[key]);
			else Reflect.deleteProperty(globalThis, key);
		}
	}
});
