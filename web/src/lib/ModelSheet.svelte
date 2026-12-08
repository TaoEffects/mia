<script lang="ts">
	import BarName from './BarName.svelte';
	// The model, at the top of the screen: its name in serif; a tap opens big cards on mobile, a compact dropdown
	// on desktop (what each one is for, how fast). Status polling never initiates a load.
	import { api, type ModelState, type Settings } from './api';
	import type { Texts } from './i18n';
	import Icon from './Icon.svelte';
	import ModelIcon from './ModelIcon.svelte';
	import MiaOrb from './MiaOrb.svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import Sheet from './Sheet.svelte';

	let {
		settings,
		t,
		ja,
		disabled,
		answers,
		onChange,
		onIntent,
		thinking = false,
	}: { settings: Settings; t: Texts; ja: boolean; disabled: boolean; answers: number; onChange: (s: Settings) => void; onIntent: (id: string) => void; thinking?: boolean } = $props();
	const desktop = new MediaQuery('(min-width: 1000px)'); // PC: Mia's bead with the model's cat, alive while she writes

	let open = $state(false);
	let anchor = $state<HTMLButtonElement>();
	let states = $state<Record<string, ModelState>>({});
	let timer: ReturnType<typeof setTimeout> | undefined;
	let stopped = false;
	let refreshing = false;
	const current = $derived(settings.menu.find((m) => m.id === settings.model) ?? settings.menu[0]);

	async function refresh() {
		if (refreshing || stopped) return;
		refreshing = true;
		clearTimeout(timer);
		try {
			const models = await api.models();
			if (!stopped) states = Object.fromEntries(models.map((m) => [m.id, m.state]));
		} catch {
			// A transient network failure must not stop future status updates.
		} finally {
			refreshing = false;
			if (!stopped) timer = setTimeout(refresh, 1500);
		}
	}

	async function pick(id: string) {
		open = false;
		try {
			// Always join the settings queue: B → A must persist A even if B's save is still in flight.
			onChange(await api.saveSettings({ model: id }));
		} catch {
			return;
		}
		onIntent(id);
		await refresh();
	}

	$effect(() => {
		void answers;
		refresh();
	});
	$effect(() => () => { stopped = true; clearTimeout(timer); });
</script>

<button class="current bar-button" bind:this={anchor} onclick={() => ((open = true), refresh())} {disabled} aria-haspopup="dialog" aria-expanded={open} title={t.chooseModel}>
	{#if desktop.current}<MiaOrb model={current} size="1.75rem" {thinking} />{:else}<span class="model-box"><ModelIcon model={current} size="var(--bar-model-icon, 1.2em)" /></span>{/if}
	<BarName name={current?.name ?? ''} />
	<span class="model-box"><Icon name="chevron" size={1} /></span>
</button>

<Sheet {open} {anchor} below label={t.modelSheetTitle} onClose={() => (open = false)}>
		<h2 class="serif">{t.modelSheetTitle}</h2>
		<ul class="cards">
			{#each settings.menu as m, i (m.id)}
				<li style="--i:{i}">
					<button class="card" class:on={m.id === current?.id} onclick={() => pick(m.id)} aria-pressed={m.id === current?.id}>
						<ModelIcon model={m} size="2.6rem" />
						<div class="description"><span class="top">
							<span class="title serif">{m.name}</span>
							<span class="state"><span class="dot {states[m.id] ?? 'asleep'}"></span>{t.modelStates[states[m.id] ?? 'asleep']}</span>
						</span>
						{#if (ja ? m.about_ja : m.about) || m.about}<span class="about">{ja ? m.about_ja || m.about : m.about}</span>{/if}
						{#if m.speed || (m.kind === 'text' && m.context)}<span class="speed">{#if m.speed}≈ {m.speed} tokens/s{/if}{#if m.kind === 'text' && m.context}{#if m.speed} · {/if}{t.contextSize(m.context)}{/if}</span>{/if}</div>
					</button>
				</li>
			{/each}
		</ul>
	</Sheet>

<style>
	.model-box { display:flex; align-items:center; justify-content:center; height:1.2em; flex:none; }

	.dot {
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 50%;
		background: var(--ink-3);
		flex: none;
		transition: background-color 0.5s var(--ease);
	}
	.dot.ready {
		background: #3fa36b;
		box-shadow: 0 0 0 3px rgb(63 163 107 / 0.18);
	}
	.dot.loading,
	.dot.waiting {
		background: #d69a2d;
		animation: pulse 1.4s var(--ease) infinite;
	}
	@keyframes pulse {
		50% {
			opacity: 0.35;
		}
	}
	h2 {
		font-weight: 500;
		font-size: 1.5rem;
		margin: 0.2rem 0.3rem 0.9rem;
	}
	.cards {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.6rem;
	}
	li {
		animation: rise 0.6s var(--ease-out) both;
		animation-delay: calc(var(--i) * 45ms);
	}
	.description { flex: 1; min-width: 0; display: grid; gap: .3rem; }
	.card {
		width: 100%;
		text-align: left;
		display: flex;
		align-items: flex-start;
		gap: 0.8rem;
		padding: 1rem 1.1rem;
		border-radius: 1.3rem;
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.card.on {
		background: var(--tint);
		border-color: color-mix(in oklab, var(--accent) 45%, transparent);
	}
	.top {
		min-height: 2.6rem;
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 0.6rem;
	}
	.title {
		font-size: 1.3rem;
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.state {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 0.78rem;
		color: var(--ink-2);
		white-space: nowrap;
	}
	.about {
		font-size: 0.9rem;
		color: var(--ink-2);
		line-height: 1.35;
	}
	.speed {
		font-size: 0.75rem;
		color: var(--ink-3);
	}
	@media (min-width: 1000px) {
		h2 { margin: 0.2rem 0 0.65rem; font-size: 1.3rem; }
		.cards { gap: 0.35rem; }
		li { animation: none; }
		.card { padding: 0.65rem 0.7rem; border-radius: 1rem; }
		.description { gap: 0.15rem; }
		.top { gap: 0.25rem; }
		.title { font-size: 1.1rem; }
		.about { font-size: 0.8rem; }
		.state, .speed { font-size: 0.7rem; }
	}
</style>
