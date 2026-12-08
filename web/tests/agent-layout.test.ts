import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const src = (name: string) => readFileSync(new URL(`../src/lib/${name}`, import.meta.url), 'utf8');

test('Sheet pinned side panel removes 34rem max-width cap so wide resize never shifts left', () => {
	const sheet = src('Sheet.svelte');
	assert.match(sheet, /\.pinned\s+\.sheet\.side\s*\{[^}]*width:\s*100%;[^}]*max-width:\s*none;/s);
});

test('AgentWorkspace mounts fullscreen preview on document.body via portal at full viewport size', () => {
	const ws = src('AgentWorkspace.svelte');
	assert.match(ws, /class="preview-fullscreen"\s+use:portal/);
	assert.match(ws, /document\.body\.appendChild\(node\)/);
	assert.match(ws, /\.preview-fullscreen\s*\{[^}]*position:\s*fixed;[^}]*inset:\s*0;[^}]*width:\s*100vw;[^}]*height:\s*100dvh;/s);
});

test('AgentWorkspace and AgentTurn constrain grid tracks and overflow to prevent horizontal scroll', () => {
	const ws = src('AgentWorkspace.svelte');
	const turn = src('AgentTurn.svelte');
	assert.match(ws, /\.agent-thread\s*\{[^}]*overflow-x:\s*hidden;/s);
	assert.match(ws, /\.agent-column\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\);/s);
	assert.match(turn, /\.turn\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\);/s);
	assert.match(turn, /\.timeline\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\);/s);
	assert.match(turn, /\.diff-view,\s*\.cmd-out\s*\{[^}]*max-width:\s*100%;/s);
});
