import { svelte } from '@sveltejs/vite-plugin-svelte';
import { defineConfig } from 'vite';
import { pwa } from './pwa/build.ts';

// `npm run dev`: interface on :5173, API forwarded to the Python server on :8765.
export default defineConfig({
	plugins: [svelte(), pwa()],
	server: { proxy: { '/api': 'http://127.0.0.1:8765' } },
	build: { target: 'es2022' },
});
