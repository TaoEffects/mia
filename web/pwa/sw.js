import { shouldCacheRequest, shouldCacheResponse, isShellNavigation } from '/sw-policy.js';

const CACHE = 'mia-shell-__VERSION__';
const SHELL = __SHELL_PATHS__;

self.addEventListener('install', (event) => {
	// No skipWaiting: an open conversation keeps its current version until a person chooses reload.
	event.waitUntil((async () => {
		const cache = await caches.open(CACHE);
		try {
			for (const path of SHELL) {
				const response = await fetch(new Request(path, { cache: 'reload', credentials: 'omit' }));
				if (!shouldCacheResponse(response)) throw new Error('Invalid shell response');
				await cache.put(path, response);
			}
		} catch (error) {
			await caches.delete(CACHE);
			throw error;
		}
	})());
});
self.addEventListener('activate', (event) => {
	event.waitUntil((async () => {
		for (const key of await caches.keys()) {
			if (key.startsWith('mia-shell-') && key !== CACHE) await caches.delete(key);
		}
		await self.clients.claim();
	})());
});
self.addEventListener('message', (event) => {
	if (event.data?.type === 'ACTIVATE_UPDATE') event.waitUntil(self.skipWaiting());
});
self.addEventListener('fetch', (event) => {
	const request = event.request;
	if (isShellNavigation(request, self.location.origin)) {
		event.respondWith((async () => {
			try {
				// index.html is never persisted: only the public offline page is the fallback.
				const response = await fetch(request, { cache: 'no-cache', signal: AbortSignal.timeout(6000) });
				if (response.status < 500) return response;
			} catch { /* PS5 unreachable */ }
			return await (await caches.open(CACHE)).match('/offline.html') ?? new Response(
				"Mia n'est pas joignable pour l'instant · 今はMiaにつながりません", {
					status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' },
				});
		})());
	} else if (shouldCacheRequest(request, self.location.origin, SHELL)) {
		event.respondWith((async () => {
			const cache = await caches.open(CACHE);
			const cached = await cache.match(request);
			if (cached) return cached;
			const response = await fetch(request);
			if (shouldCacheResponse(response)) await cache.put(request, response.clone());
			return response;
		})());
	}
	// All other requests (especially /api, private files and other origins) bypass Cache Storage entirely.
});
