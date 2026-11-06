<script lang="ts">
	import Sheet from './Sheet.svelte';
	import Icon from './Icon.svelte';
	import { api, type Drawing } from './api';
	import type { Texts } from './i18n';

	let { open, t, onClose }: { open: boolean; t: Texts; onClose: () => void } = $props();
	let drawings = $state<Drawing[] | null>(null);
	let failed = $state(false);

	$effect(() => {
		if (!open) return;
		let current = true;
		drawings = null;
		failed = false;
		api.drawings().then((d) => { if (current) drawings = d; }).catch(() => { if (current) failed = true; });
		return () => { current = false; };
	});
</script>

<Sheet {open} full label={t.galleryTitle} {onClose}>
	<header>
		<h2 class="serif">{t.galleryTitle}</h2>
		<button class="round" onclick={onClose} aria-label={t.close}><Icon name="x" /></button>
	</header>
	<div class="content">
		{#if failed}
			<p class="muted" role="alert">{t.offline}</p>
		{:else if drawings && !drawings.length}
			<div class="empty">
				<span class="empty-icon"><Icon name="images" size={2.5} /></span>
				<h3 class="serif">{t.galleryEmpty}</h3>
				<p>{t.galleryHint}</p>
			</div>
		{:else if drawings}
			<div class="grid">
				{#each drawings as d, i (d.id)}
					<figure style:animation-delay={`${Math.min(i, 8) * 45}ms`}>
						<a href="/api/files/{d.id}" aria-label={`${t.openImage} : ${d.name}`} target="_blank" rel="noopener noreferrer"><img src="/api/files/{d.id}" alt="" loading="lazy" /></a>
						<a class="dl glass" href="/api/files/{d.id}" download={d.name} aria-label={t.download} title={t.download}><Icon name="download" size={1.1} /></a>
					</figure>
				{/each}
			</div>
		{/if}
	</div>
</Sheet>

<style>
	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 .8rem .6rem 1.3rem;
		flex: none;
	}
	h2 {
		margin: 0;
		font-weight: 500;
		font-size: 1.9rem;
	}
	.content {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: .5rem 1.1rem max(1.5rem, env(safe-area-inset-bottom));
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: .7rem;
	}
	figure {
		position: relative;
		margin: 0;
		aspect-ratio: 1;
		border-radius: 1.1rem;
		overflow: hidden;
		background: var(--card);
		animation: rise .55s var(--ease-out) both;
	}
	figure img {
		display: block;
		width: 100%;
		height: 100%;
		aspect-ratio: 1;
		object-fit: cover;
		transition: transform .45s var(--ease);
	}
	@media (hover: hover) {
		figure:hover img {
			transform: scale(1.03);
		}
		.dl:hover {
			background: var(--glass-strong);
		}
	}
	.dl {
		position: absolute;
		right: .5rem;
		bottom: .5rem;
		display: grid;
		place-items: center;
		width: 2.4rem;
		height: 2.4rem;
		border-radius: 50%;
		color: var(--ink);
	}
	.empty {
		min-height: 65%;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		text-align: center;
		padding: 2rem 1rem;
	}
	.empty-icon {
		display: grid;
		place-items: center;
		width: 6rem;
		height: 6rem;
		border-radius: 50%;
		background: var(--tint);
		color: var(--accent-ink);
	}
	h3 {
		font-size: 1.6rem;
		font-weight: 500;
		margin: 1.4rem 0 .4rem;
	}
	.empty p {
		color: var(--ink-2);
		font-size: .9rem;
		line-height: 1.5;
		margin: 0;
	}
	@media (min-width: 600px) {
		.grid {
			grid-template-columns: repeat(3, minmax(0, 1fr));
		}
	}
</style>
