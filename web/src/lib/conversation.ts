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
export type Notice = ErrorCode | '' | 'waiting' | 'waking' | 'thinking' | ToolNotice | 'reading_document' | 'drawing' | 'retouching' | 'stopped' | 'failed' | 'overloaded';

export type ConversationState = {
	chat: Chat | null; // null: new conversation, created on the first message
	shown: Message[]; // the branch on screen
	draft: string;
	busy: boolean; // from Send until the answer is over (and the chat reloaded if needed)
	controller: AbortController | null;
	notice: Notice;
	query: string; // what a tool at work looks for (notices of TOOL_NOTICES)
	attachments: Attachment[]; // files chosen for the next message
};

export type Server = {
	createChat: () => Promise<ChatSummary>;
	openChat: (id: string) => Promise<Chat>;
	sendMessage: (
		chatId: string,
		content: string,
		parentId: string | null,
		extra: SendOptions,
		onEvent: (e: StreamEvent) => void,
		signal: AbortSignal,
	) => Promise<void>;
};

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
	s.shown = chat ? branch(chat.messages, chat.current_id) : [];
}

/** Sends s.draft with the chosen model and options. `onChange` is called when the screen should follow. */
/** The waiting dots: only on the answer being written, while it has neither text nor image yet. An earlier
 * drawing (no text, only its image) stays visible while another answer is written (lot 5b review, L5b-R2). */
export function showsDots(s: ConversationState, m: Message): boolean {
	return m.role === 'assistant' && s.busy && m === s.shown[s.shown.length - 1] && !m.content && !m.files?.length && !m.cards?.length && !m.mails?.length;
}

export function canSend(s: ConversationState): boolean {
	const files = s.attachments;
	return !s.busy && !files.some((a) => a.state !== 'ready') && (!!s.draft.trim() || files.some((a) => a.state === 'ready'));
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
	let requested = false; // the message left for the server
	let accepted = false; // the server announced it (event start)
	let failed = false;
	try {
		if (!chatId) {
			const created = await server.createChat();
			chatId = created.id;
			show(s, { id: created.id, title: created.title, current_id: null, messages: [] });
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
				if (e.type === 'start') {
					accepted = true;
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
				} else if (e.type === 'delta') {
					s.notice = '';
					reply.content += e.text;
					onChange();
				} else if (e.type === 'done') {
					reply.status = 'done';
				} else if (e.type === 'error') {
					failed = true;
					reply.status = 'error';
					s.notice = knownError(e.code) ? e.code : 'failed';
				}
			},
			controller.signal,
		);
	} catch (err) {
		failed = true;
		s.notice = controller.signal.aborted ? 'stopped' : (err as { status?: number }).status === 429 ? 'overloaded' : 'failed';
		// Give the text back when the server never got it, or refused it. A message stopped after it left
		// may already be saved: the reload below shows it, and it is not put back to avoid sending it twice.
		const notReceived = !requested || (!accepted && !controller.signal.aborted);
		if (notReceived && !s.draft) s.draft = content;
		if (notReceived && !s.attachments.length) s.attachments = attached; // the files come back too
	} finally {
		s.controller = null;
		if (failed && chatId && s.chat?.id === chatId) {
			// The server's version replaces the provisional one; a chat that no longer exists is closed;
			// if the server cannot be reached, at least the provisional messages go.
			try {
				show(s, await server.openChat(chatId));
			} catch (err) {
				if ((err as { status?: number }).status === 404) show(s, null);
				else s.shown = s.shown.filter((m) => !m.id.startsWith('pending-'));
			}
		}
		s.busy = false;
	}
}

export function stop(s: ConversationState) {
	s.controller?.abort();
}
