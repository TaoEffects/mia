<script lang="ts">
	let { name, src = '', size = '3.1rem' }: { name: string; src?: string; size?: string } = $props();
</script>
<span class="person-avatar serif" style:width={size} style:height={size} aria-hidden="true">
	{#if src}<img src={src} alt="" />{:else}{Array.from(name)[0]}{/if}
</span>
<style>
	.person-avatar { display: inline-grid; place-items: center; flex: none; width: 3.1rem; height: 3.1rem; border-radius: 50%; overflow: hidden; background: var(--fill); color: var(--on-fill); font-size: 1.5rem; }
	img { width: 100%; height: 100%; object-fit: cover; }
</style>
