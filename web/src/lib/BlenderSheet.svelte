<script lang="ts">
	import { blenderApi, type BlenderStatus } from './agent';
	import Icon from './Icon.svelte';
	import Sheet from './Sheet.svelte';

	let { open, onClose, ja = false }: { open: boolean; onClose: () => void; ja?: boolean } = $props();
	const word = (fr: string, jp: string) => ja ? jp : fr;
	let info = $state<BlenderStatus>();
	let prompt = $state('');
	let texture = $state(true);
	let token = $state('');
	let error = $state('');
	let busy = $state(false);
	let revision = 0;
	const job = $derived(info?.job);
	const running = $derived(!!job && ['design', 'texture', 'queued', 'rendering'].includes(job.status));
	const labels = $derived<Record<string, string>>({
		design: word('Gemma prépare la scène', 'Gemma がシーンを準備中'),
		texture: word('FLUX dessine la texture', 'FLUX がテクスチャを生成中'),
		queued: word('en attente de Blender sur ton PC', 'PC の Blender を待機中'),
		rendering: word('Blender rend la scène sur ton PC', 'PC でレンダリング中'),
		done: word('scène prête', 'シーンが完成しました'),
		failed: word('la scène a échoué', 'シーンの生成に失敗しました'),
	});

	async function refresh() { info = await blenderApi.status(); }
	$effect(() => {
		if (!open) return;
		let active = true;
		let timer: ReturnType<typeof setTimeout>;
		async function poll() {
			const version = revision;
			try {
				const value = await blenderApi.status();
				if (active && version === revision && !busy) info = value;
			} catch (e) {
				if (active && !info) error = (e as Error).message;
			}
			if (active) timer = setTimeout(poll, 2500);
		}
		void poll();
		return () => { active = false; clearTimeout(timer); };
	});

	async function pair() {
		busy = true; revision++; error = '';
		try { token = (await blenderApi.pair()).token; await refresh(); }
		catch (e) { error = (e as Error).message; }
		finally { busy = false; }
	}
	async function send() {
		if (busy || running || !prompt.trim()) return;
		busy = true; revision++; error = '';
		try { await blenderApi.start(prompt.trim(), texture && !!info?.texture_allowed); prompt = ''; await refresh(); }
		catch (e) { error = (e as Error).message; }
		finally { busy = false; }
	}
</script>

<Sheet {open} centered label="Blender" onClose={() => { token = ''; onClose(); }}>
	<div class="blender">
		<h2 class="serif">Blender</h2>
		<p class="sub">{word('Crée une scène ou un accessoire texturé sur ton ordinateur.', 'PC でシーンやテクスチャ付きの小物を作成します。')}</p>
		{#if info}
			<div class="connection">
				<span class:online={info.online || job?.status === 'rendering'} class="dot" aria-hidden="true"></span>
				<span>{job?.status === 'rendering' ? word('PC en cours de rendu', 'PC でレンダリング中') : info.online ? word('PC connecté', 'PC 接続済み') : info.paired ? word('lanceur hors ligne', 'ランチャーはオフライン') : word('aucun PC jumelé', '未接続')}</span>
				<a href={blenderApi.launcher} download>{word('lanceur', 'ランチャー')}</a>
				<button type="button" disabled={busy || running} onclick={pair}>{info.paired ? word('nouveau jeton', '新しいトークン') : word('jumeler mon PC', 'PC を接続')}</button>
			</div>
			{#if token && !info.online}
				<label class="token">{word('Colle ce jeton dans le lanceur avec --pair.', 'ランチャーにこのトークンを貼り付けてください。')}
					<input readonly value={token} onclick={(e) => e.currentTarget.select()} />
				</label>
			{/if}
			{#if info.paired}
				<form onsubmit={(e) => { e.preventDefault(); void send(); }}>
					<label for="blender-brief">{job?.status === 'done' ? word('Que veux-tu modifier ?', 'どこを変更しますか？') : word('Décris ta scène', 'シーンを説明')}</label>
					<textarea id="blender-brief" rows="3" maxlength="3000" bind:value={prompt} placeholder={word('Une radio rétro en noyer, avec un cadran turquoise…', 'クルミ材のレトロなラジオ…')}></textarea>
					{#if job?.status === 'done'}<p class="sub">{word('Télécharge les fichiers à garder avant de lancer la prochaine version.', '次の生成の前に、保存するファイルをダウンロードしてください。')}</p>{/if}
					<div class="controls">
						{#if info.texture_allowed}<label><input type="checkbox" bind:checked={texture} /> {word('texture FLUX', 'FLUX テクスチャ')}</label>{/if}
						<button class="primary" disabled={busy || running || !prompt.trim()}>{word('générer', '生成')}</button>
					</div>
				</form>
			{/if}
			{#if job}
				<div class="result">
					<p role="status">{labels[job.status] ?? job.status}</p>
					<p class="sub prompt">{job.prompt}</p>
					{#if job.error}<p role="alert">{job.error}</p>{/if}
					{#if job.status === 'done' && !busy}
						<img src={blenderApi.file(job.id, 'apercu.png')} alt={word('Rendu Blender', 'Blender レンダリング')} />
						<div class="downloads">
							<a download href={blenderApi.file(job.id, 'scene.blend')}>.blend</a>
							<a download href={blenderApi.file(job.id, 'objet.glb')}>.glb</a>
							<a download href={blenderApi.file(job.id, 'blender.zip')}><Icon name="download" size={1} /> ZIP</a>
						</div>
					{/if}
				</div>
			{/if}
		{/if}
		{#if error}<p role="alert">{error}</p>{/if}
	</div>
</Sheet>

<style>
	.blender { display:grid; gap:.8rem; }
	h2, p { margin:0; }
	.sub { color:var(--muted); font-size:.88rem; }
	.prompt { overflow-wrap:anywhere; }
	.connection,.controls,.downloads { display:flex; align-items:center; flex-wrap:wrap; gap:.55rem; }
	.connection { font-size:.83rem; }
	.dot { width:.45rem; height:.45rem; border-radius:50%; background:currentColor; opacity:.4; }
	.dot.online { background:#80ca8f; opacity:1; }
	form,.token,.result { display:grid; gap:.5rem; }
	.controls { justify-content:space-between; }
	textarea,.token input { width:100%; box-sizing:border-box; border:1px solid var(--line); border-radius:.9rem; background:var(--glass-strong); color:inherit; padding:.7rem; font:inherit; resize:none; }
	button,a { border:1px solid var(--line); border-radius:2rem; padding:.4rem .7rem; color:inherit; text-decoration:none; background:var(--glass-strong); }
	.primary { background:var(--tint); }
	button:disabled { opacity:.45; }
	img { width:100%; max-height:34vh; object-fit:contain; background:var(--glass-strong); border-radius:.9rem; }
</style>
