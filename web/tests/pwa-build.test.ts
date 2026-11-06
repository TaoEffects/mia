import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { test } from 'node:test';
import { pwa } from '../pwa/build.ts';

function build(code = 'public app') {
	let source = '';
	const plugin = pwa();
	const hook = plugin.generateBundle as Function;
	hook.call({ emitFile: (entry: { source: string }) => { source = entry.source; } }, {}, {
		'assets/index-Abcd1234.js': { type: 'chunk', fileName: 'assets/index-Abcd1234.js', code },
		'assets/font-Abcd1234.woff2': { type: 'asset', fileName: 'assets/font-Abcd1234.woff2', source: new Uint8Array([1, 2]) },
		'index.html': { type: 'asset', fileName: 'index.html', source: '<title>Mia</title>' },
	});
	return source;
}

test('build creates an exact public shell list, including hashed fonts but excluding entry and old avatar', () => {
	const sw = build();
	const paths = JSON.parse(sw.match(/const SHELL = (.*);/)![1]) as string[];
	assert.ok(paths.includes('/assets/index-Abcd1234.js'));
	assert.ok(paths.includes('/assets/font-Abcd1234.woff2'));
	assert.ok(paths.includes('/offline.html'));
	assert.ok(paths.includes('/icons/mia-maskable-512.png'));
	for (const path of paths.filter((p) => !p.startsWith('/assets/'))) {
		assert.ok(existsSync(new URL('../public' + path, import.meta.url)), path);
	}
	assert.equal(paths.includes('/index.html'), false);
	assert.equal(paths.includes('/mia-avatar.png'), false);
	assert.equal(paths.some((p) => p.startsWith('/api')), false);
	assert.equal(sw.includes('__VERSION__'), false);
	assert.equal(sw.includes('__SHELL_PATHS__'), false);
});

test('build version is stable for identical content and changes when a built file changes', () => {
	const version = (sw: string) => sw.match(/const CACHE = '([^']+)'/)![1];
	assert.equal(version(build()), version(build()));
	assert.notEqual(version(build()), version(build('updated public app')));
});
