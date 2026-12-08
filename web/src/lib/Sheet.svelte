<script lang="ts">
	// A frosted sheet that rises from the bottom (or slides from the left: side), over a dimmed page.
	// Safari on iPhone cannot animate a blurred (backdrop-filter) element that fades: it freezes it and drops it at
	// the end (Tao, 05/11: menus that « stay, then vanish at once »). On mobile the sheet only MOVES (transform, with the
	// curve of iOS sheets), never fades; the dim behind it has no blur and only fades. It stays mounted while it
	// leaves, whoever closes it (`open` turned false by the parent, the backdrop, Escape, a pull on the handle).
	import type { Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';

	let {
		open,
		onClose,
		label,
		side = false,
		right = false,
		full = false,
		persistent = false,
		centered = false,
		anchor,
		below = false,
		children,
	}: { open: boolean; onClose: () => void; label: string; side?: boolean; right?: boolean; full?: boolean; persistent?: boolean; centered?: boolean; anchor?: HTMLElement; below?: boolean; children: Snippet } = $props();

	const desktop = new MediaQuery('(min-width: 1000px)');
	const pinned = $derived(persistent && desktop.current);
	let anchorLeft = $state(0);
	let anchorBottom = $state(0);
	let anchorTop = $state(0);
	function place() {
		if (!anchor) return;
		const rect = anchor.getBoundingClientRect();
		const width = (below ? 22 : 20) * parseFloat(getComputedStyle(document.documentElement).fontSize);
		anchorLeft = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
		anchorBottom = Math.max(12, window.innerHeight - rect.top + 10);
		anchorTop = rect.bottom + 8;
	}
	$effect(() => {
		if (!open || !anchor || !desktop.current) return;
		place();
		// A workspace transition can resize the bar without resizing the browser window.
		const observer = new ResizeObserver(place);
		for (let node: Element | null = anchor; node && node !== document.body; node = node.parentElement) {
			observer.observe(node);
		}
		return () => observer.disconnect();
	});

	const LEAVE = 520; // ms, a little more than the transition
	let mounted = $state(false);
	let shown = $state(false);
	$effect(() => {
		if (open) {
			mounted = true;
			// two frames: the sheet is first laid out off screen, then moved in (so the transition runs)
			let next = 0;
			const f = requestAnimationFrame(() => { next = requestAnimationFrame(() => (shown = true)); });
			return () => { cancelAnimationFrame(f); cancelAnimationFrame(next); };
		}
		shown = false;
		const t = setTimeout(() => (mounted = false), LEAVE);
		return () => clearTimeout(t);
	});

	// Every sheet is moved to the end of <body>: inside a frosted or shifted element (the top bar, for the model
	// sheet) a « fixed » sheet would be fixed to that element instead of the screen (Tao, 05/11: the model menu
	// « stays stuck up there »).
	function portal(node: HTMLElement) {
		document.body.appendChild(node);
		return { destroy: () => node.remove() };
	}

	let pull = $state(0);
	let start = $state<number | null>(null);
	function down(e: PointerEvent) {
		start = e.clientY;
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function move(e: PointerEvent) {
		if (start !== null) pull = Math.max(0, e.clientY - start);
	}
	function up() {
		const far = pull > 90;
		start = null;
		pull = 0;
		if (far) onClose();
	}
</script>

<svelte:window onresize={place} onkeydown={(e) => open && e.key === 'Escape' && onClose()} />

{#if mounted || pinned}
<div class="root" class:pinned class:right class:centered class:below class:popover={!!anchor && desktop.current} style={`--anchor-left:${anchorLeft}px;--anchor-bottom:${anchorBottom}px;--anchor-top:${anchorTop}px`} use:portal>
	{#if !pinned}<div class="veil" class:shown>
		<button class="backdrop" aria-label={label} tabindex="-1" onclick={onClose}></button>
	</div>{/if}
	<div
		class="sheet glass"
		class:liquid={pinned}
		class:side
		class:full
		class:shown={shown || pinned}
		class:dragging={start !== null}
		role={pinned ? "complementary" : "dialog"}
		aria-modal={pinned ? undefined : true}
		aria-label={label}
		style={pull ? `transform: translate3d(0, ${pull}px, 0)` : ''}
	>
		{#if !side && !desktop.current}
			<div class="handle" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up} role="presentation"><span></span></div>
		{/if}
		{@render children()}
	</div>
</div>
{/if}

<style>
	/* Same full screen as the conversation in home-screen mode. */
	.root {
		position: fixed;
		z-index: 20;
		top: 0;
		left: 0;
		right: 0;
		height: var(--screen-h, 100dvh);
	}
	.veil {
		position: absolute;
		inset: 0;
		z-index: 20;
		background: rgb(18 12 4 / 0.3);
		opacity: 0;
		transition: opacity 0.45s var(--ease);
	}
	.veil.shown {
		opacity: 1;
	}
	.backdrop {
		position: absolute;
		inset: 0;
		width: 100%;
		border-radius: 0;
		cursor: default;
	}
	.backdrop:active {
		transform: none !important;
	}
	.sheet {
		position: absolute;
		z-index: 21;
		left: max(var(--dock-edge), env(safe-area-inset-left));
		right: max(var(--dock-edge), env(safe-area-inset-right));
		/* root height = --screen-h: border bottom = screen height minus the same side gap. */
		bottom: var(--dock-edge);
		max-width: 34rem;
		margin: 0 auto;
		max-height: calc(100% - env(safe-area-inset-top) - 1.5rem);
		overflow-y: auto;
		overscroll-behavior: contain;
		border-radius: max(1.8rem, var(--sheet-corner)) max(1.8rem, var(--sheet-corner)) var(--sheet-corner) var(--sheet-corner);
		background: var(--glass-strong);
		padding: 0.4rem 1rem max(1.1rem, calc(env(safe-area-inset-bottom) * 0.4));
		transform: translate3d(0, calc(100% + 3rem), 0);
		transition: transform 0.5s cubic-bezier(0.32, 0.72, 0, 1);
		will-change: transform;
	}
	.sheet.shown {
		transform: translate3d(0, 0, 0);
	}

	.sheet.dragging {
		transition: none;
	}
	.sheet.full {
		max-height: none;
		top: max(0.5rem, env(safe-area-inset-top));
		display: flex;
		flex-direction: column;
		padding: 0.4rem 0 0;
		overflow: hidden;
	}
	.sheet.side {
		max-height: none;
		top: max(0.5rem, env(safe-area-inset-top));
		/* hugs the left edge like at first (Tao, 07/11: « trop au milieu »): the small gap of the screen corner,
		   corners concentric with the screen's, and a strip of the page left visible on the right */
		left: max(var(--edge), env(safe-area-inset-left));
		right: auto;
		bottom: var(--edge);
		border-radius: var(--corner);
		width: min(20rem, calc(100% - 4.5rem));
		margin: 0;
		padding: 1rem 0.85rem max(0.85rem, calc(env(safe-area-inset-bottom) * 0.4));
		display: flex;
		flex-direction: column;
		overflow: hidden;
		transform: translate3d(calc(-100% - 2.5rem), 0, 0); /* out with its shadow */
	}
	.sheet.side.shown {
		transform: translate3d(0, 0, 0);
	}
	.handle {
		flex: none;
		display: grid;
		place-items: center;
		height: 1.4rem;
		touch-action: none;
		cursor: grab;
	}
	.handle span {
		width: 2.4rem;
		height: 0.3rem;
		border-radius: 1rem;
		background: color-mix(in oklab, var(--ink) 22%, transparent);
	}
	@media (max-width: 999px) {
		.sheet:not(.side) {
			bottom: max(var(--dock-edge), calc(var(--kb) + 0.5rem));
			max-height: max(0px, calc(100% - var(--sheet-top) - max(var(--dock-edge), var(--kb) + 0.5rem)));
			border-top-left-radius: max(2rem, var(--sheet-corner));
			border-top-right-radius: max(2rem, var(--sheet-corner));
		}
		.sheet.full { top: var(--sheet-top); }
	}
	@media (min-width: 1000px) {
		.root.pinned {
			z-index: 6;
			top: 0.7rem;
			left: 0.7rem;
			right: auto;
			width: var(--side-w, 17.2rem); /* the grip on its edge changes it (ResizeHandle) */
			height: calc(var(--screen-h, 100dvh) - 1.4rem);
			transform-origin: left center;
			transition: transform .55s var(--spring-soft), opacity .3s var(--ease-out);
		}
		/* ⌘\ : the glass panel slides away to the left, and comes back with a little bounce */
		:global(html[data-sidebar="hidden"]) .root.pinned {
			transform: translateX(calc(-100% - 2rem)) scale(.94);
			opacity: 0;
			pointer-events: none;
			transition-timing-function: var(--ease-out);
		}
		.root.pinned.right { left:auto; right:.6rem; width: var(--agent-w, min(26rem, 38vw)); }
		:global(html[data-resizing]) .root.pinned { transition: none; }
		:global(html[data-resizing]) { cursor: col-resize; user-select: none; }
		:global(html[data-resizing] iframe) { pointer-events: none !important; }
		.pinned .sheet.side {
			inset: 0;
			width: 100%;
			max-width: none;
			max-height: none;
			border-radius: 1.9rem;
			padding: 0.85rem 0.6rem 0.6rem;
		}
		/* windows and menus: a rim of light on their edge (their surface stays unblurred: they fade) */
		.centered .sheet::before,
		.popover .sheet::before {
			content: '';
			position: absolute;
			inset: 0;
			z-index: 2;
			border-radius: inherit;
			pointer-events: none;
			box-shadow: inset 0 1px 0 var(--rim-hi), inset 0 0 0 1px var(--rim-lo), inset 0 -1px 0 var(--rim-mid);
		}
		.centered .sheet, .popover .sheet { border-color: transparent; }
		.centered .veil { background: rgb(18 12 4 / 0.22); -webkit-backdrop-filter: blur(6px); backdrop-filter: blur(6px); }
		.centered .sheet {
			top: 50%;
			bottom: auto;
			width: min(54rem, calc(100% - 4rem));
			max-width: 54rem;
			height: min(46rem, calc(var(--screen-h, 100dvh) - 4rem));
			max-height: none;
			border-radius: 2rem;
			isolation: isolate; /* its rounded corners clip its content at rest too (Safari) */
			opacity: 0;
			transform: translateY(-50%) scale(0.94);
			transition: opacity 0.22s var(--ease-out), transform 0.38s var(--ease-out);
			/* Desktop windows fade without animating a backdrop-filtered surface. */
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
		}
		.centered .sheet.shown {
			opacity: 1;
			transform: translateY(-50%) scale(1);
		}
		.popover .sheet {
			left: var(--anchor-left);
			right: auto;
			bottom: var(--anchor-bottom);
			width: 20rem;
			max-height: calc(var(--screen-h, 100dvh) - var(--anchor-bottom) - 1rem);
			margin: 0;
			padding: 0.8rem;
			border-radius: 1.5rem;
			opacity: 0;
			transform: translate3d(0, 1rem, 0) scale(0.96);
			transform-origin: bottom left;
			transition: opacity 0.28s var(--ease), transform 0.28s var(--ease);
			/* Fade desktop menus out before unmounting; Safari needs an unfiltered surface for this. */
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
		}
		.popover .sheet.shown {
			opacity: 1;
			transform: translate3d(0, 0, 0) scale(1);
		}
		.popover.below .veil { background: transparent; }
		.popover.below .sheet {
			top: var(--anchor-top);
			bottom: auto;
			width: 22rem;
			max-height: calc(var(--screen-h, 100dvh) - var(--anchor-top) - 0.6rem);
			opacity: 0;
			transform: translateY(-0.4rem);
			transform-origin: top left;
			transition: opacity 0.22s var(--ease), transform 0.22s var(--ease);
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
		}
		.popover.below .sheet.shown { opacity: 1; transform: translateY(0); }
	}
</style>
