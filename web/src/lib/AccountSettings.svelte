<script lang="ts">
	import { api, ApiError, type User } from './api';
	import './account.css';
	let { user, forced = false, onUserChange }: { user: User; forced?: boolean; onUserChange: (u: User) => void } = $props();
	const ja = $derived(user.locale.startsWith('ja'));
	let name = $state('');
	let current = $state('');
	let password = $state('');
	let confirmation = $state('');
	let busy = $state(false);
	let error = $state('');
	let done = $state('');
	$effect(() => { name = user.display_name || user.name; });

	async function save(kind: 'name' | 'password') {
		if (busy) return;
		busy = true; error = ''; done = '';
		try {
			if (kind === 'password' && (!password || password !== confirmation)) {
				error = ja ? '空でない新しいパスワードを同じ内容で2回入力してね。' : 'saisis deux fois le même nouveau mot de passe non vide.';
				return;
			}
			onUserChange(kind === 'name' ? await api.changeName(name) : await api.changePassword(current, password, confirmation));
			if (kind === 'password') { current = ''; password = ''; confirmation = ''; }
			done = ja ? '保存しました。' : 'c’est enregistré.';
		} catch (e) {
			error = e instanceof ApiError && e.status === 429 ? (ja ? '少し待ってから試してね。' : 'patiente quelques secondes avant de réessayer.')
				: e instanceof ApiError && e.status === 400 ? (ja ? '現在のパスワードが違います。' : 'le mot de passe actuel est incorrect.')
				: e instanceof ApiError && e.status === 422 ? (ja ? '名前は1〜40文字。新しいパスワードは現在と異なるものを、空でなく72バイト以内で入力してね。' : 'nom : 1 à 40 caractères sans caractères de contrôle. nouveau mot de passe : différent de l’actuel, non vide, 72 octets maximum.')
				: (ja ? '保存できませんでした。接続を確認して、もう一度試してね。' : 'impossible d’enregistrer. vérifie la connexion et réessaie.');
		} finally { busy = false; }
	}
</script>

<h3 class="account-title">{ja ? 'アカウント' : 'compte'}</h3>
{#if forced}<p class="account-hint">{ja ? 'まず、自分だけの新しいパスワードを選んでね。' : 'avant de continuer, choisis ton propre mot de passe.'}</p>{/if}
{#if !forced}
	<form class="account-form" onsubmit={(e) => { e.preventDefault(); save('name'); }}>
		<label>{ja ? '表示名' : 'nom affiché'}<input bind:value={name} required minlength="1" maxlength="40" autocomplete="nickname" /></label>
		<button disabled={busy} type="submit">{ja ? '保存' : 'enregistrer'}</button>
	</form>
{/if}
<details class="account-password" open={forced}>
	<summary>{ja ? 'パスワードを変更' : 'changer mon mot de passe'}</summary>
	<form class="account-form" onsubmit={(e) => { e.preventDefault(); save('password'); }}>
		<label>{ja ? '現在のパスワード' : 'mot de passe actuel'}<input bind:value={current} type="password" required autocomplete="current-password" /></label>
		<label>{ja ? '新しいパスワード' : 'nouveau mot de passe'}<input bind:value={password} type="password" required autocomplete="new-password" /></label>
		<label>{ja ? 'もう一度' : 'encore une fois'}<input bind:value={confirmation} type="password" required autocomplete="new-password" /></label>
		<p class="account-hint">{ja ? 'ほかの端末のセッションは終了します。' : 'les sessions ouvertes sur tes autres appareils seront fermées.'}</p>
		<button disabled={busy} type="submit">{ja ? 'パスワードを変更' : 'changer le mot de passe'}</button>
	</form>
</details>
{#if error}<p class="account-error" role="alert">{error}</p>{/if}
{#if done}<p class="account-hint" role="status">{done}</p>{/if}
