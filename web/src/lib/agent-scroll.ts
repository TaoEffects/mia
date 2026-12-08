/** Auto-scroll controller for mia.gent that immediately yields when the user scrolls up. */
export function followAgentThread(
	viewport: HTMLElement,
	content: HTMLElement,
	onFollowingChange?: (following: boolean) => void
) {
	let following = true;
	let previousTop = viewport.scrollTop;
	let frame = 0;
	let programmatic = false;
	let touchStartY = 0;

	function setFollowing(next: boolean) {
		if (following !== next) {
			following = next;
			onFollowingChange?.(following);
		}
	}

	function changed() {
		if (!following || frame) return;
		frame = requestAnimationFrame(() => {
			frame = 0;
			if (!following) return;
			programmatic = true;
			viewport.scrollTo({ top: viewport.scrollHeight, behavior: 'auto' });
			previousTop = viewport.scrollTop;
			requestAnimationFrame(() => {
				programmatic = false;
			});
		});
	}

	function onWheel(e: WheelEvent) {
		if (e.deltaY < 0) {
			setFollowing(false);
		}
	}

	function onTouchStart(e: TouchEvent) {
		touchStartY = e.touches[0]?.clientY ?? 0;
	}

	function onTouchMove(e: TouchEvent) {
		const y = e.touches[0]?.clientY ?? touchStartY;
		// Swiping finger downward scrolls the viewport upward.
		if (y > touchStartY + 4) {
			setFollowing(false);
		}
		touchStartY = y;
	}

	function scrolled() {
		const top = viewport.scrollTop;
		if (programmatic) {
			previousTop = top;
			return;
		}
		const distanceFromBottom = viewport.scrollHeight - top - viewport.clientHeight;
		if (top < previousTop - 1) {
			setFollowing(false);
		} else if (distanceFromBottom <= 16) {
			setFollowing(true);
		}
		previousTop = top;
	}

	const observer = new ResizeObserver(changed);
	observer.observe(content);
	observer.observe(viewport);
	viewport.addEventListener('wheel', onWheel, { passive: true });
	viewport.addEventListener('touchstart', onTouchStart, { passive: true });
	viewport.addEventListener('touchmove', onTouchMove, { passive: true });
	viewport.addEventListener('scroll', scrolled, { passive: true });
	changed();

	return {
		changed,
		resume() {
			setFollowing(true);
			changed();
		},
		destroy() {
			observer.disconnect();
			viewport.removeEventListener('wheel', onWheel);
			viewport.removeEventListener('touchstart', onTouchStart);
			viewport.removeEventListener('touchmove', onTouchMove);
			viewport.removeEventListener('scroll', scrolled);
			cancelAnimationFrame(frame);
		},
	};
}
