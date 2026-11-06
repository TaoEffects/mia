// Calls to the Mia server (server/mia). Every change carries the X-Mia header (cross-site protection).

export type TextSize = 'normal' | 'grand' | 'tres-grand';
export type Personalization = {
	theme: 'auto' | 'light' | 'dark';
	nickname: string;
	reduced_motion: boolean;
	copy_buttons: boolean;
	avatar: string;
};
export type User = Personalization & {
	text_size: TextSize;
	must_change_password?: boolean;
	id: string;
	name: string;
	email: string;
	role: 'admin' | 'user';
	locale: string;
	color: string; // the person's colour (outlines, links)
	fill: string; // background of their bubbles and buttons
	on_color: string; // text on `fill`
	display_name?: string; // shown instead of the account name (« ミカ »)
	hello?: string[]; // their own welcome: one line, or morning / afternoon / evening (famille.toml)
	hello_sub?: string[];
};
export type Feature = 'web' | 'reflexion' | 'images' | 'pdf' | 'devis' | 'mail' | 'files' | 'photos' | 'demarches' | 'annonces' | 'lecture' | 'papiers';
export type MenuModel = { id: string; name: string; kind: 'text' | 'image'; icon?: string; vision: boolean; about?: string; about_ja?: string; speed?: number | null };
export type Colour = { id: string; color: string; fill: string; on_color: string };
export type Mode = 'button' | 'auto';
export type ModelState = 'asleep' | 'loading' | 'ready' | 'waiting';
export type MailSettings = { adresse: string; nom_expediteur: string; signature: string; bonjour_auto: boolean; copie_a_moi: boolean; serveur_imap: string; serveur_smtp: string; configure: boolean };
export type MailDraft = { id: string; state: string; destinataire: string; objet: string; corps: string; attachment: {id: string; name: string} | null; unknown_recipient: boolean; external_mail: boolean };
export type Settings = Personalization & {
	color: string; fill: string; on_color: string;
	mail?: MailSettings;
	features: Partial<Record<Feature, boolean>>; // only what this person may have
	web_mode: 'button' | 'auto';
	extra_models: { id: string; name: string; about: string; about_ja: string; on: boolean }[];
	menu: MenuModel[];
	model: string | null;
	text_size: TextSize;
	icons_only: boolean; // Affichage: buttons of the input box without their text
	list_style: 'groups' | 'flat';
	reflexion_mode: Mode;
	image_mode: Mode;
	colours: Colour[]; // the shared famille.toml palette
	colour: string; // the one picked, '' = famille.toml's
};
export type SettingsPatch = Partial<Omit<Personalization, 'avatar'> & {
	features: Partial<Record<Feature, boolean>>;
	web_mode: 'button' | 'auto';
	extra_models: Record<string, boolean>;
	model: string;
	text_size: TextSize;
	icons_only: boolean;
	list_style: 'groups' | 'flat';
	reflexion_mode: Mode;
	image_mode: Mode;
	colour: string;
}>;
export type SendOptions = { model?: string; options?: { internet: boolean; reflexion: boolean }; files?: string[] };
export type Card = { title: string; url: string; image: string | null; facts: string };
export type Source = { title: string; url: string };
export type FileRef = { id: string; name: string; kind: 'photo' | 'document'; mime: string; drawn?: boolean };
export type Drawing = { id: string; name: string; mime: string; created_at: number };
export type Message = {
	id: string;
	parent_id: string | null;
	model?: string;
	model_info?: Pick<MenuModel, 'name' | 'icon'> | null;
	role: 'user' | 'assistant';
	content: string;
	status: 'done' | 'partial' | 'error';
	mails?: MailDraft[];
	cards?: Card[];
	sources?: Source[]; // pages an answer searched on the web
	files?: FileRef[]; // photos and documents sent with a message
};
export type ChatSummary = { id: string; title: string; updated_at: number };
export type Chat = { id: string; title: string; current_id: string | null; messages: Message[] };
export type StreamEvent =
	| { type: 'start'; model?: string; model_info?: Pick<MenuModel, 'name' | 'icon'> | null; user_message_id: string; assistant_message_id: string }
	| { type: 'status'; code: 'listing_mails' | 'reading_mail' | 'preparing_mail' | 'waiting' | 'waking' | 'thinking' | 'drawing' | 'retouching' | 'reading_listings' | 'reading_document' }
	| { type: 'files'; items: FileRef[] }
	| { type: 'status'; code: 'searching' | 'reading_fiches' | 'searching_company' | 'searching_listings'; query: string }
	| { type: 'mails'; items: MailDraft[] }
	| { type: 'cards'; items: Card[] }
	| { type: 'sources'; items: Source[] }
	| { type: 'delta'; text: string }
	| { type: 'done'; message_id: string }
	| { type: 'error'; message: string; code?: string };

export class ApiError extends Error {
	status: number;
	constructor(status: number, message: string) {
		super(message);
		this.status = status;
	}
}

/** The answer stream closed before its last event (done or error): the connection was cut. */
export class StreamInterrupted extends Error {
	name = 'StreamInterrupted';
}

async function request(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
	const headers: Record<string, string> = { 'X-Mia': '1' };
	if (body !== undefined) headers['Content-Type'] = 'application/json';
	const r = await fetch(path, {
		method,
		headers,
		body: body === undefined ? undefined : JSON.stringify(body),
		credentials: 'same-origin',
		signal,
	});
	if (!r.ok) throw new ApiError(r.status, await r.text());
	return r;
}

const json = async <T>(method: string, path: string, body?: unknown): Promise<T> =>
	(await request(method, path, body)).json();

// Settings changes leave one after the other (two switches flipped quickly, the model menu and Réglages):
// answers then come back in the same order, so the last one received is always the latest state.
let settingsQueue: Promise<unknown> = Promise.resolve();
function queueSettings(path: string, patch: unknown): Promise<Settings> {
	const sent = settingsQueue.then(() => json<Settings>('PUT', path, patch));
	settingsQueue = sent.catch(() => {});
	return sent;
}
function saveSettings(patch: SettingsPatch): Promise<Settings> {
	return queueSettings('/api/settings', patch);
}

export type Paper = { file_id: string; titre: string; type?: string; date?: string; ajoute: string; fichier: string; resume?: string };
export type PaperJob = { id: string; batch_id: string; name: string; state: 'pending' | 'running' | 'done' | 'error'; error: string; file_id: string | null };

export type Account = { id: string; login: string; display_name: string; role: 'admin' | 'user'; locale: string; active: boolean; last_login: number | null };
export type NewAccount = { login: string; display_name: string; locale: 'fr' | 'ja'; password: string; confirmation: string; must_change_password: boolean };

export const api = {
	changePassword: (current_password: string, password: string, confirmation: string) => json<User>('POST', '/api/account/password', { current_password, password, confirmation }),
	changeName: (display_name: string) => json<User>('PUT', '/api/account/name', { display_name }),
	accounts: () => json<Account[]>('GET', '/api/admin/accounts'),
	addAccount: (body: NewAccount) => json<Account[]>('POST', '/api/admin/accounts', body),
	setAccountActive: (id: string, active: boolean) => json<Account[]>('PUT', `/api/admin/accounts/${encodeURIComponent(id)}/active`, { active }),
	me: () => json<User>('GET', '/api/me'),
	login: (login: string, password: string) => json<User>('POST', '/api/login', { login, password }),
	logout: () => json<{ ok: true }>('POST', '/api/logout'),
	chats: () => json<ChatSummary[]>('GET', '/api/chats'),
	createChat: () => json<ChatSummary>('POST', '/api/chats', {}),
	openChat: (id: string) => json<Chat>('GET', `/api/chats/${encodeURIComponent(id)}`),
	deleteChat: (id: string) => json<{ ok: true }>('DELETE', `/api/chats/${encodeURIComponent(id)}`),
	settings: () => json<Settings>('GET', '/api/settings'),
	saveSettings,
	savePhoto: (file: File): Promise<Settings> => {
		const sent = settingsQueue.then(async () => {
			const r = await fetch('/api/settings/photo', { method: 'PUT', headers: { 'X-Mia': '1', 'Content-Type': file.type || 'application/octet-stream' }, body: file, credentials: 'same-origin' });
			if (!r.ok) throw new ApiError(r.status, await r.text());
			return r.json() as Promise<Settings>;
		});
		settingsQueue = sent.catch(() => {});
		return sent;
	},
	deletePhoto: (): Promise<Settings> => {
		const sent = settingsQueue.then(() => json<Settings>('DELETE', '/api/settings/photo'));
		settingsQueue = sent.catch(() => {});
		return sent;
	},
	saveMailSettings: (mail: Partial<MailSettings> & {mot_de_passe?: string}) => queueSettings('/api/settings/mail', mail),
	mail: (id: string) => json<MailDraft>('GET', `/api/mails/${encodeURIComponent(id)}`),
	mailAction: (id: string, action: 'send' | 'cancel') => json<MailDraft>('POST', `/api/mails/${encodeURIComponent(id)}/${action}`),
	models: () => json<(MenuModel & { state: ModelState })[]>('GET', '/api/models'),
	loadModel: (id: string) => json<{ state: ModelState }>('POST', `/api/models/${encodeURIComponent(id)}/load`),
	uploadFile,
	papers: (query = '') => json<Paper[]>('GET', `/api/papers?q=${encodeURIComponent(query)}`),
	paperJobs: () => json<PaperJob[]>('GET', '/api/papers/imports'),
	importPapers: (ids: string[], batchId: string) => json<{batch_id: string; accepted: number}>('POST', '/api/papers/imports', { file_ids: ids, batch_id: batchId }),
	deletePaper: (id: string) => json<{ok: boolean}>('DELETE', `/api/papers/${encodeURIComponent(id)}`),
	drawings: () => json<Drawing[]>('GET', '/api/files/drawings'),
};

/** Sends a photo or a document; the server checks it and keeps it for this person only. */
async function uploadFile(file: File, signal?: AbortSignal): Promise<FileRef> {
	const r = await fetch('/api/files', {
		signal,
		method: 'POST',
		headers: { 'X-Mia': '1', 'Content-Type': file.type || 'application/octet-stream', 'X-File-Name': encodeURIComponent(file.name) },
		body: file,
		credentials: 'same-origin',
	});
	if (!r.ok) throw new ApiError(r.status, await r.text());
	return r.json();
}

/**
 * Sends a message and calls onEvent for each piece of the streamed answer. Abort `signal` to stop.
 * Resolves after the last event (done or error); throws StreamInterrupted if the stream ends before it.
 */
export async function sendMessage(
	chatId: string,
	content: string,
	parentId: string | null,
	extra: SendOptions,
	onEvent: (e: StreamEvent) => void,
	signal: AbortSignal,
): Promise<void> {
	const body = { content, parent_id: parentId, ...extra };
	const r = await request('POST', `/api/chats/${encodeURIComponent(chatId)}/messages`, body, signal);
	if (!r.body) throw new StreamInterrupted('no stream');
	const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
	let buffer = '';
	let finished = false;
	const emit = (block: string) => {
		for (const line of block.split('\n')) {
			if (!line.startsWith('data: ')) continue;
			const event: StreamEvent = JSON.parse(line.slice(6));
			if (event.type === 'done' || event.type === 'error') finished = true;
			onEvent(event);
		}
	};
	for (;;) {
		const { value, done } = await reader.read();
		if (done) break;
		buffer += value;
		let end;
		while ((end = buffer.indexOf('\n\n')) >= 0) {
			emit(buffer.slice(0, end));
			buffer = buffer.slice(end + 2);
		}
	}
	emit(buffer); // a last event without its blank line
	if (!finished) throw new StreamInterrupted('the answer stream ended early');
}
