<script lang="ts">
	import type { MenuModel } from './api';
	let { model, size = '1.2em' }: { model?: Pick<MenuModel, 'name' | 'icon'>; size?: string } = $props();
	const icon = $derived(model?.icon?.match(/^\/models\/[a-z0-9-]+\.svg$/) ? model.icon : '');
</script>

<!-- Shared by the top bar and model cards; SVG viewBoxes frame the complete drawings. -->
<span class="model-icon serif" style:--model-icon-size={size} aria-hidden="true">
	{#if icon}<img src={icon} alt="" />{:else}{(model?.name.replace(/^le /i, '') || 'mia').slice(0, 1).toLowerCase()}{/if}
</span>

<style>
	.model-icon {
		display: inline-grid;
		place-items: center;
		flex: none;
		width: var(--model-icon-size);
		height: var(--model-icon-size);
		overflow: hidden;
		border-radius: 50%;
		background: color-mix(in oklab, var(--ink) 4%, transparent);
		color: var(--ink);
		line-height: 1;
	}
	img {
		display: block;
		width: 65%;
		height: 65%;
		object-fit: contain;
		object-position: center;
		mix-blend-mode: multiply;
		opacity: .85;
	}
	:global(html[data-theme="dark"]) img { filter: invert(1); mix-blend-mode: screen; }
	@media (prefers-color-scheme: dark) { :global(html:not([data-theme="light"])) img { filter: invert(1); mix-blend-mode: screen; } }
</style>
