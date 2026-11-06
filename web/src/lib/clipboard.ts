/** Copy the source text, including markdown, on HTTPS and on the home's HTTP address. */
export async function copyText(text: string): Promise<void> {
	if (navigator.clipboard?.writeText) {
		try {
			await navigator.clipboard.writeText(text);
			return;
		} catch { /* Permission refused: try the local fallback as well. */ }
	}
	const active = document.activeElement;
	const selection = document.getSelection();
	const ranges = Array.from({ length: selection?.rangeCount ?? 0 }, (_, i) => selection!.getRangeAt(i).cloneRange());
	const field = document.createElement('textarea');
	field.value = text;
	field.readOnly = true;
	field.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;font-size:16px;pointer-events:none';
	document.body.appendChild(field);
	try {
		field.focus({ preventScroll: true });
		field.select();
		field.setSelectionRange(0, text.length);
		if (!document.execCommand('copy')) throw new Error('copy refused');
	} finally {
		field.remove();
		if (active instanceof HTMLElement) active.focus({ preventScroll: true });
		selection?.removeAllRanges();
		for (const range of ranges) selection?.addRange(range);
	}
}
