<script lang="ts">
	import { onDestroy } from 'svelte';
	import Sheet from './Sheet.svelte';
	import Icon from './Icon.svelte';
	import { api, type Paper, type PaperJob } from './api';
	import { errorText, fileError } from './errors';
	import type { Texts } from './i18n';

	let { open, t, ja, onClose }: { open: boolean; t: Texts; ja: boolean; onClose: () => void } = $props();
	let docs = $state<Paper[]>([]);
	let jobs = $state<PaperJob[]>([]);
	let query = $state('');
	let failed = $state(false);
	let loaded = $state(false);
	let refresh = $state(0);
	let uploading = $state(false);
	let uploaded = $state(0);
	let total = $state(0);
	let uploadErrors = $state<string[]>([]);
	let deleting = $state<string | null>(null);
	let deleteBusy = $state(false);
	let deleteFailed = $state(false);
	let picker: HTMLInputElement;
	let camera: HTMLInputElement;
	let alive = true;
	const controller = new AbortController();
	onDestroy(() => { alive = false; controller.abort(); });
	const batches = $derived([...new Set(jobs.map(j => j.batch_id))].reverse().map(id => {
		const items = jobs.filter(j => j.batch_id === id);
		return { id, items, done: items.filter(j => j.state === 'done').length,
			errors: items.filter(j => j.state === 'error').length,
			active: items.some(j => j.state === 'pending' || j.state === 'running') };
	}));

	$effect(() => {
		if (!open) return;
		const q = query;
		void refresh;
		let current = true;
		let timer: ReturnType<typeof setTimeout>;
		async function poll() {
			try {
				const [papers, progress] = await Promise.all([api.papers(q), api.paperJobs()]);
				if (current) { docs = papers; jobs = progress; failed = false; loaded = true; }
			} catch { if (current) failed = true; }
			if (current) timer = setTimeout(poll, 1800);
		}
		timer = setTimeout(poll, 180);
		return () => { current = false; clearTimeout(timer); };
	});

	async function add(list: FileList | null) {
		if (!list?.length || uploading) return;
		const selected = [...list];
		uploadErrors = [];
		if (selected.length > 20) { uploadErrors = [t.papers.tooMany]; return; }
		uploading = true; uploaded = 0; total = selected.length;
		const batch = crypto.randomUUID();
		for (const file of selected) {
			if (!alive) break;
			try {
				const ref = await api.uploadFile(file, controller.signal);
				if (!alive) break;
				// Queue each validated upload immediately: closing the app cannot strand earlier files.
				await api.importPapers([ref.id], batch);
			} catch (e) {
				if (alive) uploadErrors = [...uploadErrors, `${file.name} : ${errorText(fileError(e), ja)}`];
			}
			uploaded += 1; refresh += 1;
		}
		uploading = false;
	}
	async function remove(id: string) {
		deleteBusy = true; deleteFailed = false;
		try { await api.deletePaper(id); docs = docs.filter(d => d.file_id !== id); deleting = null; refresh += 1; }
		catch { deleteFailed = true; }
		finally { deleteBusy = false; }
	}
</script>

<Sheet {open} full label={t.papers.title} {onClose}>
	<header><h2 class="serif">{t.papers.title}</h2><button class="round" onclick={onClose} aria-label={t.close}><Icon name="x" /></button></header>
	<div class="content">
		<div class="actions">
			<button class="add" onclick={() => picker.click()} disabled={uploading}><Icon name="plus" />{t.papers.add}</button>
			<button class="round" onclick={() => camera.click()} disabled={uploading} aria-label={t.papers.camera} title={t.papers.camera}><Icon name="camera" /></button>
		</div>
		<input bind:this={picker} type="file" multiple accept="application/pdf,image/jpeg,image/png,image/webp,image/gif,text/plain,text/markdown,text/csv,.txt,.md,.csv" hidden onchange={e => { void add(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<input bind:this={camera} type="file" accept="image/*" capture="environment" hidden onchange={e => { void add(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<p class="hint">{t.papers.limits}</p>
		{#if uploading}<p role="status">{t.papers.uploading} {uploaded} {t.papers.of} {total}</p><progress max={total} value={uploaded}></progress>{/if}
		{#if uploadErrors.length}<div role="alert">{#each uploadErrors as error}<p>{error}</p>{/each}<p>{t.papers.partial}</p></div>{/if}
		{#if failed}<p role="alert">{t.offline} <button onclick={() => refresh += 1}>{t.papers.retry}</button></p>{/if}
		{#each batches as batch (batch.id)}
			<details open={batch.active || batch.errors > 0} class="batch">
				<summary>{batch.done} {t.papers.of} {batch.items.length} {t.papers.saved}{#if batch.errors} · {batch.errors} {t.papers.errors}{/if}</summary>
				{#if batch.active}<p class="hint">{t.papers.resume}</p><progress max={batch.items.length} value={batch.done + batch.errors}></progress>{/if}
				<ul>{#each batch.items as job (job.id)}<li><span>{job.name}</span><small>{job.state === 'done' ? t.papers.done : job.state === 'error' ? t.papers.failed : job.state === 'running' ? t.papers.running : t.papers.waiting}</small>{#if job.error}<p class="hint">{t.papers.failures[job.error as keyof typeof t.papers.failures] || t.papers.failures.failed}</p>{/if}</li>{/each}</ul>
			</details>
		{/each}
		<label class="search"><Icon name="search" /><input type="search" bind:value={query} placeholder={t.papers.search} aria-label={t.papers.search} /></label>
		{#if loaded && !docs.length}<div class="empty"><Icon name="folder" size={2.5} /><h3 class="serif">{query ? t.papers.noResults : t.papers.empty}</h3><p>{t.papers.hint}</p></div>{/if}
		{#if deleteFailed}<p role="alert">{t.papers.deleteFailed}</p>{/if}
		<div class="grid">
			{#each docs as d (d.file_id)}
				<article>
					<Icon name="file" /><h3 class="serif paper-content">{d.titre}</h3>
					<p class="meta paper-content">{[d.type, d.date || `${t.papers.added} ${d.ajoute}`].filter(Boolean).join(' · ')}</p>
					{#if d.resume}<p class="paper-content">{d.resume}</p>{/if}
					<div class="links">
						<a href="/api/papers/{encodeURIComponent(d.file_id)}/open" target="_blank" rel="noopener noreferrer">{t.papers.open}</a>
						<a href="/api/files/{encodeURIComponent(d.file_id)}" download={d.fichier} aria-label={t.download}><Icon name="download" /></a>
						<button class="round" onclick={() => deleting = d.file_id} aria-label={`${t.delete} : ${d.titre}`}><Icon name="trash" /></button>
					</div>
					{#if deleting === d.file_id}<div class="confirm" role="group" aria-label={t.papers.confirm}><p>{t.papers.confirm}</p><button disabled={deleteBusy} onclick={() => remove(d.file_id)}>{t.papers.remove}</button><button disabled={deleteBusy} onclick={() => deleting = null}>{t.papers.cancel}</button></div>{/if}
				</article>
			{/each}
		</div>
	</div>
</Sheet>

<style>
	header { display: flex; align-items: center; justify-content: space-between; padding: 0 .8rem .6rem 1.3rem; }
	h2 { margin: 0; font-weight: 500; font-size: 1.9rem; }
	.content { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: .5rem 1.1rem max(1.5rem, env(safe-area-inset-bottom)); }
	.actions, .links { display: flex; align-items: center; gap: .8rem; }
	.add { display: flex; align-items: center; gap: .6rem; background: var(--fill); color: var(--on-fill); border-radius: 1.2rem; padding: .9rem 1.2rem; }
	.hint, .meta { color: var(--ink-2); font-size: .85rem; line-height: 1.5; }
	.search { display: flex; align-items: center; gap: .7rem; padding: .75rem 1rem; background: var(--card); border: .5px solid var(--line); border-radius: 1rem; margin: 1rem 0; }
	.search input { min-width: 0; width: 100%; border: 0; outline: 0; background: none; font: inherit; color: var(--ink); }
	.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 250px), 1fr)); gap: .8rem; }
	article, .batch { padding: 1rem; border-radius: 1.1rem; background: var(--card); border: .5px solid var(--line); overflow-wrap: anywhere; }
	article > :global(svg) { color: var(--accent-ink); }
	h3 { font-size: 1.4rem; font-weight: 500; margin: .5rem 0; }
	.links { margin-top: 1rem; }
	.links > a:first-child { flex: 1; color: var(--accent-ink); }
	.links a { display: inline-flex; align-items: center; min-height: 44px; }
	.batch { margin: .7rem 0; }
	summary { cursor: pointer; padding: .3rem 0; }
	ul { list-style: none; padding: 0; }
	li { padding: .6rem 0; border-top: .5px solid var(--line); display: grid; gap: .25rem; }
	small { color: var(--ink-2); }
	progress { width: 100%; accent-color: var(--accent); }
	.confirm { background: var(--tint); padding: .8rem; border-radius: 1rem; }
	.confirm button { padding: .7rem; text-decoration: underline; }
	.empty { text-align: center; padding: 2rem 1rem; color: var(--ink-2); }
</style>
