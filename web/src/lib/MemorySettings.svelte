<script lang="ts">
	import { api, type MemoryCategory, type MemoryItem } from './api';
	import Icon from './Icon.svelte';

	let { visible = false, ja = false }: { visible?: boolean; ja?: boolean } = $props();

	let enabled = $state(true);
	let items = $state<MemoryItem[]>([]);
	let loading = $state(false);
	let busy = $state(false);
	let error = $state('');
	let draft = $state('');
	let category = $state<MemoryCategory>('preference');
	let editingId = $state<string | null>(null);
	let editText = $state('');
	let editCat = $state<MemoryCategory>('preference');
	let confirmClear = $state(false);

	const CAT_LABELS: Record<MemoryCategory, [string, string]> = {
		preference: ['Préférence', '好み'],
		habit: ['Habitude', '習慣'],
		project: ['Projet', 'プロジェクト'],
		profile: ['Profil', 'プロフィール'],
		correction: ['Correction', '修正'],
	};

	const labelOf = (cat: MemoryCategory) => (ja ? CAT_LABELS[cat]?.[1] : CAT_LABELS[cat]?.[0]) ?? cat;

	async function load() {
		loading = true;
		error = '';
		try {
			const res = await api.memories();
			enabled = res.enabled;
			items = res.items;
		} catch {
			error = ja ? 'メモリを読み込めませんでした。' : 'Impossible de charger la mémoire.';
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (visible) {
			confirmClear = false;
			load();
		}
	});

	async function toggle(next: boolean) {
		busy = true;
		error = '';
		const prev = enabled;
		enabled = next;
		try {
			const res = await api.toggleMemory(next);
			enabled = res.enabled;
		} catch {
			enabled = prev;
			error = ja ? '設定を保存できませんでした。' : 'Impossible de modifier ce réglage.';
		} finally {
			busy = false;
		}
	}

	async function add() {
		const text = draft.trim();
		if (!text || busy) return;
		busy = true;
		error = '';
		try {
			const created = await api.addMemory(text, category);
			items = [created, ...items.filter((i) => i.id !== created.id)];
			draft = '';
		} catch {
			error = ja ? '保存できませんでした（機密情報は登録できません）。' : 'Impossible d’enregistrer ce souvenir (les données sensibles ne sont pas conservées).';
		} finally {
			busy = false;
		}
	}

	function startEdit(it: MemoryItem) {
		editingId = it.id;
		editText = it.content;
		editCat = it.category;
		error = '';
	}

	async function saveEdit() {
		if (!editingId || !editText.trim() || busy) return;
		busy = true;
		error = '';
		try {
			const updated = await api.updateMemory(editingId, editText.trim(), editCat);
			items = items.map((i) => (i.id === updated.id ? updated : i));
			editingId = null;
		} catch {
			error = ja ? '更新できませんでした。' : 'Impossible de modifier ce souvenir.';
		} finally {
			busy = false;
		}
	}

	async function remove(id: string) {
		if (busy) return;
		busy = true;
		error = '';
		try {
			await api.deleteMemory(id);
			items = items.filter((i) => i.id !== id);
			if (editingId === id) editingId = null;
		} catch {
			error = ja ? '削除できませんでした。' : 'Impossible de supprimer ce souvenir.';
		} finally {
			busy = false;
		}
	}

	async function clearAll() {
		if (busy) return;
		busy = true;
		error = '';
		try {
			await api.clearMemories();
			items = [];
			editingId = null;
			confirmClear = false;
		} catch {
			error = ja ? 'メモリを消去できませんでした。' : 'Impossible d’effacer la mémoire.';
		} finally {
			busy = false;
		}
	}
</script>

<h3>{ja ? 'メモリ' : 'Mémoire'}</h3>
<div class="mem-card">
	<label class="mem-toggle">
		<span class="mem-text">
			<strong>{ja ? 'パーソナルメモリを使う' : 'Activer la mémoire personnelle'}</strong>
			<small>
				{ja
					? '好み・習慣・プロジェクト・修正を会話間で覚えます。パスワードや口座番号、一時的な請求書は保存しません。'
					: 'Mia retient tes préférences, habitudes, projets et corrections utiles d’une conversation à l’autre. Jamais de mots de passe, IBAN, données clients ni factures temporaires.'}
			</small>
		</span>
		<input
			type="checkbox"
			role="switch"
			checked={enabled}
			disabled={busy}
			onchange={(e) => toggle(e.currentTarget.checked)}
		/>
	</label>

	{#if error}<p class="mem-err" role="alert">{error}</p>{/if}

	<form class="mem-add" onsubmit={(e) => { e.preventDefault(); add(); }}>
		<select bind:value={category} aria-label={ja ? 'カテゴリ' : 'Catégorie'} disabled={busy}>
			{#each Object.keys(CAT_LABELS) as cat (cat)}
				<option value={cat}>{labelOf(cat as MemoryCategory)}</option>
			{/each}
		</select>
		<input
			bind:value={draft}
			maxlength="280"
			placeholder={ja ? '覚えてほしいことを追加…' : 'Ajouter un souvenir (ex. Préfère les réponses courtes)…'}
			disabled={busy}
		/>
		<button type="submit" class="mem-btn" disabled={busy || !draft.trim()}>{ja ? '追加' : 'Ajouter'}</button>
	</form>

	{#if loading}
		<p class="mem-empty">{ja ? '読み込み中…' : 'Chargement…'}</p>
	{:else if !items.length}
		<p class="mem-empty">
			{ja ? 'まだ保存されたメモリはありません。' : 'Aucun souvenir enregistré pour le moment.'}
		</p>
	{:else}
		<ul class="mem-list">
			{#each items as it (it.id)}
				<li class="mem-item">
					{#if editingId === it.id}
						<div class="mem-edit">
							<select bind:value={editCat} aria-label={ja ? 'カテゴリ' : 'Catégorie'}>
								{#each Object.keys(CAT_LABELS) as cat (cat)}
									<option value={cat}>{labelOf(cat as MemoryCategory)}</option>
								{/each}
							</select>
							<input bind:value={editText} maxlength="280" onkeydown={(e) => e.key === 'Enter' && saveEdit()} />
							<div class="mem-edit-actions">
								<button type="button" class="mem-btn" onclick={saveEdit} disabled={busy || !editText.trim()}>{ja ? '保存' : 'Enregistrer'}</button>
								<button type="button" class="mem-ghost" onclick={() => (editingId = null)}>{ja ? 'キャンセル' : 'Annuler'}</button>
							</div>
						</div>
					{:else}
						<div class="mem-item-main">
							<span class="mem-badge">{labelOf(it.category)}</span>
							<p class="mem-content">{it.content}</p>
						</div>
						<div class="mem-item-actions">
							<button type="button" class="mem-icon" onclick={() => startEdit(it)} aria-label={ja ? '編集' : 'Modifier'} disabled={busy}>
								<Icon name="new" size={0.95} />
							</button>
							<button type="button" class="mem-icon danger" onclick={() => remove(it.id)} aria-label={ja ? '削除' : 'Supprimer'} disabled={busy}>
								<Icon name="trash" size={0.95} />
							</button>
						</div>
					{/if}
				</li>
			{/each}
		</ul>

		<div class="mem-footer">
			<span class="mem-count">{items.length} {ja ? '件のメモリ' : items.length > 1 ? 'souvenirs' : 'souvenir'}</span>
			{#if confirmClear}
				<div class="mem-confirm">
					<button type="button" class="mem-danger" onclick={clearAll} disabled={busy}>{ja ? '本当にすべて消去' : 'Confirmer la suppression'}</button>
					<button type="button" class="mem-ghost" onclick={() => (confirmClear = false)}>{ja ? 'やめる' : 'Annuler'}</button>
				</div>
			{:else}
				<button type="button" class="mem-ghost danger" onclick={() => (confirmClear = true)} disabled={busy}>
					{ja ? 'すべて消去' : 'Tout effacer'}
				</button>
			{/if}
		</div>
	{/if}
</div>

<style>
	.mem-card {
		display: grid;
		gap: 0.75rem;
		padding: 0.95rem 1rem;
		border-radius: calc(var(--corner) - 0.5rem);
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.mem-toggle {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 0.85rem;
		cursor: pointer;
	}
	.mem-text { display: grid; gap: 0.25rem; min-width: 0; }
	.mem-text strong { font-size: 0.94rem; font-weight: 500; color: var(--ink); }
	.mem-text small { font-size: 0.8rem; line-height: 1.4; color: var(--ink-2); }
	.mem-err { margin: 0; font-size: 0.82rem; color: var(--danger, #c43); }
	.mem-add {
		display: flex;
		flex-wrap: wrap;
		gap: 0.45rem;
		align-items: center;
	}
	.mem-add select, .mem-edit select {
		height: 2.3rem;
		padding: 0 0.6rem;
		border-radius: 0.75rem;
		border: 0.5px solid var(--line);
		background: var(--paper);
		color: var(--ink);
		font-size: 0.82rem;
	}
	.mem-add input, .mem-edit input {
		flex: 1 1 11rem;
		min-width: 0;
		height: 2.3rem;
		padding: 0 0.75rem;
		border-radius: 0.75rem;
		border: 0.5px solid var(--line);
		background: var(--paper);
		color: var(--ink);
		font-size: 0.88rem;
	}
	.mem-btn {
		height: 2.3rem;
		padding: 0 0.9rem;
		border-radius: 0.75rem;
		background: var(--fill);
		color: var(--on-color, #fff);
		font-size: 0.84rem;
		font-weight: 500;
	}
	.mem-btn:disabled { opacity: 0.45; }
	.mem-empty { margin: 0.2rem 0; font-size: 0.84rem; color: var(--ink-3); }
	.mem-list {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.45rem;
		max-height: 18rem;
		overflow-y: auto;
	}
	.mem-item {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 0.6rem;
		padding: 0.6rem 0.75rem;
		border-radius: 0.8rem;
		background: color-mix(in oklab, var(--ink) 3.5%, transparent);
		border: 0.5px solid var(--line);
	}
	.mem-item-main { display: grid; gap: 0.25rem; min-width: 0; flex: 1; }
	.mem-badge {
		justify-self: start;
		font-size: 0.7rem;
		font-weight: 500;
		padding: 0.12rem 0.5rem;
		border-radius: 999px;
		background: var(--tint);
		color: var(--ink-2);
	}
	.mem-content { margin: 0; font-size: 0.86rem; line-height: 1.4; color: var(--ink); word-break: break-word; }
	.mem-item-actions { display: flex; gap: 0.2rem; flex: none; }
	.mem-icon {
		display: grid;
		place-items: center;
		width: 2rem;
		height: 2rem;
		border-radius: 0.6rem;
		background: none;
		color: var(--ink-2);
	}
	.mem-icon:hover { background: var(--tint); color: var(--ink); }
	.mem-icon.danger:hover { color: var(--danger, #c43); }
	.mem-edit { display: grid; gap: 0.45rem; width: 100%; }
	.mem-edit-actions, .mem-confirm { display: flex; gap: 0.4rem; flex-wrap: wrap; }
	.mem-footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
		padding-top: 0.35rem;
		border-top: 0.5px solid var(--line);
	}
	.mem-count { font-size: 0.78rem; color: var(--ink-3); }
	.mem-ghost {
		padding: 0.35rem 0.7rem;
		border-radius: 0.7rem;
		background: none;
		color: var(--ink-2);
		font-size: 0.8rem;
	}
	.mem-ghost.danger { color: var(--danger, #c43); }
	.mem-danger {
		padding: 0.35rem 0.75rem;
		border-radius: 0.7rem;
		background: var(--danger, #c43);
		color: #fff;
		font-size: 0.8rem;
		font-weight: 500;
	}
</style>
