import type { TextSize } from './api';

export function applyTextSize(size: TextSize = 'normal') {
	const pixels = { normal: 17, grand: 20, 'tres-grand': 23 };
	document.documentElement.style.setProperty('--text-size', `${pixels[size] ?? 17}px`);
}
