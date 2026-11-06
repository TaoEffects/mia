<script lang="ts">
	import { fileError, errorText } from './errors';
	import AccountSettings from './AccountSettings.svelte';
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
	}: { open: boolean; settings: Settings; user: User; t: Texts; onChange: (s: Settings) => void; onClose: () => void; onLogout: () => void; onUserChange: (u: User) => void } =
		$props();

	type Tab = 'moi' | 'mia' | 'avance';
	const TABS: [Tab, IconName][] = [['moi', 'user'], ['mia', 'mia'], ['avance', 'tools']];
	let tab = $state<Tab>('mia');
	const index = $derived(TABS.findIndex(([key]) => key === tab));
	const ja = $derived(user.locale.toLowerCase().startsWith('ja'));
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
</script>

<Sheet {open} full centered label={t.settings} {onClose}>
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

	<nav class="tabs glass" aria-label={t.settings}>
		<div class="tab-track"><span class="pill" style:transform={`translateX(${index * 100}%)`}></span></div>
		{#each TABS as [key, icon] (key)}
			<button class:on={tab === key} onclick={() => (tab = key)} aria-pressed={tab === key}>
				<Icon name={icon} /><span>{t.tabs[key]}</span>
			</button>
		{/each}
	</nav>
</Sheet>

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
	@media (min-width: 1000px) {
		header { padding-left: 1.1rem; }
		h3 { margin-left: 0; margin-right: 0; }
	}
</style>
