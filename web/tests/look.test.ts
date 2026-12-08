import assert from 'node:assert/strict';
import { test } from 'node:test';
import { keyLabel, shortcut } from '../src/lib/keys.ts';
import { siteOf, sourcePages, sourceSites } from '../src/lib/sources.ts';

const press = (key: string, mods: Partial<Record<'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey', boolean>> = {}) =>
	({ key, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...mods });

test('shortcuts on a Mac', () => {
	assert.equal(shortcut(press('O', { metaKey: true, shiftKey: true }), true), 'new');
	assert.equal(shortcut(press('k', { metaKey: true }), true), 'search');
	assert.equal(shortcut(press('S', { metaKey: true, shiftKey: true }), true), 'side');
	assert.equal(shortcut(press('/', { metaKey: true, shiftKey: true }), true), 'keys'); // ⌘⇧: on AZERTY
	assert.equal(shortcut(press('ArrowDown', { altKey: true }), true), 'next');
	assert.equal(shortcut(press('ArrowUp', { altKey: true }), true), 'prev');
	assert.equal(shortcut(press('/', { shiftKey: true }), true), 'write');
	assert.equal(shortcut(press('Escape'), true), 'esc');
	assert.equal(shortcut(press('k', { ctrlKey: true }), true), null);
	assert.equal(shortcut(press('s', { metaKey: true }), true), null); // ⌘S stays the browser's
	assert.equal(shortcut(press('a')), null);
	assert.equal(shortcut({ ...press('/'), isComposing: true }, true), null);
});

test('shortcuts elsewhere use Ctrl', () => {
	assert.equal(shortcut(press('o', { ctrlKey: true, shiftKey: true }), false), 'new');
	assert.equal(shortcut(press('k', { metaKey: true }), false), null);
	assert.equal(keyLabel('search', false), 'Ctrl+K');
	assert.equal(keyLabel('new', true), '⇧⌘O');
});

test('broken source addresses are dropped, pages kept once, grouped by site', () => {
	assert.equal(siteOf('http:///go/v1/AQEQwrcDU'), null);
	assert.equal(siteOf('https://www.QueChoisir.org/comparateur'), 'quechoisir.org');
	assert.equal(siteOf('http://192.168.1.42/x'), null);
	assert.equal(siteOf('javascript:alert(1)'), null);
	const pages = sourcePages([
		{ title: 'A', url: 'https://af.net/1' },
		{ title: 'go', url: 'http:///go/v1/xyz' },
		{ title: 'B', url: 'https://af.net/2' },
		{ title: 'A again', url: 'https://af.net/1' },
		{ title: '', url: 'https://medium.com/@x/y' },
	]);
	assert.deepEqual(pages.map((p) => [p.site, p.title]), [['af.net', 'A'], ['af.net', 'B'], ['medium.com', 'medium.com']]);
	assert.deepEqual(sourceSites(pages).map((s) => [s.site, s.pages.length]), [['af.net', 2], ['medium.com', 1]]);
});
