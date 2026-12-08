<script lang="ts">
	import { api, type Settings } from './api';
	import type { Texts } from './i18n';
	import Icon, { type IconName } from './Icon.svelte';
	let { settings, t, ja, onChange, onGallery, onPapers, onAgent }: {
		settings: Settings; t: Texts; ja: boolean; onChange: (s: Settings) => void;
		onGallery: () => void; onPapers: () => void; onAgent: () => void;
	} = $props();
	let error = $state('');
	const entries = $derived([
		...(settings.features.images ? [{id:'images' as const, name:t.myImages, icon:'images' as IconName, open:onGallery}] : []),
		...(settings.features.papiers ? [{id:'papers' as const, name:t.papers.title, icon:'folder' as IconName, open:onPapers}] : []),
		...(settings.agent_enabled ? [{id:'agent' as const, name:'mia.gent', icon:'tools' as IconName, open:onAgent}] : []),
	]);
	async function enable(input: HTMLInputElement) {
		error = '';
		try { onChange(await api.saveSettings({agent_enabled: input.checked})); }
		catch { input.checked = !!settings.agent_enabled; error = ja ? '保存できませんでした。' : 'ce réglage n’a pas pu être enregistré.'; }
	}
	async function place(id: 'images' | 'papers' | 'agent', where: 'menu' | 'settings') {
		error = '';
		try { onChange(await api.saveSettings({shortcuts: {[id]: where}})); }
		catch { error = ja ? '保存できませんでした。' : 'ce réglage n’a pas pu être enregistré.'; }
	}
</script>
<div class="shortcuts">
	<h3>mia.gent</h3>
	<label class="activation"><span><strong class="serif">{ja ? 'mia.gentを有効にする' : 'activer mia.gent'}</strong><small>{ja ? '会話でウェブサイトを作成・編集。既定では無効。' : 'créer et modifier des sites dans une conversation. désactivé par défaut.'}</small></span><input type="checkbox" role="switch" checked={!!settings.agent_enabled} onchange={(e) => enable(e.currentTarget)} /></label>
	<h3>{ja ? 'ライブラリとショートカット' : 'bibliothèque & raccourcis'}</h3>
	<p class="hint">{ja ? 'ここからいつでも開けます。会話メニューにも表示できます。' : 'toujours accessibles ici. choisis ceux qui apparaissent aussi dans le menu des conversations.'}</p>
	{#each entries as entry (entry.id)}
		<section class="entry">
			<div class="heading"><span><Icon name={entry.icon} size={1.05} /><strong class="serif">{entry.name}</strong></span><button class="open" onclick={entry.open}>{ja ? '開く' : 'ouvrir'} <Icon name="back" size={.8} /></button></div>
			<div class="locations">
				<button class:on={(settings.shortcuts?.[entry.id] ?? 'menu') === 'menu'} aria-pressed={(settings.shortcuts?.[entry.id] ?? 'menu') === 'menu'} onclick={() => place(entry.id, 'menu')}>{ja ? '会話メニュー' : 'menu des conversations'}</button>
				<button class:on={settings.shortcuts?.[entry.id] === 'settings'} aria-pressed={settings.shortcuts?.[entry.id] === 'settings'} onclick={() => place(entry.id, 'settings')}>{ja ? '設定のみ' : 'paramètres uniquement'}</button>
			</div>
		</section>
	{/each}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
</div>
<style>
	.shortcuts { margin-top:1.5rem; }
	h3 { font-family:var(--serif); font-size:1.1rem; font-weight:400; margin:1.3rem 0 .65rem; }
	.activation,.entry { background:var(--card); border:.5px solid var(--line); border-radius:1.25rem; padding:.85rem; margin:.6rem 0; }
	.activation { display:flex; justify-content:space-between; align-items:center; gap:1rem; }
	.activation strong { font-weight:500; } small { display:block; color:var(--ink-2); font-size:.72rem; margin-top:.25rem; }
	input { flex:none; width:1.15rem; height:1.15rem; accent-color:var(--accent); }
	.hint { font-size:.75rem; color:var(--ink-2); }
	.heading { display:flex; align-items:center; justify-content:space-between; gap:.7rem; }
	.heading span { display:flex; align-items:center; gap:.5rem; }.heading strong { font-weight:500; }
	.open { display:flex; align-items:center; gap:.4rem; padding:.45rem; color:var(--accent); font-size:.75rem; }
	.locations { display:grid; grid-template-columns:1fr 1fr; gap:.4rem; margin-top:.55rem; }
	.locations button { padding:.65rem .4rem; border-radius:.9rem; font-size:.72rem; transition:background .2s var(--ease); }
	.locations button.on { background:var(--tint); box-shadow:inset 0 0 0 .5px var(--line); }
	.error { color:var(--danger); font-size:.75rem; }
	@media(hover:hover){.locations button:hover,.open:hover { background:var(--tint); }}
</style>
