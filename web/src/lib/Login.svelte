<script lang="ts">
	import { onMount } from 'svelte';
	import { api, ApiError, type User } from './api';
	import type { Texts } from './i18n';

	let { t, onLogin }: { t: Texts; onLogin: (u: User) => void } = $props();
	let login = $state('');
	let password = $state('');
	let error = $state('');
	let busy = $state(false);

	onMount(() => {
		const root = document.documentElement;
		root.setAttribute('data-login-scroll', '');
		return () => {
			root.removeAttribute('data-login-scroll');
			window.scrollTo(0, 0);
		};
	});

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = '';
		try {
			onLogin(await api.login(login, password));
		} catch (err) {
			error = err instanceof ApiError && err.status === 401 ? t.wrongLogin : err instanceof ApiError && err.status === 429 ? t.loginLimited : t.offline;
		} finally {
			busy = false;
		}
	}
</script>

<!-- Lot 8 (Tao, 05/11): just « mia », « prénom », « mot de passe », in the paper-and-glass style. -->
<main class="login">
	<h1 class="serif">mia</h1>
	<form class="card glass" onsubmit={submit}>
		<label>
			<span>{t.firstNameLabel}</span>
			<input bind:value={login} autocomplete="username" autocapitalize="none" spellcheck="false" required />
		</label>
		<label>
			<span>{t.passwordLabel}</span>
			<input bind:value={password} type="password" autocomplete="current-password" required />
		</label>
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<button class="primary" disabled={busy}>{t.enter}</button>
	</form>
</main>

<style>
	.login {
		--login-keyboard-space: 0px;
		/* Extend the scroll range below the form without recentering it during native focus scroll. */
		min-height: calc(var(--screen-h, 100dvh) + var(--login-keyboard-space));
		display: grid;
		place-content: center;
		justify-items: center;
		gap: 2rem;
		padding: env(safe-area-inset-top) var(--edge) calc(env(safe-area-inset-bottom) + var(--login-keyboard-space));
	}
	:global(html[data-keyboard]) .login {
		--login-keyboard-space: var(--kb);
	}
	h1 {
		margin: 0;
		font-weight: 400;
		font-size: 4.2rem;
		letter-spacing: -0.02em;
		animation: rise 0.9s var(--ease-out) both;
	}
	.card {
		width: min(22rem, calc(100vw - 2 * var(--edge)));
		display: grid;
		gap: 0.9rem;
		padding: 1.2rem;
		border-radius: var(--corner);
		background: var(--glass-strong);
		animation: rise 0.9s 0.12s var(--ease-out) both;
	}
	label {
		display: grid;
		gap: 0.35rem;
	}
	label span {
		font-size: 0.8rem;
		color: var(--ink-2);
		padding-left: 0.4rem;
	}
	input {
		font: inherit;
		font-size: 1.05rem;
		color: var(--ink);
		background: var(--card);
		border: 0.5px solid var(--line);
		border-radius: calc(var(--corner) - 1.2rem + 0.2rem);
		padding: 0.8rem 1rem;
		outline: none;
		transition: border-color 0.4s var(--ease), box-shadow 0.4s var(--ease);
	}
	input:focus {
		border-color: color-mix(in oklab, var(--accent) 50%, transparent);
		box-shadow: 0 0 0 4px var(--tint);
	}
	.primary {
		margin-top: 0.3rem;
		padding: 0.95rem;
		border-radius: calc(var(--corner) - 1.2rem + 0.2rem);
		font-weight: 500;
	}
	.error {
		margin: 0;
		color: var(--danger);
		font-size: 0.9rem;
		text-align: center;
	}
</style>
