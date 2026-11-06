import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import { shouldCacheRequest, shouldCacheResponse, isShellNavigation } from '../public/sw-policy.js';
import { registerPwa } from '../src/lib/pwa.ts';

const origin = 'https://mia.example';
const shell = ['/assets/index-Abcd1234.js', '/icons/mia-192.png', '/offline.html'];
const request = (path: string, options = {}) => ({ url: new URL(path, origin).href, method: 'GET', mode: 'cors', ...options });
const response = (body: string, options = {}) => {
	const value = new Response(body, options);
	Object.defineProperty(value, 'type', { value: 'basic' });
	return value;
};

test('only exact same-origin, GET, query-free shell files can enter the cache', () => {
	for (const path of shell) assert.equal(shouldCacheRequest(request(path), origin, shell), true);
	for (const path of ['/api', '/api/chats', '/api/files/private.png', '/assets/private.pdf', '/photos/private.png',
		'/conversations.json', '/', '/index.html', '/icons/mia-192.png?person=lina',
		'https://other.example/icons/mia-192.png', 'http://mia.example/icons/mia-192.png',
		'https://mia.example:444/icons/mia-192.png']) {
		assert.equal(shouldCacheRequest(request(path), origin, shell), false, path);
	}
	for (const method of ['POST', 'PUT', 'DELETE', 'HEAD']) {
		assert.equal(shouldCacheRequest(request(shell[0], { method }), origin, shell), false, method);
	}
	// Defence in depth: even an erroneous build allowlist can never admit an API response.
	for (const path of ['/api', '/api/files/private.png']) {
		assert.equal(shouldCacheRequest(request(path), origin, [...shell, path]), false);
	}
});

test('navigation fallback applies only to the public app entry', () => {
	for (const path of ['/', '/index.html', '/?from=home']) {
		assert.equal(isShellNavigation(request(path, { mode: 'navigate' }), origin), true);
	}
	for (const path of ['/api/files/secret.pdf', '/api/chats', '/offline.html', 'https://other.example/']) {
		assert.equal(isShellNavigation(request(path, { mode: 'navigate' }), origin), false);
	}
	assert.equal(isShellNavigation(request('/'), origin), false);
	assert.equal(isShellNavigation(request('/', { mode: 'navigate', method: 'POST' }), origin), false);
});

test('failed, redirected, opaque or private responses never enter the cache', () => {
	assert.equal(shouldCacheResponse(response('public')), true);
	for (const value of [response('error', { status: 404 }),
		response('private', { headers: { 'Cache-Control': 'private, max-age=60' } }),
		response('private', { headers: { 'Cache-Control': 'no-store' } }),
		{ ok: true, type: 'opaque', redirected: false, headers: new Headers() },
		{ ok: true, type: 'basic', redirected: true, headers: new Headers() }]) {
		assert.equal(shouldCacheResponse(value), false);
	}
});

test('HTTP, missing support, dev and registration failure remain silent', async () => {
	let calls = 0;
	const container = { register: async () => { calls++; throw Error('blocked'); } };
	// Minimal mocks exercise the real registration wrapper, no browser/network.
	for (const args of [[false, container, true], [true, undefined, true], [true, container, false]] as const) {
		assert.equal(await registerPwa(...args as Parameters<typeof registerPwa>), undefined);
	}
	assert.equal(calls, 0);
	assert.equal(await registerPwa(true, container as unknown as ServiceWorkerContainer, true), undefined);
	assert.equal(calls, 1);
	let seen: unknown[] = [];
	const registered = {};
	const success = { register: async (...args: unknown[]) => { seen = args; return registered; } };
	assert.equal(await registerPwa(true, success as unknown as ServiceWorkerContainer, true), registered);
	assert.deepEqual(seen, ['/sw.js', { scope: '/', type: 'module', updateViaCache: 'none' }]);
});

// Execute the actual worker body. Only browser primitives are substituted, not its handlers.
function worker() {
	const handlers: Record<string, Function> = {};
	const stores = new Map<string, Map<string, Response>>();
	const fetched: string[] = [];
	let fetchImpl = async (req: { url: string }) => response(req.url);
	let skips = 0;
	let claims = 0;
	const key = (req: string | { url: string }) => typeof req === 'string' ? new URL(req, origin).href : req.url;
	const caches = {
		open: async (name: string) => {
			if (!stores.has(name)) stores.set(name, new Map());
			const store = stores.get(name)!;
			return { match: async (req: string | Request) => store.get(key(req))?.clone(),
				put: async (req: string | Request, value: Response) => store.set(key(req), value.clone()) };
		},
		keys: async () => [...stores.keys()],
		delete: async (name: string) => stores.delete(name),
	};
	const source = readFileSync(new URL('../pwa/sw.js', import.meta.url), 'utf8')
		.replace(/^import .*;\n/, '').replace('__VERSION__', 'test').replace('__SHELL_PATHS__', JSON.stringify(shell));
	vm.runInNewContext(source, {
		shouldCacheRequest, shouldCacheResponse, isShellNavigation, caches, Response, AbortSignal,
		Request: class { url: string; constructor(path: string) { this.url = new URL(path, origin).href; } },
		fetch: async (req: { url: string }) => { fetched.push(req.url); return fetchImpl(req); },
		self: { location: { origin }, addEventListener: (type: string, fn: Function) => handlers[type] = fn,
			skipWaiting: async () => { skips++; }, clients: { claim: async () => { claims++; } } },
	});
	return { stores, fetched, skips: () => skips, claims: () => claims,
		setFetch: (fn: typeof fetchImpl) => { fetchImpl = fn; },
		async lifecycle(type: string, extra = {}) {
			let work: Promise<unknown> | undefined;
			handlers[type]({ ...extra, waitUntil: (promise: Promise<unknown>) => { work = promise; } });
			await work;
		},
		fetch(req: ReturnType<typeof request>) {
			let work: Promise<Response> | undefined;
			handlers.fetch({ request: req, respondWith: (promise: Promise<Response>) => { work = promise; } });
			return work;
		},
	};
}

test('actual worker: install stores only shell, never forces activation, fetch bypasses private data', async () => {
	const sw = worker();
	await sw.lifecycle('install');
	assert.equal(sw.skips(), 0);
	assert.deepEqual(sw.fetched.sort(), shell.map(path => origin + path).sort());
	const cache = sw.stores.get('mia-shell-test')!;
	for (const path of ['/api/chats', '/api/files/private.pdf', '/assets/private.png', 'https://other.example/icons/mia-192.png']) {
		assert.equal(sw.fetch(request(path)), undefined, path);
		assert.equal(sw.fetch(request(path, { mode: 'navigate' })), undefined, path);
	}
	assert.equal(sw.fetch(request(shell[0], { method: 'POST' })), undefined);
	const before = sw.fetched.length;
	assert.ok(await sw.fetch(request(shell[0])));
	assert.equal(sw.fetched.length, before); // cache hit
	assert.equal(cache.size, shell.length);
});

test('actual worker: navigation uses network first, then bilingual offline page, never stores index', async () => {
	const sw = worker();
	await sw.lifecycle('install');
	assert.equal(await (await sw.fetch(request('/', { mode: 'navigate' })))!.text(), origin + '/');
	sw.setFetch(async () => { throw Error('PS5 off'); });
	assert.equal(await (await sw.fetch(request('/', { mode: 'navigate' })))!.text(), origin + '/offline.html');
	sw.setFetch(async () => response('unavailable', { status: 503 }));
	assert.equal(await (await sw.fetch(request('/index.html', { mode: 'navigate' })))!.text(), origin + '/offline.html');
	assert.equal(sw.stores.get('mia-shell-test')!.has(origin + '/'), false);
	assert.equal(sw.stores.get('mia-shell-test')!.has(origin + '/index.html'), false);
	sw.stores.clear(); // storage eviction still produces a readable message
	const fallback = await sw.fetch(request('/', { mode: 'navigate' }));
	assert.equal(fallback!.status, 503);
	assert.match(await fallback!.text(), /Mia n'est pas joignable.*今はMia/);
});

test('actual worker: unsafe responses are not persisted and failed installation removes partial cache', async () => {
	for (const unsafe of [() => response('private', { headers: { 'Cache-Control': 'private' } }),
		() => response('error', { status: 500 })]) {
		const sw = worker();
		sw.setFetch(async () => unsafe());
		await assert.rejects(sw.lifecycle('install'));
		assert.equal(sw.stores.size, 0);
		await sw.fetch(request(shell[0]));
		assert.equal(sw.stores.get('mia-shell-test')!.size, 0);
	}
});

test('actual worker: activation only on explicit update message, cleanup limited to Mia shell caches', async () => {
	const sw = worker();
	await sw.lifecycle('install');
	sw.stores.set('mia-shell-old', new Map());
	sw.stores.set('unrelated', new Map());
	await sw.lifecycle('message', { data: { type: 'OTHER' } });
	assert.equal(sw.skips(), 0);
	await sw.lifecycle('message', { data: { type: 'ACTIVATE_UPDATE' } });
	assert.equal(sw.skips(), 1);
	await sw.lifecycle('activate');
	assert.equal(sw.claims(), 1);
	assert.deepEqual([...sw.stores.keys()].sort(), ['mia-shell-test', 'unrelated']);
});

test('installation metadata, icon dimensions and startup targets exist locally', () => {
	const publicDir = new URL('../public/', import.meta.url);
	const manifest = JSON.parse(readFileSync(new URL('manifest.webmanifest', publicDir), 'utf8'));
	assert.equal(manifest.name, 'Mia');
	assert.equal(manifest.display, 'standalone');
	assert.equal(manifest.start_url, '/');
	assert.equal(manifest.scope, '/');
	assert.equal(manifest.theme_color, '#f7f5fb');
	for (const icon of [...manifest.icons, { src: '/icons/mia-180.png', sizes: '180x180' }]) {
		const data = readFileSync(new URL('.' + icon.src, publicDir));
		assert.equal(data.toString('hex', 0, 8), '89504e470d0a1a0a');
		assert.equal(`${data.readUInt32BE(16)}x${data.readUInt32BE(20)}`, icon.sizes);
	}
	assert.ok(manifest.icons.some((icon: {purpose: string}) => icon.purpose === 'maskable'));
	const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
	for (const [, path] of html.matchAll(/href="(\/launch\/[^\"]+)"/g)) readFileSync(new URL('.' + path, publicDir));
	assert.match(readFileSync(new URL('offline.html', publicDir), 'utf8'), /lang="ja"/);
});
