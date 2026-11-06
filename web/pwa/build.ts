import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

const publicDir = fileURLToPath(new URL('../public/', import.meta.url));
// Public, application-owned resources only. Never discover files from a data directory.
export function pwa(): Plugin {
	return {
		name: 'mia-public-shell',
		apply: 'build',
		generateBundle(_options, bundle) {
			const template = readFileSync(new URL('./sw.js', import.meta.url), 'utf8');
			const publicPaths = ['logo.svg', 'manifest.webmanifest', 'offline.html', 'offline.css', 'sw-policy.js',
				...readdirSync(`${publicDir}/icons`).map((name) => `icons/${name}`)];
			const built = Object.values(bundle).filter((entry) => entry.fileName.startsWith('assets/'));
			const shell = [...publicPaths, ...built.map((entry) => entry.fileName)].sort();
			const hash = createHash('sha256').update(template)
				.update(readFileSync(new URL('../index.html', import.meta.url)));
			for (const path of [...publicPaths].sort()) hash.update(path).update(readFileSync(`${publicDir}/${path}`));
			for (const entry of built.sort((a, b) => a.fileName.localeCompare(b.fileName))) {
				hash.update(entry.fileName).update(entry.type === 'chunk' ? entry.code : entry.source);
			}
			this.emitFile({ type: 'asset', fileName: 'sw.js', source: template
				.replace('__VERSION__', hash.digest('hex').slice(0, 20))
				.replace('__SHELL_PATHS__', JSON.stringify(shell.map((path) => `/${path}`))) });
		},
	};
}
