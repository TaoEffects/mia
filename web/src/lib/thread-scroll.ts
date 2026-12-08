/** Follow streamed text, late images and viewport changes until the reader scrolls up. */
export function followThread(viewport: HTMLElement, content: HTMLElement) {
	let following = true;
	let previousTop = viewport.scrollTop;
	let frame = 0;

	function changed() {
		if (!following || frame) return;
		frame = requestAnimationFrame(() => {
			frame = 0;
			if (!following) return;
			// Smooth scrolling restarted for every token can keep lagging behind the answer.
			viewport.scrollTo({ top: viewport.scrollHeight, behavior: 'auto' });
			previousTop = viewport.scrollTop;
		});
	}

	function scrolled() {
		const top = viewport.scrollTop;
		const atBottom = viewport.scrollHeight - top - viewport.clientHeight < 80;
		if (atBottom) following = true;
		else if (top < previousTop - 1) following = false;
		previousTop = top;
	}

	const observer = new ResizeObserver(changed);
	observer.observe(content);
	observer.observe(viewport);
	viewport.addEventListener('scroll', scrolled, { passive: true });
	changed();

	return {
		changed,
		resume() {
			following = true;
			changed();
		},
		destroy() {
			observer.disconnect();
			viewport.removeEventListener('scroll', scrolled);
			cancelAnimationFrame(frame);
		},
	};
}
