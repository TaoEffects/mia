import assert from 'node:assert/strict';
import { test } from 'node:test';
import { calculateScreenHeight, trackScreenHeight } from '../src/lib/screen.ts';

const phone = { innerHeight: 844, screenHeight: 912, screenWidth: 420, standalone: true, portrait: true };

for (const [name, metrics, expected] of [
	['standalone portrait at launch', phone, 912],
	['standalone landscape', { ...phone, portrait: false, innerHeight: 352 }, 420],
	['standalone portrait with keyboard', { ...phone, innerHeight: 500 }, 912],
	['standalone landscape with keyboard', { ...phone, portrait: false, innerHeight: 220 }, 420],
	['standalone never below innerHeight', { ...phone, innerHeight: 930 }, 930],
	['Safari with bars', { ...phone, standalone: false }, 844],
	['Safari with keyboard', { ...phone, standalone: false, innerHeight: 500 }, 500],
	['desktop window', { ...phone, standalone: false, portrait: false, innerHeight: 1050 }, 1050],
] as const) {
	test(name, () => assert.equal(calculateScreenHeight(metrics), expected));
}

test('screen tracking detects both standalone modes and refreshes on every lifecycle event', () => {
	const win = Object.assign(new EventTarget(), {
		innerHeight: 844,
		screen: { height: 912, width: 420 },
		navigator: { standalone: false },
		visualViewport: new EventTarget(),
		matchMedia: (query: string) => ({ matches: query === '(orientation: portrait)' ? portrait : standalone }),
	});
	let portrait = true;
	let standalone = false;
	const heights: string[] = [];
	const doc = Object.assign(new EventTarget(), {
		documentElement: { style: { setProperty(name: string, value: string) {
			assert.equal(name, '--screen-h');
			heights.push(value);
		} } },
	});
	trackScreenHeight(win as unknown as Window, doc as unknown as Document);
	assert.equal(heights.at(-1), '844px');
	win.navigator.standalone = true;
	win.dispatchEvent(new Event('pageshow'));
	assert.equal(heights.at(-1), '912px');
	win.navigator.standalone = false;
	standalone = true;
	win.innerHeight = 500;
	win.visualViewport.dispatchEvent(new Event('resize'));
	assert.equal(heights.at(-1), '912px');
	portrait = false;
	win.innerHeight = 352;
	win.dispatchEvent(new Event('orientationchange'));
	assert.equal(heights.at(-1), '420px');
	portrait = true;
	doc.dispatchEvent(new Event('visibilitychange'));
	assert.equal(heights.at(-1), '912px');
	standalone = false;
	win.innerHeight = 800;
	win.dispatchEvent(new Event('resize'));
	assert.equal(heights.at(-1), '800px');
	assert.equal(heights.length, 6);
});


test('Safari gesture zoom is cancelled without interfering with touch scrolling', async () => {
	const { preventGestureZoom } = await import('../src/lib/screen.ts');
	const doc = new EventTarget();
	preventGestureZoom(doc as unknown as Document);
	for (const name of ['gesturestart', 'gesturechange']) {
		const event = new Event(name, { cancelable: true });
		doc.dispatchEvent(event);
		assert.equal(event.defaultPrevented, true);
	}
	const touch = new Event('touchmove', { cancelable: true });
	doc.dispatchEvent(touch);
	assert.equal(touch.defaultPrevented, false);
});
