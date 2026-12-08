<script lang="ts">
	// The « + » sheet: three big buttons (camera, photos, file), then the switches whose mode is « avec un bouton »
	// in Réglages (Internet, Réflexion, drawing). One sheet only: iOS's own picker opens from these buttons.
	import Icon from './Icon.svelte';
	import Sheet from './Sheet.svelte';
	import type { Texts } from './i18n';

	let {
		open,
		anchor,
		t,
		canPhotos,
		canFiles,
		showInternet,
		showReflexion,
		showDraw,
		showDeep = false,
		deep = $bindable(false),
		internet = $bindable(),
		reflexion = $bindable(),
		draw = $bindable(),
		onCamera,
		onPhotos,
		onFile,
		onPaste,
		onClose,
	}: {
		open: boolean;
		anchor?: HTMLElement;
		t: Texts;
		canPhotos: boolean;
		canFiles: boolean;
		showInternet: boolean;
		showReflexion: boolean;
		showDraw: boolean;
		showDeep?: boolean;
		deep?: boolean;
		internet: boolean;
		reflexion: boolean;
		draw: boolean;
		onCamera: () => void;
		onPhotos: () => void;
		onFile: () => void;
		onPaste?: () => void;
		onClose: () => void;
	} = $props();
</script>

<Sheet {open} {anchor} label={t.attach} {onClose}>
	{#if canPhotos || canFiles}
		<div class="tiles">
			{#if canPhotos}
				<button class="tile" style="--i:0" onclick={onCamera}><Icon name="camera" size={1.9} /><span>{t.plusCamera}</span></button>
				<button class="tile" style="--i:1" onclick={onPhotos}><Icon name="photos" size={1.9} /><span>{t.plusPhotos}</span></button>
			{/if}
			{#if canFiles}
				<button class="tile" style="--i:2" onclick={onFile}><Icon name="file" size={1.9} /><span>{t.plusFile}</span></button>
			{/if}
			{#if onPaste}
				<button class="tile" style="--i:3" onclick={onPaste}><Icon name="copy" size={1.9} /><span>Coller</span></button>
			{/if}
		</div>
	{/if}
	{#if showInternet || showReflexion || showDraw || showDeep}
		<div class="rows">
			{#if showInternet}
				<button class="row" class:on={internet} aria-pressed={internet} onclick={() => (internet = !internet)}>
					<Icon name="web" /><span>{t.internetChip}</span><span class="switch"></span>
				</button>
			{/if}
			{#if showReflexion}
				<button class="row" class:on={reflexion} aria-pressed={reflexion} onclick={() => (reflexion = !reflexion)}>
					<Icon name="spark" /><span>{t.reflexionChip}</span><span class="switch"></span>
				</button>
			{/if}
			{#if showDeep}
				<button class="row" class:on={deep} aria-pressed={deep} onclick={() => (deep = !deep)}>
					<Icon name="search" /><span>{t.look.deepLong}</span><span class="switch"></span>
				</button>
			{/if}
			{#if showDraw}
				<button class="row" class:on={draw} aria-pressed={draw} onclick={() => ((draw = !draw), onClose())}>
					<Icon name="brush" /><span>{t.plusDraw}</span><span class="switch"></span>
				</button>
			{/if}
		</div>
	{/if}
</Sheet>

<style>
	.tiles {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(min(100%, 5rem), 1fr));
		gap: 0.6rem;
		margin-top: 0.3rem;
	}
	.tile {
		display: grid;
		place-items: center;
		gap: 0.55rem;
		padding: 1.15rem 0.5rem 1rem;
		border-radius: calc(var(--corner) - 1rem);
		background: var(--card);
		border: 0.5px solid var(--line);
		color: var(--ink);
		font-size: 0.92rem;
		animation: rise 0.55s var(--ease-out) both;
		animation-delay: calc(var(--i) * 50ms + 80ms);
	}
	.tile :global(svg) {
		color: var(--accent-ink);
	}
	.rows {
		margin-top: 0.8rem;
		display: grid;
		gap: 0.15rem;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 0.85rem;
		padding: 0.85rem 0.6rem;
		border-radius: 1rem;
		text-align: left;
		color: var(--ink);
	}
	.row :global(svg) {
		color: var(--ink-2);
		transition: color 0.4s var(--ease);
	}
	.row.on :global(svg) {
		color: var(--accent-ink);
	}
	.row span:nth-of-type(1) {
		flex: 1;
	}
	.switch {
		flex: none;
		position: relative;
		width: 2.9rem;
		height: 1.75rem;
		border-radius: 1rem;
		background: color-mix(in oklab, var(--ink) 16%, transparent);
		transition: background-color 0.45s var(--ease);
	}
	.switch::after {
		content: '';
		position: absolute;
		top: 0.2rem;
		left: 0.2rem;
		width: 1.35rem;
		height: 1.35rem;
		border-radius: 50%;
		background: #fff;
		box-shadow: 0 2px 6px rgb(0 0 0 / 0.18);
		transition: transform 0.45s var(--spring);
	}
	.row.on .switch {
		background: var(--fill);
	}
	.row.on .switch::after {
		transform: translateX(1.15rem);
	}
</style>
