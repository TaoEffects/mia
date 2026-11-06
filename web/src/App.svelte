<script lang="ts">
	import { applyAppearance, updateThemeMeta } from './lib/appearance';
	import { applyTextSize } from './lib/text-size';
	import { api, type User } from './lib/api';
	import AccountSettings from './lib/AccountSettings.svelte';
	import Chat from './lib/Chat.svelte';
	import { textsFor } from './lib/i18n';
	import Login from './lib/Login.svelte';
	import PwaUpdate from './lib/PwaUpdate.svelte';

	let user = $state<User | null>(null);
	let ready = $state(false);
	// Before sign-in the device language decides (a phone set to Japanese gets the Japanese login).
	const locale = $derived(user?.locale ?? navigator.language);
	const t = $derived(textsFor(locale));

	api
		.me()
		.then(identify)
		.catch(() => {})
		.finally(() => (ready = true));

	async function logoutForced() {
		try { await api.logout(); }
		finally { applyTextSize(); applyAppearance(); user = null; }
	}

	function identify(u: User) {
		applyTextSize(u.text_size);
		applyAppearance(u);
		user = u;
	}

	$effect(() => {
		const media = matchMedia('(prefers-color-scheme: dark)');
		const update = () => updateThemeMeta();
		media.addEventListener('change', update);
		return () => media.removeEventListener('change', update);
	});

	$effect(() => {
		document.documentElement.lang = locale.toLowerCase().startsWith('ja') ? 'ja' : 'fr';
	});
	// The person's colours (famille.toml); back to the default ones on the sign-in screen.
	$effect(() => {
		const root = document.documentElement.style;
		const colours: [string, string | undefined][] = [
			['--accent', user?.color],
			['--fill', user?.fill],
			['--on-fill', user?.on_color],
		];
		for (const [name, value] of colours) value ? root.setProperty(name, value) : root.removeProperty(name);
	});
</script>

<PwaUpdate {locale} />

{#if ready}
	{#if user}
		{#if user.must_change_password}
			<main class="password-gate">
				<h1 class="serif">mia</h1>
				<AccountSettings {user} forced onUserChange={identify} />
				<button onclick={() => logoutForced().catch(() => {})}>{t.logout}</button>
			</main>
		{:else}
			<Chat onUserChange={identify} {user} {t} onLogout={() => { applyTextSize(); applyAppearance(); user = null; }} />
		{/if}
	{:else}
		<Login {t} onLogin={identify} />
	{/if}
{/if}

<style>
.password-gate { min-height: var(--screen-h, 100dvh); width: min(100%, 30rem); margin: auto; padding: 2rem 1rem; }
.password-gate h1 { text-align: center; font-weight: 400; }
</style>
