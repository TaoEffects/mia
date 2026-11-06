// HTTP on the local network intentionally has no service worker. Installation metadata still works.
export async function registerPwa(
	secure: boolean,
	serviceWorker: ServiceWorkerContainer | undefined,
	production = import.meta.env?.PROD === true,
): Promise<ServiceWorkerRegistration | undefined> {
	if (!secure || !serviceWorker || !production) return;
	try {
		return await serviceWorker.register('/sw.js', { scope: '/', type: 'module', updateViaCache: 'none' });
	} catch {
		// Registration is optional: blocked storage or an unsupported browser must not block Mia.
		return;
	}
}
