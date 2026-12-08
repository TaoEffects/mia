export type PreviewPdf = { id: string; name: string };
export type PreviewImage = { src: string; name: string; from?: { x: number; y: number; w: number; h: number } };

/** Where the thumbnail is on screen: the viewer grows the photo from there and shrinks it back. */
export function origin(event: Event): PreviewImage["from"] {
	const img = (event.currentTarget as HTMLElement | null)?.querySelector("img") ?? (event.currentTarget as HTMLElement | null);
	const r = img?.getBoundingClientRect();
	return r && r.width ? { x: r.left, y: r.top, w: r.width, h: r.height } : undefined;
}

/** Prepare the actual image before the click: Safari's native share needs user activation. */
export async function imageFile(image: PreviewImage, signal?: AbortSignal): Promise<File> {
	const response = await fetch(image.src, { signal });
	if (!response.ok) throw new Error('image unavailable');
	const blob = await response.blob();
	if (!blob.type.startsWith('image/')) throw new Error('not an image');
	return new File([blob], image.name, { type: blob.type });
}

/** Never share the authenticated /api/files URL: share the image bytes themselves. */
export async function shareImage(file: File): Promise<'shared' | 'cancelled' | 'unavailable'> {
	if (!navigator.share || !navigator.canShare?.({ files: [file] })) return 'unavailable';
	try {
		await navigator.share({ files: [file] });
		return 'shared';
	} catch (error) {
		if (error instanceof Error && error.name === 'AbortError') return 'cancelled';
		throw error;
	}
}

/** iPhone and iPad (iPadOS says it is a Mac): there « download » opens a bare full-screen page in a home-screen app
 * (iOS PWA). The share sheet is the way to save: it has « Enregistrer dans Fichiers » / « Enregistrer l'image ». */
export function appleTouch(): boolean {
	if (typeof navigator === 'undefined') return false;
	return /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

/** Web Share API with files requires a secure context (HTTPS). In plain HTTP (e.g. mia.local), it is unavailable,
 * so iOS web apps should open files in SFSafariViewController via target="_blank" instead of trapping the PWA. */
export function canNativeFileShare(): boolean {
	return typeof navigator !== 'undefined' && typeof navigator.share === 'function' && typeof navigator.canShare === 'function';
}
