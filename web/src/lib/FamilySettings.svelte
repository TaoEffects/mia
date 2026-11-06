<script lang="ts">
	import { untrack } from 'svelte';
	import { api, ApiError, type Account, type User, type NewAccount } from './api';
	import './account.css';
	let { user, visible }: { user: User; visible: boolean } = $props();
	const ja = $derived(user.locale.startsWith('ja'));
	let accounts = $state<Account[]>([]);
	let loaded = $state(false);
	let busy = $state(false);
	let error = $state('');
	let done = $state('');
	let login = $state('');
	let name = $state('');
	let locale = $state<'fr' | 'ja'>('fr');
	let password = $state('');
	let confirmation = $state('');
	let mustChange = $state(true);
	async function act(operation: () => Promise<Account[]>) {
		if (busy) return;
		busy = true; error = ''; done = '';
		try { accounts = await operation(); loaded = true; return true; }
		catch (e) {
			error = e instanceof ApiError && e.status === 409 ? (ja ? '同じ名前が使われているか、このアカウントは無効にできません。' : 'ce prénom est déjà utilisé, ou ce compte ne peut pas être désactivé.')
				: e instanceof ApiError && e.status === 422 ? (ja ? '入力内容を確認してね。名前は1〜40文字、パスワードは一致する空でない72バイト以内です。' : 'vérifie les champs : prénom sans espaces, nom de 1 à 40 caractères, mots de passe identiques, non vides et de 72 octets maximum.')
				: (ja ? '変更できませんでした。もう一度試してね。' : 'impossible de terminer. réessaie dans un instant.');
		} finally { busy = false; }
	}
	$effect(() => { if (visible) untrack(() => { loaded = false; void act(api.accounts); }); });
	async function add() {
		const body: NewAccount = { login, display_name: name, locale, password, confirmation, must_change_password: mustChange };
		if (await act(() => api.addAccount(body))) {
			login = ''; name = ''; password = ''; confirmation = ''; mustChange = true;
			done = ja ? 'アカウントを追加しました。' : 'la personne a été ajoutée.';
		}
	}
</script>

<h3 class="account-title">{ja ? '家族' : 'famille'}</h3>
{#if loaded}
	<ul class="account-list">
		{#each accounts as account (account.id)}
			<li>
				<strong>{account.display_name}</strong>
				<small>{account.login} · {account.role === 'admin' ? (ja ? '管理者' : 'administrateur') : (ja ? 'メンバー' : 'personne')}{!account.active ? (ja ? ' · 無効' : ' · désactivé') : ''}</small>
				<small>{ja ? '最終ログイン：' : 'dernière connexion : '}{account.last_login ? new Date(account.last_login * 1000).toLocaleString(ja ? 'ja-JP' : 'fr-FR') : (ja ? 'まだありません' : 'aucune connexion enregistrée')}</small>
				{#if account.id !== user.id}
					<button disabled={busy || (account.active && account.role === 'admin' && accounts.filter(a => a.active && a.role === 'admin').length <= 1)} onclick={() => act(() => api.setAccountActive(account.id, !account.active))}>{account.active ? (ja ? '無効にする' : 'désactiver') : (ja ? '再有効化' : 'réactiver')}</button>
				{/if}
			</li>
		{/each}
	</ul>
{/if}
<details class="account-password">
	<summary>{ja ? 'メンバーを追加' : 'ajouter une personne'}</summary>
	<form class="account-form" onsubmit={(e) => { e.preventDefault(); add(); }}>
		<label>{ja ? 'ログイン名' : 'prénom (identifiant de connexion)'}<input bind:value={login} required maxlength="40" autocomplete="off" autocapitalize="none" spellcheck="false" /></label>
		<label>{ja ? '表示名' : 'nom affiché'}<input bind:value={name} required maxlength="40" /></label>
		<label>{ja ? '言語' : 'langue'}<select bind:value={locale}><option value="fr">français</option><option value="ja">日本語</option></select></label>
		<label>{ja ? '初期パスワード' : 'mot de passe initial'}<input bind:value={password} type="password" required autocomplete="new-password" /></label>
		<label>{ja ? 'もう一度' : 'encore une fois'}<input bind:value={confirmation} type="password" required autocomplete="new-password" /></label>
		<label class="account-checkbox"><input type="checkbox" bind:checked={mustChange} />{ja ? '初回ログイン時にパスワードを変更する' : 'devra le changer à la première connexion'}</label>
		<button disabled={busy} type="submit">{ja ? '追加' : 'ajouter'}</button>
	</form>
</details>
{#if error}<p class="account-error" role="alert">{error}</p>{/if}
{#if done}<p class="account-hint" role="status">{done}</p>{/if}
