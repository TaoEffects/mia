<script lang="ts">
	// A photo, full screen: it grows out of its thumbnail and shrinks back into it (Tao, 11/11), a pull down
	// closes it, share and download sit in a pill at the bottom. Only transform and opacity move, on plain dark
	// layers (no frosted glass): light enough for an old MacBook.
	import Icon from './Icon.svelte';
	import { appleTouch, imageFile, shareImage, type PreviewImage } from './image-preview';
	import type { Texts } from './i18n';

	let { image, t, onClose }: { image: PreviewImage | null; t: Texts; onClose: () => void } = $props();
	let dialog = $state<HTMLDialogElement>();
	let picture = $state<HTMLImageElement>();
	let displayed = $state<PreviewImage | null>(null);
	let shown = $state(false);
	let file = $state<File | null>(null);
	let preparing = $state(false);
	let sharing = $state(false);
	let message = $state('');
	let broken = $state(false);
	let pull = $state(0);
	let start = $state<number | null>(null);
	let onPhoto = false;
	const apple = appleTouch();

	const GROW = 'transform .42s cubic-bezier(.32,.72,0,1)';
	const reducedMotion = () =>
		matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.reducedMotion === 'true';

	// The thumbnail's place, as a transform of the full-size picture (FLIP).
	function fromThumbnail(img: HTMLImageElement, from: NonNullable<PreviewImage['from']>) {
		const r = img.getBoundingClientRect();
		if (!r.width || !r.height) return '';
		const scale = Math.max(from.w / r.width, from.h / r.height);
		const dx = from.x + from.w / 2 - (r.left + r.width / 2);
		const dy = from.y + from.h / 2 - (r.top + r.height / 2);
		return `translate3d(${dx}px, ${dy}px, 0) scale(${scale})`;
	}

	function grow() {
		const img = picture;
		if (!img || !displayed?.from || reducedMotion()) { shown = true; return; }
		img.style.transition = 'none';
		img.style.transform = fromThumbnail(img, displayed.from);
		img.getBoundingClientRect(); // commit the starting place
		requestAnimationFrame(() => {
			img.style.transition = GROW;
			img.style.transform = '';
			shown = true;
		});
	}

	$effect(() => {
		if (image && dialog) {
			displayed = image;
			pull = 0;
			if (!dialog.open) dialog.showModal();
			const frame = requestAnimationFrame(() => dialog?.querySelector<HTMLButtonElement>('.close')?.focus({ preventScroll: true }));
			return () => cancelAnimationFrame(frame);
		}
		// leaving: back into the thumbnail when we know where it is
		shown = false;
		const img = picture;
		if (img && displayed?.from && !reducedMotion()) {
			img.style.transition = GROW;
			img.style.transform = fromThumbnail(img, displayed.from);
		}
		const timer = setTimeout(() => { dialog?.close(); displayed = null; if (img) { img.style.transition = 'none'; img.style.transform = ''; } }, reducedMotion() ? 0 : 380);
		return () => clearTimeout(timer);
	});

	$effect(() => {
		file = null;
		message = '';
		broken = false;
		sharing = false;
		if (!image) return;
		const controller = new AbortController();
		preparing = true;
		imageFile(image, controller.signal)
			.then((value) => { if (!controller.signal.aborted) file = value; })
			.catch(() => { /* Download and viewing still work if preparing a share fails. */ })
			.finally(() => { if (!controller.signal.aborted) preparing = false; });
		return () => controller.abort();
	});

	async function share() {
		if (!file) { message = t.shareUnavailable; return; }
		sharing = true;
		message = '';
		try {
			if (await shareImage(file) === 'unavailable') message = t.shareUnavailable;
		} catch { message = t.shareFailed; }
		finally { sharing = false; }
	}

	// pull down to close
	function down(e: PointerEvent) {
		if (e.pointerType === 'mouse' && e.button !== 0) return;
		start = e.clientY;
		onPhoto = !!(e.target as HTMLElement).closest('img, p'); // read before the capture retargets the events
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function move(e: PointerEvent) {
		if (start !== null) pull = Math.max(0, e.clientY - start);
	}
	function up(e?: PointerEvent) {
		if (start === null) return;
		start = null;
		if (pull > 110) onClose();
		// a tap in the empty space around the photo closes it too (Tao, 15/11); a tap on the photo does not
		else if (e?.type === 'pointerup' && pull < 8 && !onPhoto) onClose();
		else pull = 0;
	}
	// the bars' empty space (not their buttons) closes as well
	function outside(e: MouseEvent) {
		if (e.target === e.currentTarget) onClose();
	}
</script>

<dialog
	bind:this={dialog}
	class:shown
	class:pulling={start !== null}
	style:--pull={pull}
	aria-label={t.openImage}
	onkeydown={(event) => { if (event.key === 'Escape') event.stopPropagation(); }}
	oncancel={(event) => { event.preventDefault(); onClose(); }}
>
	{#if displayed}
		<div class="shade" aria-hidden="true"></div>
		<header onclick={outside} role="presentation">
			<span class="name">{displayed.name}</span>
			<button class="close" onclick={onClose} aria-label={t.close}><Icon name="x" /></button>
		</header>
		<div
			class="picture"
			onpointerdown={down}
			onpointermove={move}
			onpointerup={up}
			onpointercancel={up}
			role="presentation"
		>
			{#if broken}<p role="alert">{t.imageUnavailable}</p>{:else}<img bind:this={picture} src={displayed.src} alt={displayed.name} onload={grow} onerror={() => { broken = true; shown = true; }} draggable="false" />{/if}
		</div>
		<footer onclick={outside} role="presentation">
			<div class="actions">
				{#if apple}
					<!-- the iPhone's share sheet has « Enregistrer l'image »; a download link opened a bare page (15/11) -->
					<button onclick={share} disabled={!image || preparing || sharing}><Icon name="share" size={1.15} />{t.saveOrSend}</button>
				{:else}
					<button onclick={share} disabled={!image || preparing || sharing}><Icon name="share" size={1.15} />{t.share}</button>
					<a href={displayed.src} download={displayed.name}><Icon name="download" size={1.15} />{t.download}</a>
				{/if}
			</div>
			{#if message}<p class="message" role="status">{message}</p>{/if}
		</footer>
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
		color: #f6f1e8;
		overflow: hidden;
	}
	dialog[open] { display: flex; flex-direction: column; }
	dialog::backdrop { background: transparent; }
	/* the dark behind the photo: fades in, and lightens while the photo is pulled down */
	.shade {
		position: absolute;
		inset: 0;
		z-index: -1;
		background: rgb(16 14 12);
		opacity: 0;
		transition: opacity .38s var(--ease);
	}
	.shown .shade { opacity: calc(0.97 - min(var(--pull), 300) / 420); }
	.pulling .shade { transition: none; }
	header, footer { opacity: 0; transform: translate3d(0, 0, 0); transition: opacity .3s var(--ease); }
	.shown header, .shown footer { opacity: calc(1 - min(var(--pull), 120) / 120); transition-delay: .12s; }
	.pulling header, .pulling footer { transition: none; }
	header {
		flex: none;
		display: flex;
		align-items: center;
		gap: 1rem;
		padding: max(.6rem, env(safe-area-inset-top)) max(.8rem, env(safe-area-inset-right)) .6rem max(1rem, env(safe-area-inset-left));
	}
	.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .85rem; opacity: .65; }
	.close { display: grid; place-items: center; width: 2.75rem; height: 2.75rem; border-radius: 50%; background: rgb(255 255 255 / .1); }
	.picture {
		flex: 1;
		min-height: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		padding: .25rem max(.75rem, env(safe-area-inset-right)) .25rem max(.75rem, env(safe-area-inset-left));
		touch-action: none;
		transform: translate3d(0, calc(var(--pull) * 1px), 0) scale(calc(1 - min(var(--pull), 300) / 1500));
		transition: transform .45s cubic-bezier(.32,.72,0,1);
	}
	.pulling .picture { transition: none; }
	img {
		display: block;
		max-width: 100%;
		max-height: 100%;
		width: auto;
		height: auto;
		object-fit: contain;
		border-radius: .9rem;
		user-select: auto;
		-webkit-user-select: auto;
		-webkit-touch-callout: default;
		will-change: transform;
	}
	footer { flex: none; padding: .8rem max(1rem, env(safe-area-inset-right)) max(1rem, env(safe-area-inset-bottom)) max(1rem, env(safe-area-inset-left)); }
	.actions {
		display: flex;
		width: fit-content;
		margin: 0 auto;
		gap: .25rem;
		padding: .3rem;
		border-radius: 1.8rem;
		background: rgb(255 255 255 / .09);
		box-shadow: 0 0 0 .5px rgb(255 255 255 / .1) inset;
	}
	.actions button, .actions a {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: .5rem;
		min-height: 2.75rem;
		padding: .6rem 1.1rem;
		border-radius: 1.5rem;
		color: inherit;
		text-decoration: none;
		font-size: .92rem;
		background: none;
	}
	.actions button:active:not(:disabled), .actions a:active { background: rgb(255 255 255 / .14); }
	.message { text-align: center; font-size: .8rem; line-height: 1.4; max-width: 35rem; margin: .75rem auto 0; color: #d7cec0; }
	@media (max-width: 999px) {
		header { padding-top: calc(env(safe-area-inset-top) + 1.5rem); }
	}
	@media (prefers-reduced-motion: reduce) {
		.shade, header, footer, .picture { transition: none; }
	}
	:global(html[data-reduced-motion="true"]) .shade { transition: none; }
	@media (hover: hover) { .close:hover, .actions button:hover, .actions a:hover { background: rgb(255 255 255 / .16); } }
</style>
