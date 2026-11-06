<script lang="ts">
	import { onDestroy } from 'svelte';
	import { copyText } from './clipboard';
	import Icon from './Icon.svelte';
	import type { Texts } from './i18n';

	let { text, t, subtle = false }: { text: string; t: Texts; subtle?: boolean } = $props();
	let copied = $state(false);
	let failed = $state(false);
	let timer: ReturnType<typeof setTimeout>;
	let busy = $state(false);
	onDestroy(() => clearTimeout(timer));
	async function copy() {
		if (busy) return;
		busy = true;
		failed = false;
		try {
			await copyText(text);
			copied = true;
			clearTimeout(timer);
			timer = setTimeout(() => (copied = false), 1500);
		} catch {
			failed = true;
		} finally {
			busy = false;
		}
	}
</script>

<div class="copy" class:subtle>
	<button class="round" class:copied onclick={copy} aria-label={copied ? t.copied : t.copy} title={t.copy}>
		{#key copied}<span class:pop={copied}><Icon name={copied ? 'check' : 'copy'} size={1} /></span>{/key}
	</button>
	<span class="feedback" role="status">{failed ? t.copyFailed : copied ? t.copied : ''}</span>
</div>

<style>
	.copy { display: flex; align-items: center; gap: .25rem; color: var(--ink-2); margin-top: .3rem; }
	.subtle { color: var(--ink-3); margin-top: -.25rem; }
	button.round { width: 2rem; height: 2rem; }
	button span { display: grid; place-items: center; }
	.copied { color: var(--accent-ink); }
	.pop { animation: pop .35s var(--spring); }
	.feedback { font-size: .75rem; overflow-wrap: anywhere; }
</style>
