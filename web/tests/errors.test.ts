import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileError, errorText } from '../src/lib/errors.ts';
import { canSend, emptyState, send } from '../src/lib/conversation.ts';

test('HTTP file reasons have distinct French and Japanese messages', () => {
  for (const [status, code] of [[413, 'file_too_large'], [415, 'file_type_refused'], [429, 'server_busy'], [400, 'too_many_pixels'], [400, 'file_processing_limit'], [400, 'file_invalid'], [403, 'file_forbidden'], [408, 'file_timeout'], [507, 'file_quota']] as const) {
    const resolved = fileError({status, message: JSON.stringify({detail: code})});
    assert.equal(resolved, code);
    assert.notEqual(errorText(resolved, false), errorText(resolved, true));
    assert.equal(errorText(resolved, false), errorText(resolved, false).toLowerCase());
  }
  assert.equal(fileError(new TypeError('Failed to fetch')), 'connection_lost');
  assert.equal(fileError({status: 500, message: 'private trace'}), 'server_busy');
});

test('a refused photo blocks Send even with text or another ready file', () => {
  const s = emptyState();
  s.draft = 'retouche cette photo';
  s.attachments = [{key: '1', name: 'photo', kind: 'photo', state: 'error', error: 'too_many_pixels'}];
  assert.equal(canSend(s), false);
  s.attachments.push({key: '2', name: 'photo2', kind: 'photo', state: 'ready', ref: {id: 'p', name: 'photo2', kind: 'photo', mime: 'image/jpeg'}});
  assert.equal(canSend(s), false);
  s.attachments.shift();
  assert.equal(canSend(s), true);
});

test('public image error survives the saved-chat reload', async () => {
  const s = emptyState();
  s.draft = 'dessine';
  await send(s, {
    async createChat() { return {id: 'c', title: '', updated_at: 0}; },
    async openChat() { return {id: 'c', title: '', current_id: 'a', messages: [{id: 'a', parent_id: null, role: 'assistant', status: 'error', content: 'saved message'}]}; },
    async sendMessage(_id, _text, _parent, _extra, event) {
      event({type: 'start', user_message_id: 'q', assistant_message_id: 'a'});
      event({type: 'error', code: 'image_unavailable', message: 'private trace'});
    },
  });
  assert.equal(s.notice, 'image_unavailable');
  assert.equal(s.shown[0].content, 'saved message');
});
