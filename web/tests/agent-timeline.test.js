import assert from 'node:assert/strict';
import fs from 'node:fs';
import { test } from 'node:test';
import { buildJobTimeline } from '../src/lib/agent-timeline.ts';

function baseJob(overrides = {}) {
	return {
		id: 'job-1',
		project: 'proj-1',
		state: 'done',
		prompt: 'Crée un jeu 3D',
		model: 'qwen4-35b-a3b',
		reflection: 'balanced',
		created: 1000,
		updated: 1020,
		answer: '',
		events: [],
		usage: { turn: 2, max_turns: 200, duration_s: 20 },
		error: '',
		...overrides,
	};
}

test('chronological order: thought -> message -> deduplicated tool pair -> message', () => {
	const job = baseJob({
		events: [
			{ name: 'waiting', at: 1 },
			{ name: 'thinking', at: 2 },
			{ name: 'thought', at: 3, text: 'Je vais installer Three.js.', duration_s: 2.4 },
			{ name: 'message', at: 4, text: 'Je commence par installer Three.js.' },
			{ name: 'install_library', at: 5, state: 'running', path: 'three' },
			{ name: 'install_library', at: 6, ok: true, path: 'three', duration_s: 0.4, result: { installed: ['vendor/three.min.js'] } },
			{ name: 'message', at: 7, text: 'Three.js est installé.' },
		],
	});
	const { items, liveActivity } = buildJobTimeline(job);
	assert.equal(liveActivity, null);
	assert.deepEqual(items.map(i => i.kind), ['thought', 'message', 'tool_group', 'message']);
	assert.equal(items[0].duration_s, 2.4);
	assert.equal(items[2].tools.length, 1); // running + ok merged into 1 item (no duplicate!)
	assert.equal(items[2].tools[0].status, 'ok');
	assert.deepEqual(items[2].tools[0].installed, ['vendor/three.min.js']);
});

test('groups repetitive consecutive tool calls of the same category', () => {
	const job = baseJob({
		events: [
			{ name: 'read_file', at: 1, state: 'running', path: 'index.html' },
			{ name: 'read_file', at: 2, ok: true, path: 'index.html', result: {} },
			{ name: 'search_code', at: 3, state: 'running', path: 'updatePlayer' },
			{ name: 'search_code', at: 4, ok: true, path: 'updatePlayer', result: {} },
			{ name: 'read_file', at: 5, state: 'running', path: 'js/main.js' },
			{ name: 'read_file', at: 6, ok: true, path: 'js/main.js', result: {} },
			{ name: 'replace_text', at: 7, state: 'running', path: 'js/main.js' },
			{ name: 'replace_text', at: 8, ok: true, path: 'js/main.js', result: { added: 10, removed: 2, diff: '+ok' } },
		],
	});
	const { items } = buildJobTimeline(job);
	assert.equal(items.length, 2);
	assert.equal(items[0].kind, 'tool_group');
	assert.equal(items[0].category, 'read');
	assert.equal(items[0].tools.length, 3);
	assert.equal(items[1].kind, 'tool_group');
	assert.equal(items[1].category, 'edit');
	assert.equal(items[1].tools[0].added, 10);
});

test('live activity, live thought, streaming text and orphaned running cleanup', () => {
	const active = baseJob({
		state: 'running',
		thought: 'Analyse en cours…',
		live: { thought_started: 1005, streaming_text: 'Voici la suite' },
		events: [
			{ name: 'run_checks', at: 1, state: 'running', path: '' },
		],
	});
	const r1 = buildJobTimeline(active);
	assert.equal(r1.liveActivity?.kind, 'tool');
	assert.equal(r1.liveActivity?.name, 'run_checks');
	assert.ok(r1.items.some(i => i.kind === 'thought' && i.live));
	assert.ok(r1.items.some(i => i.kind === 'message' && i.streaming));

	const stopped = baseJob({
		state: 'stopped',
		events: [{ name: 'run_checks', at: 1, state: 'running', path: '' }],
	});
	const r2 = buildJobTimeline(stopped);
	assert.equal(r2.liveActivity, null);
	assert.equal(r2.items[0].tools[0].status, 'error');
});

test('backwards compatibility with legacy jobs lacking explicit message events', () => {
	const legacy = baseJob({
		answer: 'Ancienne réponse enregistrée.',
		events: [
			{ name: 'write_file', at: 1, ok: true, result: { saved: 'index.html', added: 20, removed: 0 } },
		],
	});
	const { items } = buildJobTimeline(legacy);
	assert.equal(items[0].kind, 'message');
	assert.equal(items[0].text, 'Ancienne réponse enregistrée.');
	assert.equal(items[1].kind, 'tool_group');
});

test('active generation: timeline item IDs stay stable across streaming updates, status transitions, and sliding windows', () => {
	const evThought1 = { name: 'thought', at: 1700000.125, text: 'Analyse initiale', duration_s: 1.8 };
	const evEdit1Start = { name: 'write_file', at: 1700001.5, state: 'running', path: 'index.html' };
	const evEdit1Done = { name: 'write_file', at: 1700002.1, ok: true, path: 'index.html', result: { added: 12, removed: 0, diff: '+<h1>Hi</h1>' } };
	const evCheckStart = { name: 'run_checks', at: 1700003.0, state: 'running', path: '' };
	const evCheckFail = { name: 'run_checks', at: 1700004.2, ok: false, path: '', result: { error: 'SyntaxError' } };
	const evEdit2Start = { name: 'replace_text', at: 1700005.0, state: 'running', path: 'index.html' };

	// Poll 1: job running with a completed thought, completed edit, and running check
	const poll1 = buildJobTimeline(baseJob({
		state: 'running',
		thought: 'En train de vérifier…',
		live: { thought_started: 1700003.5 },
		events: [
			{ name: 'waiting', at: 1700000.0 },
			evThought1,
			evEdit1Start,
			evEdit1Done,
			evCheckStart,
		],
	}));

	const thoughtId1 = poll1.items.find(i => i.kind === 'thought' && !i.live)?.id;
	const editGroupId1 = poll1.items.find(i => i.kind === 'tool_group' && i.category === 'edit')?.id;
	const checkGroupId1 = poll1.items.find(i => i.kind === 'tool_group' && i.category === 'verify')?.id;
	const liveThoughtId1 = poll1.items.find(i => i.kind === 'thought' && i.live)?.id;
	assert.ok(thoughtId1 && editGroupId1 && checkGroupId1 && liveThoughtId1);

	// Poll 2: check transitions running -> error, new edit starts, live thought updates
	const poll2 = buildJobTimeline(baseJob({
		state: 'running',
		thought: 'En train de vérifier… erreur détectée.',
		live: { thought_started: 1700003.5 },
		events: [
			{ name: 'waiting', at: 1700000.0 },
			evThought1,
			evEdit1Start,
			evEdit1Done,
			evCheckStart,
			evCheckFail,
			evEdit2Start,
		],
	}));

	assert.equal(poll2.items.find(i => i.kind === 'thought' && !i.live)?.id, thoughtId1);
	assert.equal(poll2.items.find(i => i.kind === 'tool_group' && i.id === editGroupId1)?.id, editGroupId1);
	const checkGroup2 = poll2.items.find(i => i.kind === 'tool_group' && i.category === 'verify');
	assert.equal(checkGroup2?.id, checkGroupId1);
	assert.equal(checkGroup2?.hasError, true);
	assert.equal(poll2.items.find(i => i.kind === 'thought' && i.live)?.id, liveThoughtId1);

	// Poll 3: sliding event window drops oldest events (e.g. events[-260:])
	const poll3 = buildJobTimeline(baseJob({
		state: 'running',
		events: [
			evEdit1Start,
			evEdit1Done,
			evCheckStart,
			evCheckFail,
			evEdit2Start,
		],
	}));

	assert.equal(poll3.items.find(i => i.kind === 'tool_group' && i.category === 'edit')?.id, editGroupId1);
	assert.equal(poll3.items.find(i => i.kind === 'tool_group' && i.category === 'verify')?.id, checkGroupId1);
});

test('AgentTurn persists manual <details> open/close state via openStates without native toggle races', () => {
	const src = fs.readFileSync(new URL('../src/lib/AgentTurn.svelte', import.meta.url), 'utf8');
	assert.match(src, /let openStates = \$state<Record<string, boolean>>\(\{\}\);/);
	assert.match(src, /function toggleExpanded\(e: MouseEvent, id: string, defaultOpen = false\)\s*\{\s*e\.preventDefault\(\);/);
	assert.match(src, /<details class="thought-card"[^>]*open=\{isExpanded\(item\.id, false\)\}/);
	assert.match(src, /<details class="tool-card"[^>]*open=\{isExpanded\(item\.id, defaultOpen\)\}/);
	assert.doesNotMatch(src, /<details[^>]*open=\{item\.hasError/);
});
