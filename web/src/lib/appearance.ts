import type { Personalization } from './api';

export function themeColour(theme: Personalization['theme'], systemDark: boolean): string {
	return theme === 'dark' || (theme === 'auto' && systemDark) ? '#15120e' : '#f3eee4';
}

// Called before mounting the signed-in interface, then whenever saved settings change.
export function applyAppearance(value?: Pick<Personalization, 'theme' | 'reduced_motion'>) {
	const theme = value?.theme ?? 'auto';
	document.documentElement.dataset.theme = theme;
	document.documentElement.dataset.reducedMotion = String(value?.reduced_motion ?? false);
	updateThemeMeta(theme);
}

export function updateThemeMeta(theme = document.documentElement.dataset.theme as Personalization['theme'] ?? 'auto') {
	const dark = matchMedia('(prefers-color-scheme: dark)').matches;
	for (const meta of document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')) {
		meta.content = themeColour(theme, dark);
		meta.removeAttribute('media');
	}
}
