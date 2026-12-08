import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { calculateScreenHeight } from '../src/lib/screen.ts';

const source = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8');
const css = source('../src/app.css');
const sheet = source('../src/lib/Sheet.svelte');
const settings = source('../src/lib/SettingsPanel.svelte');

// Evaluate actual CSS tokens, including env(), var(), max() and rem.
function lengths(inset: number, rem: number, desktop = false) {
	function evaluate(expression: string): number {
		const expanded = expression.replace(/var\((--[\w-]+)\)/g, (_, name) => String(token(name)))
			.replace(/env\(safe-area-inset-bottom\)/g, String(inset))
			.replace(/([\d.]+)rem/g, (_, value) => String(Number(value) * rem))
			.replace(/([\d.]+)px/g, '$1').replace(/calc\(/g, '(').replace(/max\(/g, 'Math.max(');
		assert.match(expanded, /^[\d\s.,()+*/-]*(?:Math.max[\d\s.,()+*/-]*)*$/);
		return Function(`return ${expanded}`)();
	}
	function token(name: string): number {
		const pattern = new RegExp(`${name}:\\s*([^;]+);`);
		const overrides = desktop ? css.match(/@media \(min-width: 1000px\) \{\s*:root \{([^}]+)\}/)![1] : '';
		return evaluate((overrides.match(pattern) ?? css.match(pattern))![1]);
	}
	return token;
}

for (const rem of [17, 20, 23]) {
	for (const [device, inset, height, width] of [['Air', 34, 912, 420], ['SE', 0, 667, 375], ['desktop', 0, 900, 1440]] as const) {
		test(`${device}, text ${rem}px: sheet and tab edges follow the screen corner`, () => {
			const token = lengths(inset, rem, device === 'desktop');
			const screen = calculateScreenHeight({ innerHeight: height - 68, screenHeight: height, screenWidth: width, standalone: true, portrait: true });
			const gap = token('--dock-edge'), radius = token('--sheet-corner'), tabGap = token('--tab-edge');
			const bottom = screen - gap;
			assert.equal(screen, height);
			assert.ok(Math.abs(height - bottom - gap) < 1e-9);
			if (device === 'desktop') {
				assert.equal(radius, 1.8 * rem);
				assert.ok(Math.abs(tabGap + token('--tab-corner') - radius) < 1e-9);
				assert.ok(token('--tab-corner') - 0.3 * rem - 0.5 > 0); // rounded active pill too
			} else if (inset) {
				assert.ok(Math.abs(gap + radius - inset * 1.82) < 1e-9);
				assert.ok(Math.abs(bottom - radius - (height - inset * 1.82)) < 1e-9);
				assert.ok(Math.abs(gap + tabGap + token('--tab-corner') - inset * 1.82) < 1e-9);
			} else {
				assert.equal(radius, 0);
				assert.equal(token('--tab-corner'), 0);
			}
			// Absolute child offsets use the sheet's padding edge: account for its .5px border.
			const tabBottom = bottom - 0.5 - (tabGap - 0.5);
			const innerWidth = width - 2 * gap - 1;
			const tabWidth = innerWidth - 2 * tabGap + 1;
			assert.ok(Math.abs(bottom - tabBottom - tabGap) < 1e-9);
			assert.ok(Math.abs((innerWidth - tabWidth) / 2 + 0.5 - tabGap) < 1e-9);
		});
	}
}

test('sheet frame retains its edge offsets; full mobile sheets start below the top bar', () => {
	assert.match(sheet, /height: var\(--screen-h, 100dvh\)/);
	assert.match(sheet, /bottom: var\(--dock-edge\)/);
	assert.match(sheet, /left: max\(var\(--dock-edge\)/);
	assert.match(sheet, /right: max\(var\(--dock-edge\)/);
	for (const kind of ['full', 'side']) {
		assert.match(sheet, new RegExp(`\\.sheet\\.${kind} \\{[^}]*max-height: none;`));
	}
	assert.match(sheet, /\.sheet\.full \{ top: var\(--sheet-top\); \}/);
	assert.match(settings, /bottom: calc\(var\(--tab-edge\) - 0\.5px\)/);
	assert.match(settings, /width: calc\(100% - 2 \* var\(--tab-edge\) \+ 1px\)/);
});

test('frame disables selection and zoom, useful text stays selectable and fields stay above 16px', () => {
	const body = css.match(/body \{[^}]*user-select: none;[^}]*\}/)![0];
	assert.match(body, /-webkit-user-select: none/);
	assert.match(body, /-webkit-touch-callout: none/);
	assert.match(body, /touch-action: pan-x pan-y/);
	assert.match(css, /\.bubble, \.markdown, \.paper-content, input, textarea, select, \[contenteditable="true"\] \{\s*user-select: text;\s*-webkit-user-select: text;\s*-webkit-touch-callout: default;/);
	assert.match(css, /input, textarea, select \{\s*font-size: max\(16px, 1rem\) !important;/);
	assert.match(source('../index.html'), /initial-scale=1, maximum-scale=1, viewport-fit=cover, interactive-widget=resizes-content/);
});

test('password forms allow nonempty short passwords and preserve confirmation', () => {
	for (const component of ['AccountSettings', 'FamilySettings']) {
		const form = source(`../src/lib/${component}.svelte`);
		assert.doesNotMatch(form, /minlength="8"|8 caractères|8文字/);
		assert.match(form, /bind:value=\{confirmation\} type="password" required/);
	}
});
