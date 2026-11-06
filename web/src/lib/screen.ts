type ScreenMetrics = {
	innerHeight: number;
	screenHeight: number;
	screenWidth: number;
	standalone: boolean;
	portrait: boolean;
};

// iOS can report a shortened layout viewport in a black-translucent home-screen app,
// even with the keyboard closed. Screen dimensions are in CSS pixels, like innerHeight.
export function calculateScreenHeight(metrics: ScreenMetrics): number {
	if (!metrics.standalone) return metrics.innerHeight;
	return Math.max(metrics.innerHeight, metrics.portrait ? metrics.screenHeight : metrics.screenWidth);
}

export function trackScreenHeight(win: Window, doc: Document): void {
	function update() {
		const height = calculateScreenHeight({
			innerHeight: win.innerHeight,
			screenHeight: win.screen.height,
			screenWidth: win.screen.width,
			standalone: (win.navigator as Navigator & { standalone?: boolean }).standalone === true
				|| win.matchMedia('(display-mode: standalone)').matches,
			portrait: win.matchMedia('(orientation: portrait)').matches,
		});
		doc.documentElement.style.setProperty('--screen-h', `${height}px`);
	}
	update();
	for (const event of ['resize', 'orientationchange', 'pageshow']) {
		win.addEventListener(event, update);
	}
	doc.addEventListener('visibilitychange', update);
	win.visualViewport?.addEventListener('resize', update);
}

// Safari's nonstandard gestures can still zoom an installed app despite its viewport.
export function preventGestureZoom(doc: Document): void {
	for (const event of ['gesturestart', 'gesturechange']) {
		doc.addEventListener(event, (gesture) => gesture.preventDefault(), { passive: false });
	}
}
