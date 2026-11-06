<script lang="ts">
	// The conversation (lot 8, design): a frosted top bar (menu · the model · new conversation), Mia's answers in
	// serif, the person's in their colour with their photos just above the bubble, and the input box: in the
	// middle of an empty conversation, gliding down at the first message (the same element: the keyboard stays).
	import { safeCards } from './cards';
	import { errorText, fileError, knownError, type ErrorCode } from './errors';
	import { tick } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { fade } from 'svelte/transition';
	import { cubicInOut } from 'svelte/easing';
	import { api, sendMessage, type ChatSummary, type Settings, type User } from './api';
	import * as conversation from './conversation';
	import { preloadIntent } from './preload';
	import { TOOL_NOTICES, type Notice, type ToolNotice } from './conversation';
	import { applyAppearance } from './appearance';
	import CopyButton from './CopyButton.svelte';
	import { applyTextSize } from './text-size';
	import { render } from './markdown';
	import type { Texts } from './i18n';
	import Icon from './Icon.svelte';
	import ModelSheet from './ModelSheet.svelte';
	import PlusSheet from './PlusSheet.svelte';
	import Drawer from './Drawer.svelte';
	import SettingsPanel from './SettingsPanel.svelte';
	import Gallery from './Gallery.svelte';
	import Papers from './Papers.svelte';
	import MailCard from './MailCard.svelte';

	let { user, t, onLogout, onUserChange }: { user: User; t: Texts; onLogout: () => void; onUserChange: (u: User) => void } = $props();

	const server: conversation.Server = { createChat: api.createChat, openChat: api.openChat, sendMessage };
	const s = $state(conversation.emptyState());
	let chats = $state<ChatSummary[]>([]);
	let drawer = $state(false);
	let plus = $state(false);
	let plusButton = $state<HTMLButtonElement>();
	const desktop = new MediaQuery('(min-width: 1000px)');
	const systemReduced = new MediaQuery('(prefers-reduced-motion: reduce)');
	let scroller = $state<HTMLElement>();
	let input = $state<HTMLTextAreaElement>();
	let settings = $state<Settings | null>(null);
	const reduced = $derived(!!settings?.reduced_motion || systemReduced.current);
	let settingsOpen = $state(false);
	let galleryOpen = $state(false);
	let papersOpen = $state(false);
	let answers = $state(0);
	// The switches of the « + » sheet (modes « avec un bouton »): on for this page until switched off.
	let reflexion = $state(false);
	let internet = $state(false);
	let draw = $state(false);
	const ja = $derived(user.locale.toLowerCase().startsWith('ja'));
	const hour = new Date().getHours();
	const who = $derived(user.display_name || user.name);
	// The person's own welcome (famille.toml) or the default one; three lines = morning, afternoon, evening.
	const slot = hour >= 5 && hour < 12 ? 0 : hour >= 12 && hour < 18 ? 1 : 2;
	const pickLine = (lines: string[] | undefined) => (lines?.length ? lines[lines.length === 3 ? slot : 0] : '');
	const welcome = $derived(pickLine(user.hello) || t.greeting(who, hour));
	const welcomeSub = $derived(user.hello?.length ? pickLine(user.hello_sub) : t.heroSub(hour));
	const model = $derived(settings?.menu.find((m) => m.id === settings!.model));
	const painter = $derived(settings?.menu.find((m) => m.kind === 'image'));
	const drawing = $derived(model?.kind === 'image' || (draw && !!painter));
	const showReflexion = $derived(!!settings?.features.reflexion && settings?.reflexion_mode === 'button' && !drawing);
	const showInternet = $derived(!!settings?.features.web && settings?.web_mode === 'button' && !drawing);
	const showDraw = $derived(!!painter && settings?.image_mode === 'button' && model?.kind === 'text');
	const empty = $derived(s.shown.length === 0);
	const waiting = $derived(s.shown.some((m) => conversation.showsDots(s, m)));
	const preloads = preloadIntent(api.loadModel);
	$effect(() => () => preloads.dispose());
	$effect(() => { if (drawing) preloads.reset(); });

	api.settings().then((v) => (settings = v)).catch(() => {});

	$effect(() => {
		if (!settings) return;
		applyTextSize(settings.text_size);
		applyAppearance(settings);
		for (const [key, value] of [['--accent', settings.color], ['--fill', settings.fill], ['--on-fill', settings.on_color]]) document.documentElement.style.setProperty(key, value);
	});

	// Files and photos for the next message: sent to the server as soon as they are chosen.
	let photoInput = $state<HTMLInputElement>();
	let galleryInput = $state<HTMLInputElement>();
	let fileInput = $state<HTMLInputElement>();
	let nextKey = 0;
	const canPhotos = $derived(!!settings?.features.photos);
	const canFiles = $derived(!!settings?.features.files && !drawing);
	const photoBlocked = $derived(s.attachments.some((a) => a.kind === 'photo') && !drawing && !!model && !model.vision);
	const DOCUMENTS = '.pdf,.txt,.md,.csv,application/pdf,text/plain,text/markdown,text/csv';

	async function addFiles(list: FileList | null) {
		for (const file of Array.from(list ?? [])) {
			const kind = file.type.startsWith('image/') ? 'photo' : 'document';
			const preview = kind === 'photo' ? URL.createObjectURL(file) : undefined;
			s.attachments.push({ key: String(++nextKey), name: file.name, kind, preview, state: 'uploading' });
			const item = s.attachments[s.attachments.length - 1];
			try {
				item.ref = await api.uploadFile(file);
				item.state = 'ready';
			} catch (error) {
				item.error = fileError(error);
				item.state = 'error';
			}
		}
	}

	function removeAttachment(key: string) {
		const gone = s.attachments.find((a) => a.key === key);
		if (gone?.preview) URL.revokeObjectURL(gone.preview);
		s.attachments = s.attachments.filter((a) => a.key !== key);
	}

	function pickFrom(el: HTMLInputElement | undefined) {
		el?.click(); // within the tap: iOS opens its picker
		plus = false;
	}

	async function refreshList() {
		chats = await api.chats().catch(() => chats);
		const current = s.chat && chats.find((c) => c.id === s.chat!.id);
		if (current) s.chat!.title = current.title;
	}
	refreshList();

	async function open(id: string) {
		if (s.busy) return;
		conversation.show(s, await api.openChat(id));
		preloads.reset();
		preloads.choose(!drawing ? settings?.model ?? undefined : undefined);
		s.notice = '';
		drawer = false;
		await scrollDown(false);
	}

	function startNew() {
		if (s.busy) return;
		conversation.show(s, null);
		preloads.reset();
		s.notice = '';
		drawer = false;
		input?.focus();
	}

	async function remove(id: string) {
		if (s.busy || !confirm(t.confirmDelete)) return;
		await api.deleteChat(id);
		if (s.chat?.id === id) startNew();
		await refreshList();
	}

	async function scrollDown(smooth = true) {
		await tick();
		scroller?.scrollTo({ top: scroller.scrollHeight, behavior: smooth && !reduced ? 'smooth' : 'auto' });
	}

	async function send() {
		if (photoBlocked || !conversation.canSend(s)) return;
		preloads.reset();
		const extra = {
			model: drawing && painter ? painter.id : (settings?.model ?? undefined),
			options: { internet: internet && showInternet, reflexion: reflexion && showReflexion },
		};
		const pending = conversation.send(s, server, extra, () => scrollDown());
		await tick();
		resize();
		await pending;
		draw = false; // a drawing asked from the « + » sheet is for one message
		answers++;
		await refreshList();
	}

	function onKey(e: KeyboardEvent) {
		// Enter sends on a computer; never while a Japanese (IME) word is being composed; phones keep Enter for new lines.
		const phone = matchMedia('(pointer: coarse)').matches;
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229 && !phone) {
			e.preventDefault();
			send();
		}
	}

	function resize() {
		if (!input) return;
		input.style.height = 'auto';
		input.style.height = Math.min(input.scrollHeight, 200) + 'px';
	}

	function noticeText(): string {
		if (!s.notice) return '';
		if (knownError(s.notice)) return errorText(s.notice, ja);
		return (TOOL_NOTICES as readonly string[]).includes(s.notice) ? t[s.notice as ToolNotice](s.query) : t[s.notice as Exclude<Notice, ToolNotice | '' | ErrorCode>];
	}

	function sites(sources: { title: string; url: string }[] | undefined) {
		return (sources ?? []).flatMap((src) => {
			try {
				const url = new URL(src.url);
				if (url.protocol !== 'https:' && url.protocol !== 'http:') return [];
				return [{ ...src, site: url.hostname.replace(/^www\./, '') }];
			} catch {
				return [];
			}
		});
	}

	async function logout() {
		await api.logout().catch(() => {});
		onLogout();
	}
</script>

<div class="app" class:empty>
	<header class="topbar glass">
		<button class="round menu" onclick={() => (drawer = true)} aria-label={t.menu}><Icon name="menu" /></button>
		<div class="model-choice">
			{#if settings}<ModelSheet {settings} {t} {ja} {answers} disabled={s.busy} onChange={(v) => (settings = v)} onIntent={(id) => preloads.choose(id)} />{/if}
		</div>
		<button class="round new-chat" onclick={startNew} disabled={s.busy || empty} aria-label={t.newChat} title={t.newChat}><Icon name="new" /></button>
	</header>

	<div class="thread" bind:this={scroller}>
		<div class="column">
			{#each s.shown as m (m.id)}
				<article class={m.role} class:error={m.status === 'error'}>
					{#if m.role === 'user'}
						{#if m.files?.length}
							<div class="sent-files">
								{#each m.files as f (f.id)}
									{#if f.kind === 'photo'}
										<a href="/api/files/{f.id}" target="_blank" rel="noopener noreferrer"><img src="/api/files/{f.id}" alt={f.name} loading="lazy" /></a>
									{:else}
										<a class="doc" href="/api/files/{f.id}" download={f.name}><Icon name="file" size={1.1} />{f.name}</a>
									{/if}
								{/each}
							</div>
						{/if}
						{#if m.content}<div class="bubble">{m.content}</div>{/if}
					{:else}
						<div class="answer-body">
							{#if conversation.showsDots(s, m)}
								<div class="waiting" transition:fade={{ duration: reduced ? 0 : 240, easing: cubicInOut }}>
									<span class="waiting-dots" class:reduced aria-hidden="true"><i></i><i></i><i></i></span>
									{#if s.notice}<span class="step" role="status">{noticeText()}</span>{/if}
								</div>
							{:else}
								<div class="answer-content" in:fade={{ duration: reduced ? 0 : 240, easing: cubicInOut }}>
									{#each m.files?.filter((f) => f.kind === 'photo') ?? [] as f (f.id)}
										<figure class="drawn">
											<a href="/api/files/{f.id}" aria-label={`${t.openImage} : ${f.name}`} target="_blank" rel="noopener noreferrer"><img src="/api/files/{f.id}" alt="" /></a>
											<a class="save glass" href="/api/files/{f.id}" download={f.name} aria-label={t.download} title={t.download}><Icon name="download" size={1.1} /></a>
										</figure>
									{/each}
									{#if m.content}<div class="markdown serif" class:streaming={s.busy && m === s.shown[s.shown.length - 1]}>{@html render(m.content)}</div>{/if}
									{#each m.files?.filter((f) => f.kind === 'document') ?? [] as f (f.id)}
										<a class="doc" href="/api/files/{f.id}" download={f.name}><Icon name="file" size={1.1} /><span>{f.name}</span><Icon name="download" size={1.1} /></a>
									{/each}
									{#each m.mails ?? [] as draft (draft.id)}<MailCard {draft} {t} blocked={s.busy} />{/each}
									{#if safeCards(m.cards).length}
										<div class="cards" aria-label={t.cardsTitle}>
											{#each safeCards(m.cards) as card}
												<section class="listing">
													{#if card.image}<img src="/api/files/{encodeURIComponent(card.image)}" alt="" loading="lazy" />{/if}
													<div>
														<strong>{card.title}</strong>
														{#if card.facts}<p>{card.facts}</p>{/if}
														<a href={card.url} target="_blank" rel="noopener noreferrer">{t.viewListing}</a>
													</div>
												</section>
											{/each}
										</div>
									{/if}
									{#if sites(m.sources).length}
										<nav class="sources" aria-label={t.sourcesTitle}>
											{#each sites(m.sources) as src (src.url)}
												<a href={src.url} target="_blank" rel="noopener noreferrer" title={src.title}>{src.site}</a>
											{/each}
										</nav>
									{/if}
								</div>
							{/if}
						</div>
					{/if}
					{#if settings?.copy_buttons && m.content}<CopyButton text={m.content} {t} subtle={m.role === 'user'} />{/if}
				</article>
			{/each}
			{#if s.notice && !waiting}<p class="notice" role="status">{noticeText()}</p>{/if}
		</div>
	</div>

	<div class="dock">
		{#if empty}
			<div class="hero" out:fade={{ duration: reduced ? 0 : 260, easing: cubicInOut }}>
				<h1 class="serif">{welcome}</h1>
				{#if welcomeSub}<p>{welcomeSub}</p>{/if}
			</div>
		{/if}
		<form
			class="composer glass"
			onsubmit={(e) => {
				e.preventDefault();
				send();
			}}
		>
			{#if s.attachments.length}
				<div class="attachments">
					{#each s.attachments as a (a.key)}
						<div class="att" class:error={a.state === 'error'} class:loading={a.state === 'uploading'} transition:fade={{ duration: reduced ? 0 : 220 }}>
							{#if a.preview}<img src={a.preview} alt="" />{:else}<Icon name="file" />{/if}
							<span class="name">{a.name}</span>
							<button type="button" class="x" onclick={() => removeAttachment(a.key)} aria-label={t.removeFile}><Icon name="x" size={0.9} /></button>
						</div>
					{/each}
				</div>
				{#each s.attachments.filter((a) => a.state === 'error') as a (a.key)}<p class="att-note" role="alert">{a.name} : {errorText(a.error ?? 'file_invalid', ja)}</p>{/each}
				{#if photoBlocked}<p class="att-note">{t.noVision}</p>{/if}
			{/if}
			<textarea
				bind:this={input}
				bind:value={s.draft}
				oninput={(event) => { resize(); preloads.input(event.currentTarget.value, !drawing ? settings?.model ?? undefined : undefined); }}
				onkeydown={onKey}
				placeholder={drawing ? t.drawPlaceholder : t.composerPlaceholder}
				rows="1"
			></textarea>
			<div class="tools">
				{#if canPhotos || canFiles || showInternet || showReflexion || showDraw}
					<button type="button" class="round plus" bind:this={plusButton} onclick={() => (plus = true)} disabled={s.busy} aria-label={t.attach}><Icon name="plus" /></button>
				{/if}
				{#if internet && showInternet}
					<button type="button" class="chip mobile-chip" onclick={() => (internet = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="web" size={1} />{t.internetChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if reflexion && showReflexion}
					<button type="button" class="chip mobile-chip" onclick={() => (reflexion = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="spark" size={1} />{t.reflexionChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if draw && painter && model?.kind === 'text'}
					<button type="button" class="chip mobile-chip" onclick={() => (draw = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="brush" size={1} />{t.drawChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if showInternet}<button type="button" class="chip desktop-chip" class:on={internet} aria-pressed={internet} disabled={s.busy} onclick={() => (internet = !internet)}><Icon name="web" size={1} />{t.internetChip}</button>{/if}
				{#if showReflexion}<button type="button" class="chip desktop-chip" class:on={reflexion} aria-pressed={reflexion} disabled={s.busy} onclick={() => (reflexion = !reflexion)}><Icon name="spark" size={1} />{t.reflexionChip}</button>{/if}
				{#if showDraw}<button type="button" class="chip desktop-chip" class:on={draw} aria-pressed={draw} disabled={s.busy} onclick={() => (draw = !draw)}><Icon name="brush" size={1} />{t.plusDraw}</button>{/if}
				<span class="spacer"></span>
				{#if s.busy}
					<button type="button" class="round go stop" onclick={() => conversation.stop(s)} aria-label={t.stop}><Icon name="stop" size={1.1} /></button>
				{:else}
					<button class="round go" disabled={!conversation.canSend(s) || photoBlocked} aria-label={t.send}><Icon name="up" size={1.2} /></button>
				{/if}
			</div>
		</form>
		<input bind:this={photoInput} type="file" accept="image/*" capture="environment" hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<input bind:this={galleryInput} type="file" accept="image/*" multiple hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<input bind:this={fileInput} type="file" multiple accept={DOCUMENTS} hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
	</div>
</div>

<PlusSheet
	open={plus}
	anchor={plusButton}
		{t}
		{canPhotos}
		{canFiles}
		showInternet={showInternet && !desktop.current}
		showReflexion={showReflexion && !desktop.current}
		showDraw={showDraw && !desktop.current}
		bind:internet
		bind:reflexion
		bind:draw
		onCamera={() => pickFrom(photoInput)}
		onPhotos={() => pickFrom(galleryInput)}
		onFile={() => pickFrom(fileInput)}
		onClose={() => (plus = false)}
	/>
<Drawer
	open={drawer}
		{t}
		{user}
		{chats}
		{settings}
		current={s.chat?.id ?? null}
		busy={s.busy}
		onOpen={open}
		onNew={startNew}
		onDelete={remove}
		onPapers={() => ((drawer = false), (papersOpen = true))}
		onGallery={() => ((drawer = false), (galleryOpen = true))}
		onSettings={() => ((drawer = false), (settingsOpen = true))}
		onClose={() => (drawer = false)}
	/>
<Papers open={papersOpen} {t} {ja} onClose={() => (papersOpen = false)} />
<Gallery open={galleryOpen} {t} onClose={() => (galleryOpen = false)} />
{#if settings}
	<SettingsPanel {onUserChange} open={settingsOpen} {settings} {user} {t} onChange={(v) => (settings = v)} onClose={() => (settingsOpen = false)} onLogout={logout} />
{/if}

<style>
	/* main.ts maintains the full screen in home-screen mode, the visible window elsewhere. */
	.app {
		position: fixed;
		top: 0;
		left: 0;
		right: 0;
		height: var(--screen-h, 100dvh);
		padding: 0 env(safe-area-inset-right) 0 env(safe-area-inset-left);
		overflow: hidden;
	}
	.topbar {
		position: absolute;
		z-index: 5;
		top: calc(env(safe-area-inset-top) + 0.35rem);
		left: 50%;
		transform: translateX(-50%);
		width: min(calc(100% - 2 * var(--side-gap)), 46rem);
		display: grid;
		/* Equal side tracks keep the whole model button centred, independently of the actions. */
		grid-template-columns: minmax(44px, 1fr) minmax(0, max-content) minmax(44px, 1fr);
		align-items: center;
		padding: 0.25rem;
		border-radius: 1.6rem;
		box-shadow: var(--bar-shadow);
	}
	.model-choice {
		display: flex;
		justify-content: center;
		min-width: 0;
	}
	/* Keep room for the model on narrow screens even with the largest text setting.
	   The actions retain a 44px touch target; their height still follows the setting. */
	.topbar .round { width: min(2.6rem, 44px); }
	.new-chat {
		justify-self: end;
	}
	/* what scrolls under the island fades into the paper instead of being cut */
	.app::before {
		content: '';
		position: fixed;
		z-index: 3;
		top: 0;
		left: 0;
		right: 0;
		height: calc(env(safe-area-inset-top) + 2.2rem);
		background: linear-gradient(var(--paper) 55%, transparent);
		pointer-events: none;
		opacity: 1; /* always: the status bar area (painted by iOS in theme-color) melts into the page, no hard band */
		transition: opacity 0.45s var(--ease);
	}
	.thread {
		height: 100%;
		overflow-y: auto;
		overscroll-behavior: contain;
		scroll-padding-bottom: 9rem;
	}
	.column {
		max-width: 46rem;
		margin: 0 auto;
		padding: calc(env(safe-area-inset-top) + 4.9rem) 1.1rem calc(env(safe-area-inset-bottom) + 9rem);
		display: grid;
		gap: 1.4rem;
	}
	article {
		animation: rise 0.7s var(--ease-out) both;
		min-width: 0;
	}
	article.user {
		animation: pop 0.6s var(--spring) both;
		transform-origin: bottom right;
	}
	article.user {
		justify-self: end;
		max-width: 85%;
		display: grid;
		justify-items: end;
		gap: 0.4rem;
	}
	.bubble {
		background: var(--fill);
		color: var(--on-fill);
		padding: 0.7rem 1rem;
		border-radius: 1.4rem 1.4rem 0.45rem 1.4rem;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		line-height: 1.45;
		box-shadow: 0 10px 24px -16px color-mix(in oklab, var(--fill) 80%, black);
	}
	.sent-files {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 0.4rem;
	}
	.sent-files img {
		display: block;
		max-width: min(16rem, 70vw);
		max-height: 20rem;
		border-radius: 1.2rem;
		object-fit: cover;
		box-shadow: 0 12px 30px -18px rgb(40 25 10 / 0.6);
	}
	.doc {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.6rem 0.85rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		color: var(--ink);
		text-decoration: none;
		font-size: 0.9rem;
		max-width: 100%;
	}
	.doc span {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	article.error .markdown {
		color: var(--danger);
	}
	.markdown {
		font-size: 1.12rem;
		line-height: 1.62;
		overflow-wrap: anywhere;
	}
	.markdown :global(p) {
		margin: 0 0 0.75em;
	}
	.markdown :global(p:last-child) {
		margin-bottom: 0;
	}
	.markdown :global(h1),
	.markdown :global(h2),
	.markdown :global(h3) {
		font-weight: 500;
		line-height: 1.25;
		margin: 1.1em 0 0.4em;
	}
	.markdown :global(a) {
		color: var(--accent-ink);
		text-underline-offset: 3px;
	}
	.markdown :global(code) {
		font-family: ui-monospace, 'SF Mono', Menlo, monospace;
		font-size: 0.85em;
		background: var(--card);
		padding: 0.1em 0.35em;
		border-radius: 0.4em;
	}
	.markdown :global(pre) {
		background: var(--card);
		border: 0.5px solid var(--line);
		border-radius: 1rem;
		padding: 0.9rem 1rem;
		overflow-x: auto;
	}
	.markdown :global(pre code) {
		background: none;
		padding: 0;
	}
	.markdown :global(table) {
		border-collapse: collapse;
		font-family: var(--sans);
		font-size: 0.9rem;
		display: block;
		overflow-x: auto;
	}
	.markdown :global(th),
	.markdown :global(td) {
		border-bottom: 0.5px solid var(--line);
		padding: 0.4rem 0.6rem;
		text-align: left;
	}
	.drawn {
		position: relative;
		margin: 0;
	}
	.drawn img {
		display: block;
		width: 100%;
		max-height: 70vh;
		object-fit: contain;
		border-radius: 1.4rem;
		box-shadow: 0 20px 40px -26px rgb(40 25 10 / 0.7);
	}
	.save {
		position: absolute;
		right: 0.6rem;
		bottom: 0.6rem;
		display: grid;
		place-items: center;
		width: 2.5rem;
		height: 2.5rem;
		border-radius: 50%;
		color: var(--ink);
	}
	.cards {
		display: flex;
		gap: 0.7rem;
		overflow-x: auto;
		scroll-snap-type: x mandatory;
		margin: 0 -1.1rem;
		padding: 0.2rem 1.1rem 0.6rem;
	}
	.listing {
		flex: 0 0 min(16rem, 78vw);
		scroll-snap-align: start;
		border-radius: 1.3rem;
		overflow: hidden;
		background: var(--card);
		border: 0.5px solid var(--line);
		font-size: 0.9rem;
	}
	.listing img {
		width: 100%;
		height: 10rem;
		object-fit: cover;
		display: block;
	}
	.listing div {
		padding: 0.8rem 0.9rem 0.9rem;
	}
	.listing p {
		margin: 0.35rem 0;
		color: var(--ink-2);
	}
	.listing a,
	.sources a {
		color: var(--accent-ink);
	}
	.sources {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.sources a {
		font-size: 0.78rem;
		text-decoration: none;
		padding: 0.3rem 0.65rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.notice {
		justify-self: start;
		margin: 0;
		font-size: 0.92rem;
		padding: 0.45rem 0.9rem;
		border-radius: 1rem;
		color: transparent;
		background: linear-gradient(90deg, var(--ink-3) 0%, var(--ink) 45%, var(--ink-3) 90%) 0 0 / 200% 100%;
		-webkit-background-clip: text;
		background-clip: text;
		animation: shimmer 2.2s linear infinite;
	}
	/* The waiting row overlays the first text line during its fade, so it never pushes the answer down. */
	.answer-body {
		position: relative;
		min-height: calc(1.12rem * 1.62);
	}
	.answer-content {
		display: grid;
		gap: 0.8rem;
	}
	.waiting {
		position: absolute;
		top: 0;
		left: 0;
		width: 100%;
		min-height: calc(1.12rem * 1.62);
		display: flex;
		align-items: center;
		gap: 0.8rem;
		pointer-events: none;
	}
	.step {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 0.92rem;
		color: var(--ink-3);
	}
	.waiting-dots {
		display: flex;
		flex: none;
		gap: 6px;
	}
	.waiting-dots i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--accent);
		opacity: .35;
		animation: waiting-bounce 1.4s cubic-bezier(.65,0,.35,1) infinite;
	}
	.waiting-dots i:nth-child(2) { animation-delay: .18s; }
	.waiting-dots i:nth-child(3) { animation-delay: .36s; }
	@keyframes waiting-bounce {
		0%, 100% { transform: translateY(0); opacity: .35; }
		50% { transform: translateY(-7px); opacity: 1; }
	}
	/* Override the global reduced-motion reset only for this stationary, gentle opacity pulse. */
	.waiting-dots.reduced i {
		animation: waiting-pulse 2.8s cubic-bezier(.65,0,.35,1) infinite !important;
		transform: none;
	}
	@keyframes waiting-pulse {
		0%, 100% { opacity: .35; }
		50% { opacity: 1; }
	}
	/* Mia writing: the last lines fade in as they come */
	.markdown.streaming {
		-webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 3.4em), rgb(0 0 0 / 0.18) 100%);
		mask-image: linear-gradient(to bottom, #000 calc(100% - 3.4em), rgb(0 0 0 / 0.18) 100%);
	}
	@keyframes breathe {
		0%,
		100% {
			opacity: 0.25;
			transform: scale(0.8);
		}
		50% {
			opacity: 1;
			transform: scale(1);
		}
	}

	/* the input box: at the bottom, or in the middle of an empty conversation (the same element glides) */
	/* Concentric corners all the way (Tao, 05/11): the input box's corner = its buttons' radius + the gap around
	   them, and its distance to the screen's edge = the screen's corner (~62 pt on the iPhone Air, about 1.82 × the
	   home-indicator inset) minus that corner. */
	.dock {
		--btn: 2.6rem;
		--pad: 0.55rem;
		position: absolute;
		z-index: 4;
		left: 50%;
		bottom: var(--dock-edge);
		width: min(calc(100% - 2 * var(--side-gap)), 46rem);
		transform: translate(-50%, 0);
		transition:
			bottom 0.75s var(--ease),
			transform 0.75s var(--ease);
	}
	.app.empty .dock {
		bottom: 50%;
		transform: translate(-50%, 40%);
	}
	.hero {
		text-align: center;
		margin-bottom: 1.6rem;
		animation: rise 0.9s var(--ease-out) both;
	}
	.hero h1 {
		margin: 0;
		font-weight: 400;
		font-size: clamp(2.1rem, 9vw, 3rem);
		line-height: 1.1;
		letter-spacing: -0.015em;
	}
	.hero p {
		margin: 0.6rem 0 0;
		color: var(--ink-2);
	}
	.composer {
		border-radius: var(--box-corner);
		padding: var(--pad);
		background: var(--glass-strong);
		transition: box-shadow 0.5s var(--ease), border-color 0.5s var(--ease);
	}
	.composer:focus-within {
		border-color: color-mix(in oklab, var(--accent) 45%, var(--glass-line));
		box-shadow: var(--glass-shadow), 0 0 0 4px var(--tint);
	}
	textarea {
		display: block;
		width: 100%;
		resize: none;
		border: 0;
		outline: 0;
		background: none;
		color: var(--ink);
		font: inherit;
		font-size: 1.05rem;
		line-height: 1.4;
		padding: 0.45rem 0.6rem 0.6rem;
		max-height: 200px;
	}
	textarea::placeholder {
		color: var(--ink-3);
	}
	.tools {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		flex-wrap: wrap;
	}
	.spacer {
		flex: 1;
	}
	.plus {
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.chip {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		padding: 0.45rem 0.7rem;
		border-radius: 1.2rem;
		background: var(--tint);
		color: var(--accent-ink);
		font-size: 0.85rem;
	}
	.go {
		background: var(--fill);
		color: var(--on-fill);
		box-shadow: 0 8px 18px -10px color-mix(in oklab, var(--fill) 90%, black);
	}
	.go:disabled {
		opacity: 1;
		background: color-mix(in oklab, var(--ink) 9%, transparent);
		color: var(--ink-3);
		box-shadow: none;
	}
	.attachments {
		display: flex;
		gap: 0.45rem;
		overflow-x: auto;
		padding: 0.15rem 0.15rem 0.4rem;
	}
	.att {
		position: relative;
		display: flex;
		align-items: center;
		gap: 0.45rem;
		padding: 0.3rem 2rem 0.3rem 0.3rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		font-size: 0.82rem;
		max-width: 13rem;
		flex: none;
	}
	.att img {
		width: 2.6rem;
		height: 2.6rem;
		border-radius: 0.7rem;
		object-fit: cover;
	}
	.att .name {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.att.loading {
		opacity: 0.6;
		animation: breathe 1.6s var(--ease) infinite;
	}
	.att.error {
		border-color: var(--danger);
	}
	.att .x {
		position: absolute;
		right: 0.3rem;
		top: 50%;
		transform: translateY(-50%);
		display: grid;
		place-items: center;
		width: 1.5rem;
		height: 1.5rem;
		border-radius: 50%;
		color: var(--ink-2);
	}
	.att-note {
		margin: 0 0.4rem 0.3rem;
		font-size: 0.82rem;
		color: var(--danger);
	}
	.desktop-chip {
		display: none;
	}
	@media (min-width: 1000px) {
		.app {
			/* Sidebar ends at .6 + 17.8rem. Centre every main element in the remaining space. */
			left: 18.4rem;
			padding: 0;
			--reading-width: clamp(46rem, 72%, 76rem);
		}
		.topbar {
			top: 0.6rem;
			width: calc(100% - 1.2rem);
			max-width: none;
			padding: 0.1rem 0.25rem;
		}
		.topbar .round { width: 2.2rem; height: 2.2rem; }
		/* Keep the reading column and dock on the same available width, including on Windows. */
		.thread { scrollbar-width: none; }
		.thread::-webkit-scrollbar { display: none; }
		.menu {
			visibility: hidden;
		}
		.column {
			width: min(calc(100% - 2rem), var(--reading-width));
			max-width: none;
			padding-top: 4.5rem;
			padding-bottom: 9rem;
		}
		.dock {
			width: min(calc(100% - 2rem), var(--reading-width));
			bottom: 0.6rem;
		}
		.mobile-chip {
			display: none;
		}
		.desktop-chip {
			display: inline-flex;
			background: var(--card);
			color: var(--ink-2);
			border: 0.5px solid var(--line);
		}
		.desktop-chip.on {
			background: var(--tint);
			color: var(--accent-ink);
			border-color: var(--accent);
		}
		.app::before {
			display: none;
		}
	}
</style>
