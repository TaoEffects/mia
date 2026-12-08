<script lang="ts">
	import { activeJob, type AgentJob, type SystemTelemetry } from './agent';
	import { buildJobTimeline, type ToolCallItem, type ToolCategory } from './agent-timeline';
	import { render } from './markdown';
	import Icon from './Icon.svelte';

	let {
		job,
		isLatest = false,
		ja = false,
		nowTs = Date.now(),
		hasPreview = false,
		sys,
		submitting = false,
		copiedDiag = false,
		resumeGuidance = $bindable(''),
		onOpenPreview = () => {},
		onResume = () => {},
		onCopyDiag = () => {},
		onLoadMoreEvents = () => {},
		eventName,
		stateLabel,
		formatDuration,
		ramTone,
		apuTone,
	}: {
		job: AgentJob;
		isLatest?: boolean;
		ja?: boolean;
		nowTs?: number;
		hasPreview?: boolean;
		sys?: SystemTelemetry;
		submitting?: boolean;
		copiedDiag?: boolean;
		resumeGuidance?: string;
		onOpenPreview?: () => void;
		onResume?: () => void;
		onCopyDiag?: () => void;
		onLoadMoreEvents?: () => void;
		eventName: (name: string) => string;
		stateLabel: (state: string) => string;
		formatDuration: (sec: number | null | undefined) => string;
		ramTone: (gb: number | null | undefined) => string;
		apuTone: (c: number | null | undefined) => string;
	} = $props();

	const word = (fr: string, jp: string) => (ja ? jp : fr);
	// Explicit user-controlled expansion state per timeline item ID:
	// survives polling, streaming updates, status transitions (running -> ok/error), and nowTs ticks.
	let openStates = $state<Record<string, boolean>>({});

	function isExpanded(id: string, defaultOpen = false): boolean {
		return Object.prototype.hasOwnProperty.call(openStates, id) ? openStates[id] : defaultOpen;
	}

	function toggleExpanded(e: MouseEvent, id: string, defaultOpen = false) {
		e.preventDefault();
		openStates[id] = !isExpanded(id, defaultOpen);
	}

	const running = $derived(activeJob(job));
	const timeline = $derived(buildJobTimeline(job));
	let visibleLimit = $state(40);
	const hiddenLocalCount = $derived(Math.max(0, timeline.items.length - visibleLimit));
	const visibleItems = $derived(hiddenLocalCount > 0 ? timeline.items.slice(-visibleLimit) : timeline.items);
	const usage = $derived(job.usage ?? {});
	const turnCount = $derived(usage.turn ?? usage.calls ?? 0);
	const maxTurns = $derived(usage.max_turns ?? 200);
	const elapsedSeconds = $derived(
		running && job.created
			? Math.max(0, Math.round(nowTs / 1000 - job.created))
			: usage.duration_s != null
				? Math.round(usage.duration_s)
				: Math.max(0, Math.round((job.updated ?? job.created) - job.created))
	);

	function fmtSec(sec: number | undefined): string {
		if (sec == null || sec <= 0) return '';
		if (sec < 10) return `${sec.toFixed(1).replace('.', ja ? '.' : ',')} s`;
		return formatDuration(sec);
	}

	function liveThoughtSec(startedAt: number | undefined): string {
		if (!startedAt) return '';
		const d = Math.max(0.1, nowTs / 1000 - startedAt);
		return fmtSec(d);
	}

	function groupTitle(cat: ToolCategory, tools: ToolCallItem[]): string {
		const n = tools.length;
		if (n === 1) return eventName(tools[0].name);
		if (cat === 'read') return word(`${n} consultations du projet`, `プロジェクト確認 ${n}件`);
		if (cat === 'edit') return word(`${n} modifications de fichiers`, `ファイル編集 ${n}件`);
		if (cat === 'verify') return word(`${n} vérifications`, `検証 ${n}件`);
		if (cat === 'terminal') return word(`${n} commandes terminal`, `端末実行 ${n}件`);
		if (cat === 'asset') return word(`${n} générations d'assets`, `アセット生成 ${n}件`);
		if (cat === 'plan') return word(`${n} mises à jour du suivi`, `計画・メモ更新 ${n}件`);
		if (cat === 'web') return word(`${n} actions web / navigation`, `Web・ブラウザ操作 ${n}件`);
		return word(`${n} actions`, `${n}件の操作`);
	}

	function groupPaths(tools: ToolCallItem[]): string {
		const uniq: string[] = [];
		for (const t of tools) {
			const p = (t.path || t.saved || '').trim();
			if (p && !uniq.includes(p)) uniq.push(p);
		}
		if (!uniq.length) return '';
		if (uniq.length <= 2) return uniq.join(', ');
		return `${uniq.slice(0, 2).join(', ')} +${uniq.length - 2}`;
	}

	function groupDiffStats(tools: ToolCallItem[]): { added: number; removed: number } {
		let added = 0, removed = 0;
		for (const t of tools) {
			if (t.added) added += t.added;
			if (t.removed) removed += t.removed;
		}
		return { added, removed };
	}

	function checkSummary(t: ToolCallItem): string {
		if (!Array.isArray(t.results) || !t.results.length) return '';
		const passed = t.results.filter(r => r.pass).length;
		return `${passed}/${t.results.length}`;
	}

	function hasExpandableDetails(t: ToolCallItem): boolean {
		return Boolean(
			t.diff || t.error || t.summary || t.details || t.stdout || t.stderr ||
			(Array.isArray(t.issues) && t.issues.length) || (Array.isArray(t.results) && t.results.length) ||
			(Array.isArray(t.changed_files) && t.changed_files.length) || (Array.isArray(t.installed) && t.installed.length)
		);
	}

	function diffLines(diff: string): { kind: 'add' | 'del' | 'hunk' | 'ctx'; text: string }[] {
		return diff.split('\n').slice(0, 120).map(line => {
			if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@')) return { kind: 'hunk', text: line };
			if (line.startsWith('+')) return { kind: 'add', text: line };
			if (line.startsWith('-')) return { kind: 'del', text: line };
			return { kind: 'ctx', text: line };
		});
	}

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

<article class="question" class:latest={isLatest}>
	<div class="bubble">{job.prompt}</div>
</article>

<article class="turn" class:latest={isLatest} class:active={running}>
	<div class="timeline">
		{#if (job.events_truncated ?? 0) > 0 || hiddenLocalCount > 0}
			<button type="button" class="load-more-timeline" onclick={() => {
				if (hiddenLocalCount > 0) visibleLimit += 60;
				else onLoadMoreEvents();
			}}>
				{hiddenLocalCount > 0
					? word(`Afficher ${Math.min(60, hiddenLocalCount)} étapes précédentes (${hiddenLocalCount} masquées)`, `前の ${Math.min(60, hiddenLocalCount)} 件を表示（残り ${hiddenLocalCount} 件）`)
					: word(`Charger les ${job.events_truncated} événements plus anciens`, `古いイベント ${job.events_truncated} 件を読み込む`)}
			</button>
		{/if}
		{#each visibleItems as item (item.id)}
			{#if item.kind === 'thought'}
				<details class="thought-card" class:live={item.live} open={isExpanded(item.id, false)}>
					<summary onclick={(e) => toggleExpanded(e, item.id, false)}>
						<span class="chevron" aria-hidden="true">›</span>
						<span class="thought-label" class:shimmer={item.live}>
							{item.live ? word('Réfléchit…', '考え中…') : word('Réflexion', '思考')}
						</span>
						{#if item.live && item.startedAt}
							<span class="meta-chip">{liveThoughtSec(item.startedAt)}</span>
						{:else if item.duration_s}
							<span class="meta-chip">{fmtSec(item.duration_s)}</span>
						{/if}
					</summary>
					<div class="thought-body" use:tail={item.text}>{item.text}</div>
				</details>
			{:else if item.kind === 'message'}
				<div class="model-msg" class:streaming={item.streaming}>
					<div class="markdown serif">{@html render(item.text)}</div>
					{#if item.streaming}<span class="stream-cursor" aria-hidden="true"></span>{/if}
				</div>
			{:else if item.kind === 'direction'}
				<div class="direction-row">
					<div class="bubble direction-bubble">{item.text}</div>
				</div>
			{:else if item.kind === 'notice'}
				<div class="notice-pill" data-tone={item.tone}>
					<span class="notice-dot" aria-hidden="true"></span>
					<span class="notice-name">{eventName(item.name)}</span>
					{#if item.detail}<span class="notice-detail">· {item.detail}</span>{/if}
				</div>
			{:else if item.kind === 'tool_group'}
				{@const stats = groupDiffStats(item.tools)}
				{@const single = item.tools.length === 1 ? item.tools[0] : null}
				{@const expandable = item.tools.length > 1 || (single ? hasExpandableDetails(single) : false)}
				{#if expandable}
					{@const defaultOpen = item.hasError && item.tools.length === 1}
					<details class="tool-card" class:has-error={item.hasError} class:is-running={item.hasRunning} open={isExpanded(item.id, defaultOpen)}>
						<summary class="tool-summary" onclick={(e) => toggleExpanded(e, item.id, defaultOpen)}>
							<span class="status-mark" data-status={item.hasRunning ? 'running' : item.hasError ? 'error' : 'ok'} aria-hidden="true">
								{#if item.hasRunning}
									<i class="spin-dot"></i>
								{:else if item.hasError}
									!
								{:else}
									✓
								{/if}
							</span>
							<span class="tool-title">{groupTitle(item.category, item.tools)}</span>
							{#if groupPaths(item.tools)}
								<code class="tool-path">{groupPaths(item.tools)}</code>
							{/if}
							<span class="tool-badges">
								{#if stats.added > 0}<span class="diff-badge add">+{stats.added}</span>{/if}
								{#if stats.removed > 0}<span class="diff-badge del">−{stats.removed}</span>{/if}
								{#if single && checkSummary(single)}
									<span class="meta-chip" class:err={single.status === 'error'}>{checkSummary(single)}</span>
								{/if}
								{#if single?.duration_s && single.duration_s >= 0.2}
									<span class="meta-chip">{fmtSec(single.duration_s)}</span>
								{/if}
								<span class="chevron" aria-hidden="true">›</span>
							</span>
						</summary>
						<div class="tool-body">
							{#each item.tools as t (t.id)}
								<div class="tool-entry" class:multi={item.tools.length > 1}>
									{#if item.tools.length > 1}
										<div class="tool-entry-head">
											<span class="status-mark small" data-status={t.status}>{t.status === 'running' ? '…' : t.status === 'error' ? '!' : '✓'}</span>
											<span class="entry-name">{eventName(t.name)}</span>
											{#if t.path}<code class="tool-path">{t.path}</code>{/if}
											{#if t.added}<span class="diff-badge add">+{t.added}</span>{/if}
											{#if t.removed}<span class="diff-badge del">−{t.removed}</span>{/if}
											{#if checkSummary(t)}<span class="meta-chip" class:err={t.status === 'error'}>{checkSummary(t)}</span>{/if}
											{#if t.duration_s && t.duration_s >= 0.2}<span class="meta-chip">{fmtSec(t.duration_s)}</span>{/if}
										</div>
									{/if}
									{#if t.installed?.length}
										<p class="tool-note">{word('Installé :', '導入済み：')} <code>{t.installed.join(', ')}</code></p>
									{/if}
									{#if t.changed_files?.length}
										<p class="tool-note">{word('Fichiers modifiés :', '変更ファイル：')} <code>{t.changed_files.join(', ')}</code></p>
									{/if}
									{#if t.summary}
										<p class="tool-note">{t.summary}</p>
									{/if}
									{#if t.error}
										<p class="tool-err">{t.error}</p>
									{/if}
									{#if Array.isArray(t.issues) && t.issues.length}
										<ul class="check-list">
											{#each t.issues as iss}
												<li class="fail"><span>!</span><span>{iss}</span></li>
											{/each}
										</ul>
									{/if}
									{#if Array.isArray(t.results) && t.results.length}
										<ul class="check-list">
											{#each t.results as chk}
												<li class:pass={chk.pass} class:fail={!chk.pass}>
													<span>{chk.pass ? '✓' : '!'}</span>
													<span>
														{chk.name}
														{#if chk.error}<small>{chk.error}</small>{/if}
													</span>
												</li>
											{/each}
										</ul>
									{/if}
									{#if t.diff}
										<pre class="diff-view">{#each diffLines(t.diff) as ln}<span class="dl {ln.kind}">{ln.text}</span>{/each}</pre>
									{/if}
									{#if t.stdout?.trim()}
										<pre class="cmd-out">{t.stdout.trim().slice(0, 2000)}</pre>
									{/if}
									{#if t.stderr?.trim()}
										<pre class="cmd-out err">{t.stderr.trim().slice(0, 1500)}</pre>
									{/if}
									{#if t.details && !t.stdout && !t.stderr}
										<pre class="cmd-out">{t.details.slice(0, 1500)}</pre>
									{/if}
								</div>
							{/each}
						</div>
					</details>
				{:else if single}
					<div class="tool-row" class:has-error={single.status === 'error'} class:is-running={single.status === 'running'}>
						<span class="status-mark" data-status={single.status} aria-hidden="true">
							{#if single.status === 'running'}<i class="spin-dot"></i>{:else if single.status === 'error'}!{:else}✓{/if}
						</span>
						<span class="tool-title">{eventName(single.name)}</span>
						{#if single.path}<code class="tool-path">{single.path}</code>{/if}
						<span class="tool-badges">
							{#if single.duration_s && single.duration_s >= 0.2}<span class="meta-chip">{fmtSec(single.duration_s)}</span>{/if}
						</span>
					</div>
				{/if}
			{/if}
		{/each}
	</div>

	{#if job.error}
		<div class="error-banner" role="alert">
			<span class="status-mark" data-status="error" aria-hidden="true">!</span>
			<span>{job.error}</span>
		</div>
	{/if}

	{#if timeline.liveActivity}
		<div class="live-bar" role="status">
			<span class="working" aria-hidden="true"><i></i><i></i><i></i></span>
			<span class="live-text">
				{timeline.liveActivity.kind === 'stopping' ? stateLabel('stopping') : eventName(timeline.liveActivity.name)}
				{#if timeline.liveActivity.detail}
					<code class="tool-path">{timeline.liveActivity.detail}</code>
				{/if}
			</span>
			{#if isLatest}
				<span class="live-meta">
					<span>{word('tour', 'T')} {turnCount}/{maxTurns}</span>
					<span>{formatDuration(elapsedSeconds)}</span>
					{#if sys?.ram_available_mb != null || sys?.ram_available_gb != null}<span data-tone={ramTone(sys?.ram_available_gb)}><i class="dot" aria-hidden="true"></i>{sys?.ram_available_mb != null && sys.ram_available_mb < 1024 ? `${sys.ram_available_mb} Mo` : `${sys?.ram_available_gb} Go`}</span>{/if}
					{#if sys?.apu_temp_c != null}<span data-tone={apuTone(sys.apu_temp_c)}><i class="dot" aria-hidden="true"></i>{sys.apu_temp_c}°C</span>{/if}
				</span>
			{/if}
		</div>
	{:else}
		<div class="turn-footer">
			<span class="turn-status" data-state={job.state}>
				{#if job.state === 'done'}
					<Icon name="check" size={0.85} />
				{:else if job.state === 'failed' || job.state === 'review'}
					<span class="status-mark small" data-status="error">!</span>
				{/if}
				<span>{stateLabel(job.state)}</span>
			</span>
			{#if isLatest}
				<span class="live-meta">
					<span>{word('tour', 'T')} {turnCount}/{maxTurns}</span>
					<span>{formatDuration(elapsedSeconds)}</span>
					{#if sys?.ram_available_mb != null || sys?.ram_available_gb != null}<span data-tone={ramTone(sys?.ram_available_gb)}><i class="dot" aria-hidden="true"></i>{sys?.ram_available_mb != null && sys.ram_available_mb < 1024 ? `${sys.ram_available_mb} Mo` : `${sys?.ram_available_gb} Go`}</span>{/if}
					{#if sys?.apu_temp_c != null}<span data-tone={apuTone(sys.apu_temp_c)}><i class="dot" aria-hidden="true"></i>{sys.apu_temp_c}°C</span>{/if}
				</span>
			{/if}
		</div>
	{/if}

	{#if !running}
		<div class="job-actions">
			{#if hasPreview}
				<button class="action-pill primary" onclick={onOpenPreview}><Icon name="images" size={0.95} />{word('voir le résultat', '結果を見る')}</button>
			{/if}
			{#if ['failed', 'review'].includes(job.state)}
				<button class="action-pill" onclick={onCopyDiag}><Icon name={copiedDiag ? 'check' : 'copy'} size={0.9} />{copiedDiag ? word('diagnostic copié', 'コピー済み') : word('copier le diagnostic', '診断をコピー')}</button>
			{/if}
			{#if isLatest && ['interrupted', 'stopped', 'failed', 'review'].includes(job.state)}
				<div class="resume-bar">
					<input class="resume-hint" type="text" bind:value={resumeGuidance} maxlength="500" placeholder={word('piste pour débloquer (optionnel)…', '再開時のヒント（任意）…')} aria-label={word('piste pour débloquer la reprise', '再開時のヒント')} onkeydown={(e) => { if (e.key === 'Enter') { e.preventDefault(); onResume(); } }} />
					<button class="action-pill primary" disabled={submitting} onclick={onResume}><Icon name="spark" size={0.95} />{word('reprendre la tâche', 'タスクを再開')}</button>
				</div>
			{/if}
		</div>
	{/if}
</article>

<style>
	.question { display: flex; justify-content: flex-end; min-width: 0; max-width: 100%; }
	.question.latest .bubble { animation: pop .5s var(--spring) both; transform-origin: bottom right; }
	.bubble { background: var(--fill); color: var(--on-fill); border-radius: 1.3rem 1.3rem .3rem 1.3rem; padding: .68rem .95rem; max-width: min(90%, 38rem); white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; line-height: 1.48; box-sizing: border-box; }
	.turn { min-width: 0; max-width: 100%; display: grid; grid-template-columns: minmax(0, 1fr); gap: .6rem; }
	.timeline { display: grid; grid-template-columns: minmax(0, 1fr); gap: .55rem; min-width: 0; max-width: 100%; }

	/* ---- Thought card ---- */
	.thought-card { min-width: 0; max-width: 100%; box-sizing: border-box; overflow: hidden; border-radius: .95rem; background: color-mix(in srgb, var(--card) 72%, transparent); border: .5px solid var(--line); padding: .15rem .75rem; transition: border-color .25s var(--ease), background .25s var(--ease); }
	.thought-card.live { border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
	.thought-card summary { display: flex; align-items: center; gap: .45rem; list-style: none; cursor: pointer; padding: .42rem 0; font-size: .78rem; color: var(--ink-2); user-select: none; min-width: 0; }
	.thought-card summary::-webkit-details-marker { display: none; }
	.thought-card .chevron, .tool-card .chevron { display: inline-block; font-size: .95rem; line-height: 1; color: var(--ink-3); transition: transform .25s var(--spring-soft); }
	.thought-card[open] > summary .chevron, .tool-card[open] > summary .chevron { transform: rotate(90deg); }
	.thought-label.shimmer { background: linear-gradient(90deg, var(--ink-3) 0%, var(--ink) 45%, var(--ink-3) 90%) 0 0 / 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: shimmer 2.2s linear infinite; }
	.thought-body { margin: .15rem 0 .65rem .35rem; padding-left: .75rem; border-left: 1.5px solid var(--line); max-height: 14rem; overflow-y: auto; overflow-x: hidden; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; font-size: .8rem; line-height: 1.52; color: var(--ink-3); }

	/* ---- Model message ---- */
	.model-msg { position: relative; min-width: 0; max-width: 100%; padding: .15rem .1rem; animation: rise .35s var(--ease-out) both; }
	.markdown { font-size: 1.08rem; line-height: 1.58; color: var(--ink); overflow-wrap: anywhere; word-break: break-word; max-width: 100%; }
	.markdown :global(p:first-child) { margin-top: 0; }
	.markdown :global(p:last-child) { margin-bottom: 0; }
	.markdown :global(pre) { max-width: 100%; box-sizing: border-box; overflow-x: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: .76rem; background: var(--tint); border-radius: .75rem; padding: .7rem .85rem; }
	.markdown :global(code) { overflow-wrap: anywhere; word-break: break-word; }
	.markdown :global(table) { display: block; max-width: 100%; overflow-x: auto; }
	.markdown :global(img) { max-width: 100%; height: auto; }
	.stream-cursor { display: inline-block; width: .42rem; height: 1em; margin-left: .2rem; border-radius: 2px; background: var(--accent); vertical-align: -.12em; animation: blink 1s ease-in-out infinite; }
	@keyframes blink { 0%, 100% { opacity: .25; } 50% { opacity: .95; } }

	/* ---- Direction (inline user follow-up) ---- */
	.direction-row { display: flex; justify-content: flex-end; margin: .25rem 0; min-width: 0; max-width: 100%; }
	.direction-bubble { font-size: .92rem; padding: .55rem .85rem; }

	/* ---- Notice pill ---- */
	.notice-pill { display: inline-flex; align-items: center; gap: .4rem; align-self: start; justify-self: start; padding: .24rem .65rem; border-radius: 1rem; font-size: .72rem; color: var(--ink-2); background: var(--tint); border: .5px solid var(--line); max-width: 100%; min-width: 0; box-sizing: border-box; overflow: hidden; }
	.notice-pill[data-tone="warn"] { border-color: color-mix(in srgb, #d9822b 45%, var(--line)); color: var(--ink); }
	.notice-dot { width: .38rem; height: .38rem; border-radius: 50%; background: var(--ink-3); flex: none; }
	.notice-pill[data-tone="warn"] .notice-dot { background: #d9822b; }
	.notice-name { font-weight: 500; flex: none; }
	.notice-detail { color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }

	/* ---- Tool call cards & rows ---- */
	.tool-card, .tool-row { min-width: 0; max-width: 100%; box-sizing: border-box; overflow: hidden; border-radius: .95rem; background: var(--card); border: .5px solid var(--line); transition: border-color .2s var(--ease); }
	.tool-card.is-running, .tool-row.is-running { border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
	.tool-card.has-error, .tool-row.has-error { border-color: color-mix(in srgb, #d64545 45%, var(--line)); }
	.tool-summary, .tool-row { display: flex; align-items: center; gap: .5rem; padding: .5rem .72rem; font-size: .79rem; min-width: 0; max-width: 100%; overflow: hidden; }
	.tool-summary { list-style: none; cursor: pointer; user-select: none; }
	.tool-summary::-webkit-details-marker { display: none; }
	.tool-title { color: var(--ink); font-weight: 480; flex: none; white-space: nowrap; }
	.tool-path { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .72rem; color: var(--ink-2); background: var(--tint); padding: .1rem .4rem; border-radius: .45rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 0 1 auto; min-width: 0; max-width: 100%; }
	.tool-badges { display: inline-flex; align-items: center; gap: .32rem; margin-left: auto; flex: none; }

	.status-mark { width: 1.15rem; height: 1.15rem; border-radius: 50%; display: inline-grid; place-items: center; font-size: .68rem; font-weight: 600; flex: none; }
	.status-mark.small { width: 1rem; height: 1rem; font-size: .62rem; }
	.status-mark[data-status="ok"] { background: color-mix(in srgb, #2e9e5b 16%, transparent); color: #2e9e5b; }
	.status-mark[data-status="error"] { background: color-mix(in srgb, #d64545 18%, transparent); color: #d64545; }
	.status-mark[data-status="running"] { background: var(--tint); }
	.spin-dot { width: .45rem; height: .45rem; border-radius: 50%; background: var(--accent); animation: pulse 1.2s var(--ease) infinite; }

	.diff-badge { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .68rem; padding: .08rem .35rem; border-radius: .45rem; font-variant-numeric: tabular-nums; }
	.diff-badge.add { background: color-mix(in srgb, #2e9e5b 14%, transparent); color: #2e9e5b; }
	.diff-badge.del { background: color-mix(in srgb, #d64545 14%, transparent); color: #d64545; }
	.meta-chip { font-size: .68rem; color: var(--ink-3); padding: .08rem .38rem; border-radius: .5rem; background: var(--tint); font-variant-numeric: tabular-nums; }
	.meta-chip.err { color: #d64545; background: color-mix(in srgb, #d64545 12%, transparent); }

	.tool-body { border-top: .5px solid var(--line); padding: .55rem .72rem .65rem; display: grid; grid-template-columns: minmax(0, 1fr); gap: .55rem; min-width: 0; max-width: 100%; box-sizing: border-box; }
	.tool-entry { display: grid; grid-template-columns: minmax(0, 1fr); gap: .35rem; min-width: 0; max-width: 100%; }
	.tool-entry.multi + .tool-entry.multi { padding-top: .45rem; border-top: .5px dashed var(--line); }
	.tool-entry-head { display: flex; align-items: center; gap: .4rem; flex-wrap: wrap; font-size: .75rem; min-width: 0; max-width: 100%; }
	.entry-name { color: var(--ink-2); }
	.tool-note { margin: 0; font-size: .76rem; color: var(--ink-2); line-height: 1.45; overflow-wrap: anywhere; }
	.tool-note code { font-size: .72rem; background: var(--tint); padding: .05rem .3rem; border-radius: .35rem; overflow-wrap: anywhere; }
	.tool-err { margin: 0; font-size: .76rem; color: #d64545; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }

	.check-list { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: minmax(0, 1fr); gap: .25rem; font-size: .74rem; min-width: 0; }
	.check-list li { display: flex; gap: .4rem; align-items: flex-start; color: var(--ink-2); min-width: 0; overflow-wrap: anywhere; }
	.check-list li > span:last-child { min-width: 0; flex: 1; overflow-wrap: anywhere; }
	.check-list li.pass > span:first-child { color: #2e9e5b; font-weight: 600; }
	.check-list li.fail { color: #d64545; }
	.check-list li.fail > span:first-child { font-weight: 600; }
	.check-list small { display: block; color: var(--ink-3); font-size: .68rem; margin-top: .1rem; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }

	.diff-view, .cmd-out { margin: 0; max-width: 100%; box-sizing: border-box; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .7rem; line-height: 1.45; background: var(--tint); border-radius: .65rem; padding: .55rem .65rem; max-height: 15rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
	.cmd-out.err { border-left: 2px solid #d64545; }
	.dl { display: block; padding: 0 .2rem; border-radius: .2rem; }
	.dl.add { background: color-mix(in srgb, #2e9e5b 14%, transparent); color: #217a45; }
	.dl.del { background: color-mix(in srgb, #d64545 14%, transparent); color: #b53232; }
	.dl.hunk { color: var(--ink-3); font-weight: 500; }

	/* ---- Error banner ---- */
	.error-banner { display: flex; align-items: flex-start; gap: .5rem; padding: .6rem .8rem; border-radius: .95rem; background: color-mix(in srgb, #d64545 10%, var(--card)); border: .5px solid color-mix(in srgb, #d64545 38%, var(--line)); font-size: .8rem; color: var(--ink); line-height: 1.45; }

	/* ---- Live activity bar & footer ---- */
	.live-bar, .turn-footer { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .42rem .65rem; border-radius: .95rem; font-size: .76rem; color: var(--ink-2); }
	.live-bar { background: var(--card); border: .5px solid color-mix(in srgb, var(--accent) 35%, var(--line)); }
	.turn-footer { padding: .2rem .15rem; }
	.live-text { display: inline-flex; align-items: center; gap: .4rem; min-width: 0; font-weight: 480; color: var(--ink); }
	.turn-status { display: inline-flex; align-items: center; gap: .38rem; color: var(--ink-2); }
	.load-more-timeline { align-self: flex-start; font-size: .75rem; color: var(--accent-ink); background: var(--tint); padding: .38rem .78rem; border-radius: .9rem; cursor: pointer; }
	.load-more-timeline:hover { filter: brightness(0.96); }
	.turn-status[data-state="done"] { color: #2e9e5b; }

	.working { display: flex; gap: 3px; flex: none; }
	.working i { width: 4px; height: 4px; border-radius: 50%; background: var(--accent); animation: pulse 1.4s var(--ease) infinite; }
	.working i:nth-child(2) { animation-delay: .18s; }
	.working i:nth-child(3) { animation-delay: .36s; }

	.live-meta { display: inline-flex; flex-wrap: wrap; align-items: center; gap: .35rem; margin-left: auto; font-size: .68rem; color: var(--ink-3); font-variant-numeric: tabular-nums; }
	.live-meta span { padding: .14rem .42rem; border-radius: .65rem; background: var(--tint); color: var(--ink-2); }
	.dot { display: inline-block; width: .42rem; height: .42rem; border-radius: 50%; margin-right: .28rem; vertical-align: middle; background: var(--ink-3); }
	[data-tone="ok"] .dot { background: #2e9e5b; }
	[data-tone="warn"] .dot { background: #d9822b; }
	[data-tone="hot"] .dot { background: #d64545; }

	/* ---- Actions & guided resume ---- */
	.job-actions { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; padding-top: .15rem; }
	.action-pill { display: inline-flex; align-items: center; gap: .38rem; padding: .46rem .78rem; border-radius: 1rem; font-size: .78rem; background: var(--card); border: .5px solid var(--line); color: var(--ink); transition: background .2s var(--ease); }
	.action-pill.primary { background: var(--tint); color: var(--accent-ink); border-color: transparent; }
	@media (hover: hover) {
		.action-pill:hover { background: var(--tint); }
		.tool-card:hover { border-color: color-mix(in srgb, var(--accent) 30%, var(--line)); }
	}
	.resume-bar { display: flex; flex-wrap: wrap; align-items: center; gap: .45rem; flex: 1 1 16rem; }
	.resume-hint { flex: 1 1 12rem; min-width: 0; font: inherit; font-size: .78rem; padding: .45rem .72rem; border-radius: 1rem; background: var(--card); border: .5px solid var(--line); color: var(--ink); }

	@keyframes pulse {
		0%, 100% { transform: translateY(0); opacity: .35; }
		50% { transform: translateY(-2.5px); opacity: 1; }
	}
	@media (max-width: 999px) {
		.tool-summary, .tool-row { padding: .48rem .6rem; font-size: .76rem; }
		.markdown { font-size: 1.02rem; }
		.live-meta { margin-left: 0; width: 100%; }
	}
	@media (prefers-reduced-motion: reduce) {
		.working i, .spin-dot, .stream-cursor, .thought-label.shimmer { animation: none; }
	}
</style>
