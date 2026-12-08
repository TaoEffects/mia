<script lang="ts">
	// ⌘/ : the list of the PC shortcuts, in a small glass window (05/12). Escape or a click outside closes it.
	import { fade, scale } from 'svelte/transition';
	import { cubicOut, backOut } from 'svelte/easing';
	import type { Texts } from './i18n';
	import { KEY_ORDER, keyParts } from './keys';

	let { open, t, onClose }: { open: boolean; t: Texts; onClose: () => void } = $props();
</script>

{#if open}
	<div class="veil" transition:fade={{ duration: 180, easing: cubicOut }}>
		<button class="backdrop" tabindex="-1" aria-label={t.close} onclick={onClose}></button>
		<div class="win liquid" role="dialog" aria-modal="true" aria-label={t.look.keys} in:scale={{ start: 0.9, duration: 420, easing: backOut }} out:scale={{ start: 0.96, duration: 160 }}>
			<h2 class="serif">{t.look.keys}</h2>
			<dl>
				{#each KEY_ORDER as key (key)}
					<dt>{t.look.keyList[key]}</dt>
					<dd>{#each keyParts(key) as part}<kbd>{part}</kbd>{/each}</dd>
				{/each}
			</dl>
		</div>
	</div>
{/if}

<style>
	.veil {
		position: fixed;
		inset: 0;
		z-index: 30;
		display: grid;
		place-items: center;
		background: rgb(18 12 4 / 0.22);
		-webkit-backdrop-filter: blur(6px);
		backdrop-filter: blur(6px);
	}
	.backdrop { position: absolute; inset: 0; width: 100%; border-radius: 0; cursor: default; }
	.backdrop:active { transform: none !important; }
	.win {
		position: relative;
		width: min(27rem, calc(100% - 2rem));
		padding: 1.4rem 1.5rem 1.1rem;
		border-radius: 2rem;
		background: var(--liquid-strong);
	}
	h2 { margin: 0 0 0.7rem; font-weight: 400; font-size: 1.45rem; }
	dl { margin: 0; display: grid; grid-template-columns: 1fr auto; font-size: 0.86rem; }
	dt, dd { margin: 0; padding: 0.55rem 0; border-bottom: 1px solid var(--line); }
	dt:last-of-type, dd:last-of-type { border-bottom: 0; }
	dt { color: var(--ink-2); }
	dd { display: flex; gap: 0.25rem; justify-content: flex-end; }
	kbd {
		display: inline-grid;
		place-items: center;
		min-width: 1.6rem;
		height: 1.6rem;
		padding: 0 0.4rem;
		border-radius: 0.55rem;
		font: 500 0.78rem/1 var(--sans);
		color: var(--ink-2);
		background: var(--lens);
		box-shadow: var(--lens-shadow);
	}
</style>
