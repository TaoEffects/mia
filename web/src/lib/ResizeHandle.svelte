<script lang="ts">
	// A grip on a panel's edge, to widen or narrow it with the mouse (PC only, 05/12). The width is a CSS variable
	// on the page (`name`, in px), remembered on this computer (localStorage). Double-click: back to the usual
	// width. Arrow keys move it too. Transitions are off while dragging, so the page follows the pointer exactly.
	import { onMount } from 'svelte';

	let { name, edge, min, max, label }: { name: string; edge: 'left' | 'right'; min: number; max: () => number; label: string } = $props();

	const key = () => `mia${name}`; // e.g. mia--side-w
	let width = $state<number | null>(null);
	let dragging = $state(false);

	function apply(px: number | null, save = true) {
		const root = document.documentElement;
		if (px === null) {
			root.style.removeProperty(name);
			width = null;
		} else {
			width = Math.round(Math.min(Math.max(px, min), Math.max(min, max())));
			root.style.setProperty(name, `${width}px`);
		}
		if (!save) return;
		try { width === null ? localStorage.removeItem(key()) : localStorage.setItem(key(), String(width)); } catch { /* private window */ }
	}

	onMount(() => {
		let saved: number | null = null;
		try { saved = Number(localStorage.getItem(key())) || null; } catch { /* private window */ }
		if (saved) apply(saved, false);
		const fit = () => { if (width !== null) apply(width, false); };
		addEventListener('resize', fit);
		return () => removeEventListener('resize', fit);
	});

	function current(handle: HTMLElement) {
		return (handle.parentElement as HTMLElement).getBoundingClientRect();
	}

	function down(e: PointerEvent) {
		if (e.button !== 0) return;
		const handle = e.currentTarget as HTMLElement;
		const box = current(handle);
		handle.setPointerCapture(e.pointerId);
		dragging = true;
		document.documentElement.dataset.resizing = '';
		const startX = e.clientX, startW = box.width;
		const move = (ev: PointerEvent) => apply(startW + (edge === 'right' ? ev.clientX - startX : startX - ev.clientX), false);
		const up = () => {
			dragging = false;
			delete document.documentElement.dataset.resizing;
			handle.removeEventListener('pointermove', move);
			if (width !== null) apply(width);
		};
		handle.addEventListener('pointermove', move);
		handle.addEventListener('pointerup', up, { once: true });
		handle.addEventListener('pointercancel', up, { once: true });
	}

	function keys(e: KeyboardEvent) {
		if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
		e.preventDefault();
		const box = current(e.currentTarget as HTMLElement);
		const grow = (e.key === 'ArrowRight') === (edge === 'right');
		apply(box.width + (grow ? 16 : -16));
	}
</script>

<!-- a window splitter (WAI-ARIA « separator » that can be focused and moved): interactive on purpose -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
	class="grip {edge}"
	class:dragging
	role="separator"
	aria-orientation="vertical"
	aria-label={label}
	aria-valuenow={width ?? undefined}
	aria-valuemin={min}
	tabindex="0"
	onpointerdown={down}
	ondblclick={() => apply(null)}
	onkeydown={keys}
></div>

<style>
	.grip { display: none; }
	@media (min-width: 1000px) {
		.grip {
			display: block;
			position: absolute;
			z-index: 5;
			top: 1.6rem;
			bottom: 1.6rem;
			width: 12px;
			cursor: col-resize;
			touch-action: none;
		}
		.grip.right { right: -1px; }
		.grip.left { left: -1px; }
		/* a small bar of light, only while hovered or dragged */
		.grip::after {
			content: '';
			position: absolute;
			top: 50%;
			left: 50%;
			width: 4px;
			height: 2.6rem;
			border-radius: 2px;
			background: color-mix(in oklab, var(--ink) 30%, transparent);
			transform: translate(-50%, -50%) scaleY(0.6);
			opacity: 0;
			transition: opacity 0.2s, transform 0.35s var(--spring-soft), background-color 0.2s;
		}
		.grip:hover::after, .grip:focus-visible::after, .grip.dragging::after { opacity: 1; transform: translate(-50%, -50%) scaleY(1); }
		.grip.dragging::after { background: var(--accent); }
		.grip:focus-visible { outline: none; }
	}
</style>
