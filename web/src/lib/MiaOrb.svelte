<script lang="ts">
	// Mia's drop of ink (PC redesign, 05/12): a living bead in the person's colour, with the cat of the chosen model
	// drawn inside (the model's own icon, famille.toml). It changes shape slowly, and faster while Mia thinks or writes.
	// Only transforms, border-radius and a conic light turn: nothing is blurred again at each frame.
	import type { MenuModel } from './api';

	let { model, size = '1.6rem', thinking = false }: { model?: Pick<MenuModel, 'name' | 'icon'>; size?: string; thinking?: boolean } = $props();
	const icon = $derived(model?.icon?.match(/^\/models\/[a-z0-9-]+\.svg$/) ? model.icon : '');
	const letter = $derived((model?.name.replace(/^le /i, '') || 'mia').slice(0, 1).toLowerCase());
</script>

<span class="orb" class:thinking style:--s={size} aria-hidden="true">
	{#if icon}<span class="cat" style:--icon={`url("${icon}")`}></span>{:else}<span class="letter serif">{letter}</span>{/if}
</span>

<style>
	.orb {
		position: relative;
		display: inline-grid;
		place-items: center;
		flex: none;
		width: var(--s);
		height: var(--s);
		overflow: hidden;
		isolation: isolate;
		border-radius: 47% 53% 51% 49% / 50% 46% 54% 50%;
		background:
			radial-gradient(circle at 68% 80%, color-mix(in oklab, var(--warm) 80%, transparent), transparent 55%),
			radial-gradient(circle at 38% 40%, color-mix(in oklab, var(--accent) 82%, white), var(--accent) 45%, color-mix(in oklab, var(--accent) 55%, #120818) 100%);
		box-shadow:
			inset 0 calc(var(--s) * -.08) calc(var(--s) * .22) rgb(0 0 0 / .3),
			inset 0 calc(var(--s) * .06) calc(var(--s) * .16) rgb(255 255 255 / .35),
			0 calc(var(--s) * .16) calc(var(--s) * .32) calc(var(--s) * -.16) color-mix(in oklab, var(--accent) 80%, transparent);
		animation: morph 9s ease-in-out infinite;
	}
	/* a slow swirl of light inside the bead */
	.orb::before {
		content: '';
		position: absolute;
		inset: -30%;
		z-index: -1;
		background: conic-gradient(from var(--mia-a), transparent 0 12%, rgb(255 214 170 / .6) 22%, transparent 34% 52%, color-mix(in oklab, var(--accent) 40%, white) 66%, transparent 78%);
		filter: blur(calc(var(--s) * .09));
		mix-blend-mode: soft-light;
		animation: mia-swirl 11s linear infinite;
	}
	/* the highlight, like on a drop of water */
	.orb::after {
		content: '';
		position: absolute;
		z-index: 2;
		left: 16%;
		top: 10%;
		width: 36%;
		height: 24%;
		border-radius: 50%;
		background: radial-gradient(closest-side, rgb(255 255 255 / .7), transparent);
		transform: rotate(-24deg);
	}
	.cat {
		z-index: 1;
		width: 62%;
		height: 62%;
		background: rgb(255 255 255 / .9);
		-webkit-mask: var(--icon) center / contain no-repeat;
		mask: var(--icon) center / contain no-repeat;
		filter: drop-shadow(0 1px 1px rgb(0 0 0 / .2));
	}
	.letter {
		z-index: 1;
		color: rgb(255 255 255 / .92);
		font-size: calc(var(--s) * .55);
		line-height: 1;
	}
	.thinking { animation-duration: 2.2s; }
	.thinking::before { animation-duration: 1.6s; }
	.thinking .cat { animation: nod 1.1s ease-in-out infinite alternate; }
	@keyframes nod { to { transform: translateY(-6%) rotate(-4deg); } }
	@keyframes morph {
		0%, 100% { border-radius: 47% 53% 51% 49% / 50% 46% 54% 50%; }
		33% { border-radius: 55% 45% 43% 57% / 45% 57% 43% 55%; }
		66% { border-radius: 42% 58% 56% 44% / 56% 44% 56% 44%; }
	}
</style>
