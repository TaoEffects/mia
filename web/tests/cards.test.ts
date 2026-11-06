import assert from 'node:assert/strict';
import { test } from 'node:test';
import { safeCards } from '../src/lib/cards.ts';
import { emptyState, send, showsDots, type Server } from '../src/lib/conversation.ts';
import type { Card } from '../src/lib/api.ts';

const card: Card = { title: 'maison', url: 'https://site.example/1', image: 'owned-file', facts: '110 m²' };

test('cards only accept absolute http and https links, including reloaded data', () => {
    const bad = ['javascript:alert(1)', 'data:text/html,x', '//site.example/', '/relative', 'file:///tmp/a', 'ftp://site.example/', 'bad'];
    assert.deepEqual(safeCards([...bad.map((url) => ({ ...card, url })), card, { ...card, url: 'http://site.example/' }]), [card, { ...card, url: 'http://site.example/' }]);
    assert.deepEqual(safeCards(undefined), []);
});

test('cards event updates the answer immediately and removes waiting dots', async () => {
    const s = emptyState();
    s.draft = 'maison';
    const server: Server = {
        async createChat() { return { id: 'c', title: '', updated_at: 0 }; },
        async openChat() { throw new Error('unexpected'); },
        async sendMessage(_id, _content, _parent, _options, event) {
            event({ type: 'start', user_message_id: 'q', assistant_message_id: 'a' });
            assert.equal(showsDots(s, s.shown[1]), true);
            event({ type: 'cards', items: [card] });
            assert.deepEqual(s.shown[1].cards, [card]);
            assert.equal(showsDots(s, s.shown[1]), false);
            event({ type: 'delta', text: 'voici' });
            event({ type: 'done', message_id: 'a' });
        },
    };
    let updates = 0;
    await send(s, server, {}, () => { updates++; });
    assert.ok(updates >= 3);
    assert.deepEqual(s.shown[1].cards, [card]);
});
