<script lang="ts">
	import PersonAvatar from './PersonAvatar.svelte';
	// The side menu: search, the conversations (grouped by date or one plain list, Réglages « moi »), then at the
	// bottom the big « mes images » button and the person with their Réglages.
	import type { ChatSummary, Settings, User } from './api';
	import type { Texts } from './i18n';
	import Icon from './Icon.svelte';
	import Sheet from './Sheet.svelte';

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
		onSettings,
		onClose,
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
		onSettings: () => void;
		onClose: () => void;
	} = $props();

	let query = $state('');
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
	<div class="head">
		<span class="brand serif">mia</span>
		<button class="round new" onclick={onNew} disabled={busy} aria-label={t.newChat} title={t.newChat}><Icon name="new" /></button>
	</div>
	<label class="search">
		<Icon name="search" size={1.1} />
		<input bind:value={query} placeholder={t.searchChats} type="search" enterkeyhint="search" />
	</label>
	<nav aria-label={t.chats}>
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
			<p class="empty">{t.noChats}</p>
		{/each}
	</nav>
	<div class="foot">
		{#if settings?.features.images}
			<button class="tile" onclick={onGallery}><Icon name="images" /><span>{t.myImages}</span></button>
		{/if}
		{#if settings?.features.papiers}
			<button class="tile" onclick={onPapers}><Icon name="folder" /><span>{t.papers.title}</span></button>
		{/if}
		<button class="me" onclick={onSettings} disabled={!settings}>
			<PersonAvatar size="2.3rem" name={user.display_name || user.name} src={settings?.avatar ?? user.avatar} />
			<span class="who">{user.display_name || user.name}</span>
			<Icon name="settings" />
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
		font-size: 1.9rem;
		font-weight: 500;
		letter-spacing: -0.01em;
	}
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
</style>
