import assert from 'node:assert/strict';
import { test } from 'node:test';
import { emptyState, send, showsDots, type Server } from '../src/lib/conversation.ts';
import type { FileRef } from '../src/lib/api.ts';

const document: FileRef = { id: 'pdf', name: 'Lettre.pdf', kind: 'document', mime: 'application/pdf' };

test('PDF files events accumulate documents under the answer and remove waiting dots', async () => {
    const s = emptyState();
    s.draft = 'lettre';
    const server: Server = {
        async createChat() { return { id: 'c', title: '', updated_at: 0 }; },
        async openChat() { throw new Error('unexpected'); },
        async sendMessage(_id, _content, _parent, _options, event) {
            event({ type: 'start', user_message_id: 'q', assistant_message_id: 'a' });
            event({ type: 'status', code: 'preparing_document' });
            assert.equal(s.notice, 'preparing_document');
            event({ type: 'files', items: [document] });
            assert.deepEqual(s.shown[1].files, [document]);
            assert.equal(showsDots(s, s.shown[1]), false);
            event({ type: 'files', items: [document, { ...document, id: 'pdf2' }] });
            event({ type: 'delta', text: 'voici' });
            event({ type: 'done', message_id: 'a' });
        },
    };
    await send(s, server);
    assert.equal(s.shown[1].files?.length, 2);
    assert.equal(s.shown[1].content, 'voici');
});
