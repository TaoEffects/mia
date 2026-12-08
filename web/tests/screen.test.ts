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
	['home-button iPhone (SE) standalone keeps innerHeight', { ...phone, innerHeight: 548, screenHeight: 568, screenWidth: 320, homeIndicator: false }, 548],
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
		visualViewport: Object.assign(new EventTarget(), { height: 844, offsetTop: 0, scale: 1 }),
		matchMedia: (query: string) => ({ matches: query === '(orientation: portrait)' ? portrait : standalone }),
	});
	let portrait = true;
	let standalone = false;
	const heights: string[] = [];
	const doc = Object.assign(new EventTarget(), {
		activeElement: null,
		documentElement: { style: { setProperty(name: string, value: string) {
			if (name === '--screen-h') heights.push(value);
		} }, toggleAttribute() {}, hasAttribute: () => false },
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

function viewportFixture(standalone: boolean, mobile = true) {
	const properties = new Map<string, string>();
	let keyboard = false;
	let scrolls = 0;
	let loginScroll = false;
	const win = Object.assign(new EventTarget(), {
		innerHeight: 844, screen: { height: 912, width: 420 }, navigator: { standalone },
		visualViewport: Object.assign(new EventTarget(), { height: 844, offsetTop: 0, scale: 1 }),
		matchMedia: (query: string) => ({ matches: query === '(orientation: portrait)' || query === '(max-width: 999px)' && mobile }),
		scrollX: 0, scrollY: 0,
		scrollTo() { scrolls++; win.scrollX = win.scrollY = 0; win.visualViewport.offsetTop = 0; },
	});
	const doc = Object.assign(new EventTarget(), {
		activeElement: null as null | { matches: () => boolean },
		documentElement: {
			style: { setProperty: (name: string, value: string) => properties.set(name, value) },
			toggleAttribute: (_name: string, value: boolean) => { keyboard = value; },
			hasAttribute: (name: string) => name === 'data-login-scroll' && loginScroll,
		},
	});
	trackScreenHeight(win as unknown as Window, doc as unknown as Document);
	return { win, doc, properties, keyboard: () => keyboard, scrolls: () => scrolls,
		login(value: boolean) { loginScroll = value; },
		focus(value: boolean) { doc.activeElement = value ? { matches: () => true } : null; doc.dispatchEvent(new Event(value ? 'focusin' : 'focusout')); },
		resize(height: number) { win.visualViewport.height = height; win.visualViewport.dispatchEvent(new Event('resize')); },
	};
}

for (const standalone of [true, false]) {
	test(`${standalone ? 'home-screen' : 'Safari'} keyboard opens, pans, blurs, closes and reopens`, () => {
		const f = viewportFixture(standalone);
		const height = standalone ? 912 : 844;
		assert.equal(f.properties.get('--kb'), '0px'); // 68px home-screen discrepancy is not a keyboard
		f.focus(true);
		for (const step of [810, 780, 750, 700, 650, 600, 550]) f.resize(step);
		f.win.innerHeight = 500; // browsers may shrink both viewports
		f.resize(500);
		assert.equal(f.properties.get('--screen-h'), `${height}px`);
		assert.equal(f.properties.get('--kb'), `${height - 500}px`);
		assert.equal(f.keyboard(), true);
		f.win.visualViewport.offsetTop = 35;
		f.win.scrollY = 35;
		f.win.visualViewport.dispatchEvent(new Event('scroll'));
		assert.equal(f.properties.get('--kb'), `${height - 535}px`);
		assert.equal(f.scrolls(), 1);
		f.win.visualViewport.dispatchEvent(new Event('scroll'));
		assert.equal(f.properties.get('--kb'), `${height - 500}px`);
		f.focus(false);
		assert.equal(f.keyboard(), true); // wait for the closing keyboard, not just blur
		f.win.innerHeight = 844;
		f.resize(844);
		assert.equal(f.keyboard(), false);
		assert.equal(f.properties.get('--kb'), '0px');
		f.focus(true);
		f.resize(480);
		assert.equal(f.properties.get('--kb'), `${height - 480}px`);
	});
}

test('login keyboard space is stable during native scrolling and the chat still resets document panning', () => {
	for (const standalone of [false, true]) {
		const f = viewportFixture(standalone);
		const height = standalone ? 912 : 844;
		f.login(true);
		f.focus(true);
		f.win.innerHeight = 800;
		f.resize(800);
		assert.equal(f.keyboard(), false);
		assert.equal(f.properties.get('--screen-h'), `${height}px`);
		f.resize(300);
		for (const offset of [35, 70, 45, 85]) {
			f.win.visualViewport.offsetTop = offset;
			f.win.scrollY = offset;
			f.win.visualViewport.dispatchEvent(new Event('scroll'));
			assert.equal(f.properties.get('--kb'), `${height - 300}px`);
			assert.equal(f.win.scrollY, offset);
		}
		assert.equal(f.scrolls(), 0);
		f.login(false);
		f.win.visualViewport.dispatchEvent(new Event('scroll'));
		assert.equal(f.scrolls(), 1);
		assert.equal(f.win.scrollY, 0);
	}
});

test('browser bars, desktop resizing and pinch zoom do not activate keyboard compensation', () => {
	const mobile = viewportFixture(false);
	mobile.resize(780);
	assert.equal(mobile.keyboard(), false);
	mobile.focus(true);
	mobile.win.visualViewport.scale = 2;
	mobile.resize(400);
	assert.equal(mobile.keyboard(), false);
	assert.equal(mobile.scrolls(), 0);
	const desktop = viewportFixture(false, false);
	desktop.focus(true);
	desktop.win.innerHeight = 500;
	desktop.win.scrollY = 20;
	desktop.resize(500);
	assert.equal(desktop.properties.get('--screen-h'), '500px');
	assert.equal(desktop.properties.get('--kb'), '0px');
	assert.equal(desktop.scrolls(), 0);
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
