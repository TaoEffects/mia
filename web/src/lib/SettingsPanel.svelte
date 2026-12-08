<script lang="ts">
	import { fileError, errorText } from './errors';
	import AccountSettings from './AccountSettings.svelte';
	import MemorySettings from './MemorySettings.svelte';
	import FamilySettings from './FamilySettings.svelte';
	import PersonAvatar from './PersonAvatar.svelte';
	// Réglages, in three tabs (bar at the bottom, under the thumb):
	// « moi »: who, colour (when famille.toml lets this person pick), the conversation list, sign out;
	// « mia »: Internet, Réflexion and images, each « avec un bouton » or « automatique », and Tao's extra models;
	// « avancé »: the tools (automatic: nothing to touch), sending files, the mailbox.
	// Each change is saved at once; if the server refuses, the switch goes back and a message says so.
	import { applyTextSize } from './text-size';
	import type { TextSize } from './api';
	import MailSettings from './MailSettings.svelte';
	import BridgeSheet from './BridgeSheet.svelte';
	import WorkspaceShortcuts from './WorkspaceShortcuts.svelte';
	import Icon, { type IconName } from './Icon.svelte';
	import Sheet from './Sheet.svelte';
	import { api, type Feature, type Settings, type SettingsPatch, type User } from './api';
	import type { Texts } from './i18n';

	let {
		open,
		settings,
		user,
		t,
		onChange,
		onClose,
		onLogout,
		onUserChange,
		onGallery = () => {},
		onPapers = () => {},
		onAgent = () => {},
	}: { open: boolean; settings: Settings; user: User; t: Texts; onChange: (s: Settings) => void; onClose: () => void; onLogout: () => void; onUserChange: (u: User) => void; onGallery?: () => void; onPapers?: () => void; onAgent?: () => void } =
		$props();

	type Tab = 'moi' | 'mia' | 'avance';
	const TABS: [Tab, IconName][] = [['moi', 'user'], ['mia', 'mia'], ['avance', 'tools']];
	let tab = $state<Tab>('mia');
	const index = $derived(TABS.findIndex(([key]) => key === tab));
	const ja = $derived(user.locale.toLowerCase().startsWith('ja'));
	let bridgeOpen = $state(false);
	let browserNotice = $state('');
	let browserClearing = $state(false);
	async function clearBrowserProfile() {
		browserClearing = true; browserNotice = '';
		try {
			await api.browserClearProfile();
			browserNotice = ja ? 'ブラウザのデータを消去しました。' : 'Données de navigation effacées.';
		} catch {
			browserNotice = ja ? '消去できませんでした。' : 'Impossible d’effacer les données navigateur.';
		} finally {
			browserClearing = false;
		}
	}
	const TOOL_ICONS: Record<Feature, IconName> = { web: 'web', reflexion: 'spark', images: 'brush', lecture: 'scan', papiers: 'folder', annonces: 'tag', demarches: 'building', pdf: 'file', devis: 'receipt', mail: 'mail', photos: 'camera', files: 'file' };
	let error = $state('');
	let photoInput = $state<HTMLInputElement>();
	let photoBusy = $state(false);
	async function photo(file?: File) {
		if (photoBusy) return;
		photoBusy = true;
		error = '';
		try { onChange(file ? await api.savePhoto(file) : await api.deletePhoto()); }
		catch (e) { error = errorText(fileError(e), ja); }
		finally { photoBusy = false; }
	}
	let sizing = $state(false);
	let previewSize = $state<TextSize | null>(null);
	async function pickSize(size: TextSize) {
		if (sizing) return;
		sizing = true;
		previewSize = size;
		applyTextSize(size);
		const saved = await save({ text_size: size });
		previewSize = null;
		applyTextSize(saved?.text_size ?? settings.text_size);
		sizing = false;
	}
	const TOOLS: Feature[] = ['web', 'reflexion', 'images', 'lecture', 'papiers', 'annonces', 'demarches', 'pdf', 'devis', 'mail', 'photos', 'files'];
	const tools = $derived(TOOLS.filter((f) => f in settings.features));
	const modes = $derived(
		(
			[
				['web', settings.web_mode, 'web_mode'],
				['reflexion', settings.reflexion_mode, 'reflexion_mode'],
				['images', settings.image_mode, 'image_mode'],
			] as const
		).filter(([f]) => settings.features[f]),
	);

	async function save(patch: SettingsPatch, input?: HTMLInputElement) {
		error = '';
		try {
			const saved = await api.saveSettings(patch);
			onChange(saved);
			return saved;
		} catch {
			if (input) input.checked = !input.checked;
			error = t.saveFailed;
		}
	}

	async function pickColour(id: string) {
		await save({ colour: id });
	}

	// Message d'accueil (05/12): one line for the whole day, or one per moment (morning, afternoon, evening).
	// Empty = the usual greeting (famille.toml's, else Mia's own).
	const who = $derived(user.display_name || user.name);
	const SLOT_HOURS = [8, 14, 20];
	const nowSlot = (() => { const h = new Date().getHours(); return h >= 5 && h < 12 ? 0 : h >= 12 && h < 18 ? 1 : 2; })();
	let helloMode = $state<1 | 3>(3);
	let helloDraft = $state(['', '', '']);
	let helloSaved = $state(false);
	const helloKey = $derived(JSON.stringify(settings.hello_custom ?? []));
	$effect(() => {
		const own: string[] = JSON.parse(helloKey); // only when the saved lines change, not at every other setting
		helloMode = own.length === 1 ? 1 : 3;
		helloDraft = [own[0] ?? '', own[1] ?? '', own[2] ?? ''];
	});
	function helloPlaceholder(i: number) {
		const slot = helloMode === 1 ? nowSlot : i;
		const family = settings.hello_family ?? [];
		return (family.length ? family[family.length === 3 ? slot : 0] : '') || t.greeting(who, SLOT_HOURS[slot]);
	}
	const helloPreview = $derived((helloMode === 1 ? helloDraft[0] : helloDraft[nowSlot]).trim() || helloPlaceholder(helloMode === 1 ? 0 : nowSlot));
	async function saveHello(lines?: string[]) {
		const value = lines ?? (helloMode === 1 ? [helloDraft[0]] : [...helloDraft]).map((l) => l.trim());
		const saved = await save({ hello: value.some(Boolean) ? value : [] });
		if (saved) { helloSaved = true; setTimeout(() => (helloSaved = false), 1600); }
	}
</script>

<Sheet {open} full centered label={t.settings} {onClose}>
	<div class="body">
	<header>
		<h2 class="serif">{t.settings.toLowerCase()}</h2>
		<button class="round" onclick={onClose} aria-label={t.close}><Icon name="x" /></button>
	</header>

	<div class="pages">
		<div class="track" style:transform={`translateX(-${index * 100 / 3}%)`}>
			{#each TABS as [page] (page)}
			<section inert={tab !== page} aria-hidden={tab !== page} class:active={tab === page}>
				{#if page === 'moi'}
					<h3>{t.personal.profile}</h3>
					<div class="card who">
						<PersonAvatar name={user.display_name || user.name} src={settings?.avatar ?? user.avatar} />
						<span><strong>{user.display_name || user.name}</strong></span>
					</div>
					<div class="choice photo-actions">
						<input class="photo-picker" bind:this={photoInput} type="file" accept="image/jpeg,image/png,image/webp,image/gif" aria-label={t.personal.photo} onchange={(e) => { const file = e.currentTarget.files?.[0]; if (file) photo(file); e.currentTarget.value = ''; }} />
						<button class="option" disabled={photoBusy} onclick={() => photoInput?.click()}>{t.personal.photo}</button>
						{#if settings.avatar}<button class="option" disabled={photoBusy} onclick={() => photo()}>{t.personal.remove}</button>{/if}
					</div>
					<AccountSettings {user} {onUserChange} />
					<MemorySettings visible={open && tab === 'moi'} {ja} />
					<h3>{t.look.hello}</h3>
					<div class="hello">
						<p class="note">{t.look.helloHint}</p>
						<div class="seg" role="group" aria-label={t.look.hello} style:--index={helloMode === 1 ? 0 : 1}>
							<span class="thumb"></span>
							<button class:on={helloMode === 1} aria-pressed={helloMode === 1} onclick={() => (helloMode = 1)}>{t.look.helloModes.one}</button>
							<button class:on={helloMode === 3} aria-pressed={helloMode === 3} onclick={() => (helloMode = 3)}>{t.look.helloModes.day}</button>
						</div>
						{#each { length: helloMode } as _, i (i)}
							<label class="hello-line">
								<span>{helloMode === 1 ? t.look.helloAllDay : t.look.helloSlots[i]}</span>
								<input bind:value={helloDraft[i]} maxlength="60" placeholder={helloPlaceholder(i)} onkeydown={(e) => e.key === 'Enter' && saveHello()} />
							</label>
						{/each}
						<div class="hello-preview"><small>{t.look.helloPreview}</small><span class="serif">{helloPreview}</span></div>
						<div class="hello-actions">
							<button class="option save-hello" class:on={helloSaved} onclick={() => saveHello()}>{helloSaved ? t.look.helloSaved : t.look.helloSave}</button>
							{#if settings.hello_custom?.length}<button class="link" onclick={() => saveHello([])}>{t.look.helloReset}</button>{/if}
						</div>
					</div>
					<h3>{t.personal.appearance}</h3>
					<div class="choice" aria-label={t.personal.theme}>
						{#each ['auto', 'light', 'dark'] as const as theme (theme)}
							<button class="option" class:on={settings.theme === theme} aria-pressed={settings.theme === theme} onclick={() => save({ theme })}>{t.personal.themes[theme]}</button>
						{/each}
					</div>
					{#if settings.colours.length}
						<h3>{t.colourTitle}</h3>
						<button class="option default-colour" class:on={!settings.colour} aria-pressed={!settings.colour} onclick={() => pickColour('')}>{t.personal.defaultColour}</button>
						<div class="swatches">
							{#each settings.colours as c (c.id)}
								<button
									class="swatch"
									class:on={(settings.colour || '') === c.id}
									style="--c:{c.fill}"
									onclick={() => pickColour(c.id)}
									aria-pressed={settings.colour === c.id}
								>
									<span class="dot"></span><small>{t.colourNames[c.id] ?? c.id}</small>
								</button>
							{/each}
						</div>
					{/if}
					<h3>{t.personal.comfort}</h3>
					<div class="card list">
						{#each ['reduced_motion', 'copy_buttons'] as const as key (key)}
							<label class="row">
								<span class="text"><strong>{key === 'reduced_motion' ? t.personal.motion : t.personal.copy}</strong><small>{key === 'reduced_motion' ? t.personal.motionHint : t.personal.copyHint}</small></span>
								<input type="checkbox" role="switch" checked={settings[key]} onchange={(e) => save({ [key]: e.currentTarget.checked }, e.currentTarget)} />
							</label>
						{/each}
					</div>
					<h3>{t.textSizeTitle}</h3>
					<div class="choice sizes">
						{#each ['normal', 'grand', 'tres-grand'] as const as size (size)}
							<button class="option" class:on={(previewSize ?? settings.text_size) === size} disabled={sizing} onclick={() => pickSize(size)} aria-pressed={(previewSize ?? settings.text_size) === size}>{t.textSizes[size]}</button>
						{/each}
					</div>
					<p class="preview serif">{t.textSizePreview}</p>
					<h3>{t.listTitle}</h3>
					<div class="choice">
						{#each ['groups', 'flat'] as const as style (style)}
							<button class="option" class:on={settings.list_style === style} onclick={() => save({ list_style: style })} aria-pressed={settings.list_style === style}>
								<strong>{t.listStyles[style][0]}</strong><small>{t.listStyles[style][1]}</small>
							</button>
						{/each}
					</div>
					<button class="leave" onclick={onLogout}><Icon name="logout" /> {t.logout.toLowerCase()}</button>
				{:else if page === 'mia'}
					{#each modes as [feature, mode, key] (feature)}
						<h3><Icon name={TOOL_ICONS[feature]} size={1} />{t.modeTitles[feature]}</h3>
						<div class="choice">
							{#each ['button', 'auto'] as const as m (m)}
								<button class="option" class:on={mode === m} onclick={() => save({ [key]: m } as SettingsPatch)} aria-pressed={mode === m}>
									<span class="mode-icon"><Icon name={m === 'button' ? 'tap' : 'spark'} size={1.6} /></span>
									{#if mode === m}<span class="selected"><Icon name="check" size={0.85} /></span>{/if}
									<strong>{t.modes[feature][m][0]}</strong><small>{t.modes[feature][m][1]}</small>
								</button>
							{/each}
						</div>
					{/each}
					{#if settings.extra_models.length}
						<h3>{t.extraModels}</h3>
						<div class="card list">
							{#each settings.extra_models as m (m.id)}
								<label class="row">
									<span class="text"><strong class="serif">{m.name}</strong><small>{ja ? m.about_ja : m.about}</small></span>
									<input type="checkbox" role="switch" checked={m.on} onchange={(e) => save({ extra_models: { [m.id]: e.currentTarget.checked } }, e.currentTarget)} />
								</label>
							{/each}
						</div>
					{/if}
					<WorkspaceShortcuts {settings} {t} {ja} {onChange} {onGallery} {onPapers} {onAgent} />
					<h3>{ja ? 'インタラクティブブラウザ・Mia.bridge' : 'Navigateur interactif & Mia.bridge'}</h3>
					<div class="card list">
						<label class="row">
							<span class="tool-icon"><Icon name="web" /></span>
							<span class="text">
								<strong>{ja ? 'インタラクティブブラウザ' : 'navigateur interactif'}</strong>
								<small>{ja ? '動的サイトやフォーム操作に分離ブラウザを使う。' : 'permet à Mia de naviguer sur un site dynamique dans un profil isolé.'}</small>
							</span>
							<input type="checkbox" role="switch" checked={settings.browser_enabled !== false} onchange={(e) => save({ browser_enabled: e.currentTarget.checked }, e.currentTarget)} />
						</label>
					</div>
					<div class="choice" style="margin-top:.55rem">
						<button class="option" onclick={() => (bridgeOpen = true)}>{ja ? 'Mia.bridge (Mac / Windows)' : 'Mia.bridge (Mac / Windows)'}</button>
						<button class="option" disabled={browserClearing} onclick={clearBrowserProfile}>{ja ? 'ブラウザデータを消去' : 'Effacer les données navigateur'}</button>
					</div>
					{#if browserNotice}<p class="note" role="status">{browserNotice}</p>{/if}
				{:else}
					{#if user.role === 'admin'}<FamilySettings {user} visible={open && tab === 'avance'} />{/if}
					<p class="note">{t.toolsAuto}</p>
					<h3>{t.toolsTitle}</h3>
					<div class="card list">
						{#each tools as f (f)}
							<label class="row">
								<span class="tool-icon"><Icon name={TOOL_ICONS[f]} /></span>
								<span class="text"><strong>{t.features[f][0].toLowerCase()}</strong><small>{t.features[f][1]}</small></span>
								<input type="checkbox" role="switch" checked={settings.features[f]} onchange={(e) => save({ features: { [f]: e.currentTarget.checked } }, e.currentTarget)} />
							</label>
						{/each}
					</div>
					{#if settings.mail}<MailSettings value={settings.mail} {t} {onChange} />{/if}
				{/if}
				{#if error && tab === page}<p class="error" role="alert">{error}</p>{/if}
			</section>
			{/each}
		</div>
	</div>

	<nav class="tabs glass" aria-label={t.settings} style:--index={index}>
		<div class="tab-track"><span class="pill"></span></div>
		{#each TABS as [key, icon] (key)}
			<button class:on={tab === key} onclick={() => (tab = key)} aria-pressed={tab === key}>
				<Icon name={icon} /><span>{t.tabs[key]}</span>
			</button>
		{/each}
	</nav>
	</div>
</Sheet>
<BridgeSheet open={bridgeOpen} {ja} onClose={() => (bridgeOpen = false)} />

<style>
	.photo-actions { margin: .6rem 0; }
	.photo-picker { display: none; }
	.default-colour { margin-bottom: 1rem; }

	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 0.8rem 0.4rem 1.3rem;
	}
	h2 {
		margin: 0;
		font-weight: 500;
		font-size: 1.9rem;
		overflow-wrap: anywhere;
	}
	.pages {
		flex: 1;
		min-height: 0;
		overflow: hidden;
	}
	.track {
		display: flex;
		width: 300%;
		height: 100%;
		transition: transform .55s cubic-bezier(.32,.72,0,1);
	}
	section {
		scrollbar-width: none;
		flex: 0 0 calc(100% / 3);
		min-width: 0;
		height: 100%;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: 1.2rem 1.1rem 8rem;
		-webkit-mask-image: linear-gradient(to bottom, transparent, #000 1.2rem, #000 calc(100% - 5rem), transparent);
		mask-image: linear-gradient(to bottom, transparent, #000 1.2rem, #000 calc(100% - 5rem), transparent);
		opacity: .4;
		transition: opacity .55s var(--ease-out);
	}
	section::-webkit-scrollbar { display: none; }
	.preview { font-size: 1.5rem; margin: 1rem .3rem; overflow-wrap: anywhere; }
	.choice.sizes { grid-template-columns: repeat(auto-fit, minmax(min(100%, 6rem), 1fr)); }
	section.active {
		opacity: 1;
	}
	h3 {
		display: flex;
		align-items: center;
		gap: .4rem;
		margin: 1.4rem 0.3rem 0.6rem;
		font-size: 0.78rem;
		font-weight: 500;
		letter-spacing: 0.06em;
		color: var(--ink-3);
	}
	.card {
		background: var(--card);
		border: 0.5px solid var(--line);
		border-radius: 1.3rem;
	}
	.who {
		display: flex;
		align-items: center;
		gap: 0.9rem;
		padding: 1rem;
		margin-top: 0.4rem;
	}
	.who > span { min-width: 0; overflow-wrap: anywhere; }
	.who strong,
	.text strong,
	.option strong {
		display: block;
		font-weight: 500;
	}
	.text small,
	.option small {
		display: block;
		color: var(--ink-2);
		font-size: 0.82rem;
		margin-top: 0.15rem;
	}
	.swatches {
		display: flex;
		flex-wrap: wrap;
		gap: 0.9rem;
		padding: 0 0.3rem;
	}
	.swatch {
		display: grid;
		justify-items: center;
		gap: 0.35rem;
		padding: 0;
		color: var(--ink-2);
		font-size: 0.78rem;
	}
	.swatch .dot {
		width: 2.6rem;
		height: 2.6rem;
		border-radius: 50%;
		background: var(--c);
		box-shadow: 0 0 0 0 transparent;
		transition: box-shadow 0.45s var(--spring), transform 0.45s var(--spring);
	}
	.swatch.on .dot {
		box-shadow: 0 0 0 3px var(--paper), 0 0 0 5px var(--c);
		transform: scale(1.05);
	}
	.swatch.on {
		color: var(--ink);
	}
	.choice {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr));
		gap: 0.6rem;
	}
	.option {
		position: relative;
		text-align: left;
		padding: 1rem 1.05rem;
		border-radius: 1.3rem;
		background: var(--card);
		border: 1.5px solid var(--line);
		transition: background-color 0.45s var(--ease), border-color 0.45s var(--ease), transform 0.35s var(--ease);
	}
	.option.on {
		background: var(--card);
		border-color: var(--accent);
	}
	.option.on strong {
		color: var(--accent-ink);
	}
	.mode-icon {
		display: block;
		margin-bottom: .7rem;
		color: var(--accent-ink);
	}
	.selected {
		position: absolute;
		top: .7rem;
		right: .7rem;
		width: 1.3rem;
		height: 1.3rem;
		display: grid;
		place-items: center;
		border-radius: 50%;
		background: var(--fill);
		color: var(--on-fill);
		animation: selected-pop .45s var(--spring);
	}
	@keyframes selected-pop {
		from {
			transform: scale(.6);
		}
		to {
			transform: scale(1);
		}
	}
	.tool-icon {
		display: grid;
		place-items: center;
		width: 2.2rem;
		height: 2.2rem;
		flex: none;
		border-radius: 50%;
		background: var(--tint);
		color: var(--accent-ink);
	}
	.text .serif {
		font-size: 1.2rem;
	}
	.leave {
		margin: 2rem auto 0;
		display: flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.7rem 1.2rem;
		color: var(--danger);
		border-radius: 1rem;
	}
	.note {
		margin: 0.6rem 0.3rem 0;
		color: var(--ink-2);
		font-size: 0.9rem;
		line-height: 1.45;
	}
	.list {
		padding: 0.2rem 0;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 0.8rem;
		padding: 0.75rem 1rem;
	}
	.row + .row {
		border-top: 0.5px solid var(--line);
	}
	.text {
		overflow-wrap: anywhere;
		flex: 1;
		min-width: 0;
	}
	.row input {
		appearance: none;
		position: relative;
		width: 2.9rem;
		height: 1.75rem;
		border-radius: 1rem;
		background: color-mix(in oklab, var(--ink) 16%, transparent);
		transition: background-color 0.45s var(--ease);
		cursor: pointer;
		flex: none;
	}
	.row input::after {
		content: '';
		position: absolute;
		top: 0.2rem;
		left: 0.2rem;
		width: 1.35rem;
		height: 1.35rem;
		border-radius: 50%;
		background: #fff;
		box-shadow: 0 2px 6px rgb(0 0 0 / 0.18);
		transition: transform 0.45s var(--spring);
	}
	.row input:checked {
		background: var(--fill);
	}
	.row input:checked::after {
		transform: translateX(1.15rem);
	}
	.error {
		color: var(--danger);
		margin: 1rem 0.3rem;
	}
	.tabs {
		position: absolute;
		left: 50%;
		/* .sheet has a 0.5px border: measure the gap from its outer edge. */
		bottom: calc(var(--tab-edge) - 0.5px);
		transform: translateX(-50%);
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		width: calc(100% - 2 * var(--tab-edge) + 1px);
		background: var(--glass-strong);
		padding: 0.3rem;
		border-radius: var(--tab-corner);
	}
	.tab-track {
		position: absolute;
		inset: .3rem;
		pointer-events: none;
	}
	.pill {
		display: block;
		width: calc(100% / 3);
		height: 100%;
		border-radius: max(0px, calc(var(--tab-corner) - 0.3rem - 0.5px));
		background: var(--tint);
		transform: translateX(calc(var(--index) * 100%));
		transition: transform .5s var(--spring);
	}
	.tabs button {
		position: relative;
		display: grid;
		justify-items: center;
		gap: 0.15rem;
		min-width: 0;
		padding: 0.5rem 0.9rem 0.45rem;
		border-radius: max(0px, calc(var(--tab-corner) - 0.3rem - 0.5px));
		font-size: 0.75rem;
		color: var(--ink-2);
	}
	.tabs button.on {
		color: var(--accent-ink);
	}
	/* keyboard open on a phone: the tabs would float over the title (small iPhone SE screen); they come back with it closed */
	@media (max-width: 999px) {
		:global(:root[data-keyboard]) .tabs { display: none; }
	}
	/* message d'accueil */
	.body { display: contents; }
	.hello .note { margin: 0 0.3rem 0.8rem; font-size: 0.85rem; }
	.seg {
		position: relative;
		display: inline-grid;
		grid-template-columns: 1fr 1fr;
		padding: 3px;
		margin: 0 0 0.7rem;
		border-radius: 1.2rem;
		background: color-mix(in oklab, var(--ink) 7%, transparent);
	}
	.seg .thumb {
		position: absolute;
		top: 3px;
		bottom: 3px;
		left: 3px;
		width: calc(50% - 3px);
		border-radius: 1rem;
		background: var(--surface);
		box-shadow: 0 1px 3px rgb(0 0 0 / 0.15);
		transform: translateX(calc(var(--index) * 100%));
		transition: transform 0.5s var(--spring);
	}
	.seg button { position: relative; z-index: 1; padding: 0.45rem 0.9rem; border-radius: 1rem; font-size: 0.85rem; color: var(--ink-2); }
	.seg button.on { color: var(--ink); }
	.hello-line { display: grid; grid-template-columns: 6.5rem 1fr; align-items: center; gap: 0.8rem; padding: 0.25rem 0.3rem; font-size: 0.88rem; color: var(--ink-2); }
	.hello-line input {
		min-width: 0;
		height: 2.5rem;
		padding: 0 0.9rem;
		border: 0.5px solid var(--line);
		border-radius: 1.2rem;
		background: var(--card);
		color: var(--ink);
		font: inherit;
		outline: 0;
		transition: box-shadow 0.25s, border-color 0.25s;
	}
	.hello-line input:focus { border-color: color-mix(in oklab, var(--accent) 50%, var(--line)); box-shadow: 0 0 0 4px var(--tint); }
	.hello-line input::placeholder { color: var(--ink-3); }
	.hello-preview {
		position: relative;
		margin: 0.8rem 0 0.7rem;
		padding: 1.6rem 1rem 1.1rem;
		border-radius: 1.3rem;
		text-align: center;
		background: color-mix(in oklab, var(--ink) 4%, transparent);
	}
	.hello-preview small { position: absolute; top: 0.55rem; left: 0.9rem; font-size: 0.7rem; color: var(--ink-3); }
	.hello-preview .serif { font-size: 1.6rem; overflow-wrap: anywhere; }
	.hello-actions { display: flex; align-items: center; gap: 0.8rem; }
	.save-hello { padding: 0.6rem 1.2rem; text-align: center; }

	/* ------------------------------------------------------------------ PC (05/12): rubriques en colonne à gauche,
	   réglages en lignes, lentilles de verre qui glissent (la maquette validée) */
	@media (min-width: 1000px) {
		.body {
			display: grid;
			flex: 1;
			min-height: 0;
			grid-template-columns: 13rem 1fr;
			grid-template-rows: auto 1fr;
		}
		header { grid-column: 1; grid-row: 1; padding: 1.3rem 1.2rem 0.8rem 1.4rem; border-right: 1px solid var(--line); }
		header .round { position: absolute; z-index: 3; top: 0.9rem; right: 0.9rem; }
		h2 { font-size: 1.5rem; font-weight: 400; }
		.tabs {
			position: relative;
			grid-column: 1;
			grid-row: 2;
			left: auto;
			bottom: auto;
			transform: none;
			display: flex;
			flex-direction: column;
			align-self: stretch;
			width: auto;
			padding: 0 0.6rem;
			border: 0;
			border-right: 1px solid var(--line);
			border-radius: 0;
			background: none !important; /* not the phone's glass bar (.tabs.glass in app.css) */
			box-shadow: none;
		}
		.tab-track { inset: 0 0.6rem auto; height: calc(3 * 2.5rem); }
		.pill { height: calc(100% / 3); width: 100%; border-radius: 1.25rem; background: var(--lens); box-shadow: var(--lens-shadow); transform: translateY(calc(var(--index) * 100%)); transition: transform 0.55s var(--spring-soft); }
		.tabs button { display: flex; align-items: center; gap: 0.65rem; height: 2.5rem; padding: 0 0.8rem; border-radius: 1.25rem; font-size: 0.88rem; }
		.tabs button.on { color: var(--ink); }
		.tabs button:active:not(:disabled) { transform: none; }
		.pages { grid-column: 2; grid-row: 1 / 3; }
		.track { display: block; width: 100%; transform: none !important; transition: none; }
		section { display: none; height: 100%; padding: 1.6rem 2rem 2.5rem; opacity: 1; -webkit-mask-image: none; mask-image: none; }
		section.active { display: block; animation: pane-in 0.4s var(--ease-out) both; }
		h3 { margin: 1.7rem 0 0.5rem; letter-spacing: 0; font-size: 0.76rem; }
		section > h3:first-child { margin-top: 0; }
		.card { background: none; border: 0; border-radius: 0; }
		.who { padding: 0.4rem 0; }
		.list { padding: 0; }
		.row { padding: 0.8rem 0; }
		.option { background: color-mix(in oklab, var(--ink) 5%, transparent); border: 0; border-radius: 1.25rem; transition: background-color 0.25s, box-shadow 0.25s, transform 0.35s var(--spring-soft); }
		.option:hover:not(:disabled) { background: var(--hover-lens); }
		.option.on { background: var(--lens); box-shadow: var(--lens-shadow); }
		.seg .thumb { background: var(--lens); box-shadow: var(--lens-shadow); transition: transform 0.55s var(--spring-soft); }
		.hello-line input { background: color-mix(in oklab, var(--ink) 6%, transparent); border-color: transparent; }
		.hello-line input:focus { background: var(--lens); box-shadow: var(--lens-shadow), 0 0 0 4px color-mix(in oklab, var(--accent) 16%, transparent); border-color: transparent; }
		/* the switch's knob stretches while pressed */
		.row input::after { transition: transform 0.5s var(--spring-soft), width 0.3s var(--spring-soft); }
		.row input:active::after { width: 1.75rem; }
		.row input:checked:active::after { transform: translateX(0.75rem); }
		.leave { margin-left: 0; }
	}
	@keyframes pane-in { from { opacity: 0; transform: translateY(8px); } }
</style>
