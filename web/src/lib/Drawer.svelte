<script lang="ts">
	import { fly } from 'svelte/transition';
	import { MediaQuery } from 'svelte/reactivity';
	import PersonAvatar from './PersonAvatar.svelte';
	// The side menu: search, the conversations (grouped by date or one plain list, Réglages « moi »), then at the
	// bottom the big « mes images » button and the person with their Réglages.
	import type { ChatSummary, Settings, User } from './api';
	import type { Texts } from './i18n';
	import Icon from './Icon.svelte';
	import Sheet from './Sheet.svelte';
	import MiaOrb from './MiaOrb.svelte';
	import { keyLabel } from './keys';
	import ResizeHandle from './ResizeHandle.svelte';

	let {
		open,
		t,
		user,
		chats,
		current,
		settings,
		busy,
		onOpen,
		onNew,
		onDelete,
		onGallery,
		onPapers,
		onAgent = () => {},
		onSettings,
		onClose,
		onHide = () => {},
		thinking = false,
	}: {
		open: boolean;
		t: Texts;
		user: User;
		chats: ChatSummary[];
		current: string | null;
		settings: Settings | null;
		busy: boolean;
		onOpen: (id: string) => void;
		onNew: () => void;
		onDelete: (id: string) => void;
		onGallery: () => void;
		onPapers: () => void;
		onAgent?: () => void;
		onSettings: () => void;
		onClose: () => void;
		onHide?: () => void;
		thinking?: boolean;
	} = $props();
	// PC (05/12): a glass panel; one line per conversation and a glass « drop » that slides to the open one.
	const desktop = new MediaQuery('(min-width: 1000px)');
	const ja = $derived(user.locale.toLowerCase().startsWith('ja'));
	const model = $derived(settings?.menu.find((m) => m.id === settings.model) ?? settings?.menu[0]);
	const showImages = $derived(!!settings?.features.images && settings.shortcuts?.images !== 'settings');
	const showPapers = $derived(!!settings?.features.papiers && settings.shortcuts?.papers !== 'settings');
	let listBox = $state<HTMLElement>();
	let drop = $state<HTMLElement>();
	let hover = $state<HTMLElement>();
	let instant = $state(true);
	// Placed from the layout (offsetTop/offsetHeight inside .inner), never from the screen: the rows rise in with a
	// transform and the list scrolls, which made the drop land beside its row (Tao, 05/12 : « de travers »).
	function slide(target: Element | null | undefined, el: HTMLElement | undefined) {
		if (!el || !listBox) return;
		if (!(target instanceof HTMLElement)) { el.style.opacity = '0'; return; }
		el.style.opacity = '1';
		el.style.height = `${target.offsetHeight}px`;
		el.style.transform = `translate3d(0, ${target.offsetTop}px, 0)`;
	}
	$effect(() => {
		current; sections; desktop.current;
		if (!desktop.current || !listBox) return;
		const run = () => slide(listBox?.querySelector('.item.active'), drop);
		const frame = requestAnimationFrame(() => {
			run();
			if (instant) requestAnimationFrame(() => (instant = false));
		});
		const observer = new ResizeObserver(run);
		observer.observe(listBox);
		return () => { cancelAnimationFrame(frame); observer.disconnect(); };
	});
	function follow(e: PointerEvent) {
		const item = (e.target as Element).closest('.item');
		if (item) slide(item, hover);
	}

	let query = $state('');
	const systemReduced = new MediaQuery('(prefers-reduced-motion: reduce)');
	const reduced = $derived(!!settings?.reduced_motion || systemReduced.current);
	const agent = $derived(settings?.workspace_mode === 'agent');
	const newLabel = $derived(agent ? (ja ? '新しいプロジェクト' : 'nouveau projet') : t.newChat.toLowerCase());
	// the pill slides at once on a tap; the real mode follows when the server has saved it
	let wanted = $state<boolean | null>(null);
	const side = $derived(wanted ?? agent);
	$effect(() => { agent; wanted = null; });
	function pick(next: boolean) { if (next === side) return; wanted = next; onAgent(); }
	const canSwitch = $derived(settings?.agent_enabled && (agent || settings.shortcuts?.agent !== 'settings'));
	$effect(() => { agent; query = ''; });
	const shown = $derived(chats.filter((c) => (c.title || t.untitled).toLowerCase().includes(query.trim().toLowerCase())));

	// updated_at is in seconds; groups follow the person's own calendar days.
	function group(ts: number): keyof Texts['groups'] {
		const day = new Date();
		day.setHours(0, 0, 0, 0);
		const d = ts * 1000;
		if (d >= day.getTime()) return 'today';
		if (d >= day.getTime() - 86400000) return 'yesterday';
		if (d >= day.getTime() - 6 * 86400000) return 'week';
		if (d >= day.getTime() - 30 * 86400000) return 'month';
		return 'older';
	}
	const sections = $derived.by(() => {
		if (settings?.list_style === 'flat') return [{ key: '', items: shown }];
		const out: { key: string; items: ChatSummary[] }[] = [];
		for (const c of shown) {
			const key = group(c.updated_at);
			if (out.at(-1)?.key !== key) out.push({ key, items: [] });
			out.at(-1)!.items.push(c);
		}
		return out;
	});
	function when(ts: number) {
		const d = new Date(ts * 1000);
		return group(ts) === 'today' || group(ts) === 'yesterday'
			? d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
			: d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
	}
</script>

<Sheet {open} persistent side label={t.menu} {onClose}>
	{#if desktop.current}<ResizeHandle name="--side-w" edge="right" min={224} max={() => Math.min(480, innerWidth * 0.4)} label={ja ? 'サイドバーの幅' : 'largeur de la barre'} />{/if}
	<div class="head">
		{#if desktop.current}<span class="brand-orb"><MiaOrb {model} size="1.65rem" {thinking} /></span>{/if}
		{#if canSwitch}
			<!-- tap the name: « mia. » unfolds into « mia.gent » and folds back (the switch Tao liked, 11/11) -->
			<button class="brand serif switchable" onclick={() => pick(!side)} aria-label={side ? 'passer à mia' : 'passer à mia.gent'} aria-pressed={side}>
				<span>mia.</span><span class="suffix" class:open={side}><span>gent</span></span>
				<span class="swap" aria-hidden="true"><Icon name="chevron" size={.7} /></span>
			</button>
		{:else}
			<span class="brand serif">mia</span>
		{/if}
		{#if desktop.current}
			<button class="round hide" onclick={onHide} aria-label={t.look.hideSidebar} title={`${t.look.hideSidebar} (${keyLabel('side')})`}><Icon name="sidebar" size={1.15} /></button>
		{:else}
			<button class="round new" onclick={onNew} disabled={busy} aria-label={t.newChat} title={t.newChat}><Icon name="new" /></button>
		{/if}
	</div>
	{#if desktop.current}
		<button class="line" onclick={onNew} disabled={busy}><Icon name={agent ? 'plus' : 'new'} size={1.1} /><span>{newLabel}</span><kbd>{keyLabel('new')}</kbd></button>
	{/if}
	<label class="search">
		<Icon name="search" size={1.1} />
		<input id="mia-search" bind:value={query} placeholder={t.searchChats} type="search" enterkeyhint="search" />
		{#if desktop.current}<kbd>{keyLabel('search')}</kbd>{/if}
	</label>
	{#if desktop.current}
		{#if showImages}<button class="line" onclick={onGallery}><Icon name="images" size={1.1} /><span>{t.myImages}</span></button>{/if}
		{#if showPapers}<button class="line" onclick={onPapers}><Icon name="folder" size={1.1} /><span>{t.papers.title}</span></button>{/if}
	{/if}
	<nav aria-label={agent ? 'projets' : t.chats}>
		{#key agent}<div class="inner" bind:this={listBox} onpointermove={follow} role="presentation" in:fly={{x:12,duration:reduced ? 0 : 300}}>
		{#if desktop.current}<span class="drop lens" class:instant bind:this={drop}></span><span class="hover" bind:this={hover}></span>{/if}
		{#each sections as sec (sec.key)}
			{#if sec.key}<h3>{t.groups[sec.key as keyof Texts['groups']]}</h3>{/if}
			{#each sec.items as c, i (c.id)}
				<div class="item" class:active={current === c.id} style="--i:{Math.min(i, 12)}">
					<button class="open" onclick={() => onOpen(c.id)} disabled={busy}>
						<span class="title">{c.title || t.untitled}</span>
						<span class="when">{when(c.updated_at)}</span>
					</button>
					<button class="round del" onclick={() => onDelete(c.id)} disabled={busy} aria-label={t.delete} title={t.delete}><Icon name="trash" size={1.05} /></button>
				</div>
			{/each}
		{:else}
			<p class="empty">{agent ? (t.noChats.startsWith("pas") ? "pas encore de projet" : "まだプロジェクトはありません。") : t.noChats}</p>
		{/each}
		</div>{/key}
	</nav>
	<div class="foot">
		{#if showImages && !desktop.current}
			<button class="tile" onclick={onGallery}><Icon name="images" /><span>{t.myImages}</span></button>
		{/if}
		{#if showPapers && !desktop.current}
			<button class="tile" onclick={onPapers}><Icon name="folder" /><span>{t.papers.title}</span></button>
		{/if}
		<button class="me" onclick={onSettings} disabled={!settings}>
			<PersonAvatar size="2.3rem" name={user.display_name || user.name} src={settings?.avatar ?? user.avatar} />
			<span class="who">{user.display_name || user.name}</span>
			<span class="gear"><Icon name="settings" /></span>
		</button>
	</div>
</Sheet>

<style>
	.head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 0.2rem 0.7rem 0.4rem;
	}
	.brand {
		position:relative; display:inline-flex; align-items:center; gap:.4rem; padding:0; border-radius:.5rem; text-align:left;
		font-size: 1.9rem;
		font-weight: 500;
		letter-spacing: -0.01em;
	}
	/* mia ↔ mia.gent: « gent » unfolds after « mia. » (its width grows from 0), the arrow turns */
	.brand.switchable { display:inline-flex; align-items:baseline; gap:0; padding:.1rem .35rem .1rem 0; border-radius:.8rem; }
	.brand.switchable:active { transform:scale(.97); }
	.suffix { display:inline-block; max-width:0; overflow:hidden; white-space:nowrap; vertical-align:baseline; transition:max-width .55s var(--ease), margin-left .45s var(--ease); }
	.suffix.open { max-width:2.4em; margin-left:-.06em; }
	.suffix > span { display:inline-block; color:var(--accent-ink); opacity:0; transform:translate3d(-.35em, 0, 0); transition:opacity .35s var(--ease), transform .55s var(--spring); }
	.suffix.open > span { opacity:1; transform:translate3d(0, 0, 0); }
	.swap { display:inline-flex; align-self:center; margin-left:.3rem; color:var(--ink-3); transform:rotate(-90deg); transition:transform .5s var(--spring); }
	.brand.switchable[aria-pressed="true"] .swap { transform:rotate(90deg); }
	@media (hover: hover) { .brand.switchable:hover { background:var(--tint); } }
	.search {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.55rem 0.8rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		color: var(--ink-3);
	}
	.search input {
		flex: 1;
		min-width: 0;
		border: 0;
		outline: 0;
		background: none;
		font: inherit;
		font-size: 1rem;
		color: var(--ink);
	}
	nav {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		margin: 0.6rem -0.2rem 0;
		padding: 0 0.2rem;
	}
	h3 {
		margin: 1rem 0.5rem 0.4rem;
		font-size: 0.75rem;
		font-weight: 500;
		letter-spacing: 0.06em;
		color: var(--ink-3);
	}
	.item {
		display: flex;
		align-items: center;
		margin-bottom: 0.35rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		animation: rise 0.5s var(--ease-out) both;
		animation-delay: calc(var(--i) * 28ms + 120ms);
		transition: background-color 0.4s var(--ease), border-color 0.4s var(--ease);
	}
	.item.active {
		background: var(--tint);
		border-color: color-mix(in oklab, var(--accent) 40%, transparent);
	}
	.open {
		flex: 1;
		min-width: 0;
		display: grid;
		gap: 0.1rem;
		text-align: left;
		padding: 0.7rem 0.4rem 0.7rem 0.85rem;
		border-radius: 1rem;
	}
	.title {
		font-size: 0.98rem;
		white-space: normal;
		overflow-wrap: anywhere;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.when {
		font-size: 0.74rem;
		color: var(--ink-3);
	}
	.del {
		color: var(--ink-3);
		width: 2.4rem;
		height: 2.4rem;
		margin-right: 0.2rem;
	}
	.empty {
		color: var(--ink-3);
		padding: 1rem 0.5rem;
		font-size: 0.95rem;
	}
	.foot {
		display: grid;
		gap: 0.5rem;
		padding-top: 0.7rem;
		border-top: 0.5px solid var(--line);
	}
	.tile {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.6rem;
		padding: 0.85rem;
		border-radius: 1.1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.tile :global(svg) {
		color: var(--accent-ink);
	}
	.me {
		display: flex;
		align-items: center;
		gap: 0.7rem;
		padding: 0.45rem 0.5rem;
		border-radius: 1.1rem;
		text-align: left;
		color: var(--ink-2);
	}
	.who {
		min-width: 0;
		overflow-wrap: anywhere;
		flex: 1;
		color: var(--ink);
	}
	/* A short screen (small screen with large text: keep conversations visible above shortcut buttons): the two big
	   buttons sit side by side and everything around the list is tighter, so the list gets the room. */
	@media (max-height: 700px) and (max-width: 999px) {
		.head { padding-bottom: 0.4rem; }
		.brand { font-size: 1.6rem; }
		.search { padding: 0.4rem 0.75rem; }
		.foot { grid-template-columns: 1fr 1fr; gap: 0.4rem; padding-top: 0.5rem; }
		.tile:first-child:nth-last-child(2) { grid-column: 1 / -1; } /* one button only: full width */
		.tile { flex-direction: column; padding: 0.45rem 0.3rem; gap: 0.15rem; font-size: 0.8rem; line-height: 1.15; min-width: 0; }
		.tile span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
		.me { grid-column: 1 / -1; padding: 0.3rem 0.5rem; }
		.title { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; }
	}
	/* The profile row stays anchored when opening settings from the persistent sidebar. */
	.me:active:not(:disabled) { transform: none; }
	/* ------------------------------------------------------------------ PC (05/12): verre liquide, lignes, goutte */
	.line, .drop, .hover, .brand-orb, kbd { display: none; }
	@media (min-width: 1000px) {
		.head { gap: .5rem; justify-content: flex-start; padding: 0 0.1rem 0.6rem 0.35rem; }
		.brand-orb { display: inline-flex; }
		.brand { font-size: 1.5rem; margin-right: auto; }
		.hide { width: 2.2rem; height: 2.2rem; color: var(--ink-2); }
		.line, .search {
			position: relative;
			display: flex;
			align-items: center;
			gap: 0.65rem;
			width: 100%;
			height: 2.2rem;
			padding: 0 0.7rem;
			border: 0;
			border-radius: 1.1rem;
			background: none;
			font-size: 0.86rem;
			color: var(--ink-2);
			text-align: left;
			transition: color .2s, background-color .2s;
		}
		.line:hover:not(:disabled), .search:hover { color: var(--ink); background: var(--hover-lens); }
		.line :global(svg), .search :global(svg) { transition: transform .45s var(--spring-soft); }
		.line:hover :global(svg), .search:hover :global(svg) { transform: scale(1.12) rotate(-6deg); }
		.line:active:not(:disabled) { transform: none; }
		.search input { font-size: 0.86rem !important; }
		.search input::placeholder { color: var(--ink-2); }
		.search:focus-within { background: var(--lens); box-shadow: var(--lens-shadow); color: var(--ink); }
		kbd { display: inline; margin-left: auto; font: 500 .7rem/1 var(--sans); color: var(--ink-3); opacity: 0; transform: translateX(-4px); transition: opacity .2s, transform .3s var(--ease-out); }
		.line:hover kbd, .search:hover kbd, .search:focus-within kbd { opacity: 1; transform: none; }
		nav {
			margin-top: 0.5rem;
			-webkit-mask-image: linear-gradient(transparent, #000 .8rem, #000 calc(100% - 1.6rem), transparent);
			mask-image: linear-gradient(transparent, #000 .8rem, #000 calc(100% - 1.6rem), transparent);
			padding-bottom: .8rem;
		}
		.inner { position: relative; }
		.drop, .hover { display: block; position: absolute; z-index: 0; left: 0; right: 0; top: 0; height: 2.2rem; border-radius: 1.1rem; pointer-events: none; opacity: 0; }
		.drop { transition: transform .55s var(--spring-soft), height .4s var(--spring-soft), opacity .25s; }
		.drop.instant { transition: none; }
		.hover { background: var(--hover-lens); transition: transform .3s var(--ease-out), height .3s var(--ease-out), opacity .2s; }
		.inner:not(:hover) .hover { opacity: 0 !important; }
		h3 { position: relative; z-index: 1; margin: 1rem 0.75rem 0.3rem; font-size: 0.7rem; letter-spacing: 0; }
		.item {
			position: relative;
			z-index: 1;
			margin: 0;
			height: 2.2rem;
			border: 0;
			border-radius: 1.1rem;
			background: none;
			animation-duration: .45s;
			animation-delay: calc(var(--i) * 18ms);
		}
		.item.active { background: none; border: 0; }
		.open { display: block; height: 100%; padding: 0 0.75rem; border-radius: 1.1rem; overflow: hidden; }
		.open:active:not(:disabled) { transform: none; }
		.title { display: block; font-size: 0.86rem; line-height: 2.2rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--ink-2); transition: color .2s; }
		.item:hover .title, .item.active .title { color: var(--ink); }
		.item:hover .title { -webkit-mask-image: linear-gradient(90deg, #000 calc(100% - 2.6rem), transparent calc(100% - 1.4rem)); mask-image: linear-gradient(90deg, #000 calc(100% - 2.6rem), transparent calc(100% - 1.4rem)); }
		.when { display: none; }
		.del { position: absolute; right: 0.2rem; width: 1.8rem; height: 1.8rem; margin: 0; opacity: 0; transform: scale(.7); transition: opacity .2s, transform .35s var(--spring-soft); }
		.item:hover .del, .del:focus-visible { opacity: 1; transform: none; }
		.foot { border-top: 0; padding-top: 0.3rem; }
		.me { padding: 0.35rem 0.45rem 0.35rem 0.35rem; border-radius: 1.4rem; font-size: 0.88rem; transition: background-color .2s; }
		.me:hover:not(:disabled) { background: var(--hover-lens); }
		.gear { display: inline-grid; color: var(--ink-3); transition: transform .8s var(--spring-soft), color .2s; }
		.me:hover .gear { transform: rotate(90deg); color: var(--ink-2); }
	}
</style>
