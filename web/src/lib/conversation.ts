// What happens on screen when a message is sent. Kept apart from Chat.svelte, without Svelte or the network,
// so it runs under `node --test` (tests/conversation.test.ts) with fake server calls.
//
// Rules (lot 1 review):
// - `busy` is set before anything is awaited: a second Send, opening another chat or deleting one waits.
// - Text the server never accepted goes back into the box; a stopped message is not sent again.
// - After a stop or an error the chat is reloaded from the server, so the screen never keeps
//   provisional messages (their ids would be refused as parents).

import { knownError, type ErrorCode } from './errors.ts';
import type { Chat, ChatSummary, FileRef, Message, SendOptions, StreamEvent } from './api';

/** A file chosen in the input box: being sent to the server, ready (it has its id) or refused. */
export type Attachment = { key: string; name: string; kind: 'photo' | 'document'; preview?: string; state: 'uploading' | 'ready' | 'error'; ref?: FileRef; error?: ErrorCode };

// A tool at work: the notice shows what it looks for (s.query).
export const TOOL_NOTICES = ['searching', 'reading_fiches', 'searching_company', 'searching_listings', 'reading_listings', 'preparing_invoice', 'preparing_document', 'archiving_paper', 'searching_papers', 'listing_papers', 'listing_mails', 'reading_mail', 'preparing_mail'] as const;
export type ToolNotice = (typeof TOOL_NOTICES)[number];
export type Notice = ErrorCode | '' | 'waiting' | 'waking' | 'thinking' | 'verifying' | ToolNotice | 'reading_document' | 'drawing' | 'retouching' | 'stopped' | 'failed' | 'overloaded';

export type ConversationState = {
	chat: Chat | null; // null: new conversation, created on the first message
	shown: Message[]; // the branch on screen
	draft: string;
	busy: boolean; // from Send until the answer is over (and the chat reloaded if needed)
	controller: AbortController | null;
	notice: Notice;
	query: string; // what a tool at work looks for (notices of TOOL_NOTICES)
	attachments: Attachment[]; // files chosen for the next message
	lastEvent?: number; // when the answer's stream last said something (Date.now())
	detached?: boolean; // the page let go of a stalled stream; the server goes on, the page follows by polling
	ephemeral?: boolean; // conversation éphémère: the next chat is made so (and the one on screen is)
};

export type Server = {
	createChat: (ephemeral?: boolean) => Promise<ChatSummary>;
	openChat: (id: string) => Promise<Chat>;
	stopChat?: (id: string, requestId?: string) => Promise<unknown>;
	sendMessage: (
		chatId: string,
		content: string,
		parentId: string | null,
		extra: SendOptions,
		onEvent: (e: StreamEvent) => void,
		signal: AbortSignal,
		requestId?: string,
	) => Promise<void>;
};

const requests = new WeakMap<ConversationState, { server: Server; chatId: string | null; id: string }>();

export function emptyState(): ConversationState {
	return { chat: null, shown: [], draft: '', busy: false, controller: null, notice: '', query: '', attachments: [] };
}

/** Messages from the first one down to `leafId`: the branch shown on screen. */
export function branch(messages: Message[], leafId: string | null): Message[] {
	const byId = new Map(messages.map((m) => [m.id, m]));
	const out: Message[] = [];
	for (let id = leafId; id && byId.has(id); id = byId.get(id)!.parent_id) out.push(byId.get(id)!);
	return out.reverse();
}

export function show(s: ConversationState, chat: Chat | null) {
	s.chat = chat;
	if (chat) s.ephemeral = !!chat.ephemeral;
	s.shown = chat ? branch(chat.messages, chat.current_id) : [];
}

/** Sends s.draft with the chosen model and options. `onChange` is called when the screen should follow. */
/** The waiting dots: only on the answer being written, while it has neither text nor image yet. An earlier
 * drawing (no text, only its image) stays visible while another answer is written (lot 5b review, L5b-R2). */
export function showsDots(s: ConversationState, m: Message): boolean {
	return m.role === 'assistant' && ((s.busy && m === s.shown[s.shown.length - 1]) || !!m.generating) && !m.content && !m.files?.length && !m.cards?.length && !m.mails?.length;
}

export function canSend(s: ConversationState): boolean {
	const files = s.attachments;
	return !s.busy && !s.shown.some((m) => m.generating) && !files.some((a) => a.state !== 'ready') && (!!s.draft.trim() || files.some((a) => a.state === 'ready'));
}

export async function send(
	s: ConversationState,
	server: Server,
	extra: SendOptions = {},
	onChange: () => void = () => {},
): Promise<void> {
	if (!canSend(s)) return;
	const content = s.draft.trim();
	const attached = s.attachments.filter((a) => a.state === 'ready');
	const refs = attached.map((a) => a.ref!);
	extra = refs.length ? { ...extra, files: refs.map((r) => r.id) } : extra;
	s.busy = true;
	s.notice = '';
	s.draft = '';
	s.attachments = [];
	const controller = new AbortController();
	s.controller = controller;
	let chatId = s.chat?.id ?? null;
	const entry = { server, chatId, id: globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}` };
	requests.set(s, entry);
	let requested = false; // the message left for the server
	let accepted = false; // the server announced it (event start)
	let failed = false;
	let serverError = false; // explicit error event sent by the server (not a client disconnect)
	let replyId: string | null = null;
	const prevLastId = s.shown.at(-1)?.id ?? null;
	s.detached = false;
	s.lastEvent = Date.now();
	try {
		if (!chatId) {
			const created = await server.createChat(!!s.ephemeral);
			chatId = created.id;
			entry.chatId = chatId;
			show(s, { id: created.id, title: created.title, current_id: null, messages: [], ephemeral: !!s.ephemeral });
		}
		controller.signal.throwIfAborted();
		const parentId = s.shown.at(-1)?.id ?? null;
		const at = s.shown.length;
		s.shown.push(
			{ id: 'pending-user', parent_id: parentId, role: 'user', content, status: 'done', files: refs },
			{ id: 'pending-answer', parent_id: 'pending-user', role: 'assistant', content: '', status: 'partial' },
		);
		// Taken back from the array: with Svelte it is the reactive copy that must change.
		const question = s.shown[at];
		const reply = s.shown[at + 1];
		onChange();
		requested = true;
		await server.sendMessage(
			chatId,
			content,
			parentId,
			extra,
			(e) => {
				s.lastEvent = Date.now();
				if (e.type === 'start') {
					accepted = true;
					replyId = e.assistant_message_id;
					question.id = e.user_message_id;
					reply.id = e.assistant_message_id;
					reply.model = e.model;
					reply.model_info = e.model_info;
					reply.parent_id = e.user_message_id;
				} else if (e.type === 'status') {
					s.notice = e.code; // waiting (someone else's answer), waking (the model loads), thinking, a tool at work
					if ('query' in e) s.query = e.query; // a tool at work (TOOL_NOTICES)
				} else if (e.type === 'mails') {
					reply.mails = e.items;
					onChange();
				} else if (e.type === 'cards') {
					reply.cards = e.items;
					onChange();
				} else if (e.type === 'sources') {
					reply.sources = e.items;
				} else if (e.type === 'files') {
					reply.files = e.items; // drawings or documents
					s.notice = '';
					onChange();
				} else if (e.type === 'thinking') {
					reply.thinking = e.text;
				} else if (e.type === 'delta') {
					s.notice = '';
					reply.content += e.text;
					onChange();
				} else if (e.type === 'done') {
					reply.status = 'done';
				} else if (e.type === 'error') {
					failed = true;
					serverError = true;
					reply.status = 'error';
					s.notice = knownError(e.code) ? e.code : 'failed';
				}
			},
			controller.signal,
			entry.id,
		);
	} catch (err) {
		failed = true;
		const detached = s.detached && controller.signal.aborted;
		s.notice = detached ? '' : controller.signal.aborted ? 'stopped' : (err as { status?: number }).status === 429 ? 'overloaded' : 'failed';
		// Give the text back when the server never got it, or refused it. A message stopped after it left
		// may already be saved: the reload below shows it, and it is not put back to avoid sending it twice.
		const notReceived = !detached && (!requested || (!accepted && !controller.signal.aborted));
		if (notReceived && !s.draft) s.draft = content;
		if (notReceived && !s.attachments.length) s.attachments = attached; // the files come back too
	} finally {
		if (requests.get(s) === entry) requests.delete(s);
		s.controller = null;
		if (failed && chatId && s.chat?.id === chatId) {
			// The server's version replaces the provisional one; a chat that no longer exists is closed;
			// if the server cannot be reached, at least the provisional messages go.
			try {
				show(s, await server.openChat(chatId));
				const latest = s.shown.at(-1);
				const matchedReply = replyId ? s.shown.find((m) => m.id === replyId) : (latest?.role === 'assistant' && latest.id !== prevLastId ? latest : undefined);
				const serverAcceptedPrompt = Boolean(matchedReply) || s.shown.some((m) => m.role === 'user' && m.parent_id === prevLastId && m.content === content);
				// Avoid duplicating a prompt the server already persisted before the socket dropped.
				if (serverAcceptedPrompt && s.draft === content) s.draft = '';
				if (serverAcceptedPrompt && s.attachments.length === attached.length && attached.length > 0) s.attachments = [];
				// On disconnect (app backgrounded, phone locked, tab switch), if the server is still generating
				// OR already completed the answer (status === 'done'), never show a false connection error.
				if (!controller.signal.aborted && !serverError) {
					if (s.shown.some((m) => m.generating) || matchedReply?.status === 'done') {
						s.notice = '';
					}
				}
			} catch (err) {
				if ((err as { status?: number }).status === 404) show(s, null);
				else s.shown = s.shown.filter((m) => !m.id.startsWith('pending-'));
			}
		}
		s.busy = false;
	}
}

/** Back on a page whose answer stream went silent (a phone put the app aside, the network dropped): let the
 * stream go WITHOUT stopping anything on the server. The answer goes on there (« a disconnected page is not a
 * Stop », server/mia/responses.py); the page reloads the chat and follows it while it is written. */
export function detach(s: ConversationState, silentFor = 5000): boolean {
	if (!s.busy || !s.controller || Date.now() - (s.lastEvent ?? 0) < silentFor) return false;
	s.detached = true;
	s.controller.abort();
	return true;
}

/** Reconciles the visible chat with the server when returning to the app / regaining network connectivity.
 * Clears stale 'failed' notices once the server confirms the answer is still generating or finished ('done'). */
export async function reconcile(s: ConversationState, server: Pick<Server, 'openChat'>, silentFor = 3000): Promise<boolean> {
	if (s.busy) return detach(s, silentFor);
	const chatId = s.chat?.id;
	if (!chatId) return false;
	const needsSync = s.notice === 'failed' || s.shown.some((m) => m.generating || m.status === 'partial');
	if (!needsSync) return false;
	try {
		const fresh = await server.openChat(chatId);
		if (s.busy || s.chat?.id !== chatId) return false;
		show(s, fresh);
		const last = s.shown.at(-1);
		if (s.notice === 'failed' && (s.shown.some((m) => m.generating) || (last?.role === 'assistant' && last.status === 'done'))) {
			s.notice = '';
		}
		return true;
	} catch {
		return false;
	}
}

/** A précision typed while Mia answers (05/12): the answer stops where it is (what is written stays), then the
 * précision is sent after it, so Mia goes on with it in mind. */
export async function interrupt(s: ConversationState, server: Server, extra: SendOptions = {}, onChange: () => void = () => {}, wait = (ms: number) => new Promise((r) => setTimeout(r, ms))): Promise<void> {
	const text = s.draft.trim();
	if (!text) return;
	const chatId = s.chat?.id;
	await stop(s, server);
	for (let i = 0; i < 100 && s.busy; i++) await wait(50); // the stopped stream reloads the chat first
	// the server ends the answer it was writing (saved as it was); then the précision can go
	for (let i = 0; chatId && i < 40; i++) {
		try { show(s, await server.openChat(chatId)); } catch { break; }
		if (!s.shown.some((m) => m.generating)) break;
		await wait(250);
	}
	s.notice = '';
	s.draft = text;
	await send(s, server, extra, onChange);
}

export async function stop(s: ConversationState, server?: Server) {
	const entry = requests.get(s);
	const source = entry?.server ?? server;
	const id = entry?.chatId ?? s.chat?.id;
	const stopping = id && source?.stopChat ? source.stopChat(id, entry?.id) : undefined;
	s.controller?.abort();
	s.notice = 'stopped';
	try {
		await stopping;
		if (id && source && s.chat?.id === id && !s.busy) show(s, await source.openChat(id));
	} catch { s.notice = 'failed'; }
}
