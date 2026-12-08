// 05/12: an answer goes on when the page lets go of its stream, a précision stops then goes on, the reasoning is live.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { detach, emptyState, interrupt, send, type Server } from '../src/lib/conversation.ts';
import type { Chat, Message, StreamEvent } from '../src/lib/api.ts';

const later = (ms = 5) => new Promise((r) => setTimeout(r, ms));

function server(opts: { silent?: boolean } = {}) {
	const chat: Chat = { id: 'c1', title: '', current_id: null, messages: [] };
	const stopped: string[] = [];
	let n = 0;
	let release: () => void = () => {};
	const s: Server = {
		async createChat() { return { id: 'c1', title: '', updated_at: 0 }; },
		async openChat() { return structuredClone(chat); },
		async stopChat(id) { stopped.push(id); const a = chat.messages.at(-1)!; a.generating = false; release(); },
		async sendMessage(_c, content, parentId, _extra, onEvent: (e: StreamEvent) => void, signal) {
			const q: Message = { id: `m${++n}`, parent_id: parentId, role: 'user', content, status: 'done' };
			const a: Message = { id: `m${++n}`, parent_id: q.id, role: 'assistant', content: '', status: 'partial', generating: true };
			chat.messages.push(q, a);
			chat.current_id = a.id;
			onEvent({ type: 'start', user_message_id: q.id, assistant_message_id: a.id });
			onEvent({ type: 'thinking', text: 'je pèse' });
			a.content = 'Début';
			onEvent({ type: 'delta', text: 'Début' });
			if (opts.silent && n === 2) {
				// the phone put the page aside: nothing more arrives on this stream, until it is let go
				await new Promise<void>((resolve, reject) => { release = resolve; signal.addEventListener('abort', () => reject(signal.reason)); });
			}
			a.generating = false;
			a.status = 'done';
			onEvent({ type: 'done', message_id: a.id });
		},
	};
	return { s, chat, stopped };
}

test('the reasoning arrives live on the answer', async () => {
	const { s } = server();
	const st = emptyState();
	st.draft = 'x';
	await send(st, s);
	assert.equal(st.shown.at(-1)!.thinking, 'je pèse');
});

test('a silent stream is let go without stopping the server; the answer is followed from the saved chat', async () => {
	const { s, stopped } = server({ silent: true });
	const st = emptyState();
	st.draft = 'raconte';
	const pending = send(st, s);
	await later();
	assert.equal(detach(st, 10_000), false); // not silent long enough
	st.lastEvent = Date.now() - 20_000;
	assert.equal(detach(st, 10_000), true);
	await pending;
	assert.deepEqual(stopped, []); // nothing was stopped on the server
	assert.equal(st.notice, '');
	assert.equal(st.draft, ''); // the message is not given back: it was sent
	assert.equal(st.shown.at(-1)!.generating, true); // still being written: the page polls it (Chat.svelte)
});

test('a précision stops the answer where it is, then is sent after it', async () => {
	const { s, chat, stopped } = server({ silent: true });
	const st = emptyState();
	st.draft = 'première question';
	const first = send(st, s);
	await later();
	st.draft = 'précision : en deux lignes';
	await interrupt(st, s, {}, () => {}, () => later(1));
	await first;
	assert.deepEqual(stopped, ['c1']);
	const texts = chat.messages.map((m) => [m.role, m.content]);
	assert.deepEqual(texts, [['user', 'première question'], ['assistant', 'Début'], ['user', 'précision : en deux lignes'], ['assistant', 'Début']]);
	assert.equal(chat.messages[2].parent_id, chat.messages[1].id); // goes on after what was written
});
