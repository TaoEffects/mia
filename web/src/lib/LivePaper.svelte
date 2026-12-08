<script lang="ts">
	// The living paper behind the PC page (05/12): two or three wide, soft patches of the person's colour and of the
	// paper's apricot, drifting very slowly, under the usual grain. Cheap on purpose: radial gradients that only move
	// (transform), no blur filter. Absent on phones; still with « animations réduites ».
	let { still = false }: { still?: boolean } = $props();
</script>

<div class="paper" class:still aria-hidden="true">
	<div class="blob b1"></div>
	<div class="blob b2"></div>
	<div class="blob b3"></div>
</div>

<style>
	.paper { display: none; }
	@media (min-width: 1000px) {
		.paper {
			display: block;
			position: fixed;
			inset: 0;
			z-index: 0;
			overflow: hidden;
			pointer-events: none;
			background: url('/grain.png'), var(--paper);
		}
		.blob { position: absolute; border-radius: 50%; will-change: transform; }
		.b1 {
			width: 64vmax; height: 52vmax; left: -14vmax; top: -20vmax;
			background: radial-gradient(closest-side, color-mix(in oklab, color-mix(in oklab, var(--accent) 78%, var(--warm)) calc(var(--blob-a) * 100%), transparent), transparent);
			animation: drift1 46s ease-in-out infinite alternate;
		}
		.b2 {
			width: 56vmax; height: 46vmax; right: -18vmax; bottom: -22vmax;
			background: radial-gradient(closest-side, color-mix(in oklab, var(--warm) calc(var(--blob-b) * 100%), transparent), transparent);
			animation: drift2 54s ease-in-out infinite alternate;
		}
		.b3 {
			width: 38vmax; height: 30vmax; left: 40%; top: 34%;
			background: radial-gradient(closest-side, color-mix(in oklab, color-mix(in oklab, var(--accent) 50%, var(--warm)) calc(var(--blob-b) * 60%), transparent), transparent);
			animation: drift3 62s ease-in-out infinite alternate;
		}
		.still .blob { animation: none; }
	}
	@keyframes drift1 { to { transform: translate3d(12vmax, 8vmax, 0) rotate(20deg) scale(1.08); } }
	@keyframes drift2 { to { transform: translate3d(-10vmax, -7vmax, 0) rotate(-16deg) scale(.94); } }
	@keyframes drift3 { to { transform: translate3d(-14vmax, 5vmax, 0) rotate(30deg) scale(1.14); } }
</style>
