// An exact build-time allowlist, never a path-prefix cache rule. Shared with node --test.
export function shouldCacheRequest(request, origin, shellPaths) {
	const url = new URL(request.url);
	return request.method === 'GET' && url.origin === origin && !url.search &&
		url.pathname !== '/api' && !url.pathname.startsWith('/api/') &&
		shellPaths.includes(url.pathname);
}

export function shouldCacheResponse(response) {
	return response.ok && response.type === 'basic' && !response.redirected &&
		!/(?:no-store|private)/i.test(response.headers.get('Cache-Control') ?? '');
}

export function isShellNavigation(request, origin) {
	const url = new URL(request.url);
	return request.method === 'GET' && request.mode === 'navigate' && url.origin === origin &&
		(url.pathname === '/' || url.pathname === '/index.html');
}
