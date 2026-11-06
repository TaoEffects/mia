// Intent requests are independent of status polling: one HTTP call in flight, latest choice retained.
// Typing triggers once on empty → nonempty, after a short debounce (including IME input).
export function preloadIntent(load: (id: string) => Promise<unknown>, debounce = 300) {
	let timer: ReturnType<typeof setTimeout> | undefined;
	let pending: string | undefined;
	let running = false;
	let hasText = false;
	let disposed = false;

	async function flush() {
		if (running || disposed) return;
		running = true;
		try {
			while (pending && !disposed) {
				const id = pending;
				pending = undefined;
				await load(id).catch(() => {}); // speculative: sending a message still loads its own model
			}
		} finally {
			running = false;
		}
	}
	function reset() {
		clearTimeout(timer);
		pending = undefined;
		hasText = false;
	}
	function choose(id: string | undefined) {
		clearTimeout(timer);
		pending = id;
		void flush();
	}
	return {
		choose,
		input(text: string, id: string | undefined) {
			const first = !hasText && !!text.length;
			hasText = !!text.length;
			if (!hasText) clearTimeout(timer);
			if (first && id) timer = setTimeout(() => choose(id), debounce);
		},
		reset,
		dispose() { reset(); disposed = true; },
	};
}
