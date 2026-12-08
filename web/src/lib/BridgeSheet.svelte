<script lang="ts">
	import { bridgeApi, type BridgeStatus, type PairingCode } from './agent';
	import { api } from './api';
	import Sheet from './Sheet.svelte';

	let { open = false, ja = false, onClose = () => {} }: { open?: boolean; ja?: boolean; onClose?: () => void } = $props();
	const word = (fr: string, jp: string) => (ja ? jp : fr);

	let bridge = $state<BridgeStatus | null>(null);
	let pairing = $state<PairingCode | null>(null);
	let binsText = $state('');
	let allowWrite = $state<'auto' | 'ask'>('auto');
	let allowExec = $state<'ask' | 'deny'>('ask');
	let allowDelete = $state<'ask' | 'deny'>('ask');
	let browserVisible = $state(false);
	let busy = $state(false);
	let notice = $state('');
	let error = $state('');

	async function load() {
		try {
			const [s, st] = await Promise.all([bridgeApi.status(), api.browserStatus().catch(() => null)]);
			bridge = s;
			allowWrite = s.permissions.allow_write;
			allowExec = s.permissions.allow_exec;
			allowDelete = s.permissions.allow_delete;
			binsText = s.permissions.allowed_bins.join(', ');
			if (st && typeof st.browser_visible === 'boolean') browserVisible = st.browser_visible;
			if (s.online && pairing) {
				pairing = null;
				notice = word('Ordinateur connecté avec succès !', 'コンピュータが接続されました！');
			}
		} catch (e) {
			error = (e as Error).message;
		}
	}

	$effect(() => {
		if (!open) return;
		error = '';
		notice = '';
		load();
		const id = setInterval(load, 3000);
		return () => clearInterval(id);
	});

	async function generateCode() {
		busy = true; error = ''; notice = '';
		try {
			pairing = await bridgeApi.pairingCode();
		} catch (e) { error = (e as Error).message; }
		finally { busy = false; }
	}

	async function unpair() {
		busy = true; error = ''; notice = '';
		try {
			await bridgeApi.unpair();
			pairing = null;
			await load();
			notice = word('Appairage révoqué.', 'ペアリングを解除しました。');
		} catch (e) { error = (e as Error).message; }
		finally { busy = false; }
	}

	async function savePermissions() {
		busy = true; error = ''; notice = '';
		try {
			const allowed_bins = binsText.split(',').map(s => s.trim()).filter(Boolean);
			await bridgeApi.permissions({
				allow_write: allowWrite,
				allow_exec: allowExec,
				allow_delete: allowDelete,
				allowed_bins,
			});
			await api.browserMode(browserVisible);
			await load();
			notice = word('Permissions et mode navigateur enregistrés.', '権限とブラウザ設定を保存しました。');
		} catch (e) { error = (e as Error).message; }
		finally { busy = false; }
	}
</script>

<Sheet {open} centered label="Mia.bridge" {onClose}>
	<h2 class="serif">Mia.bridge</h2>
	<p class="intro">{word('Connecte ton Mac ou ton PC Windows à Mia en moins d’une minute, sans terminal ni Python.', 'Mac や Windows PC を 1 分以内で Mia に接続できます（ターミナル・Python 不要）。')}</p>

	{#if error}<p class="err" role="alert">{error}</p>{/if}
	{#if notice}<p class="ok">{notice}</p>{/if}

	{#if bridge}
		<div class="status-box" class:online={bridge.online}>
			<span class="dot" aria-hidden="true"></span>
			<div>
				<strong>
					{#if bridge.online}
						{bridge.device_name || word('Appareil connecté', '接続済み')} ({bridge.os_name})
					{:else if bridge.paired}
						{word('Appairé · hors ligne', 'ペアリング済み・オフライン')}
					{:else}
						{word('Aucun appareil connecté', '未接続')}
					{/if}
				</strong>
				{#if bridge.root_label}
					<small>{word('Dossier autorisé :', '許可フォルダ：')} <code>{bridge.root_label}</code></small>
				{/if}
				{#if bridge.capabilities?.length}
					<small>{word('Capacités :', '機能：')} {bridge.capabilities.join(' · ')}</small>
				{/if}
			</div>
		</div>
	{/if}

	<div class="steps-card">
		<h3>{word('1. Télécharger l’application', '1. アプリをダウンロード')}</h3>
		<div class="row-actions">
			<a class="secondary" href={bridgeApi.downloadMac} download="MiaBridge-macOS.zip">
				{word('Télécharger pour macOS (.app)', 'macOS 用をダウンロード')}
			</a>
			<a class="secondary" href={bridgeApi.downloadWin} download="MiaBridge-Windows.zip">
				{word('Télécharger pour Windows', 'Windows 用をダウンロード')}
			</a>
		</div>
		<small class="hint">{word('Ouvre simplement le fichier téléchargé : Mia est détecté automatiquement sur le réseau local.', 'ダウンロードしたアプリを開くだけでローカルネットワーク上の Mia を自動検出します。')}</small>
	</div>

	<div class="steps-card">
		<h3>{word('2. Appairer en un clic', '2. ワンクリックでペアリング')}</h3>
		<div class="row-actions">
			<button class="primary" disabled={busy} onclick={generateCode}>
				{word('Générer un code d’appairage', 'ペアリングコードを生成')}
			</button>
			{#if bridge?.paired}
				<button class="ghost" disabled={busy} onclick={unpair}>{word('Délier cet ordinateur', '接続を解除')}</button>
			{/if}
		</div>

		{#if pairing}
			<div class="code-box">
				<div class="code-val" aria-label="Code d'appairage">{pairing.code}</div>
				<small>{word('Valable 10 minutes · à usage unique', '10分間有効・1回限り')}</small>
				<div class="row-actions" style="margin-top:.6rem;margin-bottom:0">
					<a class="primary" href={pairing.deep_link}>{word('Ouvrir dans Mia.bridge', 'Mia.bridge で開く')}</a>
				</div>
			</div>
		{/if}
	</div>

	{#if bridge?.paired}
		<form class="perms" onsubmit={(e) => { e.preventDefault(); savePermissions(); }}>
			<h3>{word('Permissions locales', 'ローカル権限')}</h3>
			<label>
				<span>{word('Modifications de fichiers', 'ファイル編集')}</span>
				<select bind:value={allowWrite}>
					<option value="auto">{word('Automatiques (dans le dossier autorisé)', '自動（許可フォルダ内のみ）')}</option>
					<option value="ask">{word('Demander confirmation à chaque écriture', '毎回確認する')}</option>
				</select>
			</label>
			<label>
				<span>{word('Commandes locales', 'ローカルコマンド実行')}</span>
				<select bind:value={allowExec}>
					<option value="ask">{word('Demander confirmation (recommandé)', '毎回確認（推奨）')}</option>
					<option value="deny">{word('Interdire', '禁止')}</option>
				</select>
			</label>
			<label>
				<span>{word('Exécutables autorisés', '許可するコマンド')}</span>
				<input type="text" bind:value={binsText} />
			</label>
			<label class="toggle-row">
				<input type="checkbox" bind:checked={browserVisible} />
				<span>{word('Ouvrir une fenêtre Chrome visible sur Mac (profil Mia dédié)', 'Mac上で可視Chromeウィンドウを使用（Mia専用プロファイル）')}</span>
			</label>
			<small class="hint">{word('Le niveau de permissions choisi en bas de la conversation (Lecture seule / Approbation / Autonomie) s’applique aussi à Mia.bridge sans désactiver l’isolation Seatbelt.', '会話下部の権限レベルはMia.bridgeにも適用されます（フォルダ分離・サンドボックスは常に有効）。')}</small>
			<button class="primary" disabled={busy}>{word('Enregistrer les permissions', '権限を保存')}</button>
		</form>
	{/if}
</Sheet>

<style>
	.intro { font-size: .84rem; color: var(--ink-2); margin: .4rem 0 1rem; line-height: 1.45; }
	.status-box { display: flex; align-items: flex-start; gap: .6rem; padding: .75rem .9rem; border-radius: 1rem; background: var(--card); border: .5px solid var(--line); margin-bottom: .9rem; font-size: .84rem; }
	.status-box small { display: block; color: var(--ink-3); font-size: .74rem; margin-top: .2rem; }
	.dot { width: .55rem; height: .55rem; border-radius: 50%; background: var(--ink-3); margin-top: .32rem; flex: none; }
	.status-box.online .dot { background: #2e9e5b; }
	.steps-card { padding: .85rem .95rem; border-radius: 1rem; background: var(--card); border: .5px solid var(--line); margin-bottom: .85rem; }
	.steps-card h3 { font-size: .82rem; font-weight: 600; margin: 0 0 .55rem; }
	.hint { display: block; color: var(--ink-3); font-size: .74rem; line-height: 1.4; }
	.row-actions { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: .5rem; }
	.primary, .secondary, .ghost { display: inline-flex; align-items: center; justify-content: center; padding: .55rem .9rem; border-radius: 1rem; font-size: .8rem; text-decoration: none; cursor: pointer; }
	.primary { background: var(--fill); color: var(--on-fill); }
	.secondary { background: var(--tint); color: var(--accent-ink); }
	.ghost { color: var(--ink-3); }
	.code-box { margin-top: .65rem; padding: .85rem; border-radius: .9rem; background: var(--bg); border: 1px dashed var(--line); text-align: center; }
	.code-val { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 1.65rem; font-weight: 700; letter-spacing: .16em; margin-bottom: .25rem; }
	.err { color: #c0392b; font-size: .82rem; margin-bottom: .7rem; }
	.ok { color: #2e9e5b; font-size: .82rem; margin-bottom: .7rem; }
	.perms { display: flex; flex-direction: column; gap: .6rem; padding-top: .4rem; }
	.perms h3 { font-size: .85rem; margin: 0; }
	.perms label { display: flex; flex-direction: column; gap: .25rem; font-size: .78rem; color: var(--ink-2); }
	.perms label.toggle-row { flex-direction: row; align-items: center; gap: .5rem; cursor: pointer; }
	.perms select, .perms input[type="text"] { padding: .48rem .65rem; border-radius: .7rem; border: .5px solid var(--line); background: var(--card); color: var(--ink); font-size: .82rem; }
</style>
