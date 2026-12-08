// The real stream reader (api.sendMessage) fed with fake HTTP answers, alone and inside conversation.send.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sendMessage, StreamInterrupted, type Chat, type StreamEvent } from '../src/lib/api.ts';
import { emptyState, send, type Server } from '../src/lib/conversation.ts';

const ev = (e: StreamEvent) => `data: ${JSON.stringify(e)}\n\n`;
const START = ev({ type: 'start', user_message_id: 'u1', assistant_message_id: 'a1' });
const DELTA = ev({ type: 'delta', text: 'début' });
const DONE = ev({ type: 'done', message_id: 'a1' });
const ERROR = ev({ type: 'error', message: 'boom' });

/** fetch answers 200 text/event-stream with these chunks, then closes the stream normally. */
function serveStream(...chunks: string[]) {
	const requests: unknown[] = [];
	globalThis.fetch = (async (_url: string, init: RequestInit) => {
		requests.push(JSON.parse(init.body as string));
		const body = new ReadableStream({
			start(c) {
				for (const chunk of chunks) c.enqueue(new TextEncoder().encode(chunk));
				c.close();
			},
		});
		return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
	}) as typeof fetch;
	return requests;
}

async function read(...chunks: string[]) {
	serveStream(...chunks);
	const events: StreamEvent[] = [];
	await sendMessage('c', 'x', null, {}, (e) => events.push(e), new AbortController().signal);
	return events;
}

test('normal end after done, or after an error event: no exception', async () => {
	assert.deepEqual((await read(START, DELTA, DONE)).map((e) => e.type), ['start', 'delta', 'done']);
	assert.deepEqual((await read(START, ERROR)).map((e) => e.type), ['start', 'error']);
	assert.deepEqual((await read(ERROR)).map((e) => e.type), ['error']); // chat deleted before the answer
});

test('events cut across chunks are put back together', async () => {
	const all = START + DELTA + DONE;
	const events = await read(all.slice(0, 7), all.slice(7, 60), all.slice(60));
	assert.deepEqual(events.map((e) => e.type), ['start', 'delta', 'done']);
});

test('stream closed before its last event: StreamInterrupted', async () => {
	await assert.rejects(read(), StreamInterrupted); // empty body
	await assert.rejects(read(START, DELTA), StreamInterrupted);
});

/** conversation.send with the real sendMessage; the saved chat is what the server would return. */
function server(saved: Chat): Server & { reloads: number } {
	const s = {
		reloads: 0,
		createChat: async () => ({ id: saved.id, title: '', updated_at: 0 }),
		openChat: async () => {
			s.reloads++;
			return structuredClone(saved);
		},
		sendMessage,
	};
	return s;
}

test('R2: stream closed before start: text back, chat reloaded, retry uses no pending id', async () => {
	const saved: Chat = {
		id: 'c',
		title: 't',
		current_id: 'a0',
		messages: [
			{ id: 'u0', parent_id: null, role: 'user', content: 'avant', status: 'done' },
			{ id: 'a0', parent_id: 'u0', role: 'assistant', content: 'ok', status: 'done' },
		],
	};
	const srv = server(saved);
	const s = emptyState();
	s.chat = structuredClone(saved);
	s.shown = structuredClone(saved.messages);

	serveStream(); // closed without any event
	s.draft = 'question';
	await send(s, srv);
	assert.equal(s.notice, 'failed');
	assert.equal(s.draft, 'question');
	assert.equal(srv.reloads, 1);
	assert.ok(s.shown.every((m) => !m.id.startsWith('pending-')));

	const requests = serveStream(START, DONE);
	await send(s, srv);
	assert.match(requests[0].request_id, /^[a-zA-Z0-9-]{1,64}$/);
	assert.deepEqual(requests.map(({ request_id, ...body }) => body), [{ content: 'question', parent_id: 'a0' }]);

	const more = serveStream(START, DONE);
	s.draft = 'avec Mao';
	await send(s, srv, { model: 'mao', options: { internet: true, reflexion: false } });
	assert.notEqual(more[0].request_id, requests[0].request_id);
	assert.deepEqual(more.map(({ request_id, ...body }) => body), [{ content: 'avec Mao', parent_id: 'a1', model: 'mao', options: { internet: true, reflexion: false } }]);
	assert.equal(s.notice, '');
});

test('R2: stream closed after some words: reported as failed and reloaded, text not sent twice', async () => {
	const saved: Chat = { id: 'c', title: '', current_id: null, messages: [] };
	const srv = server(saved);
	const s = emptyState();
	serveStream(START, DELTA);
	s.draft = 'question';
	await send(s, srv);
	assert.equal(s.notice, 'failed');
	assert.equal(s.draft, ''); // accepted by the server (start): not given back
	assert.equal(srv.reloads, 1);
	assert.equal(s.busy, false);
});

test('normal answer through the real reader: no reload, notice empty', async () => {
	const srv = server({ id: 'c', title: '', current_id: null, messages: [] });
	const s = emptyState();
	serveStream(START, DELTA, DONE);
	s.draft = 'question';
	await send(s, srv);
	assert.equal(s.notice, '');
	assert.equal(srv.reloads, 0);
	assert.deepEqual(
		s.shown.map((m) => [m.id, m.content, m.status]),
		[
			['u1', 'question', 'done'],
			['a1', 'début', 'done'],
		],
	);
});
