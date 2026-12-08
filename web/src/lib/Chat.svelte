<script lang="ts">
	// The conversation (lot 8, design): a frosted top bar (menu · the model · new conversation), Mia's answers in
	// serif, the person's in their colour with their photos just above the bubble, and the input box: in the
	// middle of an empty conversation, gliding down at the first message (the same element: the keyboard stays).
	import { resizeComposer } from './composer';
	import { safeCards } from './cards';
	import { errorText, fileError, knownError, type ErrorCode } from './errors';
	import { tick, onDestroy } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { fade } from 'svelte/transition';
	import { cubicInOut } from 'svelte/easing';
	import { api, sendMessage, type ChatSummary, type Settings, type User } from './api';
	import * as conversation from './conversation';
	import { preloadIntent } from './preload';
	import { TOOL_NOTICES, type Notice, type ToolNotice } from './conversation';
	import { applyAppearance } from './appearance';
	import CopyButton from './CopyButton.svelte';
	import { applyTextSize } from './text-size';
	import { followThread } from './thread-scroll';
	import { render } from './markdown';
	import type { Texts } from './i18n';
	import Icon from './Icon.svelte';
	import ModelSheet from './ModelSheet.svelte';
	import PlusSheet from './PlusSheet.svelte';
	import Drawer from './Drawer.svelte';
	import SettingsPanel from './SettingsPanel.svelte';
	import Gallery from './Gallery.svelte';
	import ImagePreview from './ImagePreview.svelte';
	import PdfPreview from './PdfPreview.svelte';
	import type { PreviewPdf } from './image-preview';
	import { appleTouch, canNativeFileShare, origin, shareImage, type PreviewImage } from './image-preview';
	import Papers from './Papers.svelte';
	import MailCard from './MailCard.svelte';
	import AgentWorkspace from './AgentWorkspace.svelte';
	import BrowserPanel from './BrowserPanel.svelte';
	import Sheet from './Sheet.svelte';
	import BarName from './BarName.svelte';
	import MiaOrb from './MiaOrb.svelte';
	import LivePaper from './LivePaper.svelte';
	import KeyboardHelp from './KeyboardHelp.svelte';
	import { shortcut } from './keys';
	import { sourcePages, sourceSites } from './sources';
	import type { ProjectSummary } from './agent';

	let { user, t, onLogout, onUserChange }: { user: User; t: Texts; onLogout: () => void; onUserChange: (u: User) => void } = $props();

	const server: conversation.Server = { createChat: api.createChat, openChat: api.openChat, stopChat: api.stopChat, sendMessage };
	const s = $state(conversation.emptyState());
	let chats = $state<ChatSummary[]>([]);
	let drawer = $state(false);
	let plus = $state(false);
	let plusButton = $state<HTMLButtonElement>();
	const desktop = new MediaQuery('(min-width: 1000px)');
	const systemReduced = new MediaQuery('(prefers-reduced-motion: reduce)');
	let scroller = $state<HTMLElement>();
	let threadContent = $state<HTMLElement>();
	let threadScroll: ReturnType<typeof followThread> | undefined;
	$effect(() => {
		if (!scroller || !threadContent) return;
		const scroll = followThread(scroller, threadContent);
		threadScroll = scroll;
		return () => { scroll.destroy(); threadScroll = undefined; };
	});
	let input = $state<HTMLTextAreaElement>();
	let settings = $state<Settings | null>(null);
	const agentMode = $derived(!!settings?.agent_enabled && settings?.workspace_mode === 'agent');
	let agentWorkspace = $state<{whenReady: () => Promise<void>; openPicker: () => void; newProject: () => void; openProject: (id: string) => Promise<void>; deleteProject: (id: string) => Promise<void>}>();
	let agentProjects = $state<ProjectSummary[]>([]);
	let agentCurrent = $state('');
	let agentName = $state('');
	let switchingWorkspace = $state(false);
	let savingWorkspace = false;
	let workspaceTimer: ReturnType<typeof setTimeout> | undefined;
	onDestroy(() => clearTimeout(workspaceTimer));
	const reduced = $derived(!!settings?.reduced_motion || systemReduced.current);
	let settingsOpen = $state(false);
	let galleryOpen = $state(false);
	let preview = $state<PreviewImage | null>(null);
	let pdfPreview = $state<PreviewPdf | null>(null);
	// A tap on the input box while it is closed: focus it ourselves, without letting iOS scroll the whole app up to
	// show it (Tao, 15/11: « toute l'app bascule » when the keyboard opens). The box then rides up on the keyboard.
	function focusInPlace(event: TouchEvent) {
		const field = event.currentTarget as HTMLTextAreaElement;
		if (document.activeElement === field || event.touches.length) return;
		event.preventDefault();
		field.focus({ preventScroll: true });
	}
	const isPdf = (f: { name: string; mime?: string }) => f.mime === 'application/pdf' || /\.pdf$/i.test(f.name);
	// Other files (a spreadsheet…) on an iPhone: the share sheet (« Ouvrir dans Numbers », « Enregistrer dans
	// Fichiers ») instead of a bare full-screen page. The file is fetched at the touch, shared at the tap.
	const apple = appleTouch();
	const nativeShare = canNativeFileShare();
	const fetched = new Map<string, Promise<File>>();
	function prefetch(f: { id: string; name: string; mime?: string }) {
		if (!fetched.has(f.id)) fetched.set(f.id, fetch(`/api/files/${f.id}`).then((r) => r.ok ? r.blob() : Promise.reject(new Error('file')))
			.then((blob) => new File([blob], f.name, { type: f.mime || blob.type })));
		return fetched.get(f.id)!;
	}
	async function shareFile(f: { id: string; name: string; mime?: string }) {
		try {
			const file = await prefetch(f);
			if (await shareImage(file) === 'unavailable') window.open(`/api/files/${f.id}`, '_blank', 'noopener');
		} catch {
			fetched.delete(f.id);
			window.open(`/api/files/${f.id}`, '_blank', 'noopener');
		}
	}
	let papersOpen = $state(false);
	let answers = $state(0);
	// The switches of the « + » sheet (modes « avec un bouton »): on for this page until switched off.
	let reflexion = $state(false);
	let internet = $state(false);
	let draw = $state(false);
	let deep = $state(false); // recherche approfondie, for one message
	let permSheetOpen = $state(false);
	const permLevels = ['read_only', 'ask', 'full_auto'] as const;
	const curPerm = $derived((settings?.permission_level ?? 'ask') as 'read_only' | 'ask' | 'full_auto');
	const permLabel = (v: 'read_only' | 'ask' | 'full_auto') => ({
		read_only: ja ? '読み取り専用' : 'Lecture seule',
		ask: ja ? '承認制' : 'Approbation',
		full_auto: ja ? '完全自律' : 'Autonomie',
	})[v];
	const permDetail = (v: 'read_only' | 'ask' | 'full_auto') => ({
		read_only: ja ? '閲覧のみ。編集や送信は行いません。' : 'Consultation uniquement, aucune modification ni soumission.',
		ask: ja ? '重要な操作の前に確認を求めます（既定）。' : 'Confirmation demandée avant les actions sensibles (défaut).',
		full_auto: ja ? '許可範囲内で自律実行（決済・セキュリティ・不可逆操作は常に確認）。' : 'Exécution autonome dans le périmètre autorisé (paiements, sécurité et actions irréversibles toujours confirmés).',
	})[v];
	async function choosePerm(lvl: 'read_only' | 'ask' | 'full_auto') {
		permSheetOpen = false;
		try {
			settings = await api.saveSettings({ permission_level: lvl });
		} catch { /* ignore transient error */ }
	}
	const ja = $derived(user.locale.toLowerCase().startsWith('ja'));
	const hour = new Date().getHours();
	const who = $derived(user.display_name || user.name);
	// The person's own welcome (famille.toml) or the default one; three lines = morning, afternoon, evening.
	const slot = hour >= 5 && hour < 12 ? 0 : hour >= 12 && hour < 18 ? 1 : 2;
	const pickLine = (lines: string[] | undefined) => (lines?.length ? lines[lines.length === 3 ? slot : 0] : '');
	// Réglages « message d'accueil » (05/12): the settings know the person's own lines as soon as they are saved.
	const helloLines = $derived(settings?.hello ?? user.hello);
	const welcome = $derived(pickLine(helloLines) || t.greeting(who, hour));
	const welcomeSub = $derived(helloLines?.length ? pickLine(settings?.hello_sub ?? user.hello_sub) : t.heroSub(hour));
	const model = $derived(settings?.menu.find((m) => m.id === settings!.model));
	const painter = $derived(settings?.menu.find((m) => m.kind === 'image'));
	const drawing = $derived(model?.kind === 'image' || (draw && !!painter));
	const showReflexion = $derived(!!settings?.features.reflexion && settings?.reflexion_mode === 'button' && !drawing);
	const showInternet = $derived(!!settings?.features.web && settings?.web_mode === 'button' && !drawing);
	const showDraw = $derived(!!painter && settings?.image_mode === 'button' && model?.kind === 'text');
	const showDeep = $derived(!!settings?.features.web && !drawing);
	const empty = $derived(s.shown.length === 0);
	const waiting = $derived(s.shown.some((m) => conversation.showsDots(s, m)));
	const continuing = $derived(s.shown.some((m) => m.generating));
	const preloads = preloadIntent(api.loadModel);
	$effect(() => () => preloads.dispose());
	$effect(() => { if (drawing) preloads.reset(); });

	api.settings().then((v) => (settings = v)).catch(() => {});

	$effect(() => {
		if (!settings) return;
		applyTextSize(settings.text_size);
		applyAppearance(settings);
		for (const [key, value] of [['--accent', settings.color], ['--fill', settings.fill], ['--on-fill', settings.on_color]]) document.documentElement.style.setProperty(key, value);
	});

	// Files and photos for the next message: sent to the server as soon as they are chosen.
	let photoInput = $state<HTMLInputElement>();
	let galleryInput = $state<HTMLInputElement>();
	let fileInput = $state<HTMLInputElement>();
	let nextKey = 0;
	const canPhotos = $derived(!!settings?.features.photos);
	const canFiles = $derived(!!settings?.features.files && !drawing);
	const photoBlocked = $derived(s.attachments.some((a) => a.kind === 'photo') && !drawing && !!model && !model.vision);
	const DOCUMENTS = '.pdf,.txt,.md,.csv,application/pdf,text/plain,text/markdown,text/csv';

	let dragging = $state(false);
	let dragDepth = 0;
	let clipHint = $state('');

	function normalizeFile(file: File): File {
		if (file.name && file.name.trim()) return file;
		const ext = file.type === 'application/pdf' ? 'pdf' : file.type.split('/')[1]?.replace('jpeg', 'jpg') || 'bin';
		const stamp = new Date().toTimeString().slice(0, 8).replace(/:/g, '');
		return new File([file], `${file.type.startsWith('image/') ? 'capture' : 'fichier'}-${stamp}.${ext}`, { type: file.type });
	}

	async function addFiles(list: FileList | File[] | null) {
		clipHint = '';
		for (const raw of Array.from(list ?? [])) {
			const file = normalizeFile(raw);
			const kind = file.type.startsWith('image/') ? 'photo' : 'document';
			if (kind === 'photo' && !canPhotos) continue;
			if (kind === 'document' && !canFiles) continue;
			const preview = kind === 'photo' ? URL.createObjectURL(file) : undefined;
			s.attachments.push({ key: String(++nextKey), name: file.name, kind, preview, state: 'uploading' });
			const item = s.attachments[s.attachments.length - 1];
			try {
				item.ref = await api.uploadFile(file);
				item.state = 'ready';
			} catch (error) {
				item.error = fileError(error);
				item.state = 'error';
			}
		}
	}

	function extractClipboardFiles(dt: DataTransfer | null): File[] {
		if (!dt) return [];
		const out: File[] = [];
		if (dt.items) {
			for (const item of Array.from(dt.items)) {
				if (item.kind === 'file') {
					const f = item.getAsFile();
					if (f) out.push(f);
				}
			}
		}
		if (!out.length && dt.files?.length) {
			out.push(...Array.from(dt.files));
		}
		return out;
	}

	function handlePaste(e: ClipboardEvent) {
		if (agentMode || s.busy || (!canPhotos && !canFiles)) return;
		const modalOpen = settingsOpen || galleryOpen || papersOpen || !!preview || !!pdfPreview;
		if (modalOpen) return;
		const files = extractClipboardFiles(e.clipboardData);
		if (!files.length) return;
		e.preventDefault();
		addFiles(files);
	}

	async function pasteFromClipboard() {
		plus = false;
		clipHint = '';
		if (navigator.clipboard && 'read' in navigator.clipboard) {
			try {
				const items = await navigator.clipboard.read();
				const found: File[] = [];
				for (const item of items) {
					const mime = item.types.find((mt) => mt.startsWith('image/') || mt === 'application/pdf');
					if (mime) {
						const blob = await item.getType(mime);
						found.push(normalizeFile(new File([blob], '', { type: mime })));
					}
				}
				if (found.length) {
					await addFiles(found);
					return;
				}
				clipHint = ja ? 'クリップボードに画像やPDFがありません。ファイルを選んでください。'
					: 'Aucune image ou PDF dans le presse-papiers. Utilise Photos ou Fichier ci-dessous.';
				return;
			} catch {
				// Browser restricted clipboard.read() (e.g. HTTP iOS web app): fall back gracefully
			}
		}
		clipHint = ja ? 'このブラウザでは自動貼り付けが制限されています。入力欄で長押し→ペーストするか、ファイルを選んでください。'
			: 'Accès direct au presse-papiers limité par le navigateur : colle directement dans le champ (⌘V / Ctrl+V ou appui long) ou choisis un fichier.';
		input?.focus();
	}

	function hasFiles(e: DragEvent): boolean {
		return !!e.dataTransfer?.types && Array.from(e.dataTransfer.types).includes('Files');
	}
	function onDragEnter(e: DragEvent) {
		if (agentMode || s.busy || (!canPhotos && !canFiles) || !hasFiles(e)) return;
		e.preventDefault();
		dragDepth += 1;
		dragging = true;
	}
	function onDragOver(e: DragEvent) {
		if (!dragging && (!hasFiles(e) || agentMode || s.busy || (!canPhotos && !canFiles))) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
	}
	function onDragLeave(e: DragEvent) {
		if (!dragging) return;
		e.preventDefault();
		dragDepth = Math.max(0, dragDepth - 1);
		if (dragDepth === 0) dragging = false;
	}
	function onDrop(e: DragEvent) {
		if (!dragging) return;
		e.preventDefault();
		dragDepth = 0;
		dragging = false;
		const files = extractClipboardFiles(e.dataTransfer);
		if (files.length) addFiles(files);
	}

	function removeAttachment(key: string) {
		const gone = s.attachments.find((a) => a.key === key);
		if (gone?.preview) URL.revokeObjectURL(gone.preview);
		s.attachments = s.attachments.filter((a) => a.key !== key);
	}

	function pickFrom(el: HTMLInputElement | undefined) {
		el?.click(); // within the tap: iOS opens its picker
		plus = false;
	}

	async function refreshList() {
		chats = await api.chats().catch(() => chats);
		const current = s.chat && chats.find((c) => c.id === s.chat!.id);
		if (current) s.chat!.title = current.title;
	}
	refreshList();

	// Conversation éphémère (05/12): leaving it (another chat, a new one, mia.gent, signing out, closing the page)
	// deletes it on the server with its files; one left behind is cleaned there after a few hours.
	function leaveEphemeral(closing = false) {
		const id = s.chat?.ephemeral ? s.chat.id : null;
		if (!id) return;
		if (closing) api.forgetOnLeave(id);
		else api.deleteChat(id).catch(() => api.forgetOnLeave(id));
	}
	$effect(() => {
		const closing = () => leaveEphemeral(true);
		addEventListener('pagehide', closing);
		return () => removeEventListener('pagehide', closing);
	});

	async function open(id: string) {
		if (s.busy) return;
		if (s.chat?.id !== id) leaveEphemeral();
		if (agentMode) await changeWorkspace('chat');
		conversation.show(s, await api.openChat(id));
		preloads.reset();
		preloads.choose(!drawing ? settings?.model ?? undefined : undefined);
		s.notice = '';
		drawer = false;
		await scrollDown();
	}

	$effect(() => {
		const id = s.chat?.id;
		if (!id || s.busy || !s.shown.some((m) => m.generating)) return;
		let active = true;
		let timer: ReturnType<typeof setTimeout>;
		async function refreshAnswer() {
			try {
				const chat = await api.openChat(id!);
				if (active && !s.busy && s.chat?.id === id) {
					conversation.show(s, chat);
					const gen = s.shown.find((m) => m.generating);
					if (gen?.live_notice) {
						s.notice = gen.live_notice as Notice;
						s.query = gen.live_query ?? '';
					} else if (!gen) {
						const last = s.shown.at(-1);
						if (last?.role === 'assistant' && last.status === 'done') s.notice = '';
						else if (last?.role === 'assistant' && last.status === 'error') s.notice = 'failed';
					}
					threadScroll?.changed();
				}
			} catch { /* Keep the saved view and retry after a transient network failure. */ }
			if (active) timer = setTimeout(refreshAnswer, 2000);
		}
		timer = setTimeout(refreshAnswer, 2000);
		return () => { active = false; clearTimeout(timer); };
	});

	function startNew() {
		if (agentMode) { drawer = false; agentWorkspace?.newProject(); return; }
		if (s.busy) return;
		leaveEphemeral();
		conversation.show(s, null);
		s.ephemeral = false;
		preloads.reset();
		s.notice = '';
		drawer = false;
		input?.focus();
	}

	async function remove(id: string) {
		if (s.busy || !confirm(t.confirmDelete)) return;
		await api.deleteChat(id);
		if (s.chat?.id === id) startNew();
		await refreshList();
	}

	async function scrollDown() {
		await tick();
		threadScroll?.resume();
	}

	function sendOptions() {
		return {
			model: drawing && painter ? painter.id : (settings?.model ?? undefined),
			options: { internet: internet && showInternet, reflexion: reflexion && showReflexion, profonde: deep && showDeep },
		};
	}

	async function send() {
		// a précision typed while Mia answers: the answer stops where it is and goes on with it (05/12)
		if (writing && s.draft.trim()) {
			threadScroll?.resume();
			const extra = sendOptions();
			const pending = conversation.interrupt(s, server, extra, () => threadScroll?.changed());
			await tick();
			resize();
			await pending;
			answers++;
			await refreshList();
			return;
		}
		if (photoBlocked || !conversation.canSend(s)) return;
		preloads.reset();
		const extra = sendOptions();
		threadScroll?.resume();
		const pending = conversation.send(s, server, extra, () => threadScroll?.changed());
		await tick();
		resize();
		await pending;
		draw = false; // a drawing asked from the « + » sheet is for one message
		deep = false; // so is a deep search
		answers++;
		await refreshList();
	}

	// Back on the page (a phone put the app aside, the network came back): a stream that went silent is let go,
	// or a completed/generating server answer is reconciled without showing a false connection error.
	$effect(() => {
		const back = () => {
			if (document.visibilityState === 'visible') {
				conversation.reconcile(s, server).then((synced) => { if (synced) threadScroll?.changed(); });
			}
		};
		const watchdog = setInterval(() => conversation.detach(s, 60000), 15000);
		document.addEventListener('visibilitychange', back);
		addEventListener('online', back);
		addEventListener('pageshow', back);
		return () => {
			clearInterval(watchdog);
			document.removeEventListener('visibilitychange', back);
			removeEventListener('online', back);
			removeEventListener('pageshow', back);
		};
	});
	// the reasoning box follows its last line while it grows
	function tail(node: HTMLElement, _text?: string) {
		node.scrollTop = node.scrollHeight;
		return { update() { node.scrollTop = node.scrollHeight; } };
	}

	function onKey(e: KeyboardEvent) {
		// Enter sends on a computer; never while a Japanese (IME) word is being composed; phones keep Enter for new lines.
		const phone = matchMedia('(pointer: coarse)').matches;
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229 && !phone) {
			e.preventDefault();
			send();
		}
	}

	function resize() { resizeComposer(input); }
	function noticeText(): string {
		if (!s.notice) return '';
		if (knownError(s.notice)) return errorText(s.notice, ja);
		return (TOOL_NOTICES as readonly string[]).includes(s.notice) ? t[s.notice as ToolNotice](s.query) : t[s.notice as Exclude<Notice, ToolNotice | '' | ErrorCode>];
	}

	// Sources: real pages only, grouped by site; the list opens under the capsule (one answer at a time).
	let sourcesOpen = $state<string | null>(null);
	const siteHue = (site: string) => [...site].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

	// PC (05/12): the sidebar can be hidden (remembered on this computer), and the keyboard shortcuts.
	let sideHidden = $state(false);
	try { sideHidden = localStorage.getItem('mia-sidebar') === 'hidden'; } catch { /* private window */ }
	function toggleSide(hidden = !sideHidden) {
		sideHidden = hidden;
		try { localStorage.setItem('mia-sidebar', hidden ? 'hidden' : 'shown'); } catch { /* private window */ }
	}
	$effect(() => {
		const root = document.documentElement;
		if (sideHidden && desktop.current) root.dataset.sidebar = 'hidden';
		else delete root.dataset.sidebar;
		return () => { delete root.dataset.sidebar; };
	});
	let keysOpen = $state(false);
	const writing = $derived(s.busy || continuing);
	const typing = (el: Element | null) => !!el && (el.matches('input, textarea, select') || (el as HTMLElement).isContentEditable);
	function onShortcut(e: KeyboardEvent) {
		if (!desktop.current || e.defaultPrevented) return;
		const key = shortcut(e);
		if (!key) return;
		const sheet = settingsOpen || galleryOpen || papersOpen || plus || drawer || !!preview || !!pdfPreview;
		if (key === 'keys') { e.preventDefault(); if (!sheet) keysOpen = !keysOpen; return; }
		if (keysOpen) { if (key === 'esc') { e.preventDefault(); keysOpen = false; } return; }
		if (sheet) return; // the open window keeps its own keys (Escape closes it)
		const focus = document.activeElement;
		if (key === 'new') { e.preventDefault(); startNew(); }
		else if (key === 'search') {
			e.preventDefault();
			toggleSide(false);
			const field = document.getElementById('mia-search') as HTMLInputElement | null;
			field?.focus();
			field?.select();
		}
		else if (key === 'side') { e.preventDefault(); toggleSide(); }
		else if (key === 'write') { if (!typing(focus)) { e.preventDefault(); input?.focus(); } }
		else if (key === 'next' || key === 'prev') {
			// arrows keep their meaning in a field with text (the caret moves)
			if (agentMode || s.busy || (typing(focus) && (focus as HTMLInputElement).value)) return;
			e.preventDefault();
			const list = chats;
			const at = list.findIndex((c) => c.id === s.chat?.id);
			const next = key === 'next' ? (at < 0 ? 0 : at + 1) : at - 1;
			if (next >= 0 && next < list.length) open(list[next].id);
		}
		else if (key === 'esc') {
			if (writing && !typing(focus)) { e.preventDefault(); conversation.stop(s, server); }
			else if (focus instanceof HTMLElement && focus.id === 'mia-search') focus.blur();
		}
	}

	async function logout() {
		leaveEphemeral();
		await api.logout().catch(() => {});
		onLogout();
	}

	// mia ↔ mia.gent: the page dissolves into the paper and comes back as the other workspace (a paper veil that
	// only fades: nothing frosted is faded, Safari-safe), instead of everything snapping at once (Tao, 11/11).
	let veil = $state(false);
	const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));
	async function changeWorkspace(mode: 'chat' | 'agent') {
		if (savingWorkspace || (agentMode ? 'agent' : 'chat') === mode) return;
		savingWorkspace = true;
		preloads.reset();
		clearTimeout(workspaceTimer);
		settingsOpen = false; plus = false;
		veil = true;
		try {
			// the switch's pill slides, then the menu leaves while the paper covers the page
			const saving = api.saveSettings({workspace_mode: mode});
			await pause(reduced ? 0 : 240);
			drawer = false;
			const [next] = await Promise.all([saving, pause(reduced ? 0 : 180)]);
			switchingWorkspace = true;
			settings = next;
			await tick();
			if (mode === 'agent') await agentWorkspace?.whenReady();
			await tick();
			if (mode === 'chat') await scrollDown();
		} catch { s.notice = 'failed'; }
		finally {
			veil = false;
			savingWorkspace = false;
			workspaceTimer = setTimeout(() => { switchingWorkspace = false; }, reduced ? 0 : 450);
		}
	}

</script>

<svelte:window onkeydown={onShortcut} onpaste={handlePaste} />
<LivePaper still={reduced} />
<div
	class="app"
	class:switching={switchingWorkspace}
	class:empty={empty && !agentMode}
	class:agent={agentMode}
	class:writing
	class:side-hidden={sideHidden}
	class:dragging
	ondragenter={onDragEnter}
	ondragover={onDragOver}
	ondragleave={onDragLeave}
	ondrop={onDrop}
	role="presentation"
>
	{#if dragging}
		<div class="drop-veil" aria-live="polite">
			<div class="drop-card glass">
				<Icon name="file" size={2} />
				<p>{ja ? 'ここにファイルや画像をドロップ' : 'Dépose tes fichiers ou images ici'}</p>
			</div>
		</div>
	{/if}
	<div class="workspace-veil" class:on={veil} aria-hidden="true"></div>
	<header class="topbar glass">
		<button class="round menu" class:liquid={desktop.current} onclick={() => (desktop.current ? toggleSide(false) : (drawer = true))} aria-label={desktop.current ? t.look.showSidebar : t.menu} title={desktop.current ? t.look.showSidebar : undefined}><Icon name={desktop.current ? 'sidebar' : 'menu'} /></button>
		{#key agentMode}
		<div class="model-choice" class:liquid={desktop.current}>
			{#if agentMode}<button class="agent-title bar-button" onclick={() => agentWorkspace?.openPicker()} aria-label={ja ? 'プロジェクト' : 'mes projets'}><span class="agent-mark"><Icon name="tools" size={.9} /></span><BarName name={agentName || 'mia.gent'} /><Icon name="chevron" size={1} /></button>
			{:else if settings}<ModelSheet {settings} {t} {ja} {answers} thinking={writing} disabled={s.busy} onChange={(v) => (settings = v)} onIntent={(id) => preloads.choose(id)} />{/if}
		</div>
		{/key}
		{#if empty && !agentMode && !s.busy}
			<button class="round ephemeral-toggle" class:liquid={desktop.current} class:on={s.ephemeral} aria-pressed={!!s.ephemeral}
				onclick={() => (s.ephemeral = !s.ephemeral)} aria-label={s.ephemeral ? t.look.ephemeralOff : t.look.ephemeral} title={s.ephemeral ? t.look.ephemeralOff : t.look.ephemeral}><Icon name="ephemeral" /></button>
		{/if}
		<button class="round new-chat" class:liquid={desktop.current} class:hidden-empty={empty && !agentMode && !s.busy} onclick={startNew} disabled={!agentMode && (s.busy || empty)} aria-label={agentMode ? (ja ? '新しいプロジェクト' : 'nouveau projet') : t.newChat}><Icon name="new" /></button>
	</header>

	{#if s.ephemeral && !agentMode}
		<p class="ephemeral-badge" role="status" transition:fade={{ duration: reduced ? 0 : 220 }}><Icon name="ephemeral" size={0.95} />{t.look.ephemeralOn}</p>
	{/if}
	{#if agentMode}
		<AgentWorkspace {ja} {reduced} bind:this={agentWorkspace} onProjects={p => agentProjects = p} onSelected={id => agentCurrent = id} onName={n => agentName = n} />
	{:else}
	<div class="thread" bind:this={scroller}>
		<div class="column" bind:this={threadContent}>
			{#each s.shown as m (m.id)}
				<article class={m.role} class:error={m.status === 'error'}>
					{#if m.role === 'user'}
						{#if m.files?.length}
							<div class="sent-files">
								{#each m.files as f (f.id)}
									{#if f.kind === 'photo'}
										<button class="photo-preview" onclick={(e) => (preview = { src: `/api/files/${f.id}`, name: f.name, from: origin(e) })} aria-label={`${t.openImage} : ${f.name}`}><img src="/api/files/{f.id}" alt={f.name} loading="lazy" /></button>
									{:else if isPdf(f)}
										<button class="doc" onclick={() => (pdfPreview = { id: f.id, name: f.name })} aria-label={`${t.openPdf} : ${f.name}`}><Icon name="file" size={1.1} /><span>{f.name}</span></button>
									{:else}
										<a class="doc" href="/api/files/{f.id}" download={f.name} target={apple ? '_blank' : undefined} rel={apple ? 'noopener' : undefined}><Icon name="file" size={1.1} /><span>{f.name}</span></a>
									{/if}
								{/each}
							</div>
						{/if}
						{#if m.content}<div class="bubble">{m.content}</div>{/if}
					{:else}
						{#if m.thinking}
							{@const live = !m.content && ((s.busy && m === s.shown[s.shown.length - 1]) || !!m.generating)}
							<details class="thought">
								<summary>{#if desktop.current && live}<MiaOrb {model} size="1.2rem" thinking />{/if}<span class:live>{live ? t.look.thinkingLive : t.look.thought}</span></summary>
								<p use:tail={m.thinking}>{m.thinking}</p>
							</details>
						{/if}
						<div class="answer-body">
							{#if conversation.showsDots(s, m) && !m.thinking}
								<div class="waiting" transition:fade={{ duration: reduced ? 0 : 240, easing: cubicInOut }}>
									<span class="waiting-dots" class:reduced aria-hidden="true"><i></i><i></i><i></i></span>
									{#if desktop.current}<MiaOrb {model} size="1.5rem" thinking />{/if}
									{#if m.generating}<span class="step" role="status">{m.generation_kind === 'image' ? t.drawing : t.responding}</span>{:else if s.notice}<span class="step" role="status">{noticeText()}</span>{/if}
								</div>
							{:else}
								<div class="answer-content" in:fade={{ duration: reduced ? 0 : 240, easing: cubicInOut }}>
									{#each m.files?.filter((f) => f.kind === 'photo') ?? [] as f (f.id)}
										<figure class="drawn">
											<button class="photo-preview" onclick={(e) => (preview = { src: `/api/files/${f.id}`, name: f.name, from: origin(e) })} aria-label={`${t.openImage} : ${f.name}`}><img src="/api/files/{f.id}" alt="" /></button>
											<a class="save glass" href="/api/files/{f.id}" download={f.name} aria-label={t.download} title={t.download}><Icon name="download" size={1.1} /></a>
										</figure>
									{/each}
									{#if m.content}<div class="markdown serif" class:streaming={(s.busy && m === s.shown[s.shown.length - 1]) || !!m.generating}>{@html render(m.content)}</div>{/if}
									{#if s.busy && m === s.shown[s.shown.length - 1] && s.notice && !conversation.showsDots(s, m)}
										<div class="tool-step" role="status" transition:fade={{ duration: reduced ? 0 : 180, easing: cubicInOut }}>
											<span class="waiting-dots" class:reduced aria-hidden="true"><i></i><i></i><i></i></span>
											<span class="step">{noticeText()}</span>
										</div>
									{:else if m.generating}
										<span class="step" role="status">{m.generation_kind === 'image' ? t.drawing : t.responding}</span>
									{/if}
									{#if m.files?.some((f) => f.kind === 'document')}
										<div class="doc-list">
											{#each m.files?.filter((f) => f.kind === 'document') ?? [] as f (f.id)}
												<div class="doc-row">
													{#if isPdf(f)}
														<button class="doc" onclick={() => (pdfPreview = { id: f.id, name: f.name })} aria-label={`${t.openPdf} : ${f.name}`}><Icon name="file" size={1.1} /><span>{f.name}</span></button>
													{:else if apple && nativeShare}
														<button class="doc" onpointerdown={() => prefetch(f)} onclick={() => shareFile(f)}><Icon name="file" size={1.1} /><span>{f.name}</span></button>
													{:else if apple}
														<a class="doc" href="/api/files/{f.id}" download={f.name} target="_blank" rel="noopener"><Icon name="file" size={1.1} /><span>{f.name}</span></a>
													{:else}
														<a class="doc" href="/api/files/{f.id}" download={f.name}><Icon name="file" size={1.1} /><span>{f.name}</span></a>
													{/if}
													{#if apple && nativeShare}
														<button class="doc-dl" onpointerdown={() => prefetch(f)} onclick={() => shareFile(f)} aria-label={`${t.saveOrSend} : ${f.name}`} title={t.saveOrSend}><Icon name="share" size={1.05} /></button>
													{:else if apple}
														<a class="doc-dl" href="/api/files/{f.id}" download={f.name} target="_blank" rel="noopener" aria-label={`${t.saveOrSend} : ${f.name}`} title={t.saveOrSend}><Icon name="download" size={1.05} /></a>
													{:else}
														<a class="doc-dl" href="/api/files/{f.id}" download={f.name} aria-label={`${t.download} : ${f.name}`} title={t.download}><Icon name="download" size={1.05} /></a>
													{/if}
												</div>
											{/each}
										</div>
									{/if}
									{#each m.mails ?? [] as draft (draft.id)}<MailCard {draft} {t} blocked={s.busy} />{/each}
									{#if safeCards(m.cards).length}
										<div class="cards" aria-label={t.cardsTitle}>
											{#each safeCards(m.cards) as card}
												<section class="listing">
													{#if card.image}<img src="/api/files/{encodeURIComponent(card.image)}" alt="" loading="lazy" />{/if}
													<div>
														<strong>{card.title}</strong>
														{#if card.facts}<p>{card.facts}</p>{/if}
														<a href={card.url} target="_blank" rel="noopener noreferrer">{t.viewListing}</a>
													</div>
												</section>
											{/each}
										</div>
									{/if}
									{#if sourcePages(m.sources).length}
										{@const pages = sourcePages(m.sources)}
										{@const groups = sourceSites(pages)}
										<div class="sources" class:open={sourcesOpen === m.id}>
											<button class="capsule" class:liquid={desktop.current} aria-expanded={sourcesOpen === m.id} onclick={() => (sourcesOpen = sourcesOpen === m.id ? null : m.id)}>
												<span class="favs">
													{#each groups.slice(0, 5) as g (g.site)}
														<span class="site"><span class="fav" style:--h={siteHue(g.site)}><span>{g.site[0]}</span><img src="/api/favicon/{g.site}" alt="" loading="lazy" onerror={(e) => e.currentTarget.remove()} /></span><span class="name">{g.site}</span></span>
													{/each}
												</span>
												<span class="count">{t.look.sources(pages.length)}</span>
											</button>
											<div class="pages" inert={sourcesOpen !== m.id}><div>
												<ol class:liquid={desktop.current} aria-label={t.sourcesTitle}>
													{#each pages as src, i (src.url)}
														<li style:--i={i}><a href={src.url} target="_blank" rel="noopener noreferrer"><span class="fav" style:--h={siteHue(src.site)}><span>{src.site[0]}</span><img src="/api/favicon/{src.site}" alt="" loading="lazy" onerror={(e) => e.currentTarget.remove()} /></span><span class="host">{src.site}</span><span class="title">{src.title}</span></a></li>
													{/each}
												</ol>
											</div></div>
										</div>
									{/if}
								</div>
							{/if}
						</div>
					{/if}
					{#if settings?.copy_buttons && m.content}<CopyButton text={m.content} {t} subtle={m.role === 'user'} />{/if}
				</article>
			{/each}
			{#if s.notice && !waiting}<p class="notice" role="status">{noticeText()}</p>{/if}
		</div>
	</div>

	<div class="dock">
		{#if empty}
			<div class="hero" out:fade={{ duration: reduced ? 0 : 260, easing: cubicInOut }}>
				{#if desktop.current}<span class="hero-orb"><MiaOrb {model} size="6.5rem" thinking={writing} /></span>{/if}
				<h1 class="serif" aria-label={welcome}>{#if desktop.current}{#each [...welcome] as letter, i}<span class="letter" style:--i={i} aria-hidden="true">{letter}</span>{/each}{:else}{welcome}{/if}</h1>
				{#if s.ephemeral}<p class="ephemeral-sub">{t.look.ephemeralHint}</p>{:else if welcomeSub}<p>{welcomeSub}</p>{/if}
			</div>
		{/if}
		<form
			class="composer glass"
			class:liquid={desktop.current}
			class:ephemeral={s.ephemeral && !agentMode}
			onsubmit={(e) => {
				e.preventDefault();
				send();
			}}
		>
			{#if s.attachments.length}
				<div class="attachments">
					{#each s.attachments as a (a.key)}
						<div class="att" class:error={a.state === 'error'} class:loading={a.state === 'uploading'} transition:fade={{ duration: reduced ? 0 : 220 }}>
							{#if a.preview}<button type="button" class="photo-preview" onclick={(e) => (preview = { src: a.preview!, name: a.name, from: origin(e) })} aria-label={`${t.openImage} : ${a.name}`}><img src={a.preview} alt="" /></button>{:else}<Icon name="file" />{/if}
							<span class="name">{a.name}</span>
							<button type="button" class="x" onclick={() => removeAttachment(a.key)} aria-label={t.removeFile}><Icon name="x" size={0.9} /></button>
						</div>
					{/each}
				</div>
				{#each s.attachments.filter((a) => a.state === 'error') as a (a.key)}<p class="att-note" role="alert">{a.name} : {errorText(a.error ?? 'file_invalid', ja)}</p>{/each}
				{#if photoBlocked}<p class="att-note">{t.noVision}</p>{/if}
			{/if}
			{#if clipHint}<p class="att-note" role="status">{clipHint}</p>{/if}
			<textarea class="composer-input"
				bind:this={input}
				bind:value={s.draft}
				oninput={(event) => { resize(); preloads.input(event.currentTarget.value, !drawing ? settings?.model ?? undefined : undefined); }}
				onkeydown={onKey}
				ontouchend={focusInPlace}
				placeholder={drawing ? t.drawPlaceholder : t.composerPlaceholder}
				rows="1"
			></textarea>
			<div class="tools">
				{#if canPhotos || canFiles || showInternet || showReflexion || showDraw}
					<button type="button" class="round plus" bind:this={plusButton} onclick={() => (plus = true)} disabled={s.busy} aria-label={t.attach}><Icon name="plus" /></button>
				{/if}
				{#if internet && showInternet}
					<button type="button" class="chip mobile-chip" onclick={() => (internet = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="web" size={1} />{t.internetChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if reflexion && showReflexion}
					<button type="button" class="chip mobile-chip" onclick={() => (reflexion = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="spark" size={1} />{t.reflexionChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if draw && painter && model?.kind === 'text'}
					<button type="button" class="chip mobile-chip" onclick={() => (draw = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="brush" size={1} />{t.drawChip}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if showInternet}<button type="button" class="chip desktop-chip" class:on={internet} aria-pressed={internet} disabled={s.busy} onclick={() => (internet = !internet)}><Icon name="web" size={1} />{t.internetChip}</button>{/if}
				{#if showReflexion}<button type="button" class="chip desktop-chip" class:on={reflexion} aria-pressed={reflexion} disabled={s.busy} onclick={() => (reflexion = !reflexion)}><Icon name="spark" size={1} />{t.reflexionChip}</button>{/if}
				{#if showDraw}<button type="button" class="chip desktop-chip" class:on={draw} aria-pressed={draw} disabled={s.busy} onclick={() => (draw = !draw)}><Icon name="brush" size={1} />{t.plusDraw}</button>{/if}
				{#if showDeep}<button type="button" class="chip desktop-chip" class:on={deep} aria-pressed={deep} disabled={s.busy} onclick={() => (deep = !deep)} title={t.look.deepLong}><Icon name="search" size={1} />{t.look.deep}</button>{/if}
				{#if deep && showDeep}
					<button type="button" class="chip mobile-chip" onclick={() => (deep = false)} transition:fade={{ duration: reduced ? 0 : 200 }}><Icon name="search" size={1} />{t.look.deep}<Icon name="x" size={0.8} /></button>
				{/if}
				{#if !drawing && settings}
					<button type="button" class="chip perm-chip" data-perm={curPerm} onclick={() => (permSheetOpen = true)} aria-label={ja ? '権限レベル' : 'Niveau de permissions'} title={permDetail(curPerm)}><Icon name="shield" size={0.95} />{permLabel(curPerm)}</button>
				{/if}
				<span class="spacer"></span>
				{#if writing && !s.draft.trim()}
					<button type="button" class="round go stop" onclick={() => conversation.stop(s, server)} aria-label={t.stop}><Icon name="stop" size={1.1} /></button>
				{:else if writing}
					<button class="round go precise" aria-label={t.look.addPrecision} title={t.look.addPrecision}><Icon name="up" size={1.2} /></button>
				{:else}
					<button class="round go" disabled={!conversation.canSend(s) || photoBlocked} aria-label={t.send}><Icon name="up" size={1.2} /></button>
				{/if}
			</div>
		</form>
		<input bind:this={photoInput} type="file" accept="image/*" capture="environment" hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<input bind:this={galleryInput} type="file" accept="image/*" multiple hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
		<input bind:this={fileInput} type="file" multiple accept={DOCUMENTS} hidden onchange={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
	</div>
	{/if}
</div>
<BrowserPanel {ja} activeHint={s.busy || agentMode} />
<Sheet open={permSheetOpen} centered label={ja ? '権限レベル' : 'Niveau de permissions'} onClose={() => (permSheetOpen = false)}>
	<h2 class="serif">{ja ? '権限レベル' : 'Permissions'}</h2>
	<p class="perm-intro">{ja ? 'Miaの自律レベルを選択します（アカウントごとに保存、会話中でも変更可能）。' : 'Choisis le niveau d’autonomie de Mia (mémorisé par compte, modifiable pendant la conversation).'}</p>
	<div class="perm-list">
		{#each permLevels as lvl (lvl)}
			<button type="button" class="perm-opt" class:on={curPerm === lvl} onclick={() => choosePerm(lvl)}>
				<span class="perm-opt-main">
					<strong>{permLabel(lvl)}</strong>
					<small>{permDetail(lvl)}</small>
				</span>
				{#if curPerm === lvl}<Icon name="check" size={0.9} />{/if}
			</button>
		{/each}
	</div>
	<p class="perm-guard">{ja ? 'フォルダ分離・SSRF保護・決済/セキュリティ確認は常に有効です。' : 'L’isolation des dossiers, les protections SSRF et les confirmations obligatoires (paiements, sécurité, actions irréversibles) restent toujours actives.'}</p>
</Sheet>

<PlusSheet
	open={plus}
	anchor={plusButton}
		{t}
		{canPhotos}
		{canFiles}
		showInternet={showInternet && !desktop.current}
		showReflexion={showReflexion && !desktop.current}
		showDraw={showDraw && !desktop.current}
		showDeep={showDeep && !desktop.current}
		bind:deep
		bind:internet
		bind:reflexion
		bind:draw
		onCamera={() => pickFrom(photoInput)}
		onPhotos={() => pickFrom(galleryInput)}
		onFile={() => pickFrom(fileInput)}
		onPaste={pasteFromClipboard}
		onClose={() => (plus = false)}
	/>
<Drawer
	open={drawer}
		{t}
		{user}
		chats={agentMode ? agentProjects.map(p => ({id:p.id,title:p.name,updated_at:p.updated})) : chats}
		{settings}
		current={agentMode ? agentCurrent : s.chat?.id ?? null}
		busy={!agentMode && s.busy}
		onOpen={agentMode ? id => { drawer = false; agentWorkspace?.openProject(id); } : open}
		onNew={startNew}
		onDelete={agentMode ? id => agentWorkspace?.deleteProject(id) : remove}
		onPapers={() => ((drawer = false), (papersOpen = true))}
		onAgent={() => changeWorkspace(agentMode ? 'chat' : 'agent')}
		onGallery={() => ((drawer = false), (galleryOpen = true))}
		onSettings={() => ((drawer = false), (settingsOpen = true))}
		onClose={() => (drawer = false)}
		onHide={() => toggleSide(true)}
		thinking={writing}
	/>
<KeyboardHelp open={keysOpen} {t} onClose={() => (keysOpen = false)} />
<Papers open={papersOpen} {t} {ja} onClose={() => (papersOpen = false)} />
<Gallery open={galleryOpen} {t} onClose={() => (galleryOpen = false)} onPreview={(image) => (preview = image)} />
<ImagePreview image={preview} {t} onClose={() => (preview = null)} />
<PdfPreview pdf={pdfPreview} {t} onClose={() => (pdfPreview = null)} />
{#if settings}
	<SettingsPanel {onUserChange} open={settingsOpen} {settings} {user} {t} onChange={(v) => (settings = v)} onClose={() => (settingsOpen = false)} onLogout={logout}
		onGallery={() => { settingsOpen = false; galleryOpen = true; }}
		onPapers={() => { settingsOpen = false; papersOpen = true; }}
		onAgent={() => changeWorkspace('agent')} />
{/if}

<style>
	/* main.ts maintains the full screen in home-screen mode, the visible window elsewhere. */
	.app {
		position: fixed;
		top: 0;
		left: 0;
		right: 0;
		height: var(--screen-h, 100dvh);
		padding: 0 env(safe-area-inset-right) 0 env(safe-area-inset-left);
		overflow: hidden;
	}
	.topbar {
		position: absolute;
		z-index: 5;
		top: var(--topbar-top);
		min-height: var(--topbar-height);
		left: 50%;
		transform: translateX(-50%);
		width: min(calc(100% - 2 * var(--side-gap)), 46rem);
		display: grid;
		/* Equal side tracks keep the whole model button centred, independently of the actions. */
		grid-template-columns: minmax(44px, 1fr) minmax(0, max-content) minmax(44px, 1fr);
		align-items: center;
		padding: 0.25rem;
		border-radius: 1.6rem;
		box-shadow: var(--bar-shadow);
	}
	.model-choice {
		display: flex;
		justify-content: center;
		min-width: 0;
	}
	/* Keep room for the model on narrow screens even with the largest text setting.
	   The actions retain a 44px touch target; their height still follows the setting. */
	.topbar .round { width: min(2.6rem, 44px); }
	.new-chat {
		justify-self: end;
	}
	/* what scrolls under the island fades into the paper instead of being cut */
	.app::before {
		content: '';
		position: fixed;
		z-index: 3;
		top: 0;
		left: 0;
		right: 0;
		height: calc(env(safe-area-inset-top) + 2.2rem);
		background: linear-gradient(var(--paper) 55%, transparent);
		pointer-events: none;
		opacity: 1; /* always: the status bar area (painted by iOS in theme-color) melts into the page, no hard band */
		transition: opacity 0.45s var(--ease);
	}
	.thread {
		height: calc(100% - var(--kb));
		transition: height var(--keyboard-time) var(--keyboard-curve);
		overflow-y: auto;
		overflow-x: hidden;
		overscroll-behavior: contain;
		scroll-padding-bottom: 9rem;
	}
	.column {
		width: 100%;
		max-width: 46rem;
		margin: 0 auto;
		padding: calc(env(safe-area-inset-top) + 5.35rem) 1.1rem calc(env(safe-area-inset-bottom) + 9rem);
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 1.4rem;
		box-sizing: border-box;
	}
	article {
		animation: rise 0.7s var(--ease-out) both;
		min-width: 0;
		/* long conversations: the browser skips laying out and painting what is far off screen */
		content-visibility: auto;
		contain-intrinsic-size: auto 12rem;
	}
	article.user {
		animation: pop 0.6s var(--spring) both;
		transform-origin: bottom right;
	}
	article.user {
		justify-self: end;
		max-width: 85%;
		display: grid;
		justify-items: end;
		gap: 0.4rem;
	}
	.bubble {
		background: var(--fill);
		color: var(--on-fill);
		padding: 0.7rem 1rem;
		border-radius: 1.4rem 1.4rem 0.45rem 1.4rem;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		word-break: break-word;
		max-width: 100%;
		line-height: 1.45;
		box-shadow: 0 10px 24px -16px color-mix(in oklab, var(--fill) 80%, black);
	}
	.sent-files {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 0.4rem;
		max-width: 100%;
		min-width: 0;
	}
	.sent-files img {
		display: block;
		max-width: min(16rem, 70vw);
		max-height: 20rem;
		border-radius: 1.2rem;
		object-fit: cover;
		box-shadow: 0 12px 30px -18px rgb(40 25 10 / 0.6);
	}
	.photo-preview { display: block; padding: 0; max-width: 100%; border-radius: 1.2rem; }
	.drawn .photo-preview { width: 100%; }
	@media (min-width: 1000px) {
		.drawn {
			width: fit-content;
			max-width: min(100%, 32rem);
			border-radius: 1.2rem;
			overflow: hidden;
		}
		.drawn .photo-preview { width: auto; border-radius: inherit; }
		.drawn img {
			width: auto;
			max-width: 100%;
			max-height: calc(var(--screen-h, 100%) * .7);
			border-radius: inherit;
		}
	}
	.doc {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		padding: 0.6rem 0.85rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		color: var(--ink);
		text-decoration: none;
		font-size: 0.9rem;
		min-width: 0;
		max-width: 100%;
		box-sizing: border-box;
	}
	button.doc { text-align: left; }
	.doc span {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	article.error .markdown {
		color: var(--danger);
	}
	.markdown {
		font-size: 1.12rem;
		line-height: 1.62;
		min-width: 0;
		max-width: 100%;
		overflow-wrap: anywhere;
		word-break: break-word;
	}
	.markdown :global(p) {
		margin: 0 0 0.75em;
	}
	.markdown :global(p:last-child) {
		margin-bottom: 0;
	}
	.markdown :global(h1),
	.markdown :global(h2),
	.markdown :global(h3) {
		font-weight: 500;
		line-height: 1.25;
		margin: 1.1em 0 0.4em;
	}
	.markdown :global(a) {
		color: var(--accent-ink);
		text-underline-offset: 3px;
	}
	.markdown :global(code) {
		font-family: ui-monospace, 'SF Mono', Menlo, monospace;
		font-size: 0.85em;
		background: var(--card);
		padding: 0.1em 0.35em;
		border-radius: 0.4em;
	}
	.markdown :global(pre) {
		background: var(--card);
		border: 0.5px solid var(--line);
		border-radius: 1rem;
		padding: 0.9rem 1rem;
		max-width: 100%;
		box-sizing: border-box;
		overflow-x: auto;
	}
	.markdown :global(pre code) {
		background: none;
		padding: 0;
	}
	.markdown :global(img) {
		max-width: 100%;
		height: auto;
	}
	.markdown :global(table) {
		border-collapse: collapse;
		font-family: var(--sans);
		font-size: 0.9rem;
		display: block;
		max-width: 100%;
		overflow-x: auto;
	}
	.markdown :global(th),
	.markdown :global(td) {
		border-bottom: 0.5px solid var(--line);
		padding: 0.4rem 0.6rem;
		text-align: left;
	}
	.drawn {
		position: relative;
		margin: 0;
	}
	.drawn img {
		display: block;
		width: 100%;
		max-height: 70vh;
		object-fit: contain;
		border-radius: 1.4rem;
		box-shadow: 0 20px 40px -26px rgb(40 25 10 / 0.7);
	}
	.save {
		position: absolute;
		right: 0.6rem;
		bottom: 0.6rem;
		display: grid;
		place-items: center;
		width: 2.5rem;
		height: 2.5rem;
		border-radius: 50%;
		color: var(--ink);
	}
	.cards {
		display: flex;
		gap: 0.7rem;
		overflow-x: auto;
		scroll-snap-type: x mandatory;
		margin: 0 -1.1rem;
		padding: 0.2rem 1.1rem 0.6rem;
	}
	.listing {
		flex: 0 0 min(16rem, 78vw);
		scroll-snap-align: start;
		border-radius: 1.3rem;
		overflow: hidden;
		background: var(--card);
		border: 0.5px solid var(--line);
		font-size: 0.9rem;
	}
	.listing img {
		width: 100%;
		height: 10rem;
		object-fit: cover;
		display: block;
	}
	.listing div {
		padding: 0.8rem 0.9rem 0.9rem;
	}
	.listing p {
		margin: 0.35rem 0;
		color: var(--ink-2);
	}
	.listing a {
		color: var(--accent-ink);
	}
	/* conversation éphémère (05/12): a dashed edge and a small badge, so it is never mistaken for a kept one */
	.ephemeral-toggle { justify-self: end; color: var(--ink-2); }
	.ephemeral-toggle.on { color: var(--accent-ink); background: var(--tint); }
	.new-chat.hidden-empty { display: none; }
	.ephemeral-badge {
		position: absolute;
		z-index: 4;
		left: 50%;
		top: calc(var(--topbar-top) + var(--topbar-height) + 0.45rem);
		transform: translateX(-50%);
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
		margin: 0;
		padding: 0.3rem 0.8rem;
		border-radius: 1rem;
		border: 1px dashed color-mix(in oklab, var(--accent) 55%, transparent);
		background: color-mix(in oklab, var(--paper) 80%, transparent);
		color: var(--accent-ink);
		font-size: 0.78rem;
		white-space: nowrap;
		pointer-events: none;
	}
	.ephemeral-sub { color: var(--accent-ink) !important; }
	.composer.ephemeral { outline: 1.5px dashed color-mix(in oklab, var(--accent) 55%, transparent); outline-offset: 3px; }
	.perm-chip[data-perm="read_only"] { color: var(--ink-2); }
	.perm-chip[data-perm="full_auto"] { background: color-mix(in oklab, #2e9e5b 18%, var(--card)); color: #1f7a44; }
	.perm-intro { font-size: .82rem; color: var(--ink-2); margin: .35rem 0 .8rem; line-height: 1.4; }
	.perm-list { display: grid; gap: .45rem; margin-bottom: .85rem; }
	.perm-opt { display: flex; align-items: center; justify-content: space-between; gap: .65rem; padding: .75rem .85rem; border-radius: 1rem; background: var(--card); border: .5px solid var(--line); text-align: left; cursor: pointer; }
	.perm-opt.on { background: var(--tint); border-color: transparent; }
	.perm-opt-main { display: grid; gap: .18rem; min-width: 0; }
	.perm-opt-main strong { font-size: .88rem; }
	.perm-opt-main small { font-size: .74rem; color: var(--ink-2); line-height: 1.35; }
	.perm-guard { font-size: .72rem; color: var(--ink-3); line-height: 1.4; margin: 0; }
	/* « voir ce qu'il cogite » (05/12): the end of the reasoning, folded, grey, never saved */
	.thought { margin: 0 0 0.6rem; font: 0.86rem/1.5 var(--sans); color: var(--ink-3); }
	.thought summary { cursor: pointer; list-style: none; display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.2rem 0; }
	.thought summary::-webkit-details-marker { display: none; }
	.thought summary::after { content: '›'; display: inline-block; transition: transform 0.3s var(--spring); }
	.thought[open] summary::after { transform: rotate(90deg); }
	.thought .live { background: linear-gradient(90deg, var(--ink-3) 0%, var(--ink) 45%, var(--ink-3) 90%) 0 0 / 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: shimmer 2.2s linear infinite; }
	.thought p { margin: 0.4rem 0 0; max-height: 13rem; overflow-y: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding-left: 0.85rem; border-left: 2px solid var(--line); }
	.go.precise { background: var(--fill); color: var(--on-fill); }
	/* Sources (05/12): one capsule with the sites' icons and how many pages; a tap opens the list of pages. */
	.sources {
		display: grid;
		justify-items: start;
		font-family: var(--sans);
	}
	.capsule {
		position: relative;
		display: inline-flex;
		align-items: center;
		height: 2.1rem;
		padding: 0 0.8rem 0 0.45rem;
		border-radius: 1.05rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		font-size: 0.8rem;
		color: var(--ink-2);
	}
	.favs { display: inline-flex; align-items: center; }
	.site { display: inline-flex; align-items: center; gap: 0.35rem; margin-right: -5px; }
	.site .name { max-width: 0; opacity: 0; overflow: hidden; white-space: nowrap; }
	.fav {
		position: relative;
		display: inline-grid;
		place-items: center;
		width: 18px;
		height: 18px;
		flex: none;
		overflow: hidden;
		border-radius: 50%;
		background: oklch(0.55 0.12 var(--h));
		color: #fff;
		font: 600 0.6rem/1 var(--sans);
		text-transform: uppercase;
		box-shadow: 0 0 0 2px var(--paper);
	}
	.fav img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; background: #fff; }
	.count { margin-left: 0.8rem; white-space: nowrap; }
	.pages {
		display: grid;
		grid-template-rows: 0fr;
		width: 100%;
		transition: grid-template-rows 0.45s var(--spring);
	}
	.sources.open .pages { grid-template-rows: 1fr; }
	.pages > div { overflow: hidden; min-height: 0; }
	.pages ol {
		position: relative;
		list-style: none;
		margin: 0.6rem 0 0;
		padding: 0.35rem;
		border-radius: 1.2rem;
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.pages li { opacity: 0; transform: translateY(-6px); transition: opacity 0.25s, transform 0.4s var(--spring); }
	.sources.open .pages li { opacity: 1; transform: none; transition-delay: calc(var(--i) * 30ms + 60ms); }
	.pages a {
		position: relative;
		z-index: 1;
		display: grid;
		grid-template-columns: 18px minmax(0, 8.5rem) minmax(0, 1fr);
		gap: 0.65rem;
		align-items: center;
		padding: 0.5rem 0.55rem;
		border-radius: 0.85rem;
		font-size: 0.82rem;
		color: var(--ink);
		text-decoration: none;
	}
	.pages .host { color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.pages .title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	/* phone: the page's title first, its site underneath */
	@media (max-width: 999px) {
		.pages a { grid-template-columns: 18px minmax(0, 1fr); grid-template-areas: 'fav title' 'fav host'; row-gap: 0.1rem; }
		.pages a > .fav { grid-area: fav; }
		.pages .title { grid-area: title; }
		.pages .host { grid-area: host; font-size: 0.75rem; }
	}
	.notice {
		justify-self: start;
		margin: 0;
		font-size: 0.92rem;
		padding: 0.45rem 0.9rem;
		border-radius: 1rem;
		color: transparent;
		background: linear-gradient(90deg, var(--ink-3) 0%, var(--ink) 45%, var(--ink-3) 90%) 0 0 / 200% 100%;
		-webkit-background-clip: text;
		background-clip: text;
		animation: shimmer 2.2s linear infinite;
	}
	/* The waiting row overlays the first text line during its fade, so it never pushes the answer down. */
	.answer-body {
		position: relative;
		min-height: calc(1.12rem * 1.62);
		min-width: 0;
		max-width: 100%;
	}
	.answer-content {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 0.8rem;
		min-width: 0;
		max-width: 100%;
	}
	.waiting {
		position: absolute;
		top: 0;
		left: 0;
		width: 100%;
		min-height: calc(1.12rem * 1.62);
		display: flex;
		align-items: center;
		gap: 0.8rem;
		pointer-events: none;
	}
	.step {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 0.92rem;
		color: var(--ink-3);
	}
	.waiting-dots {
		display: flex;
		flex: none;
		gap: 6px;
	}
	.waiting-dots i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--accent);
		opacity: .35;
		animation: waiting-bounce 1.4s cubic-bezier(.65,0,.35,1) infinite;
	}
	.waiting-dots i:nth-child(2) { animation-delay: .18s; }
	.waiting-dots i:nth-child(3) { animation-delay: .36s; }
	@keyframes waiting-bounce {
		0%, 100% { transform: translateY(0); opacity: .35; }
		50% { transform: translateY(-7px); opacity: 1; }
	}
	/* Override the global reduced-motion reset only for this stationary, gentle opacity pulse. */
	.waiting-dots.reduced i {
		animation: waiting-pulse 2.8s cubic-bezier(.65,0,.35,1) infinite !important;
		transform: none;
	}
	@keyframes waiting-pulse {
		0%, 100% { opacity: .35; }
		50% { opacity: 1; }
	}
	.markdown.streaming {
		position: relative;
	}
	.tool-step {
		display: flex;
		align-items: center;
		gap: 0.65rem;
		padding: 0.2rem 0;
	}
	.doc-list {
		display: flex;
		flex-wrap: wrap;
		gap: 0.45rem;
		min-width: 0;
		max-width: 100%;
	}
	.doc-row {
		display: inline-flex;
		align-items: stretch;
		min-width: 0;
		max-width: 100%;
		box-sizing: border-box;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		overflow: hidden;
		transition: transform 0.25s var(--spring-soft), border-color 0.2s;
	}
	.doc-row .doc {
		border: 0;
		background: none;
		border-radius: 0;
		margin: 0;
	}
	.doc-dl {
		display: inline-grid;
		place-items: center;
		padding: 0 0.75rem;
		border-left: 0.5px solid var(--line);
		color: var(--accent-ink);
		text-decoration: none;
		flex: none;
		transition: background-color 0.2s;
	}
	.doc-dl:hover {
		background: var(--tint);
	}
	@media (max-width: 999px) {
		.doc-row {
			width: 100%;
			justify-content: space-between;
		}
		.doc-row .doc {
			flex: 1;
			min-width: 0;
		}
		.doc-row:active {
			transform: scale(0.985);
		}
		.reply, .question {
			animation: mobile-rise 0.32s var(--ease-out) both;
		}
	}
	@keyframes mobile-rise {
		from { opacity: 0; transform: translate3d(0, 8px, 0); }
		to { opacity: 1; transform: translate3d(0, 0, 0); }
	}
	@keyframes breathe {
		0%,
		100% {
			opacity: 0.25;
			transform: scale(0.8);
		}
		50% {
			opacity: 1;
			transform: scale(1);
		}
	}

	/* the input box: at the bottom, or in the middle of an empty conversation (the same element glides) */
	/* Concentric corners all the way (Tao, 05/11): the input box's corner = its buttons' radius + the gap around
	   them, and its distance to the screen's edge = the screen's corner (~62 pt on the iPhone Air, about 1.82 × the
	   home-indicator inset) minus that corner. */
	.dock {
		--btn: 2.6rem;
		--pad: 0.55rem;
		position: absolute;
		z-index: 4;
		left: 50%;
		bottom: var(--composer-bottom);
		width: min(calc(100% - 2 * var(--side-gap)), 46rem);
		transform: translate(-50%, 0);
		transition:
			bottom 0.75s var(--ease),
			transform 0.75s var(--ease);
	}
	@media (max-width: 999px) {
		/* the keyboard lifts the box with a transform (no layout per frame), on the keyboard's own curve */
		.app:not(.empty) .dock {
			bottom: var(--dock-edge);
			transform: translate(-50%, calc(-1 * var(--lift)));
		}
		:global(:root[data-keyboard]) .app .dock {
			bottom: var(--dock-edge);
			transform: translate(-50%, calc(-1 * var(--lift)));
		}
		/* from the middle of the home screen, the box only moves down to the keyboard: one direction, no rebound */
		:global(:root[data-keyboard]) .app.empty .dock {
			bottom: var(--composer-bottom);
			transform: translate(-50%, 0);
		}
		.dock { transition-duration: var(--keyboard-time); transition-timing-function: var(--keyboard-curve); }
		:global(:root[data-keyboard]) .hero { display: none; }
	}
	/* the paper veil of the mia ↔ mia.gent switch (above everything of the page, under the sheets) */
	.workspace-veil {
		position: absolute;
		inset: 0;
		z-index: 9;
		pointer-events: none;
		opacity: 0;
		background:
			radial-gradient(120% 60% at 50% -10%, color-mix(in oklab, var(--accent) 16%, transparent), transparent 60%),
			var(--paper);
		transition: opacity 0.42s var(--ease);
	}
	.workspace-veil.on {
		opacity: 1;
		pointer-events: auto;
		transition-duration: 0.24s;
	}
	.app.switching .dock { transition: none; }
	/* what arrives rises gently out of the paper */
	/* what arrives lifts gently out of the paper (transform only: the veil does the fading, glass is never faded) */
	.app.switching .thread, .app.switching :global(.agent-workspace) { animation: lift 0.6s var(--ease-out) both; }
	@keyframes lift { from { transform: translate3d(0, 12px, 0); } }
	.agent-title { display: inline-flex; align-items: center; gap: 0.45rem; }
	.agent-mark { display: grid; place-items: center; width: 1.6em; height: 1.6em; border-radius: 50%; background: var(--tint); color: var(--accent-ink); flex: none; }
	.app.empty .dock {
		bottom: 50%;
		transform: translate(-50%, 40%);
	}
	.hero {
		text-align: center;
		margin-bottom: 1.6rem;
		animation: rise 0.9s var(--ease-out) both;
	}
	.hero h1 {
		margin: 0;
		font-weight: 400;
		font-size: clamp(2.1rem, 9vw, 3rem);
		line-height: 1.1;
		letter-spacing: -0.015em;
	}
	.hero p {
		margin: 0.6rem 0 0;
		color: var(--ink-2);
	}
	.composer {
		margin:0;
		border-radius: var(--box-corner);
		padding: var(--pad);
		background: var(--glass-strong);
		transition: box-shadow 0.5s var(--ease), border-color 0.5s var(--ease);
	}
	.composer:focus-within {
		border-color: color-mix(in oklab, var(--accent) 45%, var(--glass-line));
		box-shadow: var(--glass-shadow), 0 0 0 4px var(--tint);
	}
	.tools {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		flex-wrap: wrap;
	}
	.spacer {
		flex: 1;
	}
	.plus {
		background: var(--card);
		border: 0.5px solid var(--line);
	}
	.chip {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		padding: 0.45rem 0.7rem;
		border-radius: 1.2rem;
		background: var(--tint);
		color: var(--accent-ink);
		font-size: 0.85rem;
	}
	.go {
		background: var(--fill);
		color: var(--on-fill);
		box-shadow: 0 8px 18px -10px color-mix(in oklab, var(--fill) 90%, black);
	}
	.go:disabled {
		opacity: 1;
		background: color-mix(in oklab, var(--ink) 9%, transparent);
		color: var(--ink-3);
		box-shadow: none;
	}
	.attachments {
		display: flex;
		gap: 0.45rem;
		overflow-x: auto;
		padding: 0.15rem 0.15rem 0.4rem;
	}
	.att {
		position: relative;
		display: flex;
		align-items: center;
		gap: 0.45rem;
		padding: 0.3rem 2rem 0.3rem 0.3rem;
		border-radius: 1rem;
		background: var(--card);
		border: 0.5px solid var(--line);
		font-size: 0.82rem;
		max-width: 13rem;
		flex: none;
	}
	.att img {
		width: 2.6rem;
		height: 2.6rem;
		border-radius: 0.7rem;
		object-fit: cover;
	}
	.att .name {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.att.loading {
		opacity: 0.6;
		animation: breathe 1.6s var(--ease) infinite;
	}
	.att.error {
		border-color: var(--danger);
	}
	.att .x {
		position: absolute;
		right: 0.3rem;
		top: 50%;
		transform: translateY(-50%);
		display: grid;
		place-items: center;
		width: 1.5rem;
		height: 1.5rem;
		border-radius: 50%;
		color: var(--ink-2);
	}
	.att-note {
		margin: 0 0.4rem 0.3rem;
		font-size: 0.82rem;
		color: var(--danger);
	}
	.desktop-chip {
		display: none;
	}
	@media (min-width: 1000px) {
		.app.agent { right: calc(var(--agent-w, min(26rem, 38vw)) + 1.2rem); --reading-width:100%; }
		.app {
			/* Sidebar ends at .6 + 17.8rem. Centre every main element in the remaining space. */
			left: 18.4rem;
			padding: 0;
			--reading-width: clamp(46rem, 72%, 76rem);
		}
		.topbar {
			top: 0.6rem;
			min-height: 0;
			width: calc(100% - 1.2rem);
			max-width: none;
			padding: 0.1rem 0.25rem;
		}
		.topbar .round { width: 2.2rem; height: 2.2rem; }
		/* Keep the reading column and dock on the same available width, including on Windows. */
		.thread { scrollbar-width: none; }
		.thread::-webkit-scrollbar { display: none; }
		.menu {
			visibility: hidden;
		}
		.column {
			width: min(calc(100% - 2rem), var(--reading-width));
			max-width: none;
			padding-top: 4.5rem;
			padding-bottom: 9rem;
		}
		.dock {
			width: min(calc(100% - 2rem), var(--reading-width));
			bottom: 0.6rem;
		}
		.mobile-chip {
			display: none;
		}
		.desktop-chip {
			display: inline-flex;
			background: var(--card);
			color: var(--ink-2);
			border: 0.5px solid var(--line);
		}
		.desktop-chip.on {
			background: var(--tint);
			color: var(--accent-ink);
			border-color: var(--accent);
		}
		.app::before {
			display: none;
		}
	}

	/* ------------------------------------------------------------------ PC (05/12, maquette validée) : verre liquide
	   sur papier vivant, colonne de 720 px, barre du haut sans cadre (des pastilles de verre qui flottent) */
	@media (min-width: 1000px) {
		.app {
			z-index: 1;
			left: calc(var(--side-w, 17.2rem) + 1.4rem);
			--reading-width: 45rem;
			transition: left 0.55s var(--spring-soft);
		}
		.app.side-hidden:not(.agent) { left: 0; transition-timing-function: var(--ease-out); }
		.app.side-hidden.agent { left: 0; }
		:global(html[data-resizing]) .app { transition: none; }
		.topbar {
			top: 0.8rem;
			left: 1rem;
			right: 1rem;
			width: auto;
			transform: none;
			padding: 0;
			background: none;
			border: 0;
			box-shadow: none;
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
			pointer-events: none;
		}
		.topbar > * { pointer-events: auto; }
		.topbar .round { position: relative; width: 2.6rem; height: 2.6rem; color: var(--ink-2); transition: transform 0.35s var(--spring-soft), color 0.2s; }
		.topbar .round:hover:not(:disabled) { color: var(--ink); background: var(--liquid); }
		.topbar .round:active:not(:disabled) { transform: scale(0.88); }
		.menu { visibility: hidden; opacity: 0; transform: scale(0.6); transition: opacity 0.3s, transform 0.45s var(--spring-soft), visibility 0s 0.3s; }
		.app.side-hidden .menu { visibility: visible; opacity: 1; transform: none; transition: opacity 0.3s, transform 0.45s var(--spring-soft); }
		.model-choice { position: relative; justify-self: center; border-radius: 1.4rem; padding: 0.15rem; transition: transform 0.35s var(--spring-soft); }
		.model-choice:hover { transform: scale(1.03); }
		.model-choice :global(.bar-button) { position: relative; z-index: 1; padding: 0.2rem 0.85rem 0.2rem 0.35rem; font-size: 1rem; }
		.column { padding-top: 5.4rem; gap: 1.9rem; }
		.bubble {
			background: linear-gradient(180deg, color-mix(in oklab, var(--fill) 88%, white), var(--fill) 55%);
			box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.28), inset 0 -1px 2px rgb(0 0 0 / 0.15), 0 10px 22px -14px color-mix(in oklab, var(--fill) 90%, black);
		}
		.markdown { line-height: 1.64; }
		.markdown :global(li::marker) { color: color-mix(in oklab, var(--accent) 70%, var(--ink-3)); }
		.waiting-dots { display: none; }
		/* the sources capsule stretches to show the sites' names */
		.capsule { background: var(--liquid); border: 0; transition: transform 0.35s var(--spring-soft); }
		.capsule:hover { transform: scale(1.03); color: var(--ink); }
		.capsule:active { transform: scale(0.97); }
		.capsule > * { position: relative; z-index: 1; }
		.site { transition: margin 0.45s var(--spring-soft); }
		.site .name { transition: max-width 0.5s var(--spring-soft), opacity 0.25s; }
		.capsule:hover .site, .sources.open .site { margin-right: 0.7rem; }
		.capsule:hover .site .name, .sources.open .site .name { max-width: 9rem; opacity: 1; }
		.capsule .count { color: var(--ink-3); transition: color 0.2s; }
		.capsule:hover .count { color: var(--ink-2); }
		.pages ol { background: var(--liquid); border: 0; }
		.pages a:hover { background: var(--hover-lens); }
		/* the input box: a big drop of glass; while Mia writes, a glint of the person's colour runs round its edge */
		.dock { bottom: 1.1rem; }
		.composer { position: relative; border-radius: 1.75rem; background: var(--liquid-strong); }
		.composer.glass.liquid { background: var(--liquid-strong); }
		.composer > * { position: relative; z-index: 1; }
		.composer:focus-within { border-color: transparent; box-shadow: var(--liquid-shadow), 0 0 0 5px color-mix(in oklab, var(--accent) 14%, transparent); }
		.composer::after {
			content: '';
			position: absolute;
			z-index: 2;
			inset: -1px;
			border-radius: inherit;
			padding: 1.5px;
			pointer-events: none;
			opacity: 0;
			transition: opacity 0.5s;
			background: conic-gradient(from var(--mia-a), transparent 0 55%, color-mix(in oklab, var(--accent) 80%, white) 75%, var(--warm) 85%, transparent 95%);
			-webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
			mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
			-webkit-mask-composite: xor;
			mask-composite: exclude;
			animation: mia-swirl 2.4s linear infinite;
		}
		.app.writing .composer::after { opacity: 1; }
		.plus { background: var(--lens); border: 0; box-shadow: var(--lens-shadow); }
		.plus :global(svg) { transition: transform 0.5s var(--spring-soft); }
		.plus:hover :global(svg) { transform: rotate(90deg); }
		.desktop-chip { background: none; border: 0; color: var(--ink-2); height: 2.15rem; padding: 0 0.8rem; border-radius: 1.1rem; transition: color 0.2s, background-color 0.25s, box-shadow 0.25s, transform 0.35s var(--spring-soft); }
		.desktop-chip:hover:not(:disabled) { color: var(--ink); background: var(--hover-lens); }
		.desktop-chip :global(svg) { transition: transform 0.5s var(--spring-soft); }
		.desktop-chip.on { color: var(--accent-ink); background: var(--lens); box-shadow: var(--lens-shadow); border: 0; }
		.desktop-chip.on :global(svg) { transform: rotate(-12deg) scale(1.15); }
		.desktop-chip.on::after { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 8px var(--accent); }
		.go {
			background: radial-gradient(circle at 35% 28%, color-mix(in oklab, var(--fill) 50%, white), var(--fill) 62%);
			box-shadow: inset 0 -2px 4px rgb(0 0 0 / 0.22), inset 0 1px 1px rgb(255 255 255 / 0.4), 0 6px 14px -6px color-mix(in oklab, var(--fill) 85%, transparent);
			transition: transform 0.35s var(--spring-soft), opacity 0.2s;
		}
		.go:hover:not(:disabled) { transform: scale(1.08); }
		.go:disabled { background: color-mix(in oklab, var(--ink) 9%, transparent); }
		/* the welcome: Mia's bead, then the greeting drawing itself letter by letter */
		.hero { display: flex; flex-direction: column; align-items: center; margin-bottom: 2rem; }
		.hero-orb { display: inline-flex; margin-bottom: 1.5rem; animation: appear 0.9s var(--spring-soft) both; }
		.hero h1 { font-size: 2.9rem; }
		.letter { display: inline-block; white-space: pre; animation: letter 0.7s var(--ease-out) both; animation-delay: calc(var(--i) * 32ms + 0.15s); }
		.app.empty .dock { transform: translate(-50%, 52%); }
	}
	@keyframes appear { from { opacity: 0; transform: scale(0.4); } }
	@keyframes letter { from { opacity: 0; transform: translateY(0.3em); filter: blur(8px); } }
	.drop-veil {
		position: fixed;
		inset: 0;
		z-index: 90;
		display: grid;
		place-items: center;
		pointer-events: none;
		background: rgb(16 14 12 / 0.28);
		backdrop-filter: blur(6px);
	}
	.drop-card {
		display: grid;
		justify-items: center;
		gap: 0.6rem;
		padding: 1.6rem 2.2rem;
		border-radius: 1.6rem;
		border: 1.5px dashed color-mix(in oklab, var(--accent) 70%, transparent);
		color: var(--ink);
		font-size: 0.98rem;
		font-weight: 500;
		box-shadow: 0 1rem 3rem rgb(0 0 0 / 0.18);
	}
</style>
