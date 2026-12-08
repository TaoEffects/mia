/** Keep both workspace inputs sized to their content without a manual resize handle. */
export function resizeComposer(field: HTMLTextAreaElement | undefined): void {
	if (!field) return;
	field.style.height = 'auto';
	field.style.height = Math.min(field.scrollHeight, 200) + 'px';
}
