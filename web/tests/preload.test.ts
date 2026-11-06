import assert from 'node:assert/strict';
import { test } from 'node:test';
import { preloadIntent } from '../src/lib/preload.ts';

const turn = () => new Promise<void>((resolve) => setImmediate(resolve));

test('first character, debounce, then no further requests for the same draft (including IME)', async (t) => {
	t.mock.timers.enable({ apis: ['setTimeout'] });
	const calls: string[] = [];
	const intent = preloadIntent(async (id) => { calls.push(id); });
	intent.input('あ', 'mao');
	t.mock.timers.tick(299);
	assert.deepEqual(calls, []);
	intent.input('あい', 'mao');
	t.mock.timers.tick(1);
	await turn();
	assert.deepEqual(calls, ['mao']);
	intent.input('あいう', 'mao');
	t.mock.timers.tick(1000);
	assert.deepEqual(calls, ['mao']);
	intent.input('', 'mao');
	intent.input('nouveau', 'mao');
	t.mock.timers.tick(300);
	assert.deepEqual(calls, ['mao', 'mao']);
	intent.dispose();
});

test('erase, send, drawing mode or destruction withdraw the typing timer', (t) => {
	t.mock.timers.enable({ apis: ['setTimeout'] });
	const calls: string[] = [];
	const intent = preloadIntent(async (id) => { calls.push(id); });
	intent.input('x', 'mao');
	intent.input('', 'mao');
	t.mock.timers.tick(300);
	intent.input('x', 'mao');
	intent.reset();
	t.mock.timers.tick(300);
	intent.input('x', undefined); // drawing mode: no text model requested
	t.mock.timers.tick(300);
	intent.reset();
	intent.input('x', 'mao');
	intent.dispose();
	t.mock.timers.tick(300);
	assert.deepEqual(calls, []);
});

test('choices supersede typing; one HTTP request in flight, only the latest next choice', async (t) => {
	t.mock.timers.enable({ apis: ['setTimeout'] });
	const calls: string[] = [];
	let finish!: () => void;
	const intent = preloadIntent(async (id) => {
		calls.push(id);
		if (calls.length === 1) await new Promise<void>((r) => { finish = r; });
	});
	intent.input('x', 'old');
	intent.choose('a');
	intent.choose('b');
	intent.choose('c');
	t.mock.timers.tick(300);
	assert.deepEqual(calls, ['a']);
	finish();
	await turn();
	assert.deepEqual(calls, ['a', 'c']);
	intent.dispose();
});

test('a failed request does not block the next intention, disposal discards a pending choice', async () => {
	const calls: string[] = [];
	const intent = preloadIntent(async (id) => { calls.push(id); throw new Error('offline'); });
	intent.choose('a');
	intent.choose('b');
	await turn();
	assert.deepEqual(calls, ['a', 'b']);
	intent.dispose();
	intent.choose('c');
	assert.deepEqual(calls, ['a', 'b']);
});

