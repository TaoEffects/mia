import assert from 'node:assert/strict';
import { test } from 'node:test';
import { api } from '../src/lib/api.ts';

test('private archive API encodes search and file identifiers and protects mutations', async () => {
 const original = globalThis.fetch;
 const calls: { url: string; init: RequestInit }[] = [];
 globalThis.fetch = async (url, init) => {
  calls.push({ url: String(url), init: init! });
  return new Response(JSON.stringify([]), { status: 200 });
 };
 try {
  await api.papers('garantie & 2026');
  await api.paperJobs();
  await api.importPapers(['private-file'], 'batch');
  await api.deletePaper('paper/id');
  assert.equal(calls[0].url, '/api/papers?q=garantie%20%26%202026');
  assert.equal(calls[1].url, '/api/papers/imports');
  assert.equal(calls[2].init.method, 'POST');
  assert.deepEqual(JSON.parse(calls[2].init.body as string), { file_ids: ['private-file'], batch_id: 'batch' });
  assert.equal(calls[3].url, '/api/papers/paper%2Fid');
  assert.equal(calls[3].init.method, 'DELETE');
  for (const c of calls.slice(2)) assert.equal((c.init.headers as Record<string,string>)['X-Mia'], '1');
 } finally { globalThis.fetch = original; }
});

test('leaving the account can abort an archive upload', async () => {
 const original = globalThis.fetch;
 const controller = new AbortController();
 globalThis.fetch = async (_url, init) => {
  assert.equal(init?.signal, controller.signal);
  assert.equal((init?.headers as Record<string,string>)['Content-Type'], 'text/plain');
  assert.equal((init?.headers as Record<string,string>)['X-File-Name'], 'garantie.txt');
  throw new DOMException('aborted', 'AbortError');
 };
 try {
  controller.abort();
  await assert.rejects(api.uploadFile(new File(['test'], 'garantie.txt', { type: 'text/plain' }), controller.signal), { name: 'AbortError' });
 } finally { globalThis.fetch = original; }
});
