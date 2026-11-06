<script lang="ts">
	import { onMount } from 'svelte';
	import { registerPwa } from './pwa';

	let { locale }: { locale: string } = $props();
	const japanese = $derived(locale.toLowerCase().startsWith('ja'));
	let waiting = $state<ServiceWorker | null>(null);
	let activating = $state(false);

	onMount(() => {
		let disposed = false;
		let registration: ServiceWorkerRegistration | undefined;
		let installing: ServiceWorker | null = null;
		const container = 'serviceWorker' in navigator ? navigator.serviceWorker : undefined;
		const check = () => {
			if (registration?.waiting && container?.controller) waiting = registration.waiting;
		};
		const installed = () => check();
		const updateFound = () => {
			installing?.removeEventListener('statechange', installed);
			installing = registration?.installing ?? null;
			installing?.addEventListener('statechange', installed);
		};
		const changed = () => {
			// Other tabs and the first installation never trigger an unsolicited reload here.
			if (activating) window.location.reload();
		};
		const update = () => {
			if (document.visibilityState === 'visible') void registration?.update().catch(() => {});
		};
		void registerPwa(window.isSecureContext, container).then((result) => {
			if (disposed || !result) return;
			registration = result;
			check();
			updateFound();
			registration.addEventListener('updatefound', updateFound);
			container?.addEventListener('controllerchange', changed);
			document.addEventListener('visibilitychange', update);
		});
		return () => {
			disposed = true;
			registration?.removeEventListener('updatefound', updateFound);
			installing?.removeEventListener('statechange', installed);
			container?.removeEventListener('controllerchange', changed);
			document.removeEventListener('visibilitychange', update);
		};
	});

	function reload() {
		if (!waiting) return;
		activating = true;
		if (waiting.state === 'activated') window.location.reload();
		else waiting.postMessage({ type: 'ACTIVATE_UPDATE' });
	}
</script>

{#if waiting}
	<div class="update glass" role="status">
		<span>{japanese ? '新しいバージョンがあります' : 'nouvelle version'}</span>
		<button onclick={reload} disabled={activating}>{japanese ? '再読み込み' : 'recharger'}</button>
	</div>
{/if}

<style>
	.update {
		position: fixed;
		z-index: 20;
		top: calc(env(safe-area-inset-top) + 4.4rem);
		left: max(0.5rem, env(safe-area-inset-left));
		right: max(0.5rem, env(safe-area-inset-right));
		margin: 0 auto;
		width: fit-content;
		max-width: calc(100% - env(safe-area-inset-left) - env(safe-area-inset-right) - 1rem);
		display: flex;
		align-items: center;
		gap: 0.4rem;
		padding: .5rem .5rem .5rem 1rem;
		background: var(--glass-strong);
		color: var(--ink);
		border: 1px solid var(--line);
		border-radius: 999px;
		box-shadow: 0 2px 10px rgb(0 0 0 / 0.15);
		font-size: 0.85rem;
		animation: update-pop .5s var(--spring);
	}
	button {
		padding: .5rem .8rem;
		border-radius: 999px;
		background: var(--fill);
		color: var(--on-fill);
	}
	@keyframes update-pop {
		from {
			transform: translateY(-.6rem) scale(.9);
		}
		to {
			transform: translateY(0) scale(1);
		}
	}
</style>
