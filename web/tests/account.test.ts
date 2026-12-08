import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { brotliDecompressSync } from 'node:zlib';
import { test } from 'node:test';

const source = (name: string) => readFileSync(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('model alignment uses equal-height centered boxes and cap trimming with a real Newsreader fallback', () => {
	const css = source('lib/ModelSheet.svelte') + source('lib/BarName.svelte') + source('app.css');
	assert.match(css, /button\.bar-button\s*\{[^}]*display:\s*inline-flex;[^}]*align-items:\s*center;/s);
	assert.match(css, /\.name-box\s*\{[^}]*align-items:\s*center;[^}]*height:\s*1\.2em;/s);
	assert.match(css, /\.name\s*\{[^}]*line-height:\s*1;[^}]*text-box:\s*trim-both cap alphabetic;/s);
	assert.match(css, /@supports not \(text-box: trim-both cap alphabetic\)/);
	assert.doesNotMatch(css.match(/\.name\s*\{[^}]*\}/s)![0], /transform|padding-top/);

	// Read untransformed head, hhea and OS/2 directly from the shipped WOFF2. Brotli is built into Node.
	const font = readFileSync(new URL('../node_modules/@fontsource-variable/newsreader/files/newsreader-latin-opsz-normal.woff2', import.meta.url));
	assert.equal(font.toString('ascii', 0, 4), 'wOF2');
	let pos = 48, offset = 0;
	const tables = new Map<number, { offset: number; size: number }>();
	function uintBase128() {
		let value = 0, byte: number;
		do { byte = font[pos++]; value = value * 128 + (byte & 127); } while (byte & 128);
		return value;
	}
	for (let i = 0; i < font.readUInt16BE(12); i++) {
		const flags = font[pos++], tag = flags & 63;
		if (tag === 63) pos += 4;
		const length = uintBase128();
		const transformed = tag === 10 || tag === 11 ? (flags >> 6) !== 3 : (flags >> 6) !== 0;
		const size = transformed ? uintBase128() : length;
		tables.set(tag, { offset, size }); offset += size;
	}
	const data = brotliDecompressSync(font.subarray(pos, pos + font.readUInt32BE(20)));
	const head = tables.get(1)!.offset, hhea = tables.get(2)!.offset, os2 = tables.get(6)!.offset;
	const units = data.readUInt16BE(head + 18), ascent = data.readInt16BE(hhea + 4), descent = data.readInt16BE(hhea + 6), cap = data.readInt16BE(os2 + 88);
	assert.deepEqual([units, ascent, descent, cap, data.readInt16BE(hhea + 8)], [2000, 1470, -530, 1340, 0]);
	assert.equal((ascent - descent) / units, 1);
	const fallback = css.slice(css.indexOf('@supports not'));
	assert.equal(Number(fallback.match(/margin-top:\s*(-?[\d.]+)em/)![1]), -(ascent - cap) / units);
	assert.equal(Number(fallback.match(/margin-bottom:\s*(-?[\d.]+)em/)![1]), descent / units);
});

test('display names preserve case, configured greetings remain, and forced change gates the chat', () => {
	const drawer = source('lib/Drawer.svelte');
	assert.match(drawer, /class="who">\{user.display_name \|\| user.name\}/);
	const chat = source('lib/Chat.svelte');
	// the person's own welcome (Réglages) first, then famille.toml's, then the usual greeting
	assert.match(chat, /const helloLines = \$derived\(settings\?\.hello \?\? user\.hello\)/);
	assert.match(chat, /const welcome = \$derived\(pickLine\(helloLines\) \|\| t.greeting/);
	const app = source('App.svelte');
	assert.match(app, /\{#if user.must_change_password\}[\s\S]*<AccountSettings[^>]*forced[\s\S]*\{:else\}\s*<Chat/);
	const settings = source('lib/SettingsPanel.svelte');
	assert.match(settings, /user.role === 'admin'[\s\S]*<FamilySettings/);
	assert.match(source('lib/FamilySettings.svelte'), /let mustChange = \$state\(true\)/);
});
