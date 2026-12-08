import type { AgentEvent, AgentJob } from './agent';

const isActiveJob = (job: AgentJob | undefined) => !!job && ['queued', 'running', 'stopping'].includes(job.state);

export type ToolCategory = 'read' | 'edit' | 'verify' | 'terminal' | 'asset' | 'plan' | 'web' | 'other';

export type ToolCallItem = {
	id: string;
	name: string;
	category: ToolCategory;
	path: string;
	status: 'running' | 'ok' | 'error';
	duration_s?: number;
	added?: number;
	removed?: number;
	diff?: string;
	saved?: string;
	summary?: string;
	error?: string;
	issues?: string[];
	results?: { name: string; pass: boolean; error?: string }[];
	details?: string;
	stdout?: string;
	stderr?: string;
	changed_files?: string[];
	installed?: string[];
};

export type TimelineItem =
	| { kind: 'thought'; id: string; text: string; duration_s?: number; live?: boolean; startedAt?: number }
	| { kind: 'message'; id: string; text: string; streaming?: boolean }
	| { kind: 'direction'; id: string; text: string }
	| { kind: 'notice'; id: string; tone: 'info' | 'warn' | 'error'; name: string; detail?: string }
	| { kind: 'tool_group'; id: string; category: ToolCategory; tools: ToolCallItem[]; hasRunning: boolean; hasError: boolean };

export type LiveActivity = {
	kind: 'waiting' | 'loading' | 'thinking' | 'tool' | 'stopping';
	name: string;
	detail?: string;
};

const STATUS_ONLY = new Set(['waiting', 'loading', 'thinking']);
const NOTICE_EVENTS = new Set([
	'compact', 'checkpoint', 'loop', 'memory_pressure', 'autonomy_continue', 'retry_model', 'invalid_tool',
]);

export function toolCategory(name: string): ToolCategory {
	if (['list_files', 'read_file', 'search_code', 'file_outline'].includes(name)) return 'read';
	if (['write_file', 'replace_text', 'install_library'].includes(name)) return 'edit';
	if (['run_checks', 'capture_screenshot', 'verify'].includes(name)) return 'verify';
	if (name === 'run_terminal') return 'terminal';
	if (['generate_image', 'blender_asset'].includes(name)) return 'asset';
	if (['update_plan', 'save_notes', 'create_checkpoint'].includes(name)) return 'plan';
	if (['naviguer_web', 'chercher_sur_internet'].includes(name)) return 'web';
	return 'other';
}

function noticeTone(name: string): 'info' | 'warn' | 'error' {
	if (name === 'loop' || name === 'memory_pressure' || name === 'invalid_tool') return 'warn';
	if (name === 'retry_model') return 'warn';
	return 'info';
}

function noticeDetail(ev: AgentEvent): string | undefined {
	if (ev.name === 'loop') return ev.reason;
	if (ev.name === 'checkpoint') return ev.result?.checkpoint?.label;
	if (ev.name === 'memory_pressure') {
		const mib = ev.result?.available_mib;
		const tool = ev.result?.deferred_tool;
		return [tool, mib != null ? `${mib} MiB dispo` : ''].filter(Boolean).join(' · ') || undefined;
	}
	return ev.text || ev.reason || undefined;
}

function makeStableId(prefix: string, ev: AgentEvent, seen: Map<string, number>): string {
	// Key by event timestamp (ms) + name so sliding event windows (events[-260:]) NEVER shift IDs!
	const base = `${prefix}-${ev.name}-${Math.round((ev.at || 0) * 1000)}`;
	const n = seen.get(base) ?? 0;
	seen.set(base, n + 1);
	return n === 0 ? base : `${base}-${n}`;
}

function makeToolFromEvent(ev: AgentEvent, id: string): ToolCallItem {
	const r = (ev.result ?? {}) as Record<string, unknown>;
	const snap = (r.snapshot && typeof r.snapshot === 'object' ? r.snapshot : {}) as Record<string, unknown>;
	const isRunning = ev.state === 'running' && ev.ok === undefined && !ev.result;
	const status: ToolCallItem['status'] = isRunning ? 'running' : ev.ok === false ? 'error' : 'ok';
	const resultsArr = Array.isArray(r.results) ? (r.results as ToolCallItem['results']) : undefined;
	const legacyStrResult = typeof r.results === 'string' ? r.results : undefined;
	const webPath = String(ev.path || r.saved || r.url || snap.url || r.query || '');
	const webSummary = (r.summary as string | undefined) || (snap.title as string | undefined) || (r.title as string | undefined);
	const webDetails = (r.details as string | undefined) || (r.text as string | undefined) || legacyStrResult;
	return {
		id,
		name: ev.name,
		category: toolCategory(ev.name),
		path: webPath,
		status,
		duration_s: ev.duration_s,
		added: r.added as number | undefined,
		removed: r.removed as number | undefined,
		diff: r.diff as string | undefined,
		saved: r.saved as string | undefined,
		summary: webSummary,
		error: r.error as string | undefined,
		issues: Array.isArray(r.issues) ? (r.issues as string[]) : undefined,
		results: resultsArr,
		details: webDetails,
		stdout: r.stdout as string | undefined,
		stderr: r.stderr as string | undefined,
		changed_files: Array.isArray(r.changed_files) ? (r.changed_files as string[]) : undefined,
		installed: Array.isArray(r.installed) ? (r.installed as string[]) : undefined,
	};
}

function mergeToolResult(target: ToolCallItem, ev: AgentEvent) {
	const r = (ev.result ?? {}) as Record<string, unknown>;
	const snap = (r.snapshot && typeof r.snapshot === 'object' ? r.snapshot : {}) as Record<string, unknown>;
	target.status = ev.ok === false ? 'error' : 'ok';
	const webPath = String(ev.path || r.saved || r.url || snap.url || r.query || '');
	if (webPath && !target.path) target.path = webPath;
	if (ev.duration_s !== undefined) target.duration_s = ev.duration_s;
	if (r.added !== undefined) target.added = r.added as number;
	if (r.removed !== undefined) target.removed = r.removed as number;
	if (r.diff !== undefined) target.diff = r.diff as string;
	if (r.saved !== undefined) target.saved = r.saved as string;
	const webSummary = (r.summary as string | undefined) || (snap.title as string | undefined) || (r.title as string | undefined);
	if (webSummary !== undefined) target.summary = webSummary;
	if (r.error !== undefined) target.error = r.error as string;
	if (Array.isArray(r.issues)) target.issues = r.issues as string[];
	if (Array.isArray(r.results)) target.results = r.results as ToolCallItem['results'];
	const webDetails = (r.details as string | undefined) || (r.text as string | undefined) || (typeof r.results === 'string' ? r.results : undefined);
	if (webDetails !== undefined) target.details = webDetails;
	if (r.stdout !== undefined) target.stdout = r.stdout as string;
	if (r.stderr !== undefined) target.stderr = r.stderr as string;
	if (Array.isArray(r.changed_files)) target.changed_files = r.changed_files as string[];
	if (Array.isArray(r.installed)) target.installed = r.installed as string[];
}

function appendTool(items: TimelineItem[], tool: ToolCallItem) {
	const last = items.at(-1);
	// Group consecutive tool calls of the same category (or read/plan together) into one collapsible block
	if (last && last.kind === 'tool_group' && last.category === tool.category) {
		last.tools.push(tool);
		last.hasRunning = last.tools.some(t => t.status === 'running');
		last.hasError = last.tools.some(t => t.status === 'error');
		return;
	}
	items.push({
		kind: 'tool_group',
		id: `grp-${tool.id}`,
		category: tool.category,
		tools: [tool],
		hasRunning: tool.status === 'running',
		hasError: tool.status === 'error',
	});
}

function refreshGroupFlags(items: TimelineItem[]) {
	for (const item of items) {
		if (item.kind === 'tool_group') {
			item.hasRunning = item.tools.some(t => t.status === 'running');
			item.hasError = item.tools.some(t => t.status === 'error');
		}
	}
}

/**
 * Builds a clean, deduplicated, chronological timeline for a Mia.gent job.
 * Backwards-compatible with older jobs that only persisted job.answer + raw events.
 */
export function buildJobTimeline(job: AgentJob): { items: TimelineItem[]; liveActivity: LiveActivity | null } {
	const items: TimelineItem[] = [];
	const events = job.events ?? [];
	const isActive = isActiveJob(job);
	const hasExplicitMessages = events.some(e => e.name === 'message' && e.text);

	// Track open running tools by name (FIFO queue per tool name) so completion events update in place.
	const openRunning = new Map<string, ToolCallItem[]>();
	const seenIds = new Map<string, number>();

	for (let i = 0; i < events.length; i++) {
		const ev = events[i];
		if (!ev || !ev.name) continue;
		if (STATUS_ONLY.has(ev.name)) continue;

		if (ev.name === 'thought') {
			if (ev.text?.trim()) {
				items.push({
					kind: 'thought',
					id: makeStableId('thought', ev, seenIds),
					text: ev.text.trim(),
					duration_s: ev.duration_s,
				});
			}
			continue;
		}

		if (ev.name === 'message') {
			if (ev.text?.trim()) {
				items.push({
					kind: 'message',
					id: makeStableId('msg', ev, seenIds),
					text: ev.text.trim(),
				});
			}
			continue;
		}

		if (ev.name === 'direction') {
			if (ev.text?.trim()) {
				items.push({
					kind: 'direction',
					id: makeStableId('dir', ev, seenIds),
					text: ev.text.trim(),
				});
			}
			continue;
		}

		if (NOTICE_EVENTS.has(ev.name)) {
			items.push({
				kind: 'notice',
				id: makeStableId('notice', ev, seenIds),
				tone: noticeTone(ev.name),
				name: ev.name,
				detail: noticeDetail(ev),
			});
			continue;
		}

		// Tool call lifecycle: pair state='running' with subsequent ok/result event
		const isStart = ev.state === 'running' && ev.ok === undefined && !ev.result;
		if (isStart) {
			const tool = makeToolFromEvent(ev, makeStableId('tool', ev, seenIds));
			appendTool(items, tool);
			const q = openRunning.get(ev.name) ?? [];
			q.push(tool);
			openRunning.set(ev.name, q);
		} else {
			const q = openRunning.get(ev.name);
			const match = q?.shift();
			if (match) {
				mergeToolResult(match, ev);
			} else {
				appendTool(items, makeToolFromEvent(ev, makeStableId('tool', ev, seenIds)));
			}
		}
	}

	// If job is no longer active, close any orphaned running tools cleanly
	if (!isActive) {
		for (const q of openRunning.values()) {
			for (const tool of q) {
				if (tool.status === 'running') {
					tool.status = 'error';
					tool.error = tool.error || 'interrompu avant la fin';
				}
			}
		}
	}
	refreshGroupFlags(items);

	// Backwards compatibility: older jobs (before chronological message events) only have job.answer
	if (!hasExplicitMessages && job.answer?.trim()) {
		items.unshift({
			kind: 'message',
			id: `legacy-answer-${job.id}`,
			text: job.answer.trim(),
		});
	}

	// Live thought & live streaming text while active
	if (isActive) {
		if (job.thought?.trim()) {
			items.push({
				kind: 'thought',
				id: `live-thought-${job.id}`,
				text: job.thought.trim(),
				live: true,
				startedAt: job.live?.thought_started ?? undefined,
			});
		}
		if (job.live?.streaming_text?.trim()) {
			items.push({
				kind: 'message',
				id: `live-msg-${job.id}`,
				text: job.live.streaming_text.trim(),
				streaming: true,
			});
		}
	}

	// Compute clean live activity indicator
	let liveActivity: LiveActivity | null = null;
	if (isActive) {
		if (job.state === 'stopping') {
			liveActivity = { kind: 'stopping', name: 'stopping' };
		} else {
			// Check if any tool is currently running
			let activeTool: ToolCallItem | null = null;
			for (const item of items) {
				if (item.kind === 'tool_group') {
					for (const t of item.tools) {
						if (t.status === 'running') activeTool = t;
					}
				}
			}
			if (activeTool) {
				liveActivity = { kind: 'tool', name: activeTool.name, detail: activeTool.path || undefined };
			} else {
				const lastEv = events.at(-1);
				const nm = lastEv?.name ?? 'waiting';
				if (nm === 'loading') liveActivity = { kind: 'loading', name: 'loading' };
				else if (nm === 'waiting') liveActivity = { kind: 'waiting', name: 'waiting' };
				else liveActivity = { kind: 'thinking', name: 'thinking' };
			}
		}
	}

	return { items, liveActivity };
}
