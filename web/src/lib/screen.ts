type ScreenMetrics = {
	innerHeight: number;
	screenHeight: number;
	screenWidth: number;
	standalone: boolean;
	portrait: boolean;
	/** false on an iPhone with a home button (no bottom safe area): there the app's height IS innerHeight. */
	homeIndicator?: boolean;
};

// iOS can report a shortened layout viewport in a black-translucent home-screen app,
// even with the keyboard closed. Screen dimensions are in CSS pixels, like innerHeight.
export function calculateScreenHeight(metrics: ScreenMetrics): number {
	if (!metrics.standalone) return metrics.innerHeight;
	// Small iPhone SE: screen.height reaches under the status bar, the page does not: the input box was cut
	// at the bottom by about 20 pt. The shortened viewport this works around was seen on Face ID iPhones only.
	if (metrics.homeIndicator === false) return metrics.innerHeight;
	return Math.max(metrics.innerHeight, metrics.portrait ? metrics.screenHeight : metrics.screenWidth);
}

export function trackScreenHeight(win: Window, doc: Document): void {
	let restingViewport = 0;
	let restingHeight = 0;
	let previousOrientation = '';
	let keyboard = false;
	const editable = () => {
		const node = doc.activeElement;
		return !!node && node.matches('textarea, input:not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="submit"]):not([type="file"]), [contenteditable="true"]');
	};
	let probe: HTMLElement | null = null;
	function bottomInset() {
		if (!doc.body || typeof doc.createElement !== 'function') return 1; // unknown: keep the screen height
		if (!probe) {
			probe = doc.createElement('div');
			probe.style.cssText = 'position:fixed;left:0;bottom:0;width:0;height:env(safe-area-inset-bottom);visibility:hidden;pointer-events:none';
			doc.body?.appendChild(probe);
		}
		return probe.isConnected ? probe.getBoundingClientRect().height : 0;
	}
	function update() {
		const portrait = win.matchMedia('(orientation: portrait)').matches;
		const orientation = portrait ? 'portrait' : 'landscape';
		const viewport = win.visualViewport;
		const mobile = win.matchMedia('(max-width: 999px)').matches;
		const loginScroll = doc.documentElement.hasAttribute('data-login-scroll');
		const fieldFocused = editable();
		if (orientation !== previousOrientation) {
			restingViewport = 0;
			restingHeight = 0;
			keyboard = false;
			previousOrientation = orientation;
		}
		// Compare with the last unobscured viewport: the home-screen app can already
		// be shorter than screen.height without a keyboard. Browser bars are not a keyboard.
		keyboard = mobile && !!viewport && viewport.scale === 1
			&& (fieldFocused || keyboard) && restingViewport - viewport.height > 100;
		// Keep the login form in place from the first frame of the keyboard opening.
		const keepRestingHeight = keyboard || (mobile && loginScroll && fieldFocused);
		const height = calculateScreenHeight({
			innerHeight: keepRestingHeight ? Math.max(restingHeight, win.innerHeight) : win.innerHeight,
			screenHeight: win.screen.height,
			screenWidth: win.screen.width,
			standalone: (win.navigator as Navigator & { standalone?: boolean }).standalone === true
				|| win.matchMedia('(display-mode: standalone)').matches,
			portrait,
			homeIndicator: bottomInset() > 0,
		});
		// Freeze the reference on focus, before the keyboard's intermediate resize events.
		// Otherwise many small animation steps could move the reference down with it.
		if (!keyboard && (!fieldFocused || restingViewport === 0)) {
			restingViewport = viewport?.height ?? win.innerHeight;
			restingHeight = height;
		}
		// The login page scrolls naturally. Its keyboard space must stay stable as Safari pans.
		const hidden = keyboard && viewport
			? Math.max(0, height - viewport.height - (loginScroll ? 0 : viewport.offsetTop))
			: 0;
		doc.documentElement.style.setProperty('--screen-h', `${height}px`);
		doc.documentElement.style.setProperty('--kb', `${hidden}px`);
		doc.documentElement.toggleAttribute('data-keyboard', keyboard);
		// Safari may pan the document to reveal a focused field despite overflow:hidden.
		// Only the inner conversation/sheet should scroll; leave desktop and pinch zoom alone.
		if (!loginScroll && mobile && viewport?.scale === 1 && (keyboard || fieldFocused)
			&& (win.scrollY !== 0 || win.scrollX !== 0 || viewport.offsetTop !== 0)) win.scrollTo(0, 0);
	}
	update();
	for (const event of ['resize', 'orientationchange', 'pageshow']) {
		win.addEventListener(event, update);
	}
	doc.addEventListener('visibilitychange', update);
	doc.addEventListener('focusin', update);
	doc.addEventListener('focusout', update);
	win.visualViewport?.addEventListener('resize', update);
	win.visualViewport?.addEventListener('scroll', update);
}

// Safari's nonstandard gestures can still zoom an installed app despite its viewport.
export function preventGestureZoom(doc: Document): void {
	for (const event of ['gesturestart', 'gesturechange']) {
		doc.addEventListener(event, (gesture) => gesture.preventDefault(), { passive: false });
	}
}
