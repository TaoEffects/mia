<script lang="ts">
	// A PDF above the chat (on iOS, opening a quote as a bare full-screen PDF leaves no way to share or
	// save it). A sheet rises from the bottom with the pages as pictures (rendered by the server: an iPhone shows only
	// the first page of a PDF in a frame), and share / download in a pill. A pull down on the top bar, Escape or the
	// cross closes it. Only transform and opacity move.
	import Icon from './Icon.svelte';
	import { appleTouch, canNativeFileShare, shareImage, type PreviewPdf } from './image-preview';
	import type { Texts } from './i18n';

	let { pdf, t, onClose }: { pdf: PreviewPdf | null; t: Texts; onClose: () => void } = $props();
	let dialog = $state<HTMLDialogElement>();
	let displayed = $state<PreviewPdf | null>(null);
	let shown = $state(false);
	let pages = $state(0);
	let total = $state(0);
	let broken = $state(false);
	let file = $state<File | null>(null);
	let sharing = $state(false);
	let message = $state('');
	let pull = $state(0);
	let start = $state<number | null>(null);
	let current = $state(1);
	let scroller = $state<HTMLDivElement>();
	let zoom = $state(1);
	let renderZoom = $state(1);
	let panning = $state(false);
	let panOrigin: { x: number; y: number; sl: number; st: number } | null = null;
	let pinch: { dist: number; startZoom: number; midX: number; midY: number; sl: number; st: number } | null = null;
	let lastTap = 0;
	let zoomTimer: ReturnType<typeof setTimeout> | undefined;
	const MIN_ZOOM = 1;
	const MAX_ZOOM = 3.5;
	const apple = appleTouch();
	const nativeShare = canNativeFileShare();

	const reducedMotion = () =>
		matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.reducedMotion === 'true';
	const baseWidth = () => Math.round(Math.min(window.innerWidth, 900) * Math.min(devicePixelRatio || 1, 2));
	const width = () => Math.min(3200, Math.round(baseWidth() * Math.max(1, renderZoom)));

	function setZoom(next: number, focal?: { x: number; y: number }) {
		const clamped = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(next * 100) / 100));
		const box = scroller;
		const prev = zoom;
		zoom = clamped;
		clearTimeout(zoomTimer);
		zoomTimer = setTimeout(() => { renderZoom = zoom; }, 220);
		if (box && prev !== clamped) {
			const rect = box.getBoundingClientRect();
			const fx = focal ? focal.x - rect.left : rect.width / 2;
			const fy = focal ? focal.y - rect.top : rect.height / 2;
			const ratio = clamped / prev;
			requestAnimationFrame(() => {
				box.scrollLeft = Math.max(0, (box.scrollLeft + fx) * ratio - fx);
				box.scrollTop = Math.max(0, (box.scrollTop + fy) * ratio - fy);
			});
		}
	}

	function zoomIn() { setZoom(zoom + 0.35); }
	function zoomOut() { setZoom(zoom - 0.35); }
	function resetZoom() { setZoom(1); }

	function onWheel(e: WheelEvent) {
		if (!e.ctrlKey && !e.metaKey) return;
		e.preventDefault();
		const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
		setZoom(zoom * factor, { x: e.clientX, y: e.clientY });
	}

	function touchDist(t1: Touch, t2: Touch) {
		return Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY);
	}

	function onTouchStart(e: TouchEvent) {
		if (e.touches.length === 2 && scroller) {
			const [a, b] = [e.touches[0], e.touches[1]];
			pinch = {
				dist: Math.max(1, touchDist(a, b)),
				startZoom: zoom,
				midX: (a.clientX + b.clientX) / 2,
				midY: (a.clientY + b.clientY) / 2,
				sl: scroller.scrollLeft,
				st: scroller.scrollTop,
			};
		} else if (e.touches.length === 1) {
			const now = Date.now();
			if (now - lastTap < 280) {
				const t0 = e.touches[0];
				setZoom(zoom > 1.15 ? 1 : 2.2, { x: t0.clientX, y: t0.clientY });
				lastTap = 0;
			} else {
				lastTap = now;
			}
		}
	}

	function onTouchMove(e: TouchEvent) {
		if (!pinch || e.touches.length !== 2) return;
		e.preventDefault();
		const [a, b] = [e.touches[0], e.touches[1]];
		const next = pinch.startZoom * (touchDist(a, b) / pinch.dist);
		setZoom(next, { x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2 });
	}

	function onTouchEnd(e: TouchEvent) {
		if (e.touches.length < 2) pinch = null;
	}

	function onPanDown(e: PointerEvent) {
		if (e.pointerType !== 'mouse' || e.button !== 0 || zoom <= 1 || !scroller) return;
		panning = true;
		panOrigin = { x: e.clientX, y: e.clientY, sl: scroller.scrollLeft, st: scroller.scrollTop };
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function onPanMove(e: PointerEvent) {
		if (!panOrigin || !scroller) return;
		scroller.scrollLeft = panOrigin.sl - (e.clientX - panOrigin.x);
		scroller.scrollTop = panOrigin.st - (e.clientY - panOrigin.y);
	}
	function onPanUp() {
		panning = false;
		panOrigin = null;
	}

	$effect(() => {
		if (pdf && dialog) {
			displayed = pdf;
			pull = 0;
			current = 1;
			zoom = 1;
			renderZoom = 1;
			if (!dialog.open) dialog.showModal();
			const frame = requestAnimationFrame(() => {
				shown = true;
				dialog?.querySelector<HTMLButtonElement>('.close')?.focus({ preventScroll: true });
			});
			return () => cancelAnimationFrame(frame);
		}
		shown = false;
		const timer = setTimeout(() => { dialog?.close(); displayed = null; }, reducedMotion() ? 0 : 420);
		return () => clearTimeout(timer);
	});

	// the page count, and the PDF itself ready before a tap on « partager » (Safari's share needs the tap's activation)
	$effect(() => {
		pages = 0; total = 0; broken = false; file = null; message = ''; sharing = false;
		if (!pdf) return;
		const controller = new AbortController();
		const { signal } = controller;
		fetch(`/api/files/${pdf.id}/pages`, { signal })
			.then((r) => (r.ok ? r.json() : Promise.reject(new Error('pages'))))
			.then((info) => { if (!signal.aborted) { pages = info.pages; total = info.total; } })
			.catch(() => { if (!signal.aborted) broken = true; });
		const name = pdf.name;
		fetch(`/api/files/${pdf.id}`, { signal })
			.then((r) => (r.ok ? r.blob() : Promise.reject(new Error('file'))))
			.then((blob) => { if (!signal.aborted) file = new File([blob], name, { type: 'application/pdf' }); })
			.catch(() => { /* download still works */ });
		return () => controller.abort();
	});

	async function share() {
		if (!file) { message = t.sharePdfUnavailable; return; }
		sharing = true;
		message = '';
		try {
			if (await shareImage(file) === 'unavailable') message = t.sharePdfUnavailable;
		} catch { message = t.shareFailed; }
		finally { sharing = false; }
	}

	function track() {
		const box = scroller;
		if (!box || !pages) return;
		const items = [...box.querySelectorAll<HTMLElement>('.page')];
		const middle = box.scrollTop + box.clientHeight / 2;
		const index = items.findIndex((el) => el.offsetTop + el.offsetHeight > middle);
		current = index < 0 ? pages : index + 1;
	}

	// pull the top bar down to close
	function down(e: PointerEvent) {
		if (e.pointerType === 'mouse' && e.button !== 0) return;
		if ((e.target as HTMLElement).closest('button')) return;
		start = e.clientY;
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function move(e: PointerEvent) { if (start !== null) pull = Math.max(0, e.clientY - start); }
	function up() {
		if (start === null) return;
		start = null;
		if (pull > 90) onClose();
		else pull = 0;
	}
</script>

<dialog
	bind:this={dialog}
	class:shown
	class:pulling={start !== null}
	style:--pull={pull}
	aria-label={displayed?.name ?? t.openPdf}
	onkeydown={(event) => { if (event.key === 'Escape') event.stopPropagation(); }}
	oncancel={(event) => { event.preventDefault(); onClose(); }}
>
	{#if displayed}
		<button class="shade" aria-label={t.close} tabindex="-1" onclick={onClose}></button>
		<section class="sheet">
			<header role="presentation" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
				<span class="grip" aria-hidden="true"></span>
				<Icon name="file" size={1.1} />
				<span class="name">{displayed.name}</span>
				<button class="close" onclick={onClose} aria-label={t.close}><Icon name="x" /></button>
			</header>
			<div
				class="pages"
				class:zoomed={zoom > 1}
				class:panning
				style:--zoom={zoom}
				bind:this={scroller}
				onscroll={track}
				onwheel={onWheel}
				ontouchstart={onTouchStart}
				ontouchmove={onTouchMove}
				ontouchend={onTouchEnd}
				onpointerdown={onPanDown}
				onpointermove={onPanMove}
				onpointerup={onPanUp}
				onpointercancel={onPanUp}
				role="presentation"
			>
				{#if broken}
					<p class="message" role="alert">{t.pdfUnavailable}</p>
				{:else}
					<div class="zoom-stage">
						{#each Array(pages) as _, i (i)}
							<img class="page" src="/api/files/{displayed.id}/pages/{i}?w={width()}" alt={t.pdfPage(i + 1, total)}
								loading={i < 2 ? 'eager' : 'lazy'} draggable="false" />
						{:else}
							<div class="page placeholder" aria-hidden="true"></div>
						{/each}
					</div>
					{#if total > pages}<p class="message">{t.pdfPage(pages, total)} · {t.pdfUnavailable}</p>{/if}
				{/if}
			</div>
			<footer>
				<div class="footer-meta">
					{#if pages > 1}<span class="count">{t.pdfPage(current, pages)}</span>{/if}
					{#if pages > 0}
						<div class="zoom-bar" role="group" aria-label="Zoom">
							<button type="button" onclick={zoomOut} disabled={zoom <= MIN_ZOOM} aria-label="Dézoomer">−</button>
							<button type="button" class="zoom-val" onclick={resetZoom} aria-label="Réinitialiser le zoom">{Math.round(zoom * 100)}%</button>
							<button type="button" onclick={zoomIn} disabled={zoom >= MAX_ZOOM} aria-label="Zoomer">+</button>
						</div>
					{/if}
				</div>
				<div class="actions">
					{#if apple && nativeShare}
						<!-- HTTPS iOS: native share sheet (Save to Files / Mail / AirDrop) + SFSafariViewController fallback -->
						<button onclick={share} disabled={sharing || !file}><Icon name="share" size={1.15} />{t.saveOrSend}</button>
						<a href="/api/files/{displayed.id}" download={displayed.name} target="_blank" rel="noopener"><Icon name="download" size={1.15} />{t.download}</a>
					{:else if apple}
						<!-- HTTP iOS web app: target="_blank" opens SFSafariViewController (native Download/Share + Done button) -->
						<a href="/api/files/{displayed.id}" download={displayed.name} target="_blank" rel="noopener"><Icon name="download" size={1.15} />{t.saveOrSend}</a>
					{:else}
						{#if nativeShare}<button onclick={share} disabled={sharing}><Icon name="share" size={1.15} />{t.share}</button>{/if}
						<a href="/api/files/{displayed.id}" download={displayed.name}><Icon name="download" size={1.15} />{t.download}</a>
					{/if}
				</div>
				{#if message}<p class="message" role="status">{message}</p>{/if}
			</footer>
		</section>
	{/if}
</dialog>

<style>
	dialog {
		position: fixed;
		inset: 0;
		margin: 0;
		padding: 0;
		width: 100%;
		max-width: none;
		height: var(--screen-h, 100%);
		max-height: none;
		border: 0;
		background: transparent;
		color: var(--ink);
		overflow: hidden;
	}
	dialog[open] { display: flex; flex-direction: column; justify-content: flex-end; align-items: center; }
	dialog::backdrop { background: transparent; }
	.shade {
		position: absolute;
		inset: 0;
		border-radius: 0;
		background: rgb(16 14 12 / .55);
		opacity: 0;
		transition: opacity .38s var(--ease);
		cursor: default;
	}
	.shown .shade { opacity: calc(1 - min(var(--pull), 300) / 300); }
	.pulling .shade, .pulling .sheet { transition: none; }
	.sheet {
		position: relative;
		display: flex;
		flex-direction: column;
		width: 100%;
		max-width: 52rem;
		height: calc(var(--screen-h, 100dvh) - env(safe-area-inset-top) - 0.75rem);
		border-radius: max(1.4rem, var(--sheet-corner)) max(1.4rem, var(--sheet-corner)) 0 0;
		background: var(--paper);
		box-shadow: 0 -0.5rem 2.5rem rgb(0 0 0 / .25), 0 0 0 .5px var(--line);
		overflow: hidden;
		transform: translate3d(0, 100%, 0);
		transition: transform .48s cubic-bezier(.32,.72,0,1);
	}
	.shown .sheet { transform: translate3d(0, calc(var(--pull) * 1px), 0); }
	header {
		position: relative;
		flex: none;
		display: flex;
		align-items: center;
		gap: .6rem;
		padding: 1.1rem max(.8rem, env(safe-area-inset-right)) .6rem max(1.1rem, env(safe-area-inset-left));
		touch-action: none;
		color: var(--ink-2);
	}
	.grip {
		position: absolute;
		top: .45rem;
		left: 50%;
		width: 2.4rem;
		height: .3rem;
		margin-left: -1.2rem;
		border-radius: .3rem;
		background: var(--line);
	}
	.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .92rem; color: var(--ink); }
	.close { flex: none; display: grid; place-items: center; width: 2.6rem; height: 2.6rem; border-radius: 50%; background: var(--tint); }
	.pages {
		flex: 1;
		min-height: 0;
		overflow: auto;
		overscroll-behavior: contain;
		-webkit-overflow-scrolling: touch;
		padding: .4rem max(.9rem, env(safe-area-inset-right)) 1.2rem max(.9rem, env(safe-area-inset-left));
		background: color-mix(in oklab, var(--ink) 6%, transparent);
	}
	.pages.zoomed { cursor: grab; }
	.pages.panning { cursor: grabbing; user-select: none; }
	.zoom-stage {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: .9rem;
		width: calc(100% * var(--zoom, 1));
		min-width: 100%;
		margin: 0 auto;
	}
	.page {
		display: block;
		width: 100%;
		max-width: calc(46rem * var(--zoom, 1));
		height: auto;
		aspect-ratio: 210 / 297;
		object-fit: contain;
		background: #fff;
		border-radius: .35rem;
		box-shadow: 0 .15rem .9rem rgb(0 0 0 / .14), 0 0 0 .5px rgb(0 0 0 / .08);
		-webkit-touch-callout: default;
	}
	.placeholder { opacity: .6; }
	footer {
		flex: none;
		display: grid;
		justify-items: center;
		gap: .45rem;
		padding: .7rem max(1rem, env(safe-area-inset-right)) max(.9rem, env(safe-area-inset-bottom)) max(1rem, env(safe-area-inset-left));
		border-top: .5px solid var(--line);
	}
	.footer-meta {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: .75rem;
		flex-wrap: wrap;
	}
	.zoom-bar {
		display: inline-flex;
		align-items: center;
		gap: .15rem;
		padding: .15rem;
		border-radius: 1.2rem;
		background: var(--tint);
		box-shadow: 0 0 0 .5px var(--line) inset;
	}
	.zoom-bar button {
		min-width: 2rem;
		height: 1.85rem;
		padding: 0 .45rem;
		border-radius: 1rem;
		font-size: .85rem;
		font-weight: 500;
		color: var(--ink);
		background: none;
	}
	.zoom-bar .zoom-val { min-width: 3.1rem; font-variant-numeric: tabular-nums; font-size: .78rem; color: var(--ink-2); }
	.zoom-bar button:disabled { opacity: .35; }
	.count { font-size: .78rem; color: var(--ink-3); }
	.actions {
		display: flex;
		gap: .25rem;
		padding: .3rem;
		border-radius: 1.8rem;
		background: var(--card);
		box-shadow: 0 0 0 .5px var(--line) inset;
	}
	.actions button, .actions a {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: .5rem;
		min-height: 2.75rem;
		padding: .6rem 1.15rem;
		border-radius: 1.5rem;
		color: var(--ink);
		text-decoration: none;
		font-size: .95rem;
		background: none;
	}
	.actions button:active:not(:disabled), .actions a:active { background: var(--tint); }
	.message { text-align: center; font-size: .82rem; line-height: 1.4; max-width: 32rem; margin: .4rem auto; color: var(--ink-2); }
	@media (min-width: 1000px) {
		dialog[open] { justify-content: center; }
		.sheet { height: min(92dvh, 70rem); border-radius: 1.6rem; }
	}
	@media (prefers-reduced-motion: reduce) {
		.shade, .sheet { transition: none; }
	}
	:global(html[data-reduced-motion="true"]) .sheet, :global(html[data-reduced-motion="true"]) .shade { transition: none; }
	@media (hover: hover) { .close:hover, .actions button:hover, .actions a:hover { background: var(--tint); } }
</style>
