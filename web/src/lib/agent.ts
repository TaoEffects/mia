export type AgentModel = { id: string; name: string; context: number };
export type AgentUsage = {
	input_tokens?: number; output_tokens?: number; cached_tokens?: number | null;
	reasoning_tokens?: number; reasoning_estimated?: boolean; estimated?: boolean;
	context_tokens?: number; context_limit?: number; context_estimated?: boolean;
	calls?: number; turn?: number; max_turns?: number; duration_s?: number; decode_tokens_s?: number | null;
};
export type SystemTelemetry = {
	ram_available_gb?: number | null;
	ram_available_mb?: number | null;
	ram_total_gb?: number | null;
	zram_phys_mb?: number | null;
	zram_data_mb?: number | null;
	disk_swap_used_mb?: number | null;
	disk_swap_total_mb?: number | null;
	apu_temp_c?: number | null;
};
export type CheckResult = { available?: boolean; passed?: boolean; error?: string; details?: string; results?: {name: string; pass: boolean; error?: string}[] };
export type AgentEvent = {name: string; at: number; ok?: boolean; state?: string; path?: string; text?: string; reason?: string; duration_s?: number; automatic?: boolean; strikes?: number;
	result?: {saved?: string; added?: number; removed?: number; diff?: string; error?: string; installed?: string[]; summary?: string; issues?: string[]; stdout?: string; stderr?: string; changed_files?: string[]; deferred?: boolean; available_mib?: number; deferred_tool?: string; checkpoint?: {label?: string}; url?: string; title?: string; query?: string; text?: string; snapshot?: { url?: string; title?: string }} & CheckResult };
export type AgentLive = { thought_started?: number | null; streaming_text?: string };
export type AgentJob = { id: string; project: string; state: string; prompt: string; model: string;
	reflection: string; verify?: boolean; created: number; updated: number; answer: string; events: AgentEvent[]; events_total?: number; events_truncated?: number; usage: AgentUsage; error: string; thought?: string; live?: AgentLive };
export type PlanTask = { id: string; title: string; status: 'pending' | 'in_progress' | 'done' | 'blocked'; note?: string };
export type Checkpoint = { id: string; project: string; label: string; auto: boolean; created: number; files_count: number };
export type BridgePermissions = {
	allow_write: 'auto' | 'ask';
	allow_exec: 'ask' | 'deny';
	allow_delete: 'ask' | 'deny';
	allowed_bins: string[];
};
export type BridgeApproval = {
	id: string;
	project: string;
	action: string;
	summary: string;
	payload: Record<string, unknown>;
	created: number;
};
export type BridgeStatus = {
	paired: boolean;
	online: boolean;
	device_name: string;
	os_name: string;
	root_label: string;
	capabilities: string[];
	permissions: BridgePermissions;
	pending_approvals: BridgeApproval[];
	bridge_version?: string;
	downloads?: { macos: boolean; windows: boolean };
};

export type PairingCode = {
	code: string;
	expires_in: number;
	server_url: string;
	deep_link: string;
};
export type ProjectSummary = { id: string; name: string; created: number; updated: number; workspace_mode?: 'ps5' | 'bridge'; tools_mode?: 'ps5' | 'bridge' };
export type PermissionLevel = 'read_only' | 'ask' | 'full_auto';
export type PendingApproval = {
	id: string;
	owner?: string;
	project: string;
	job?: string;
	scope: string;
	action: string;
	summary: string;
	reason?: string;
	payload: Record<string, unknown>;
	hard_confirm?: boolean;
	status?: string;
	created: number;
};
export type AgentProject = ProjectSummary & {
	notes: string; files: string[]; jobs: AgentJob[]; preview_url: string;
	context_estimate: number; context_changed?: boolean;
	pending?: {id: string; prompt: string; created: number}[];
	plan?: PlanTask[]; checkpoints?: Checkpoint[];
	system?: SystemTelemetry; export_filename?: string;
	bridge?: BridgeStatus;
	permission_level?: PermissionLevel;
	pending_approvals?: PendingApproval[];
};
export const activeJob = (job: AgentJob | undefined) => !!job && ['queued', 'running', 'awaiting_approval', 'stopping'].includes(job.state);
export const COMMANDS = [
	['/help', 'les commandes', 'コマンド一覧'],
	['/usage', 'contexte et tokens', 'コンテキストとトークン'],
	['/compact', 'alléger la conversation', '履歴を圧縮'],
	['/libs', 'bibliothèques hors ligne', 'オフラインライブラリ'],
	['/files', 'les fichiers du projet', 'プロジェクトのファイル'],
	['/stop', 'arrêter la tâche', 'タスクを停止'],
] as const;
async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
	const r = await fetch('/api/agent' + path, {method, credentials: 'same-origin',
		headers: {'X-Mia': '1', ...(body === undefined ? {} : {'Content-Type': 'application/json'})},
		body: body === undefined ? undefined : JSON.stringify(body)});
	if (!r.ok) {
		const data = await r.json().catch(() => ({}));
		throw Error(typeof data.detail === 'string' ? data.detail : 'mia.gent est indisponible');
	}
	return r.json();
}
const path = (id: string) => '/projects/' + encodeURIComponent(id);
export const agentApi = {
	list: () => request<{projects: ProjectSummary[]; models: AgentModel[]; default_model: string | null; environment: string}>('/projects'),
	create: (name: string, workspace_mode: 'ps5' | 'bridge' = 'ps5', tools_mode: 'ps5' | 'bridge' = 'ps5') => request<AgentProject>('/projects', 'POST', {name, workspace_mode, tools_mode}),
	setWorkspace: (id: string, opts: { workspace_mode?: 'ps5' | 'bridge'; tools_mode?: 'ps5' | 'bridge' }) => request<AgentProject>(path(id) + '/workspace', 'PUT', opts),
	project: (id: string, eventsLimit?: number) => request<AgentProject>(path(id) + (eventsLimit !== undefined ? `?events_limit=${eventsLimit}` : '')),
	jobEvents: (id: string, jobId: string, offset = 0, limit = 120) =>
		request<{ events: AgentEvent[]; total: number; offset: number; limit: number }>(
			path(id) + `/jobs/${encodeURIComponent(jobId)}/events?offset=${offset}&limit=${limit}`
		),
	send: (id: string, prompt: string, model: string, reflection: string, verify = false) =>
		request<AgentJob>(path(id) + '/jobs', 'POST', {prompt, model, reflection, verify}),
	resume: (id: string, model?: string, reflection?: string, verify?: boolean, guidance?: string) =>
		request<AgentJob>(path(id) + '/resume', 'POST', {
			...(model ? {model} : {}),
			...(reflection ? {reflection} : {}),
			...(verify !== undefined ? {verify} : {}),
			...(guidance?.trim() ? {guidance: guidance.trim()} : {}),
		}),
	stop: (id: string) => request(path(id) + '/stop', 'POST'),
	command: (id: string, command: string) => request<{text: string; usage?: AgentUsage}>(path(id) + '/commands', 'POST', {command}),
	file: (id: string, name: string) => request<{path: string; content: string}>(path(id) + '/file?path=' + encodeURIComponent(name)),
	import: (id: string, name: string, content: string) => request(path(id) + '/files', 'POST', {path: name, content}),
	restore: (id: string, job: string, stage = 'before') => request<AgentProject>(path(id) + '/restore/' + encodeURIComponent(job) + '?stage=' + stage, 'POST'),
	createCheckpoint: (id: string, label: string) => request<AgentProject>(path(id) + '/checkpoints', 'POST', {label}),
	restoreCheckpoint: (id: string, cpId: string) => request<AgentProject>(path(id) + '/checkpoints/' + encodeURIComponent(cpId) + '/restore', 'POST'),
	exportUrl: (id: string) => '/api/agent' + path(id) + '/export',
	remove: (id: string) => request(path(id), 'DELETE'),
};

export type BlenderStatus = {
	paired: boolean; online: boolean; texture_allowed: boolean;
	job: {id: string; status: string; prompt: string; error: string} | null;
};
export const blenderApi = {
	status: () => request<BlenderStatus>('/blender'),
	pair: () => request<{token: string}>('/blender/pair', 'POST'),
	start: (prompt: string, texture: boolean) => request<{id: string}>('/blender/jobs', 'POST', {prompt, texture}),
	launcher: '/api/agent/blender/launcher',
	file: (id: string, name: string) => '/api/agent/blender/jobs/' + encodeURIComponent(id) + '/' + name,
};

export const bridgeApi = {
	status: () => request<BridgeStatus>('/bridge'),
	pairingCode: () => request<PairingCode>('/bridge/pairing-code', 'POST'),
	pair: () => request<{token: string; secret: string}>('/bridge/pair', 'POST'),
	unpair: () => request<{ok: boolean}>('/bridge/pair', 'DELETE'),
	permissions: (perms: BridgePermissions) => request<{permissions: BridgePermissions}>('/bridge/permissions', 'PUT', perms),
	approve: (id: string) => request<{ok: boolean}>('/bridge/jobs/' + encodeURIComponent(id) + '/approve', 'POST'),
	deny: (id: string) => request<{ok: boolean}>('/bridge/jobs/' + encodeURIComponent(id) + '/deny', 'POST'),
	launcher: '/api/agent/bridge/launcher',
	downloadMac: '/api/agent/bridge/download/macos',
	downloadWin: '/api/agent/bridge/download/windows',
};
