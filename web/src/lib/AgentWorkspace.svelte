<script lang="ts">
	import { MediaQuery } from 'svelte/reactivity';
	import { onMount, tick } from 'svelte';
	import { agentApi, bridgeApi, activeJob, COMMANDS, type AgentProject, type AgentEvent, type ProjectSummary, type AgentModel, type PermissionLevel } from './agent';
	import { api } from './api';
	import { resizeComposer } from './composer';
	import { render } from './markdown';
	import { followAgentThread } from './agent-scroll';
	import Icon from './Icon.svelte';
	import Sheet from './Sheet.svelte';
	import ResizeHandle from './ResizeHandle.svelte';
	import BlenderSheet from './BlenderSheet.svelte';
	import BridgeSheet from './BridgeSheet.svelte';
	import AgentTurn from './AgentTurn.svelte';
	let { ja = false, reduced = false, onProjects = (_: ProjectSummary[]) => {}, onSelected = (_: string) => {}, onName = (_: string) => {} }: { ja?: boolean; reduced?: boolean; onProjects?: (p: ProjectSummary[]) => void; onSelected?: (id: string) => void; onName?: (name: string) => void } = $props();
	$effect(() => onName(project?.name ?? ''));
	const desktop = new MediaQuery('(min-width: 1000px)');
	let choices = $state('model');
	let choicesOpen = $state(false);
	let permOpen = $state(false);
	let permissionLevel = $state<PermissionLevel>('ask');
	let blenderOpen = $state(false);
	let bridgeOpen = $state(false);
	let plusOpen = $state(false);
	function openChoices(kind: string) { choices = kind; choicesOpen = true; }
	const levels = ['quick', 'balanced', 'deep'];
	const permLevels: PermissionLevel[] = ['read_only', 'ask', 'full_auto'];
	const levelName = (v: string) => ({quick: word('rapide', '速く'), balanced: word('équilibrée', '標準'), deep: word('approfondie', '深く')})[v] ?? v;
	const permName = (v: PermissionLevel) => ({
		read_only: word('Lecture seule', '読み取り専用'),
		ask: word('Approbation', '承認制'),
		full_auto: word('Autonomie', '完全自律'),
	})[v] ?? v;
	const permDesc = (v: PermissionLevel) => ({
		read_only: word('Consultation uniquement, aucune modification ni commande.', '閲覧のみ。ファイル編集や送信は行いません。'),
		ask: word('Confirmation demandée avant les actions sensibles (défaut).', '重要な操作の前に確認を求めます（既定）。'),
		full_auto: word('Exécution autonome dans le périmètre autorisé (paiements, sécurité et actions irréversibles toujours confirmés).', '許可範囲内で自律実行（決済・セキュリティ・不可逆操作は常に確認）。'),
	})[v] ?? '';
	const word = (fr: string, jp: string) => ja ? jp : fr;
	let projects = $state<ProjectSummary[]>([]);
	let models = $state<AgentModel[]>([]);
	let model = $state('');
	let environment = $state('');
	let project = $state<AgentProject | null>(null);
	let selected = $state('');
	let reflection = $state('balanced');
	let verify = $state(true);
	let followingScroll = $state(true);
	let tab = $state('conversation');
	let side = $state('activity');
	let draft = $state('');
	let name = $state('');
	let error = $state('');
	let commandReply = $state('');
	let picker = $state(false);
	let source = $state<{path: string; content: string} | null>(null);
	let submitting = $state(false);
	let previewRevision = $state(0);
	let previewFullscreen = $state(false);
	let panelExpanded = $state(false);
	let projectFilter = $state('');
	let resumeGuidance = $state('');
	let copiedDiag = $state(false);
	let nowTs = $state(Date.now());
	let confirmRestore = $state<{id: string; stage: string; kind?: 'job' | 'checkpoint'; label?: string} | null>(null);
	let confirmDelete = $state(false);
	let textarea = $state<HTMLTextAreaElement>();
	let uploads = $state<HTMLInputElement>();
	let scroller = $state<HTMLElement>();
	let column = $state<HTMLElement>();
	let scroll: ReturnType<typeof followAgentThread> | undefined;
	let alive = true;
	let initialization: Promise<void> = Promise.resolve();
	const latest = $derived(project?.jobs.at(-1));
	const running = $derived(activeJob(latest));
	const usage = $derived(latest?.usage ?? {});
	const sys = $derived(project?.system);
	const turnCount = $derived(usage.turn ?? usage.calls ?? 0);
	const maxTurns = $derived(usage.max_turns ?? 200);
	const elapsedSeconds = $derived(
		running && latest?.created
			? Math.max(0, Math.round(nowTs / 1000 - latest.created))
			: usage.duration_s != null
				? Math.round(usage.duration_s)
				: latest
					? Math.max(0, Math.round((latest.updated ?? latest.created) - latest.created))
					: 0
	);
	const filteredProjects = $derived(
		projectFilter.trim()
			? projects.filter(p => p.name.toLowerCase().includes(projectFilter.trim().toLowerCase()))
			: projects
	);
	const contextLimit = $derived(usage.context_limit || models.find(m => m.id === model)?.context || 0);
	const contextTokens = $derived(project?.context_changed ? project.context_estimate : usage.context_tokens ?? project?.context_estimate ?? 0);
	const contextEstimated = $derived(project?.context_changed || usage.context_estimated !== false);
	const contextPercent = $derived(contextLimit ? Math.min(100, Math.round(contextTokens / contextLimit * 100)) : 0);
	const commands = $derived(draft.startsWith('/') && !draft.includes(' ') ? COMMANDS.filter(c => c[0].startsWith(draft.trim())) : []);
	const completed = $derived(project?.jobs.filter(j => !activeJob(j)).at(-1));
	const previewUrl = $derived(project ? project.preview_url + '?v=' + (completed?.updated ?? project.updated) + '-' + previewRevision : '');
	const number = (n: number | null | undefined) => n == null ? '—' : new Intl.NumberFormat(ja ? 'ja' : 'fr').format(n);
	function formatDuration(sec: number | null | undefined) {
		if (sec == null || sec < 0) return '—';
		const s = Math.round(sec);
		if (s < 60) return `${s}s`;
		const m = Math.floor(s / 60);
		const rem = s % 60;
		if (m < 60) return rem ? `${m}m ${rem}s` : `${m}m`;
		const h = Math.floor(m / 60);
		return `${h}h ${m % 60}m`;
	}
	function formatDate(ts: number) {
		return new Date(ts * 1000).toLocaleDateString(ja ? 'ja' : 'fr', { day: 'numeric', month: 'short' });
	}
	function formatRam(t: typeof sys): string {
		if (!t) return '—';
		if (t.ram_available_mb != null && t.ram_available_mb < 1024) return `${t.ram_available_mb} Mo`;
		if (t.ram_available_gb != null) return `${t.ram_available_gb} Go`;
		return '—';
	}
	function ramTone(gb: number | null | undefined): string {
		if (gb == null) return '';
		return gb < 0.35 ? 'hot' : gb < 0.7 ? 'warn' : 'ok';
	}
	function apuTone(c: number | null | undefined): string {
		if (c == null) return '';
		return c >= 85 ? 'hot' : c >= 75 ? 'warn' : 'ok';
	}
	async function copyDiagnostic(job: NonNullable<typeof latest>) {
		const plan = project?.plan ?? [];
		const done = plan.filter(t => t.status === 'done').length;
		const recentErrs = job.events
			.filter(e => e.ok === false || e.name === 'loop' || e.name === 'memory_pressure' || e.result?.error)
			.slice(-8)
			.map(e => `- ${e.name}${e.path ? ' (' + e.path + ')' : ''}: ${e.reason ?? e.result?.error ?? (Array.isArray(e.result?.results) ? e.result.results.filter(r => !r.pass).map(r => r.name + ': ' + (r.error ?? '')).join(' | ') : 'échec')}`);
		const swapParts = [
			sys?.zram_phys_mb != null ? `zram ${sys.zram_phys_mb} Mo phys (${sys.zram_data_mb ?? '—'} Mo data)` : '',
			sys?.disk_swap_total_mb != null ? `swap SSD ${sys.disk_swap_used_mb ?? 0}/${sys.disk_swap_total_mb} Mo` : '',
		].filter(Boolean).join(' · ');
		const text = [
			`Projet : ${project?.name ?? ''}`,
			`État : ${job.state}${job.error ? ' — ' + job.error : ''}`,
			`Tour : ${job.usage?.turn ?? job.usage?.calls ?? 0}/${job.usage?.max_turns ?? 200} · Durée : ${formatDuration(job.usage?.duration_s)}`,
			sys ? `PS5 : RAM dispo ${formatRam(sys)} / ${sys.ram_total_gb ?? '—'} Go · APU ${sys.apu_temp_c ?? '—'} °C${swapParts ? ' · ' + swapParts : ''}` : '',
			plan.length ? `Plan : ${done}/${plan.length}` : '',
			recentErrs.length ? `Dernières erreurs :\n${recentErrs.join('\n')}` : '',
		].filter(Boolean).join('\n');
		try {
			await navigator.clipboard.writeText(text);
		} catch {
			const ta = document.createElement('textarea');
			ta.value = text;
			ta.style.position = 'fixed';
			ta.style.opacity = '0';
			document.body.appendChild(ta);
			ta.select();
			document.execCommand('copy');
			ta.remove();
		}
		copiedDiag = true;
		setTimeout(() => { copiedDiag = false; }, 2000);
	}
	type StepGroup = { name: string; count: number; paths: string[]; text?: string };
	function groupSteps(events: AgentEvent[]): StepGroup[] {
		const out: StepGroup[] = [];
		for (const ev of events) {
			if (ev.state !== 'running' && ev.name !== 'direction') continue;
			const last = out.at(-1);
			if (last && last.name === ev.name && ev.name !== 'direction' && !ev.text) {
				last.count++;
				if (ev.path && !last.paths.includes(ev.path)) last.paths.push(ev.path);
			} else {
				out.push({ name: ev.name, count: 1, paths: ev.path ? [ev.path] : [], text: ev.text });
			}
		}
		return out.slice(-8);
	}
	type ActivityGroup = { name: string; ok: boolean | undefined; count: number; items: AgentEvent[] };
	function groupActivity(events: AgentEvent[]): ActivityGroup[] {
		const out: ActivityGroup[] = [];
		for (const ev of events) {
			if (ev.ok === undefined && !ev.result) continue;
			const last = out.at(-1);
			if (last && last.name === ev.name && last.ok === ev.ok) {
				last.count++;
				last.items.push(ev);
			} else {
				out.push({ name: ev.name, ok: ev.ok, count: 1, items: [ev] });
			}
		}
		return out;
	}
	function toggleWidePanel() {
		panelExpanded = !panelExpanded;
		const root = document.documentElement;
		if (panelExpanded) {
			const px = Math.max(420, Math.min(Math.round(innerWidth * 0.62), maxPanelWidth()));
			root.style.setProperty('--agent-w', `${px}px`);
		} else {
			root.style.removeProperty('--agent-w');
		}
	}
	function maxPanelWidth() {
		const sidebarHidden = document.documentElement.dataset.sidebar === 'hidden';
		const sideW = sidebarHidden ? 0 : (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--side-w')) || 295);
		return Math.max(300, Math.round(innerWidth - sideW - 340));
	}
	function portal(node: HTMLElement) {
		document.body.appendChild(node);
		return {
			destroy() {
				node.remove();
			},
		};
	}
	const states: Record<string, string> = $derived({
		queued: word('en attente', '待機中'), running: word('en cours', '実行中'),
		awaiting_approval: word('en attente d’approbation', '承認待ち'),
		stopping: word('arrêt en cours…', '停止中…'), stopped: word('arrêté', '停止済み'),
		done: word('vérifications réussies', '確認済み'), review: word('à vérifier', '要確認'),
		failed: word('interrompu', '中断'), interrupted: word('à reprendre', '再開待ち'),
	});
	function eventName(name: string) {
		const names: Record<string, string> = {
			waiting: word('attend son tour', '順番待ち'), loading: word('charge le modèle', 'モデル読み込み中'),
			thinking: word('réfléchit', '考え中'), list_files: word('parcourt le projet', 'ファイルを確認中'),
			search_code: word('recherche dans le code', 'コード検索'),
			file_outline: word('analyse la structure', '構造を解析'),
			read_file: word('lit un fichier', 'ファイル読み込み'), write_file: word('écrit un fichier', 'ファイル書き込み'),
			replace_text: word('modifie un fichier', 'ファイル編集'), save_notes: word('actualise sa mémoire', 'メモ更新'),
			install_library: word('installe une bibliothèque', 'ライブラリ導入'),
			run_terminal: word('exécute dans le terminal isolé', '隔離端末を実行'),
			update_plan: word('met à jour le plan', '計画を更新'),
			create_checkpoint: word('crée un checkpoint', 'チェックポイント作成'),
			checkpoint: word('checkpoint automatique', '自動チェックポイント'),
			generate_image: word('génère une image (FLUX)', '画像生成 (FLUX)'),
			blender_asset: word('crée un asset 3D (Blender)', '3Dアセット生成 (Blender)'),
			capture_screenshot: word('inspecte le rendu visuel', '画面キャプチャ確認'),
			run_checks: word('vérifie le site', 'サイト確認'), compact: word('allège son contexte', '履歴を圧縮'),
			naviguer_web: word('navigue sur le web', 'Webブラウザ操作'),
			chercher_sur_internet: word('cherche sur Internet', 'Web検索'),
			create_dir: word('crée un dossier', 'フォルダ作成'),
			delete_file: word('supprime un fichier', 'ファイル削除'),
			local_server: word('gère le serveur local', 'ローカルサーバー操作'),
			approval_pending: word('confirmation en attente', '承認待ち'),
			awaiting_approval: word('en attente d’approbation', '承認待ち'),
			approval_resolved: word('confirmation traitée', '承認処理済み'),
			verify: word('vérification indépendante', '独立検証'),
			loop: word('boucle détectée · change de stratégie', 'ループ検知・方針変更'),
			autonomy_continue: word('poursuit automatiquement', '自律続行'),
			retry_model: word('reprend après coupure', '切断後に再試行'),
			memory_pressure: word('pression mémoire · outil différé', 'メモリ圧迫・ツール延期'),
			direction: word('précision lue', '補足を読み込み'),
			invalid_tool: word('reprend un appel incomplet', 'ツール呼び出しを再試行'),
		};
		return names[name] ?? name;
	}
	async function loadList() {
		const list = await agentApi.list();
		if (!alive) return;
		projects = list.projects; onProjects(projects); models = list.models; environment = list.environment;
		if (!model) model = list.default_model ?? '';
	}
	let fullEventsLimit = $state<number | undefined>(undefined);
	let chooseToken = 0;
	async function choose(id: string) {
		error = ''; commandReply = ''; fullEventsLimit = undefined;
		const tok = ++chooseToken;
		try {
			const data = await agentApi.project(id);
			if (!alive || tok !== chooseToken) return;
			project = data; selected = id; onSelected(id); picker = false; tab = 'conversation';
			if (data.permission_level) permissionLevel = data.permission_level;
			model = data.jobs.at(-1)?.model ?? model;
			reflection = data.jobs.at(-1)?.reflection ?? 'balanced';
			if (data.jobs.at(-1)?.verify !== undefined) verify = !!data.jobs.at(-1)?.verify;
			await tick(); scroll?.resume();
		} catch (e) { if (tok === chooseToken) error = String((e as Error).message); }
	}
	async function refresh(id = selected) {
		const tok = chooseToken;
		const value = await agentApi.project(id, fullEventsLimit);
		if (alive && selected === id && tok === chooseToken) {
			project = value;
			if (value.permission_level) permissionLevel = value.permission_level;
			if (projects.find(p => p.id === id)?.updated !== value.updated) {
				projects = projects.map(p => p.id === id ? {...p, updated:value.updated} : p).sort((a,b) => b.updated-a.updated);
				onProjects(projects);
			}
		}
	}
	async function loadAllEvents() {
		fullEventsLimit = 0;
		await refresh();
	}
	onMount(() => {
		alive = true;
		api.permissions().then(p => { if (alive && p?.permission_level) permissionLevel = p.permission_level; }).catch(() => {});
		initialization = loadList().then(() => { if (projects[0]) return choose(projects[0].id); }).catch(e => { error = e.message; });
		return () => { alive = false; };
	});
	$effect(() => {
		const id = selected;
		if (!id) return;
		let active = true;
		let timer: ReturnType<typeof setTimeout>;
		async function poll() {
			try { await refresh(id); }
			catch { /* Keep the last saved state while the connection recovers. */ }
			// every second while mia.gent works, then calmly (each poll re-renders the project)
			if (active) timer = setTimeout(poll, document.hidden ? 8000 : running ? 1000 : 5000);
		}
		timer = setTimeout(poll, 1000);
		return () => { active = false; clearTimeout(timer); };
	});
	$effect(() => {
		if (!running) return;
		nowTs = Date.now();
		const id = setInterval(() => { nowTs = Date.now(); }, 1000);
		return () => clearInterval(id);
	});
	$effect(() => {
		if (!scroller || !column) return;
		const following = followAgentThread(scroller, column, (isFollowing) => { followingScroll = isFollowing; });
		scroll = following;
		return () => { following.destroy(); scroll = undefined; };
	});
	export function whenReady() { return initialization; }
	export function openPicker() { picker = true; }
	export function newProject() { if (submitting) return; selected = ''; project = null; draft = ''; commandReply = ''; error = ''; tab = 'conversation'; onSelected(''); }
	export async function openProject(id: string) { if (!submitting) await choose(id); }
	export async function deleteProject(id: string) { if (submitting) return; await choose(id); confirmDelete = true; }
	function resize() { resizeComposer(textarea); }
	$effect(() => { draft; if (textarea) { tick().then(resize); } });
	$effect(() => {
		if (!textarea) return;
		const field = textarea;
		let width = 0, font = '', frame = 0;
		const observer = new ResizeObserver(() => {
			const nextWidth = field.clientWidth, nextFont = getComputedStyle(field).font;
			if (width !== nextWidth || font !== nextFont) {
				width = nextWidth; font = nextFont;
				cancelAnimationFrame(frame); frame = requestAnimationFrame(resize);
			}
		});
		observer.observe(field);
		let active = true;
		document.fonts.ready.then(() => { if (active) resize(); });
		return () => { active = false; observer.disconnect(); cancelAnimationFrame(frame); };
	});
	async function create() {
		if (!name.trim() || submitting) return;
		submitting = true; error = '';
		try {
			const p = await agentApi.create(name.trim());
			await loadList(); await choose(p.id); name = '';
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function send() {
		if (!draft.trim() || submitting) return;
		const text = draft.trim(); submitting = true; error = '';
		try {
			if (text.startsWith('/') && !selected) {
				commandReply = text.toLowerCase() === '/help' ? COMMANDS.map(c => c[0] + ' — ' + (ja ? c[2] : c[1])).join('\n') : word('Commence un projet avec ta première demande.', '最初の依頼でプロジェクトを開始してください。');
				draft = ''; return;
			}
			if (!selected) {
				const p = await agentApi.create(Array.from(text.split('\n')[0].replace(/\s+/g, ' ').trim()).slice(0, 64).join(''));
				await loadList(); await choose(p.id);
			}
			if (text.startsWith('/')) {
				const reply = await agentApi.command(selected, text);
				commandReply = reply.usage ? word('Les compteurs sont affichés dans activité.', '使用状況を表示しました。') : reply.text;
				if (reply.usage) { side = 'activity'; tab = 'activity'; }
			} else {
				await agentApi.send(selected, text, model, reflection, verify);
				commandReply = '';
			}
			draft = ''; await refresh(); await tick(); scroll?.resume();
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function resumeJob() {
		if (!selected || running || submitting) return;
		submitting = true; error = '';
		try {
			await agentApi.resume(selected, model, reflection, verify, resumeGuidance);
			resumeGuidance = '';
			commandReply = '';
			await refresh(); await tick(); scroll?.resume();
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function stop() {
		error = '';
		try { await agentApi.stop(selected); await refresh(); }
		catch (e) { error = (e as Error).message; }
	}
	async function inspect(path: string) {
		try { source = await agentApi.file(selected, path); }
		catch (e) { error = (e as Error).message; }
	}
	async function importFiles(list: FileList | null) {
		if (!list?.length || running) return;
		submitting = true; error = '';
		try {
			// no project yet (Tao, 05/12: « impossible d'envoyer un fichier ») : one is made, named after the first file
			if (!selected) {
				const first = list[0].webkitRelativePath?.split('/')[0] || list[0].name.replace(/\.[^.]+$/, '');
				const p = await agentApi.create(Array.from(first.trim() || word('fichiers importés', '取り込んだファイル')).slice(0, 64).join(''));
				await loadList(); await choose(p.id);
			}
			for (const file of Array.from(list)) {
				if (file.size > 100000) throw Error(word('100 ko maximum par fichier.', 'ファイルは100KBまで。'));
				const path = file.webkitRelativePath ? file.webkitRelativePath.split('/').slice(1).join('/') : file.name;
				await agentApi.import(selected, path, await file.text());
			}
			await refresh(); previewRevision++;
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; if (uploads) uploads.value = ''; }
	}
	async function restore() {
		if (!confirmRestore) return;
		submitting = true; error = '';
		try {
			project = confirmRestore.kind === 'checkpoint'
				? await agentApi.restoreCheckpoint(selected, confirmRestore.id)
				: await agentApi.restore(selected, confirmRestore.id, confirmRestore.stage);
			previewRevision++; confirmRestore = null;
		}
		catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function saveManualCheckpoint() {
		if (!selected || running || submitting) return;
		submitting = true; error = '';
		try {
			const label = word('point manuel', '手動チェックポイント') + ' · ' + new Date().toLocaleTimeString(ja ? 'ja' : 'fr', {timeStyle: 'short'});
			project = await agentApi.createCheckpoint(selected, label);
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function remove() {
		submitting = true;
		try {
			await agentApi.remove(selected); project = null; selected = ''; confirmDelete = false;
			await loadList(); onSelected(''); if (projects[0]) await choose(projects[0].id);
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function switchWorkspace(opts: { workspace_mode?: 'ps5' | 'bridge'; tools_mode?: 'ps5' | 'bridge' }) {
		if (!selected || running || submitting) return;
		submitting = true; error = '';
		try {
			project = await agentApi.setWorkspace(selected, opts);
		} catch (e) { error = (e as Error).message; }
		finally { submitting = false; }
	}
	async function setPermission(lvl: PermissionLevel) {
		error = '';
		const prev = permissionLevel;
		permissionLevel = lvl;
		try {
			await api.saveSettings({ permission_level: lvl });
			permOpen = false;
			if (selected) await refresh();
		} catch (e) {
			permissionLevel = prev;
			error = (e as Error).message;
		}
	}
	async function decideApproval(approvalId: string, approve: boolean) {
		error = '';
		try {
			if (approve) await api.approveAction(approvalId);
			else await api.denyAction(approvalId);
			await refresh();
		} catch (e) { error = (e as Error).message; }
	}
	function openSide(view: string) { side = view; tab = view; }
	// the reasoning box follows its last line while it grows, unless the user scrolls up
	function tail(node: HTMLElement, _text: string) {
		let pinned = true;
		let prevTop = node.scrollTop;
		const onScroll = () => {
			const top = node.scrollTop;
			const atBottom = node.scrollHeight - top - node.clientHeight <= 16;
			if (top < prevTop - 1) pinned = false;
			else if (atBottom) pinned = true;
			prevTop = top;
		};
		const onWheel = (e: WheelEvent) => { if (e.deltaY < 0) pinned = false; };
		node.addEventListener('scroll', onScroll, { passive: true });
		node.addEventListener('wheel', onWheel, { passive: true });
		node.scrollTop = node.scrollHeight;
		prevTop = node.scrollTop;
		return {
			update() {
				if (pinned) {
					node.scrollTop = node.scrollHeight;
					prevTop = node.scrollTop;
				}
			},
			destroy() {
				node.removeEventListener('scroll', onScroll);
				node.removeEventListener('wheel', onWheel);
			},
		};
	}
</script>

{#snippet mobileTabs()}
	{#if project}
		<nav class="mobile-tabs glass" aria-label={word('vue du projet', '表示')} style:--tab={['conversation', 'preview', 'activity'].indexOf(tab)}>
			<span class="thumb" aria-hidden="true"></span>
			{#each [['conversation', word('discussion', '会話')], ['preview', word('aperçu', 'プレビュー')], ['activity', word('activité', '状況')]] as [id, label]}
				<button class:on={tab === id} aria-pressed={tab === id} onclick={() => { tab = id; if (id !== 'conversation') side = id; }}>{label}</button>
			{/each}
		</nav>
	{/if}
{/snippet}
{#snippet dock()}
<div class="agent-dock">

				<form class="composer glass" onsubmit={(e) => { e.preventDefault(); send(); }}>
					{#if commands.length}<div class="commands">
						{#each commands as c}<button type="button" onclick={() => { draft = c[0]; textarea?.focus(); }}><strong>{c[0]}</strong><span>{ja ? c[2] : c[1]}</span></button>{/each}
					</div>{/if}
					<textarea class="composer-input" bind:this={textarea} bind:value={draft} rows="1" oninput={resize} aria-label={word('message à mia.gent', 'mia.gentへのメッセージ')} placeholder={project ? word('décris une modification… ou /help', '変更内容を入力… または /help') : word('décris ton projet…', 'プロジェクトを説明…')}
						onkeydown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !matchMedia('(pointer: coarse)').matches) { e.preventDefault(); send(); } }}></textarea>
					<div class="composer-controls">
						<button class="round plus" type="button" onclick={() => (plusOpen = true)} aria-label={word('ajouter', '追加')}><Icon name="plus" size={1.1} /></button>
						<div class="choice-chips">
							<button type="button" class="choice-chip" disabled={running || submitting} onclick={() => openChoices('model')} aria-label={word('modèle et réflexion', 'モデルと思考')}><Icon name="spark" size={.85} /><span>{models.find(m => m.id === model)?.name ?? word('modèle', 'モデル')}<i>&nbsp;· {levelName(reflection)}{verify ? word(' · vérif.', ' · 検証') : ''}</i></span><Icon name="chevron" size={.7} /></button>
							<button type="button" class="choice-chip perm-chip" data-perm={permissionLevel} onclick={() => (permOpen = true)} aria-label={word('niveau de permissions', '権限レベル')} title={permDesc(permissionLevel)}><Icon name="shield" size={.85} /><span>{permName(permissionLevel)}</span><Icon name="chevron" size={.7} /></button>
						</div>

						<div class="send-actions">
						{#if running}<button class="round stop" type="button" onclick={stop} disabled={latest?.state === 'stopping'} aria-label={word('arrêter', '停止')}><Icon name="stop" size={1.05} /></button>{/if}
						<button class="round send" disabled={submitting || !draft.trim() || latest?.state === 'stopping'} aria-label={running ? word('envoyer une précision', '補足を送信') : word('envoyer', '送信')}><Icon name="up" size={1.05} /></button>
						</div>
					</div>
				</form>
</div>
{/snippet}
{#snippet projectPanel()}
{#if project}
				{#if desktop.current}
				<nav class="side-tabs" aria-label={word('panneau du projet', 'プロジェクトパネル')} style:--tab={side === 'preview' ? 0 : 1}>
					<span class="thumb" aria-hidden="true"></span>
					<button class:on={side === 'preview'} aria-pressed={side === 'preview'} onclick={() => (side = 'preview')}>{word('aperçu', 'プレビュー')}</button>
					<button class:on={side === 'activity'} aria-pressed={side === 'activity'} onclick={() => (side = 'activity')}>{word('activité', '状況')}</button>
				</nav>
				{/if}
				{#if side === 'preview'}
					<div class="preview-controls">
						<span>{project.name}</span>
						<div class="preview-actions">
							<button class="round" onclick={() => previewRevision++} aria-label={word('actualiser l’aperçu', '更新')}><Icon name="back" size={1} /></button>
							{#if desktop.current}<button class="round" class:on={panelExpanded} onclick={toggleWidePanel} aria-label={panelExpanded ? word('réduire le panneau', 'パネルを戻す') : word('agrandir le panneau', 'パネルを広げる')}><Icon name="sidebar" size={1} /></button>{/if}
							{#if project.files.includes('index.html')}<button class="round" onclick={() => (previewFullscreen = true)} aria-label={word('plein écran', '全画面表示')}><Icon name="expand" size={1} /></button>{/if}
						</div>
					</div>
					{#if project.files.includes('index.html')}
						<iframe title={word('aperçu isolé du projet', 'プロジェクトのプレビュー')} src={previewUrl} sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
					{:else}<p class="preview-empty">{word('l’aperçu apparaît quand index.html est créé.', 'index.htmlが作成されるとプレビューが表示されます。')}</p>{/if}
				{:else}
					<div class="inspector">
						<section class="telemetry-card">
							<h2>{word('état en direct', 'ライブ状態')}</h2>
							<div class="telemetry-grid">
								<div class="stat"><span>{word('tour', 'ターン')}</span><strong>{turnCount} / {maxTurns}</strong></div>
								<div class="stat"><span>{word('temps écoulé', '経過時間')}</span><strong>{formatDuration(elapsedSeconds)}</strong></div>
								<div class="stat" data-tone={ramTone(sys?.ram_available_gb)}><span><i class="dot" aria-hidden="true"></i>{word('RAM dispo', '空きRAM')}</span><strong>{formatRam(sys)}{#if sys?.ram_total_gb}<small>/{sys.ram_total_gb} Go</small>{/if}</strong></div>
								<div class="stat" data-tone={apuTone(sys?.apu_temp_c)}><span><i class="dot" aria-hidden="true"></i>{word('APU', 'APU温度')}</span><strong>{sys?.apu_temp_c != null ? `${sys.apu_temp_c} °C` : '—'}</strong></div>
								{#if sys?.zram_phys_mb != null}
									<div class="stat"><span>{word('zram phys.', 'zram物理')}</span><strong>{sys.zram_phys_mb} Mo{#if sys.zram_data_mb != null}<small> ({sys.zram_data_mb})</small>{/if}</strong></div>
								{/if}
								{#if sys?.disk_swap_total_mb != null}
									<div class="stat"><span>{word('swap SSD', 'SSDスワップ')}</span><strong>{sys.disk_swap_used_mb ?? 0} Mo<small>/{Math.round(sys.disk_swap_total_mb / 1024)} Go</small></strong></div>
								{/if}
							</div>
						</section>
						<section>
							<h2>{word('environnement', '環境')}</h2>
							<div class="info"><span>{word('fichiers du projet', 'プロジェクト配置')}</span><span>
								<button class="ws-chip" class:on={(project.workspace_mode ?? 'ps5') === 'ps5'} disabled={running || submitting} onclick={() => switchWorkspace({ workspace_mode: 'ps5' })}>PS5</button>
								<button class="ws-chip" class:on={project.workspace_mode === 'bridge'} disabled={running || submitting} onclick={() => switchWorkspace({ workspace_mode: 'bridge' })}>Mac/PC</button>
							</span></div>
							<div class="info"><span>{word('exécution des outils', 'ツール実行先')}</span><span>
								<button class="ws-chip" class:on={(project.tools_mode ?? 'ps5') === 'ps5'} disabled={running || submitting} onclick={() => switchWorkspace({ tools_mode: 'ps5' })}>PS5</button>
								<button class="ws-chip" class:on={project.tools_mode === 'bridge'} disabled={running || submitting} onclick={() => switchWorkspace({ tools_mode: 'bridge' })}>Mac/PC</button>
							</span></div>
							{#if project.workspace_mode === 'bridge' || project.tools_mode === 'bridge'}
								<div class="info"><span>Mia.bridge</span><span>{project.bridge?.online ? `${project.bridge.device_name} · ${project.bridge.root_label}` : word('hors ligne (secours PS5)', 'オフライン（PS5で継続）')} <button class="ws-link" onclick={() => (bridgeOpen = true)}>{word('configurer', '設定')}</button></span></div>
							{:else}
								<div class="info"><span>{word('exécution', '実行環境')}</span><span>{environment}</span></div>
							{/if}
							<div class="info"><span>{word('modèle', 'モデル')}</span><span>{models.find(m => m.id === (latest?.model ?? model))?.name ?? model}</span></div>
							<div class="info"><span>{word('outils', 'ツール')}</span><span>{word('fichiers · terminal · navigateur · FLUX/Blender', 'ファイル・端末・ブラウザ・FLUX/Blender')}</span></div>
						</section>
						{#if (project.plan ?? []).length}<section><h2>{word('plan', '計画')} ({(project.plan ?? []).filter(t => t.status === 'done').length}/{(project.plan ?? []).length})</h2><ul class="plan-list">{#each project.plan ?? [] as task (task.id)}<li class={task.status}><span class="plan-mark">{task.status === 'done' ? '✓' : task.status === 'in_progress' ? '…' : task.status === 'blocked' ? '!' : '○'}</span><span>{task.title}{#if task.note}<small>{task.note}</small>{/if}</span></li>{/each}</ul></section>{/if}
						<section><h2>{word('contexte', 'コンテキスト')}</h2><div class="info"><span>{contextEstimated ? '≈ ' : ''}{number(contextTokens)} / {number(contextLimit)}</span><span>{contextPercent} %</span></div><div class="context-meter" role="meter" aria-label={word('contexte occupé', '使用中のコンテキスト')} aria-valuenow={contextPercent} aria-valuemin="0" aria-valuemax="100"><span style:width={contextPercent + '%'}></span></div><small>{word('instructions, conversation et résultats d’outils', '指示・会話・ツール結果')}</small></section>
						<section><h2>{word('usage de la tâche', 'タスクの使用状況')}</h2><div class="info"><span>{word('entrée cumulée', '入力合計')}</span><span>{usage.estimated ? '≈ ' : ''}{number(usage.input_tokens)}</span></div><div class="info"><span>{word('dont cache réutilisé', 'うちキャッシュ')}</span><span>{number(usage.cached_tokens)}</span></div><div class="info"><span>{word('sortie cumulée', '出力合計')}</span><span>{usage.estimated ? '≈ ' : ''}{number(usage.output_tokens)}</span></div><div class="info"><span>{word('dont réflexion', 'うち思考')}</span><span>{usage.reasoning_estimated ? '≈ ' : ''}{number(usage.reasoning_tokens)}</span></div><div class="info"><span>{word('débit', '生成速度')}</span><span>{number(usage.decode_tokens_s)} t/s</span></div><div class="info"><span>{word('appels · durée', '呼出・経過')}</span><span>{number(usage.calls)} · {formatDuration(elapsedSeconds)}</span></div><small>{word('— : mesure non fournie · ≈ : estimation', '—：未提供・≈：推定値')}</small></section>
						<section><h2>{word('fichiers', 'ファイル')}</h2>{#if !project.files.length}<small>{word('aucun fichier pour le moment', 'ファイルはまだありません')}</small>{/if}{#each project.files as path}<button class="file" onclick={() => inspect(path)}><Icon name="file" size={0.9} /><span>{path}</span></button>{/each}<button class="result-link" onclick={() => uploads?.click()} disabled={running || submitting}>{word('importer des fichiers', 'ファイルを追加')}</button></section>
						{#if project.notes}<section><details><summary>{word('mémoire du projet', 'プロジェクトのメモ')}</summary><pre>{project.notes}</pre></details></section>{/if}
						{#if latest}<section><h2>{word('activité', '実行履歴')}</h2>
							{#each groupActivity(latest.events) as group, i (i)}
								<details class="event"><summary><span class:failed={group.ok === false}>{group.ok === false ? '!' : '✓'}</span> {eventName(group.name)}{#if group.count > 1}<span class="count-pill">×{group.count}</span>{:else if group.items[0]?.result?.saved} · {group.items[0].result.saved}{/if}</summary>
									{#each group.items as event, j (j)}
										{#if group.count > 1 && (event.path || event.result?.saved)}<p class="check muted">{event.path ?? event.result?.saved}</p>{/if}
										{#if event.result?.diff}<pre class="diff">{event.result.diff}</pre>{/if}
										{#if event.result?.summary}<p class="check">{event.result.summary}</p>{/if}
										{#each event.result?.issues ?? [] as iss}<p class="check failed">! {iss}</p>{/each}
										{#if event.result?.error}<p class="job-error">{event.result.error}</p>{/if}
										{#if event.result?.details}<pre>{event.result.details}</pre>{/if}
										{#each Array.isArray(event.result?.results) ? event.result.results : [] as check}<p class="check" class:failed={!check.pass}>{check.pass ? '✓' : '!'} {check.name}{#if check.error}<small>{check.error}</small>{/if}</p>{/each}
									{/each}
								</details>
							{/each}
						</section>{/if}
						{#if project.jobs.length}<section><h2>{word('versions', '履歴')}</h2>{#each project.jobs.slice().reverse() as job (job.id)}<div class="version"><span>{new Date(job.created * 1000).toLocaleString(ja ? 'ja' : 'fr', {dateStyle:'short', timeStyle:'short'})}</span><span><button disabled={running || submitting} onclick={() => (confirmRestore = {id: job.id, stage: 'before'})}>{word('avant', '前')}</button><button disabled={running || submitting} onclick={() => (confirmRestore = {id: job.id, stage: 'after'})}>{word('après', '後')}</button></span></div>{/each}</section>{/if}
						<section><h2>{word('checkpoints', 'チェックポイント')}</h2>{#each (project.checkpoints ?? []).slice(0, 12) as cp (cp.id)}<div class="version"><span class="cp-label">{#if !cp.auto}<span class="cp-badge">{word('manuel', '手動')}</span>{/if}{cp.label} <small>({cp.files_count})</small></span><button disabled={running || submitting} onclick={() => (confirmRestore = {id: cp.id, stage: 'checkpoint', kind: 'checkpoint', label: cp.label})}>{word('restaurer', '復元')}</button></div>{/each}{#if !(project.checkpoints ?? []).length}<small>{word('créés automatiquement avant les modifications importantes', '大きな変更前に自動作成されます')}</small>{/if}<button class="result-link" disabled={running || submitting} onclick={saveManualCheckpoint}>{word('créer un checkpoint', 'チェックポイントを作成')}</button></section>
						<div class="actions-row"><a class="result-link" href={running ? undefined : agentApi.exportUrl(selected)} aria-disabled={running} download={project.export_filename ?? 'mia-gent.zip'}>{word('télécharger', 'ダウンロード')}</a><button class="delete-project" disabled={running || submitting} onclick={() => (confirmDelete = true)}>{word('supprimer', '削除')}</button></div>
					</div>
				{/if}{:else}<p class="preview-empty">{word('Les fichiers et l’activité de ton projet apparaîtront ici.', 'ファイルと実行状況がここに表示されます。')}</p>{/if}
{/snippet}
<svelte:window onkeydown={(e) => { if (e.key === 'Escape' && previewFullscreen) previewFullscreen = false; }} />
<section class="agent-workspace" class:reduced class:starting={!project} data-tab={tab} aria-label="mia.gent">
	{@render mobileTabs()}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if project}<div class="panes"><div class="conversation-pane">				<div class="agent-thread" bind:this={scroller}><div class="agent-column" bind:this={column}>
					{#if !project.jobs.length && !(project.pending ?? []).length}<p class="first-step"><Icon name="spark" size={1.4} /><br />{word('décris ce que tu veux construire ou changer : mia.gent écrit les fichiers et vérifie le site.', '作りたいもの・直したいことを書いてね。mia.gent がファイルを書いて確認します。')}</p>{/if}
{#each project.jobs as job (job.id)}
						<AgentTurn
							{job}
							isLatest={job.id === latest?.id}
							{ja}
							{nowTs}
							hasPreview={project.files.includes('index.html')}
							{sys}
							{submitting}
							{copiedDiag}
							bind:resumeGuidance
							onOpenPreview={() => openSide('preview')}
							onResume={resumeJob}
							onCopyDiag={() => copyDiagnostic(job)}
							onLoadMoreEvents={loadAllEvents}
							{eventName}
							stateLabel={(st) => states[st] ?? st}
							{formatDuration}
							{ramTone}
							{apuTone}
						/>
					{/each}
					{#each project.pending_approvals ?? [] as req (req.id)}
						<div class="approval-card" class:hard={req.hard_confirm} role="alert">
							<div class="approval-head">
								<strong>{req.hard_confirm ? word('Confirmation obligatoire', '必須確認') : word('Confirmation requise', '承認が必要です')}</strong>
								<span class="meta-pill">{req.scope} · {req.action}</span>
							</div>
							<p>{req.summary || req.reason || String(req.payload?.command ?? req.payload?.path ?? req.payload?.url ?? req.action)}</p>
							<div class="approval-actions">
								<button class="approve-btn" onclick={() => decideApproval(req.id, true)}>{word('Autoriser', '許可')}</button>
								<button class="deny-btn" onclick={() => decideApproval(req.id, false)}>{word('Refuser', '拒否')}</button>
							</div>
						</div>
					{/each}
					{#each project.pending ?? [] as message}<article class="question pending"><div class="bubble">{message.prompt}<small>{word('en attente · lue à la prochaine étape', '次のステップで読み込み')}</small></div></article>{/each}
					{#if commandReply}<pre class="command-reply">{commandReply}</pre>{/if}
				</div></div>
	{#if !followingScroll}<button type="button" class="jump-bottom glass" onclick={() => scroll?.resume()} aria-label={word('revenir en bas', '下に戻る')}>↓ {word('bas', '最新')}</button>{/if}

	{#if desktop.current}{@render dock()}{/if}
	</div>{#if !desktop.current}<aside class="side-pane glass">{@render projectPanel()}</aside>{/if}</div>{/if}
	{#if !project}
		<div class="hero">
			<span class="hero-mark" aria-hidden="true"><Icon name="tools" size={1.6} /></span>
			<h1 class="serif">{word('on construit quoi ?', '何を作る？')}</h1>
			<p>{word('mia.gent crée et modifie des petits sites, ici, sur la PS5.', 'mia.gent は小さなサイトを作って直します。PS5の中で。')}</p>
		</div>
	{/if}
	{#if !desktop.current || !project}{@render dock()}{/if}
	{#if !project && projects.length}
		<div class="recent">
			<h2>{word('reprendre', '続きから')}</h2>
			<div class="recent-list">
				{#each projects.slice(0, 6) as p, i (p.id)}
					<button style:--row={i} onclick={() => choose(p.id)}><Icon name="folder" size={1} /><span>{p.name}</span></button>
				{/each}
			</div>
		</div>
	{/if}
	{#if !project && commandReply}<pre class="command-reply">{commandReply}</pre>{/if}
	<input hidden type="file" multiple accept=".html,.css,.js,.mjs,.json,.md,.svg,.txt" bind:this={uploads} onchange={(e) => importFiles(e.currentTarget.files)} />
</section>
{#if desktop.current}<Sheet open={false} persistent side right label={word('activité et contexte', '状況とコンテキスト')} onClose={() => {}}><ResizeHandle name="--agent-w" edge="left" min={280} max={maxPanelWidth} label={word('largeur du panneau', 'パネルの幅')} />{@render projectPanel()}</Sheet>{/if}
{#if previewFullscreen && project && project.files.includes('index.html')}
	<div class="preview-fullscreen" use:portal role="dialog" aria-modal="true" aria-label={word('aperçu plein écran', '全画面プレビュー')}>
		<div class="preview-fs-bar glass">
			<span>{project.name}</span>
			<div class="preview-actions">
				<button class="round" onclick={() => previewRevision++} aria-label={word('actualiser l’aperçu', '更新')}><Icon name="back" size={1} /></button>
				<button class="round" onclick={() => (previewFullscreen = false)} aria-label={word('quitter le plein écran', '全画面を閉じる')}><Icon name="x" size={1.1} /></button>
			</div>
		</div>
		<iframe title={word('aperçu plein écran du projet', '全画面プレビュー')} src={previewUrl} sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
	</div>
{/if}
<BlenderSheet open={blenderOpen} onClose={() => blenderOpen = false} {ja} />
<BridgeSheet open={bridgeOpen} onClose={() => { bridgeOpen = false; if (selected) refresh(); }} {ja} />
<Sheet open={permOpen} centered label={word('niveau de permissions', '権限レベル')} onClose={() => (permOpen = false)}>
	<h2 class="serif">{word('permissions', '権限レベル')}</h2>
	<p class="perm-intro">{word('Choisis le degré d’autonomie de Mia. Modifiable à tout moment, mémorisé pour ton compte.', 'Miaの自律レベルを選択します。会話中でも変更でき、アカウントごとに保存されます。')}</p>
	<div class="perm-list">
		{#each permLevels as lvl (lvl)}
			<button type="button" class="perm-opt" class:on={permissionLevel === lvl} onclick={() => setPermission(lvl)}>
				<span class="perm-opt-main">
					<strong>{permName(lvl)}</strong>
					<small>{permDesc(lvl)}</small>
				</span>
				{#if permissionLevel === lvl}<span class="tick"><Icon name="check" size={.8} /></span>{/if}
			</button>
		{/each}
	</div>
	<p class="perm-guard">{word('L’isolation des dossiers, la sandbox Seatbelt, les règles SSRF et les confirmations obligatoires (paiements, sécurité, suppressions irréversibles) restent toujours actives.', 'フォルダ分離・Seatbeltサンドボックス・SSRF保護・必須確認（決済/セキュリティ/不可逆操作）は常に有効です。')}</p>
</Sheet>
<Sheet open={choicesOpen} centered label={word('modèle et réflexion', 'モデルと思考')} onClose={() => choicesOpen = false}>
	<h2 class="serif">{word('modèle', 'モデル')}</h2>
	<div class="project-list">
		{#each models as m, index (m.id)}
			<button class:on={model === m.id} style:--row={Math.min(index, 5)} onclick={() => (model = m.id)}>
				<span>{m.name}</span>
				<small>{Math.round(m.context / 1024)}k</small>
				{#if model === m.id}<span class="tick"><Icon name="check" size={.8} /></span>{/if}
			</button>
		{/each}
	</div>
	<h2 class="serif">{word('réflexion', '思考')}</h2>
	<div class="levels" style:--level={levels.indexOf(reflection)}>
		<span class="thumb" aria-hidden="true"></span>
		{#each levels as level (level)}
			<button class:on={reflection === level} aria-pressed={reflection === level} onclick={() => (reflection = level)}>{levelName(level)}</button>
		{/each}
	</div>
	<label class="verify-toggle">
		<input type="checkbox" bind:checked={verify} />
		<span>
			<strong>{word('vérification indépendante', '独立検証モード')}</strong>
			<small>{word('le modèle inspecte et teste dans un contexte vierge avant livraison', '同じモデルが新しいコンテキストで納品前に検証します')}</small>
		</span>
	</label>
	<button class="create done" onclick={() => (choicesOpen = false)}>{word('ok', 'OK')}</button>
</Sheet>
<Sheet open={plusOpen} label={word('ajouter', '追加')} onClose={() => (plusOpen = false)}>
	<div class="plus-grid">
		<button disabled={running || submitting} onclick={() => { plusOpen = false; uploads?.click(); }}>
			<Icon name="file" size={1.6} /><span>{word('importer des fichiers', 'ファイルを追加')}</span>
			<small>{project ? word('html, css, js, svg…', 'html・css・js・svg…') : word('un projet est créé avec', 'プロジェクトを作って追加')}</small>
		</button>
		<button onclick={() => { plusOpen = false; blenderOpen = true; }}>
			<Icon name="tools" size={1.6} /><span>Blender</span><small>{word('une scène 3d sur ton pc', 'PCで3Dシーン')}</small>
		</button>
		<button onclick={() => { plusOpen = false; bridgeOpen = true; }}>
			<Icon name="folder" size={1.6} /><span>Mia.bridge</span><small>{word('dossier local Mac / Windows', 'Mac/PCローカル連携')}</small>
		</button>
	</div>
</Sheet>

<Sheet open={picker} label={word('mes projets', 'プロジェクト')} onClose={() => { picker = false; projectFilter = ''; }} centered>
	<div class="picker-head">
		<h2 class="serif">{word('mes projets', 'プロジェクト')}</h2>
		{#if projects.length}<span class="picker-count">{projects.length}</span>{/if}
	</div>
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	{#if projects.length > 3}
		<div class="project-search">
			<Icon name="search" size={0.95} />
			<input type="search" bind:value={projectFilter} placeholder={word('filtrer les projets…', 'プロジェクトを検索…')} aria-label={word('filtrer les projets', 'プロジェクトを検索')} />
		</div>
	{/if}
	<div class="project-list">
		{#each filteredProjects as p, index (p.id)}
			<div class="project-row" class:on={selected === p.id} style:--row={Math.min(index, 5)}>
				<button class="project-pick" onclick={() => choose(p.id)}>
					<Icon name="folder" size={1.05} />
					<span class="project-meta">
						<span class="project-title">{p.name}</span>
						<small>{formatDate(p.updated)}</small>
					</span>
					{#if selected === p.id}<span class="tick"><Icon name="check" size={.75} /></span>{/if}
				</button>
				<button class="project-del" type="button" disabled={submitting} aria-label={word('supprimer ce projet', 'このプロジェクトを削除')} onclick={() => { picker = false; deleteProject(p.id); }}>
					<Icon name="trash" size={0.9} />
				</button>
			</div>
		{:else}
			<p class="preview-empty">{projectFilter.trim() ? word('aucun projet trouvé.', '該当するプロジェクトがありません。') : word('aucun projet pour le moment.', 'プロジェクトはまだありません。')}</p>
		{/each}
	</div>
	<form class="project-create" onsubmit={(e) => { e.preventDefault(); create(); }}><label for="agent-project-name">{word('nouveau projet', '新しいプロジェクト')}</label><input id="agent-project-name" bind:value={name} maxlength="80" placeholder={word('nom du projet…', 'プロジェクト名…')} /><button class="create" disabled={!name.trim() || submitting}>{word('créer', '作成')}</button></form>
</Sheet>
<Sheet open={!!source} full label={source?.path ?? ''} onClose={() => (source = null)} centered>
	<h2 class="serif">{source?.path}</h2><pre class="source">{source?.content}</pre>
</Sheet>
<Sheet open={!!confirmRestore || confirmDelete} centered label={word('confirmer', '確認')} onClose={() => { confirmRestore = null; confirmDelete = false; }}>
	<h2 class="serif">{confirmDelete ? word('supprimer ce projet ?', 'プロジェクトを削除しますか？') : word('restaurer cette version ?', 'この履歴に戻しますか？')}</h2>
	<p class="confirm-note">{confirmDelete ? word('les fichiers et les versions seront supprimés.', 'ファイルと履歴が削除されます。') : word('les fichiers de la version choisie seront rétablis.', '選択した変更前のファイルに戻します。')}</p>
	<div class="confirm-actions"><button onclick={() => { confirmRestore = null; confirmDelete = false; }}>{word('garder', 'キャンセル')}</button><button class="create" disabled={submitting} onclick={() => confirmDelete ? remove() : restore()}>{word('confirmer', '確認')}</button></div>
</Sheet>

<style>
	.agent-workspace { position:absolute; inset:4.4rem 0.65rem 0.5rem; display:flex; flex-direction:column; min-width:0; gap:0.55rem; }
	.panes { flex:1; min-height:0; display:grid; grid-template-columns:minmax(0,1fr); gap:.8rem; }
	.conversation-pane { min-width:0; min-height:0; display:flex; flex-direction:column; }
	.agent-thread { overflow-y:auto; overflow-x:hidden; flex:1; min-height:0; min-width:0; overscroll-behavior:contain; }
	.agent-column { padding:1.4rem .55rem 1rem; display:grid; grid-template-columns:minmax(0,1fr); gap:1.3rem; min-width:0; max-width:100%; box-sizing:border-box; }
	.question { display:flex; justify-content:flex-end; }
	.bubble { background:var(--fill); color:var(--on-fill); border-radius:1.3rem 1.3rem .3rem 1.3rem; padding:.65rem .9rem; max-width:90%; white-space:pre-wrap; overflow-wrap:anywhere; }
	.result-link { display:inline-flex; align-items:center; gap:.4rem; color:var(--accent); font-size:.78rem; margin-top:.6rem; padding:.4rem .2rem; }
	.composer { position:relative; margin:0; border-radius:var(--box-corner); padding:.55rem; background:var(--glass-strong); flex:none; }
	.composer-controls { display:flex; flex-wrap:nowrap; align-items:center; gap:.25rem; }
	.round { flex:none; width:2.6rem; height:2.6rem; border-radius:50%; display:grid; place-items:center; }
	.send,.stop { background:var(--tint); }
	.agent-dock { flex:none; min-width:0; width:100%; }
	.starting .agent-dock { margin:auto; max-width:46rem; }
	.composer:focus-within { box-shadow:var(--glass-shadow),0 0 0 3px var(--tint); }
	.choice-chips { display:flex; align-items:center; gap:.3rem; min-width:0; flex:1; flex-wrap:wrap; }
	.choice-chip { display:inline-flex; align-items:center; gap:.3rem; min-width:0; max-width:100%; padding:.45rem .6rem; border-radius:1.2rem; background:var(--tint); color:var(--accent-ink); font-size:.78rem; }
	.perm-chip[data-perm="read_only"] { background: color-mix(in oklab, var(--ink-3) 14%, var(--card)); color: var(--ink-2); }
	.perm-chip[data-perm="full_auto"] { background: color-mix(in oklab, #2e9e5b 18%, var(--card)); color: #1f7a44; }
	.perm-intro { font-size:.8rem; color:var(--ink-2); margin:.35rem 0 .8rem; line-height:1.4; }
	.perm-list { display:grid; gap:.45rem; margin-bottom:.85rem; }
	.perm-opt { display:flex; align-items:center; gap:.65rem; padding:.75rem .85rem; border-radius:1rem; background:var(--card); border:.5px solid var(--line); text-align:left; cursor:pointer; }
	.perm-opt.on { background:var(--tint); border-color:transparent; }
	.perm-opt-main { display:grid; gap:.18rem; min-width:0; }
	.perm-opt-main strong { font-size:.88rem; }
	.perm-opt-main small { font-size:.74rem; color:var(--ink-2); line-height:1.35; }
	.perm-guard { font-size:.72rem; color:var(--ink-3); line-height:1.4; margin:0; }
	.approval-card.hard { border-color: color-mix(in srgb, #d64545 65%, var(--line)); }
	.choice-chip span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
	.send-actions { display:flex; flex:none; margin-left:auto; }
	.send { background:var(--fill); color:var(--on-fill); }
	.send:disabled { opacity:.45; }
	.pending small { display:block; margin-top:.4rem; font-size:.7rem; opacity:.7; }

	.commands { position:absolute; bottom:calc(100% + .5rem); left:.5rem; right:.5rem; border-radius:1rem; background:var(--paper); border:1px solid var(--line); padding:.35rem; box-shadow:var(--bar-shadow); }
	.commands button { display:flex; width:100%; justify-content:space-between; gap:1rem; padding:.65rem; border-radius:.7rem; text-align:left; font-size:.78rem; }
	.commands span { color:var(--ink-2); }.commands strong { font-weight:500; }
	.side-pane { min-height:0; min-width:0; border-radius:1.4rem; display:flex; flex-direction:column; overflow:hidden; animation:arrive .3s var(--ease); }
	.side-tabs,.mobile-tabs { display:flex; gap:.25rem; padding:.5rem; flex:none; }
	.side-tabs button,.mobile-tabs button { padding:.45rem .65rem; font-size:.78rem; border-radius:1rem; }
	button.on { background:var(--tint); } .mobile-tabs { display:none; }
	.inspector { overflow-y:auto; padding:.4rem 1rem 1rem; min-height:0; }
	.inspector section { margin-bottom:1.3rem; } .inspector h2 { font-family:var(--serif); font-weight:400; font-size:1.05rem; margin-bottom:.5rem; }
	.info { display:flex; justify-content:space-between; gap:.7rem; font-size:.72rem; padding:.16rem 0; font-variant-numeric:tabular-nums; }
	.info span:first-child { color:var(--ink-2); } .info span:last-child { text-align:right; }
	.inspector small { color:var(--ink-3); font-size:.65rem; display:block; padding-top:.2rem; }
	.context-meter { height:4px; border-radius:4px; background:var(--tint); margin:.45rem 0; overflow:hidden; }
	.context-meter span { display:block; height:100%; background:var(--accent); transition:width .4s var(--ease); }
	.file { display:flex; align-items:center; gap:.4rem; width:100%; text-align:left; padding:.35rem 0; font-size:.72rem; }
	.file span { overflow-wrap:anywhere; min-width:0; }
	summary { font-size:.72rem; color:var(--ink-2); padding:.35rem 0; cursor:pointer; }
	pre { white-space:pre-wrap; overflow-wrap:anywhere; font-size:.7rem; background:var(--tint); border-radius:.7rem; padding:.65rem; max-width:100%; }
	.source { max-height:calc(var(--screen-h) - 12rem); overflow:auto; margin-top:1rem; }
	.event { margin:.2rem 0; } .check { font-size:.7rem; padding:.3rem 0; } .failed,.job-error,.error { color:var(--danger,var(--accent)); }
	.job-error { font-size:.76rem; padding:.4rem 0; } .error { font-size:.78rem; padding:.4rem; }
	.version { display:flex; align-items:center; justify-content:space-between; gap:.5rem; font-size:.65rem; margin:.3rem 0; }
	.version button { padding:.4rem; border-radius:.8rem; background:var(--tint); }
	.preview-controls { display:flex; align-items:center; justify-content:space-between; gap:.5rem; padding:.4rem .6rem; font-size:.72rem; flex:none; }
	.preview-controls > span { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; line-height:1.2; }
	iframe { flex:1; width:100%; min-height:0; border:0; background:var(--paper); }
	.preview-empty { padding:2rem 1rem; color:var(--ink-2); font-size:.85rem; }
	.delete-project { color:var(--ink-3); font-size:.68rem; padding:.5rem 0; }
	.project-create label { font-size:.78rem; color:var(--ink-2); }
	.project-create input { width:100%; font:inherit; background:var(--tint); border:1px solid var(--line); border-radius:1rem; padding:.7rem; color:var(--ink); }

	.create { display:inline-flex; justify-content:center; align-items:center; gap:.5rem; background:var(--fill); color:var(--on-fill); padding:.7rem 1rem; border-radius:1.2rem; }
	.project-list { display:grid; gap:.4rem; margin:1rem 0; } .project-list button { display:flex; align-items:center; gap:.6rem; padding:.75rem; border-radius:1rem; text-align:left; }
	@media(max-width:999px) {
		.project-list button {
			animation: rise .6s var(--ease-out) both;
			animation-delay: calc(var(--row) * 45ms);
		}
	}
	.project-create { display:grid; gap:.5rem; margin:1rem 0; } .confirm-note { margin:1rem 0; color:var(--ink-2); }
	.confirm-actions { display:flex; justify-content:flex-end; gap:1rem; margin-top:1rem; }
	@media(hover:hover) { .file:hover,.result-link:hover,.commands button:hover,.project-list button:hover { background:var(--tint); } }
	@media(max-width:999px) {
		.agent-workspace { inset:calc(env(safe-area-inset-top) + 4.7rem) .5rem var(--composer-bottom); }
		:global(:root[data-keyboard]) .starting .agent-dock { margin-top:auto; margin-bottom:0; }
		.panes { display:flex; flex-direction:column; }
		.conversation-pane,.side-pane { flex:1; min-height:0; }
		.agent-workspace[data-tab="conversation"] .side-pane { display:none; }
		.agent-workspace:not([data-tab="conversation"]) .conversation-pane { display:none; }
		.side-tabs { display:none; }.inspector { padding:1rem; }.composer { margin-inline:calc(var(--side-gap) - .5rem); }
		.agent-column { padding-top:.8rem; }
	}
	@keyframes arrive { from { transform:translateY(.6rem); } to { transform:translateY(0); } }
	@keyframes pulse {
		0%,100% { transform:translateY(0); opacity:.35; }
		50% { transform:translateY(-3px); opacity:1; }
	}
	.reduced .side-pane { animation:none; }.reduced .context-meter span { transition:none; }
	@media(prefers-reduced-motion:reduce) { .side-pane { animation:none; }.context-meter span { transition:none; } }

	/* ---- design (Claude, 11/11): one calm column, a greeting, sliding segmented controls ---- */
	.starting { justify-content:center; }
	.hero { text-align:center; padding:0 1rem 1.4rem; animation:rise .8s var(--ease-out) both; }
	.hero-mark { display:inline-grid; place-items:center; width:3.4rem; height:3.4rem; border-radius:50%; background:var(--tint); color:var(--accent-ink); margin-bottom:1rem; animation:pop .7s var(--spring) both; }
	.hero h1 { margin:0; font-weight:400; font-size:clamp(2rem, 8vw, 2.7rem); line-height:1.1; letter-spacing:-.015em; }
	.hero p { margin:.6rem auto 0; max-width:22rem; color:var(--ink-2); font-size:.95rem; line-height:1.45; }
	.starting .agent-dock { margin:0 auto; max-width:46rem; }
	.recent { margin:1.6rem auto 0; width:100%; max-width:46rem; padding:0 .4rem; }
	.recent h2 { font-size:.75rem; font-weight:500; letter-spacing:.06em; color:var(--ink-3); margin:0 .3rem .6rem; }
	.recent-list { display:flex; gap:.5rem; overflow-x:auto; scrollbar-width:none; padding-bottom:.2rem; }
	.recent-list::-webkit-scrollbar { display:none; }
	.recent-list button { flex:none; display:flex; align-items:center; gap:.5rem; max-width:14rem; padding:.7rem .95rem; border-radius:1.1rem; background:var(--card); border:.5px solid var(--line); color:var(--ink); animation:rise .6s var(--ease-out) both; animation-delay:calc(var(--row) * 50ms + 200ms); }
	.recent-list span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:.9rem; }
	.recent-list :global(svg) { color:var(--accent-ink); }
	.mobile-tabs { position:relative; display:none; grid-template-columns:repeat(3, 1fr); gap:0; padding:.25rem; border-radius:1.5rem; align-self:center; width:min(100%, 22rem); flex:none; }
	.mobile-tabs .thumb { position:absolute; top:.25rem; bottom:.25rem; left:.25rem; width:calc((100% - .5rem) / 3); border-radius:1.25rem; background:var(--tint); transform:translateX(calc(var(--tab) * 100%)); transition:transform .5s var(--spring); }
	.mobile-tabs button { position:relative; padding:.55rem .4rem; border-radius:1.25rem; font-size:.82rem; color:var(--ink-2); background:none; transition:color .35s var(--ease); }
	.mobile-tabs button.on { color:var(--accent-ink); background:none; }
	.choice-chip i { font-style:normal; color:var(--ink-3); }
	.plus { background:var(--card); border:.5px solid var(--line); }
	.plus-grid { display:grid; grid-template-columns:1fr 1fr; gap:.6rem; padding:.4rem 0 .2rem; }
	.plus-grid button { display:grid; justify-items:center; gap:.35rem; padding:1.2rem .6rem; border-radius:1.3rem; background:var(--card); border:.5px solid var(--line); text-align:center; }
	.plus-grid button :global(svg) { color:var(--accent-ink); }
	.plus-grid span { font-size:.95rem; }
	.plus-grid small { font-size:.72rem; color:var(--ink-3); }
	.tick { margin-left:auto; display:grid; place-items:center; width:1.4rem; height:1.4rem; border-radius:50%; background:var(--fill); color:var(--on-fill); animation:pop .4s var(--spring) both; }
	.project-list small { color:var(--ink-3); }
	.levels { position:relative; display:grid; grid-template-columns:repeat(3, 1fr); padding:.25rem; margin:.8rem 0 1.2rem; border-radius:1.4rem; background:var(--card); border:.5px solid var(--line); }
	.levels .thumb { position:absolute; top:.25rem; bottom:.25rem; left:.25rem; width:calc((100% - .5rem) / 3); border-radius:1.15rem; background:var(--fill); transform:translateX(calc(var(--level) * 100%)); transition:transform .5s var(--spring); }
	.levels button { position:relative; padding:.6rem .3rem; border-radius:1.15rem; font-size:.85rem; color:var(--ink-2); background:none !important; transition:color .35s var(--ease); }
	.levels button.on { color:var(--on-fill); }
	.done { width:100%; }
	@media (max-width:999px) { .mobile-tabs { display:grid; } }
	/* activity: calm cards instead of a long sheet of small text */
	.inspector section { background:var(--card); border:.5px solid var(--line); border-radius:1.2rem; padding:.85rem 1rem; margin-bottom:.65rem; animation:rise .5s var(--ease-out) both; }
	.inspector section:nth-child(2) { animation-delay:40ms; } .inspector section:nth-child(3) { animation-delay:80ms; } .inspector section:nth-child(4) { animation-delay:120ms; }
	.inspector h2 { font-size:1rem; margin:0 0 .45rem; }
	.info { font-size:.78rem; padding:.22rem 0; }
	.context-meter { height:6px; }
	.actions-row { display:flex; justify-content:space-between; align-items:center; gap:.6rem; padding:.4rem .2rem 1rem; }
	.actions-row .result-link { margin:0; padding:.6rem .9rem; border-radius:1rem; background:var(--tint); text-decoration:none; }
	.delete-project { padding:.6rem .4rem; }
	.first-step { text-align:center; color:var(--ink-3); font-size:.88rem; padding:2.5rem 1rem 0; animation:rise .6s var(--ease-out) both; }
	.first-step :global(svg) { color:var(--accent-ink); margin-bottom:.5rem; }
	.side-tabs { position:relative; display:grid; grid-template-columns:1fr 1fr; gap:0; margin:.6rem; padding:.22rem; border-radius:1.3rem; background:var(--card); border:.5px solid var(--line); }
	.side-tabs .thumb { position:absolute; top:.22rem; bottom:.22rem; left:.22rem; width:calc((100% - .44rem) / 2); border-radius:1.1rem; background:var(--tint); transform:translateX(calc(var(--tab) * 100%)); transition:transform .5s var(--spring); }
	.side-tabs button { position:relative; background:none; color:var(--ink-2); font-size:.82rem; transition:color .35s var(--ease); }
	.side-tabs button.on { background:none; color:var(--accent-ink); }
	.conversation-pane { position: relative; }
	.jump-bottom { position: absolute; right: 1rem; bottom: 5.4rem; z-index: 5; padding: .4rem .75rem; border-radius: 1.2rem; font-size: .78rem; color: var(--accent-ink); border: .5px solid var(--line); background: var(--glass-strong); box-shadow: var(--bar-shadow); }
	.verify-toggle { display: flex; align-items: flex-start; gap: .65rem; padding: .7rem .85rem; margin: 0 0 1rem; border-radius: 1.1rem; background: var(--card); border: .5px solid var(--line); cursor: pointer; }
	.verify-toggle input { margin-top: .2rem; accent-color: var(--accent); width: 1rem; height: 1rem; flex: none; }
	.verify-toggle span { display: grid; gap: .15rem; font-size: .85rem; }
	.verify-toggle small { font-size: .72rem; color: var(--ink-3); line-height: 1.35; }
	.plan-list { list-style: none; padding: 0; margin: 0; display: grid; gap: .35rem; font-size: .76rem; }
	.plan-list li { display: flex; gap: .45rem; align-items: flex-start; color: var(--ink-2); }
	.plan-list li.done { color: var(--ink-3); text-decoration: line-through; }
	.plan-list li.in_progress { color: var(--ink); font-weight: 500; }
	.plan-list li.blocked { color: var(--danger, var(--accent)); }
	.plan-mark { flex: none; width: 1rem; text-align: center; color: var(--accent-ink); }
	.cp-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.cp-label small { display: inline; padding: 0; }
	.preview-actions { display: flex; align-items: center; gap: .25rem; flex: none; }
	.preview-actions .round { width: 2.2rem; height: 2.2rem; }
	.preview-actions .round.on { background: var(--tint); color: var(--accent-ink); }
	.preview-fullscreen { position: fixed; inset: 0; width: 100vw; height: 100dvh; margin: 0; z-index: 200; display: flex; flex-direction: column; background: var(--paper); animation: arrive .22s var(--ease-out) both; }
	.preview-fs-bar { display: flex; align-items: center; justify-content: space-between; gap: .6rem; padding: calc(env(safe-area-inset-top) + .45rem) .75rem .45rem; border-bottom: .5px solid var(--line); flex: none; font-size: .82rem; }
	.preview-fs-bar > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
	.preview-fullscreen iframe { flex: 1; width: 100%; border: 0; background: var(--paper); }
	.telemetry-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .45rem; }
	.stat { display: grid; gap: .12rem; padding: .45rem .6rem; border-radius: .85rem; background: var(--tint); font-variant-numeric: tabular-nums; }
	.stat span { font-size: .66rem; color: var(--ink-3); }
	.stat strong { font-size: .86rem; font-weight: 500; color: var(--ink); }
	.stat strong small { display: inline; padding: 0; font-size: .68rem; color: var(--ink-3); font-weight: 400; }
	.count-pill { display: inline-flex; align-items: center; padding: .05rem .42rem; margin-left: .25rem; border-radius: .8rem; background: var(--tint); color: var(--accent-ink); font-size: .66rem; font-weight: 500; font-variant-numeric: tabular-nums; }
	.check.muted { color: var(--ink-3); font-size: .66rem; padding: .15rem 0 0; }
	.picker-head { display: flex; align-items: baseline; justify-content: space-between; gap: .6rem; }
	.picker-count { font-size: .75rem; color: var(--ink-3); padding: .15rem .5rem; border-radius: .8rem; background: var(--tint); font-variant-numeric: tabular-nums; }
	.project-search { display: flex; align-items: center; gap: .45rem; margin-top: .7rem; padding: .45rem .75rem; border-radius: 1rem; background: var(--tint); border: .5px solid var(--line); color: var(--ink-3); }
	.project-search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: .85rem; color: var(--ink); outline: none; }
	.project-row { display: flex; align-items: center; gap: .3rem; border-radius: 1rem; background: var(--card); border: .5px solid var(--line); padding: .15rem .25rem .15rem .15rem; }
	.project-row.on { background: var(--tint); border-color: transparent; }
	.project-pick { flex: 1; min-width: 0; display: flex; align-items: center; gap: .6rem; padding: .6rem .65rem; border-radius: .85rem; text-align: left; }
	.project-meta { flex: 1; min-width: 0; display: grid; gap: .1rem; }
	.project-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .9rem; }
	.project-del { flex: none; width: 2.1rem; height: 2.1rem; border-radius: 50%; display: grid; place-items: center; color: var(--ink-3); }
	@media (hover: hover) {
		.project-del:hover { background: var(--tint); color: var(--danger, var(--accent)); }
	}
	@media (max-width: 999px) {
		.project-row { animation: rise .5s var(--ease-out) both; animation-delay: calc(var(--row) * 40ms); }
	}
	.dot { display: inline-block; width: .45rem; height: .45rem; border-radius: 50%; margin-right: .32rem; vertical-align: middle; background: var(--ink-3); }
	[data-tone="ok"] .dot { background: #2e9e5b; }
	[data-tone="warn"] .dot { background: #d9822b; }
	[data-tone="hot"] .dot { background: #d64545; }
	.cp-badge { display: inline-block; margin-right: .35rem; padding: .05rem .35rem; border-radius: .5rem; background: var(--tint); color: var(--accent-ink); font-size: .62rem; }
	.ws-chip { padding: .15rem .5rem; border-radius: .7rem; font-size: .7rem; background: var(--tint); color: var(--ink-2); margin-left: .2rem; }
	.ws-chip.on { background: var(--fill); color: var(--on-fill); }
	.ws-link { color: var(--accent-ink); font-size: .7rem; margin-left: .3rem; text-decoration: underline; }
	.approval-card { display: grid; gap: .5rem; padding: .8rem .95rem; border-radius: 1.05rem; background: var(--card); border: 1px solid color-mix(in srgb, #d9822b 55%, var(--line)); }
	.approval-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; font-size: .82rem; }
	.approval-card p { margin: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .76rem; color: var(--ink-2); overflow-wrap: anywhere; }
	.meta-pill { font-size: .68rem; padding: .1rem .45rem; border-radius: .6rem; background: var(--tint); color: var(--ink-2); }
	.approval-actions { display: flex; gap: .5rem; }
	.approve-btn, .deny-btn { padding: .42rem .85rem; border-radius: .9rem; font-size: .78rem; }
	.approve-btn { background: var(--fill); color: var(--on-fill); }
	.deny-btn { background: var(--tint); color: #d64545; }
</style>
