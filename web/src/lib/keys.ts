// Keyboard shortcuts of the PC page (05/12). Kept to keys that work on a French (AZERTY) Mac too: letters, arrows,
// and « / » (read from the character typed, so ⇧: on AZERTY counts). The page's own shortcuts only: nothing that the
// browser keeps for itself (⌘T, ⌘W, ⌘N…). No animation is tied to them (moving with keys must feel instant).

export type KeyName = 'new' | 'search' | 'side' | 'next' | 'prev' | 'write' | 'keys' | 'esc';
export const KEY_ORDER: KeyName[] = ['new', 'search', 'next', 'prev', 'write', 'side', 'keys', 'esc'];

export function isMac(platform = typeof navigator === 'undefined' ? '' : navigator.platform || navigator.userAgent): boolean {
	return /Mac|iPhone|iPad/.test(platform);
}

const MAC: Record<KeyName, string[]> = { new: ['⇧', '⌘', 'O'], search: ['⌘', 'K'], side: ['⇧', '⌘', 'S'], next: ['⌥', '↓'], prev: ['⌥', '↑'], write: ['/'], keys: ['⌘', '/'], esc: ['esc'] };
const PC: Record<KeyName, string[]> = { new: ['Ctrl', '⇧', 'O'], search: ['Ctrl', 'K'], side: ['Ctrl', '⇧', 'S'], next: ['Alt', '↓'], prev: ['Alt', '↑'], write: ['/'], keys: ['Ctrl', '/'], esc: ['Échap'] };

export function keyParts(name: KeyName, mac = isMac()): string[] {
	return (mac ? MAC : PC)[name];
}

export function keyLabel(name: KeyName, mac = isMac()): string {
	return keyParts(name, mac).join(mac ? '' : '+');
}

type Press = Pick<KeyboardEvent, 'key' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'> & { isComposing?: boolean };

/** Which shortcut a key press is, or null. `/` alone and the arrows are for the caller to accept or not
 * (they are ordinary keys while typing). */
export function shortcut(e: Press, mac = isMac()): KeyName | null {
	if (e.isComposing) return null;
	const mod = mac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
	const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
	if (mod && !e.altKey) {
		if (e.shiftKey && key === 'o') return 'new';
		if (e.shiftKey && key === 's') return 'side';
		if (!e.shiftKey && key === 'k') return 'search';
		if (key === '/') return 'keys';
		return null;
	}
	if (e.metaKey || e.ctrlKey) return null;
	if (e.altKey && !e.shiftKey && key === 'ArrowDown') return 'next';
	if (e.altKey && !e.shiftKey && key === 'ArrowUp') return 'prev';
	if (!e.altKey && key === '/') return 'write';
	if (key === 'Escape') return 'esc';
	return null;
}
