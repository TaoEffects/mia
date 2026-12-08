// Tests of src/lib/conversation.ts with a fake server (no browser, no network): `npm test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { canSend, emptyState, reconcile, send, showsDots, stop, type Server } from '../src/lib/conversation.ts';
import type { Chat, Message, StreamEvent } from '../src/lib/api.ts';

const later = () => new Promise((r) => setTimeout(r, 5));

/** A server that answers like server/mia: ids, words, and a copy of what it saved. */
function fakeServer(overrides: Partial<Server> = {}) {
	const saved = new Map<string, Chat>();
	const calls = { create: 0, send: [] as { chatId: string; content: string; parentId: string | null }[] };
	let n = 0;
	const server: Server = {
		async createChat() {
			calls.create++;
			await later();
			const id = `chat-${calls.create}`;
			saved.set(id, { id, title: '', current_id: null, messages: [] });
			return { id, title: '', updated_at: 0 };
		},
		async openChat(id) {
			const chat = saved.get(id);
			if (!chat) throw Object.assign(new Error('404'), { status: 404 });
			return structuredClone(chat);
		},
		async sendMessage(chatId, content, parentId, _extra, onEvent: (e: StreamEvent) => void, signal) {
			calls.send.push({ chatId, content, parentId });
			const chat = saved.get(chatId)!;
			const q: Message = { id: `m${++n}`, parent_id: parentId, role: 'user', content, status: 'done' };
			const a: Message = { id: `m${++n}`, parent_id: q.id, role: 'assistant', content: '', status: 'partial' };
			chat.messages.push(q, a);
			chat.current_id = a.id;
			onEvent({ type: 'start', user_message_id: q.id, assistant_message_id: a.id });
			for (const word of ['Bonjour', ' toi']) {
				await later();
				signal.throwIfAborted();
				a.content += word;
				onEvent({ type: 'delta', text: word });
			}
			a.status = 'done';
			onEvent({ type: 'done', message_id: a.id });
		},
		...overrides,
	};
	return { server, saved, calls };
}

test('a message is sent, streamed, and the screen shows the real ids', async () => {
	const { server, calls } = fakeServer();
	const s = emptyState();
	s.draft = 'Salut';
	await send(s, server);
	assert.equal(calls.create, 1);
	assert.deepEqual(
		s.shown.map((m) => [m.id, m.role, m.content, m.status]),
		[
			['m1', 'user', 'Salut', 'done'],
			['m2', 'assistant', 'Bonjour toi', 'done'],
		],
	);
	assert.equal(s.busy, false);
	assert.equal(s.notice, '');
	s.draft = 'Et ensuite';
	await send(s, server);
	assert.deepEqual(calls.send[1], { chatId: 'chat-1', content: 'Et ensuite', parentId: 'm2' });
});

test('R1: a second Send while the chat is being created does nothing and keeps the new draft', async () => {
	const { server, calls } = fakeServer();
	const s = emptyState();
	s.draft = 'premier';
	const first = send(s, server);
	assert.equal(s.busy, true); // set before anything is awaited
	s.draft = 'second';
	await send(s, server); // pressed again while the first is still creating the chat
	await first;
	assert.equal(calls.create, 1);
	assert.deepEqual(calls.send.map((c) => c.content), ['premier']);
	assert.equal(s.draft, 'second');
	assert.equal(new Set(s.shown.map((m) => m.id)).size, s.shown.length); // no duplicate ids
});

test('R2: the chat cannot be created: the text comes back, nothing is left on screen', async () => {
	const { server } = fakeServer({
		createChat: async () => {
			throw new Error('network');
		},
	});
	const s = emptyState();
	s.draft = 'important';
	await send(s, server);
	assert.equal(s.draft, 'important');
	assert.equal(s.notice, 'failed');
	assert.deepEqual(s.shown, []);
	assert.equal(s.busy, false);
});

test('R2: failure before start on an existing chat: text back, no provisional ids, retry uses a real parent', async () => {
	const fake = fakeServer();
	const s = emptyState();
	s.draft = 'un';
	await send(s, fake.server);
	const working = fake.server.sendMessage;
	fake.server.sendMessage = async () => {
		throw new Error('network');
	};
	s.draft = 'deux';
	await send(s, fake.server);
	assert.equal(s.draft, 'deux');
	assert.equal(s.notice, 'failed');
	assert.ok(s.shown.every((m) => !m.id.startsWith('pending-')));
	fake.server.sendMessage = working;
	await send(s, fake.server);
	assert.equal(fake.calls.send.at(-1)!.parentId, 'm2');
});

test('stop: the message is not sent again, the screen shows what the server kept', async () => {
	const { server, calls } = fakeServer();
	const s = emptyState();
	s.draft = 'longue histoire';
	const sending = send(s, server);
	await later(); // after the first word
	stop(s);
	await sending;
	assert.equal(s.notice, 'stopped');
	assert.equal(s.draft, ''); // not given back: it was accepted
	assert.equal(calls.send.length, 1);
	assert.deepEqual(
		s.shown.map((m) => [m.id, m.status]),
		[
			['m1', 'done'],
			['m2', 'partial'],
		],
	);
});

test('stop while the chat is being created: nothing is sent, no text is lost', async () => {
	const { server, calls } = fakeServer();
	const s = emptyState();
	s.draft = 'x';
	const sending = send(s, server);
	stop(s);
	await sending;
	assert.equal(calls.send.length, 0);
	assert.equal(s.notice, 'stopped');
	assert.deepEqual(s.shown, []);
	assert.equal(s.draft, 'x');
});

test('the chat was deleted elsewhere: the screen closes it', async () => {
	const fake = fakeServer();
	const s = emptyState();
	s.draft = 'un';
	await send(s, fake.server);
	fake.saved.delete('chat-1');
	fake.server.sendMessage = async () => {
		throw Object.assign(new Error('404'), { status: 404 });
	};
	s.draft = 'deux';
	await send(s, fake.server);
	assert.equal(s.chat, null);
	assert.deepEqual(s.shown, []);
	assert.equal(s.draft, 'deux');
});

test('an error event from the server: the saved version is shown', async () => {
	const { server } = fakeServer({
		async sendMessage(_chatId, _c, _p, _x, onEvent) {
			onEvent({ type: 'start', user_message_id: 'u', assistant_message_id: 'a' });
			onEvent({ type: 'error', message: 'boom' });
		},
	});
	const s = emptyState();
	s.draft = 'x';
	await send(s, server);
	assert.equal(s.notice, 'failed');
	assert.equal(s.busy, false);
	assert.ok(s.shown.every((m) => !m.id.startsWith('pending-')));
});

test('waking and waiting statuses are shown, then cleared by the first word', async () => {
	const seen: string[] = [];
	const s = emptyState();
	const { server } = fakeServer({
		async createChat() {
			return { id: 'c', title: '', updated_at: 0 };
		},
		async sendMessage(_c, _t, _p, _x, onEvent) {
			onEvent({ type: 'start', user_message_id: 'u', assistant_message_id: 'a' });
			onEvent({ type: 'status', code: 'waiting' });
			seen.push(s.notice);
			onEvent({ type: 'status', code: 'waking' });
			seen.push(s.notice);
			onEvent({ type: 'delta', text: 'ok' });
			seen.push(s.notice);
			onEvent({ type: 'done', message_id: 'a' });
		},
	});
	s.draft = 'x';
	await send(s, server);
	assert.deepEqual(seen, ['waiting', 'waking', '']);
});

test('a search: the notice shows the query, the sources are attached to the answer', async () => {
	const seen: string[] = [];
	const s = emptyState();
	const { server } = fakeServer({
		async createChat() {
			return { id: 'c', title: '', updated_at: 0 };
		},
		async sendMessage(_c, _t, _p, _x, onEvent) {
			onEvent({ type: 'start', user_message_id: 'u', assistant_message_id: 'a' });
			onEvent({ type: 'status', code: 'searching', query: 'météo Toulouse' });
			seen.push(`${s.notice}:${s.query}`);
			onEvent({ type: 'sources', items: [{ title: 'Météo', url: 'https://meteo.example/' }] });
			onEvent({ type: 'delta', text: 'Soleil.' });
			onEvent({ type: 'done', message_id: 'a' });
		},
	});
	s.draft = 'quel temps ?';
	await send(s, server);
	assert.deepEqual(seen, ['searching:météo Toulouse']);
	assert.deepEqual(s.shown[1].sources, [{ title: 'Météo', url: 'https://meteo.example/' }]);
	assert.equal(s.notice, '');
});

test('files go with the message, and come back if it could not leave', async () => {
	const ref = { id: 'f1', name: 'chat.png', kind: 'photo' as const, mime: 'image/png' };
	const sent: unknown[] = [];
	const fake = fakeServer({
		async sendMessage(chatId, content, parentId, extra, onEvent, signal) {
			sent.push(extra);
			throw new Error('network');
		},
	});
	const s = emptyState();
	s.attachments = [{ key: '1', name: 'chat.png', kind: 'photo', state: 'ready', ref }];
	assert.equal(canSend(s), true); // a photo alone can be sent
	await send(s, fake.server, { model: 'mia-ou' });
	assert.deepEqual(sent, [{ model: 'mia-ou', files: ['f1'] }]);
	assert.equal(s.attachments.length, 1); // given back: the message did not leave
	s.attachments.push({ key: '2', name: 'b.pdf', kind: 'document', state: 'uploading' });
	assert.equal(canSend(s), false); // wait for every upload
});

test('a drawing arrives as files on the answer, and the drawing notice goes', async () => {
	const s = emptyState();
	const seen: string[] = [];
	const drawn = { id: 'img', name: 'dessin.png', kind: 'photo' as const, mime: 'image/png', drawn: true };
	const { server } = fakeServer({
		async sendMessage(_c, _t, _p, _x, onEvent) {
			onEvent({ type: 'start', user_message_id: 'u', assistant_message_id: 'a' });
			onEvent({ type: 'status', code: 'drawing' });
			seen.push(s.notice);
			onEvent({ type: 'files', items: [drawn] });
			seen.push(s.notice);
			onEvent({ type: 'done', message_id: 'a' });
		},
	});
	s.draft = 'un chat';
	await send(s, server, { model: 'images' });
	assert.deepEqual(seen, ['drawing', '']);
	assert.deepEqual(s.shown[1].files, [drawn]);
	assert.equal(s.shown[1].content, '');
});

test('earlier drawings stay visible while another answer is written (L5b-R2)', () => {
	const s = emptyState();
	const picture = { id: 'p', name: 'dessin.png', kind: 'photo' as const, mime: 'image/png', drawn: true };
	s.shown = [
		{ id: 'u1', parent_id: null, role: 'user', content: 'un chat', status: 'done' },
		{ id: 'a1', parent_id: 'u1', role: 'assistant', content: '', status: 'done', files: [picture] },
		{ id: 'u2', parent_id: 'a1', role: 'user', content: 'plus sombre', status: 'done' },
		{ id: 'a2', parent_id: 'u2', role: 'assistant', content: '', status: 'partial' },
	];
	s.busy = true;
	assert.equal(showsDots(s, s.shown[1]), false); // the first drawing is not hidden
	assert.equal(showsDots(s, s.shown[3]), true); // the answer being drawn waits
	s.shown[3].files = [picture];
	assert.equal(showsDots(s, s.shown[3]), false); // its drawing is shown as soon as it arrives
	s.busy = false;
	s.shown[3].files = undefined;
	assert.equal(showsDots(s, s.shown[3]), false);
});

test('SEC-R2: a 429 explains the queue limit and restores text and attachments', async () => {
 const { server } = fakeServer({ async sendMessage() { throw Object.assign(new Error('busy'), { status: 429 }); } });
 const s = emptyState();
 s.draft = 'question';
 s.attachments = [{ key: 'f', name: 'doc', kind: 'document', state: 'ready', ref: { id: 'f', name: 'doc', kind: 'document', mime: 'text/plain' } }];
 await send(s, server);
 assert.equal(s.notice, 'overloaded');
 assert.equal(s.draft, 'question');
 assert.equal(s.attachments[0].ref?.id, 'f');
 assert.equal(s.busy, false);
 assert.deepEqual(s.shown, []);
});

test('stream records the actual answering model even if a different model was selected', async () => {
	const model_info = { name: 'le Minou', icon: '/models/minou.svg' };
	const { server } = fakeServer({
		async sendMessage(_chat, _content, _parent, _extra, emit) {
			emit({ type: 'start', user_message_id: 'q', assistant_message_id: 'a', model: 'images', model_info });
			emit({ type: 'delta', text: 'dessin' });
			emit({ type: 'done', message_id: 'a' });
		},
	});
	const s = emptyState();
	s.draft = 'dessine';
	await send(s, server, { model: 'mia-ou' });
	assert.equal(s.shown[1].model, 'images');
	assert.deepEqual(s.shown[1].model_info, model_info);
});


test('Stop sends the same request id to the server; a plain disconnect does not', async () => {
 const s = emptyState();
 let captured = '', calls: unknown[] = [];
 const chat = {id:'c',title:'t',current_id:null,messages:[]};
 const srv = {
  createChat: async()=>({id:'c',title:'t',updated_at:0}),openChat:async()=>chat,
  stopChat:async(id:string,requestId?:string)=>{calls.push([id,requestId])},
  sendMessage:async(id:string,text:string,parent:string|null,extra:any,emit:any,signal:AbortSignal,requestId?:string)=>{
   captured=requestId!;emit({type:'start',user_message_id:'u',assistant_message_id:'a'});
   await new Promise<void>((resolve,reject)=>signal.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true}));
  }
 };
 s.draft='premier';const first=send(s,srv);await new Promise(r=>setTimeout(r,0));s.controller!.abort();await first;
 assert.equal(calls.length,0);
 s.draft='second';const second=send(s,srv);await new Promise(r=>setTimeout(r,0));await stop(s,srv);await second;
 assert.deepEqual(calls,[['c',captured]]);assert.equal(s.notice,'stopped');
});

test('reconnect after app backgrounded: completed server answer clears false failed notice', async () => {
	const fake = fakeServer({
		async sendMessage(chatId, content, parentId, _extra, onEvent) {
			const chat = fake.saved.get(chatId)!;
			const q: Message = { id: 'u1', parent_id: parentId, role: 'user', content, status: 'done' };
			const a: Message = { id: 'a1', parent_id: 'u1', role: 'assistant', content: 'Réponse complète générée en arrière-plan.', status: 'done' };
			chat.messages.push(q, a);
			chat.current_id = 'a1';
			onEvent({ type: 'start', user_message_id: 'u1', assistant_message_id: 'a1' });
			onEvent({ type: 'delta', text: 'Réponse' });
			// Simulate iOS/Safari dropping the SSE connection while the server finishes cleanly
			throw new TypeError('Load failed');
		},
	});
	const s = emptyState();
	s.draft = 'Raconte une histoire';
	await send(s, fake.server);
	assert.equal(s.busy, false);
	assert.equal(s.notice, '');
	assert.equal(s.draft, '');
	assert.equal(s.shown.length, 2);
	assert.equal(s.shown[1].content, 'Réponse complète générée en arrière-plan.');
	assert.equal(s.shown[1].status, 'done');
});

test('temporary offline during disconnect: reconcile recovers completed answer and clears notice', async () => {
	let online = false;
	const fake = fakeServer({
		async sendMessage(chatId, content, parentId, _extra, onEvent) {
			const chat = fake.saved.get(chatId)!;
			const q: Message = { id: 'u1', parent_id: parentId, role: 'user', content, status: 'done' };
			const a: Message = { id: 'a1', parent_id: 'u1', role: 'assistant', content: 'Tout est prêt.', status: 'done' };
			chat.messages.push(q, a);
			chat.current_id = 'a1';
			onEvent({ type: 'start', user_message_id: 'u1', assistant_message_id: 'a1' });
			throw new TypeError('NetworkError');
		},
		async openChat(id) {
			if (!online) throw new TypeError('Offline');
			return structuredClone(fake.saved.get(id)!);
		},
	});
	const s = emptyState();
	s.draft = 'Question';
	await send(s, fake.server);
	assert.equal(s.notice, 'failed'); // temporarily offline during finally reload

	online = true;
	const synced = await reconcile(s, fake.server);
	assert.equal(synced, true);
	assert.equal(s.notice, '');
	assert.equal(s.shown.at(-1)?.content, 'Tout est prêt.');
	assert.equal(s.shown.at(-1)?.status, 'done');
});

test('disconnect before start event does not restore draft if server already saved the prompt', async () => {
	const fake = fakeServer({
		async sendMessage(chatId, content, parentId) {
			const chat = fake.saved.get(chatId)!;
			const q: Message = { id: 'u1', parent_id: parentId, role: 'user', content, status: 'done' };
			const a: Message = { id: 'a1', parent_id: 'u1', role: 'assistant', content: 'En cours…', status: 'partial', generating: true };
			chat.messages.push(q, a);
			chat.current_id = 'a1';
			throw new TypeError('Load failed');
		},
	});
	const s = emptyState();
	s.draft = 'Ne pas dupliquer';
	await send(s, fake.server);
	assert.equal(s.draft, '');
	assert.equal(s.notice, '');
	assert.equal(s.shown.length, 2);
	assert.equal(s.shown[1].generating, true);
});
