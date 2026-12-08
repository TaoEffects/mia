<script lang="ts">
	import { MediaQuery } from 'svelte/reactivity';
	import { api, type BrowserStatus } from './api';
	import Icon from './Icon.svelte';

	let { ja = false, activeHint = false }: { ja?: boolean; activeHint?: boolean } = $props();
	const word = (fr: string, jp: string) => (ja ? jp : fr);
	const desktop = new MediaQuery('(min-width: 1000px)');

	let status = $state<BrowserStatus | null>(null);
	let expanded = $state(true);
	let fullscreen = $state(false);
	let busy = $state(false);
	let msg = $state('');
	let zoom = $state(1);

	// Desktop floating geometry (automatically kept clear of Mia.gent right sidebar & left sidebar)
	let rightInset = $state(16);
	let leftInset = $state(16);
	let vw = $state(typeof window !== 'undefined' ? window.innerWidth : 1280);
	let vh = $state(typeof window !== 'undefined' ? window.innerHeight : 800);
	let panelW = $state(480);
	let panelH = $state(480);
	let posX = $state<number | null>(null);
	let posY = $state<number | null>(null);

	function portal(node: HTMLElement) {
		document.body.appendChild(node);
		return { destroy: () => node.remove() };
	}

	function measureBounds() {
		if (typeof window === 'undefined') return;
		vw = window.innerWidth;
		vh = window.innerHeight;
		if (!desktop.current) {
			rightInset = 8;
			leftInset = 8;
			return;
		}
		let rInset = 16;
		const rightSidebar = document.querySelector<HTMLElement>('.root.pinned.right');
		if (rightSidebar) {
			const rect = rightSidebar.getBoundingClientRect();
			const cs = getComputedStyle(rightSidebar);
			if (rect.width > 10 && cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0') {
				rInset = Math.max(16, Math.round(vw - rect.left + 12));
			}
		}
		let lInset = 16;
		const leftHidden = document.documentElement.dataset.sidebar === 'hidden';
		const leftSidebar = !leftHidden ? document.querySelector<HTMLElement>('.root.pinned:not(.right)') : null;
		if (leftSidebar) {
			const rect = leftSidebar.getBoundingClientRect();
			if (rect.width > 10 && getComputedStyle(leftSidebar).display !== 'none') {
				lInset = Math.max(16, Math.round(rect.right + 12));
			}
		}
		rightInset = rInset;
		leftInset = lInset;
		clampGeometry();
	}

	function clampGeometry() {
		if (!desktop.current || fullscreen) return;
		const minW = 340;
		const maxAvailW = Math.max(minW, vw - rightInset - leftInset);
		panelW = Math.min(Math.max(panelW, minW), Math.min(920, maxAvailW));
		const maxAvailH = Math.max(300, vh - 24);
		panelH = Math.min(Math.max(panelH, 300), maxAvailH);
		const minX = Math.max(8, Math.min(leftInset, vw - rightInset - panelW));
		const maxX = Math.max(8, vw - rightInset - panelW);
		const defaultX = maxX;
		const defaultY = Math.max(12, vh - panelH - 86);
		posX = Math.min(Math.max(posX ?? defaultX, minX), maxX);
		posY = Math.min(Math.max(posY ?? defaultY, 12), Math.max(12, vh - panelH - 12));
	}

	$effect(() => {
		if (typeof window === 'undefined') return;
		measureBounds();
		const ro = new ResizeObserver(() => measureBounds());
		const observeSidebars = () => {
			ro.disconnect();
			document.querySelectorAll('.root.pinned').forEach((el) => ro.observe(el));
			measureBounds();
		};
		observeSidebars();
		const mo = new MutationObserver(observeSidebars);
		mo.observe(document.body, { childList: true });
		mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-sidebar', 'style', 'data-resizing'] });
		window.addEventListener('resize', measureBounds);
		return () => {
			ro.disconnect();
			mo.disconnect();
			window.removeEventListener('resize', measureBounds);
		};
	});

	// Dragging (header) & Resizing (corner / left edge)
	let dragOrigin = $state<{ px: number; py: number; x: number; y: number } | null>(null);
	let resizeOrigin = $state<{ px: number; py: number; x: number; y: number; w: number; h: number; mode: 'br' | 'tl' | 'l' } | null>(null);

	function startDrag(e: PointerEvent) {
		if (!desktop.current || fullscreen) return;
		if ((e.target as HTMLElement).closest('button, a, select, input')) return;
		measureBounds();
		dragOrigin = { px: e.clientX, py: e.clientY, x: posX ?? 0, y: posY ?? 0 };
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function moveDrag(e: PointerEvent) {
		if (!dragOrigin) return;
		posX = dragOrigin.x + (e.clientX - dragOrigin.px);
		posY = dragOrigin.y + (e.clientY - dragOrigin.py);
		clampGeometry();
	}
	function endDrag() { dragOrigin = null; }

	function startResize(e: PointerEvent, mode: 'br' | 'tl' | 'l') {
		if (!desktop.current || fullscreen) return;
		e.stopPropagation();
		measureBounds();
		resizeOrigin = { px: e.clientX, py: e.clientY, x: posX ?? 0, y: posY ?? 0, w: panelW, h: panelH, mode };
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
	}
	function moveResize(e: PointerEvent) {
		if (!resizeOrigin) return;
		const dx = e.clientX - resizeOrigin.px;
		const dy = e.clientY - resizeOrigin.py;
		if (resizeOrigin.mode === 'br') {
			panelW = resizeOrigin.w + dx;
			panelH = resizeOrigin.h + dy;
		} else if (resizeOrigin.mode === 'l') {
			const nextW = Math.max(340, resizeOrigin.w - dx);
			posX = resizeOrigin.x + (resizeOrigin.w - nextW);
			panelW = nextW;
		} else {
			const nextW = Math.max(340, resizeOrigin.w - dx);
			const nextH = Math.max(300, resizeOrigin.h - dy);
			posX = resizeOrigin.x + (resizeOrigin.w - nextW);
			posY = resizeOrigin.y + (resizeOrigin.h - nextH);
			panelW = nextW;
			panelH = nextH;
		}
		clampGeometry();
	}
	function endResize() { resizeOrigin = null; }

	async function poll() {
		try {
			const s = await api.browserStatus();
			status = s;
			if (s.pending) expanded = true;
		} catch {
			// Ignore transient poll errors
		}
	}

	$effect(() => {
		poll();
		const ms = activeHint || status?.active || status?.pending ? 2200 : 7500;
		const id = setInterval(poll, ms);
		return () => clearInterval(id);
	});

	async function approve(id: string) {
		busy = true; msg = '';
		try {
			const res = await api.browserConfirm(id);
			msg = res.ok ? word('Action confirmée et exécutée.', '操作を承認して実行しました。') : (res.error || word('Erreur', 'エラー'));
			await poll();
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	async function refuse(id: string) {
		busy = true; msg = '';
		try {
			await api.browserCancel(id);
			msg = word('Action annulée.', '操作をキャンセルしました。');
			await poll();
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	async function resetTab() {
		busy = true; msg = '';
		try {
			await api.browserReset();
			msg = word('Onglet réinitialisé.', 'タブをリセットしました。');
			await poll();
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	async function stopBrowser() {
		busy = true; msg = '';
		try {
			await api.browserStop();
			fullscreen = false;
			await poll();
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	async function toggleVisibleMode() {
		if (!status) return;
		busy = true; msg = '';
		try {
			status = await api.browserMode(!status.browser_visible);
			msg = status.browser_visible
				? word('Fenêtre Chrome visible activée (profil Mia).', 'Chrome可視ウィンドウを有効化しました。')
				: word('Mode headless activé.', 'ヘッドレスモードに切り替えました。');
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	async function toggleManualControl() {
		if (!status) return;
		busy = true; msg = '';
		try {
			const next = !status.manual_control;
			status = await api.browserTakeover(next);
			msg = next
				? word('Tu as la main sur Chrome. Connecte-toi puis clique « Rendre la main à Mia ».', '手動操作中です。完了後「Miaに返す」を押してください。')
				: word('Main rendue à Mia : la session est conservée.', 'Miaに操作を返しました（セッション保持）。');
		} catch (e) { msg = (e as Error).message; }
		finally { busy = false; }
	}

	function stepZoom(delta: number) {
		zoom = Math.min(3, Math.max(1, Math.round((zoom + delta) * 100) / 100));
	}

	const visible = $derived(!!(status && (status.active || status.pending || status.downloads.length > 0)));
	const desktopStyle = $derived(
		!desktop.current || fullscreen
			? ''
			: expanded
				? `left:${posX ?? Math.max(8, vw - rightInset - panelW)}px;top:${posY ?? Math.max(12, vh - panelH - 86)}px;width:${panelW}px;height:${panelH}px;`
				: `right:${rightInset}px;bottom:16px;`
	);
</script>

<svelte:window onkeydown={(e) => fullscreen && e.key === 'Escape' && (fullscreen = false)} />

{#if visible && status}
	<aside
		use:portal
		class="browser-dock glass"
		class:collapsed={!expanded && !fullscreen}
		class:fullscreen
		class:desktop={desktop.current}
		style={desktopStyle}
		aria-label={word('Navigateur Mia', 'Mia ブラウザ')}
	>
		{#if desktop.current && expanded && !fullscreen}
			<div class="resize-left" onpointerdown={(e) => startResize(e, 'l')} onpointermove={moveResize} onpointerup={endResize} onpointercancel={endResize} role="presentation" title={word('Redimensionner', 'サイズ変更')}></div>
			<div class="resize-tl" onpointerdown={(e) => startResize(e, 'tl')} onpointermove={moveResize} onpointerup={endResize} onpointercancel={endResize} role="presentation"></div>
		{/if}

		<div
			class="dock-head"
			class:draggable={desktop.current && !fullscreen}
			role="presentation"
			onpointerdown={startDrag}
			onpointermove={moveDrag}
			onpointerup={endDrag}
			onpointercancel={endDrag}
		>
			<button type="button" class="dock-toggle" onclick={() => { if (fullscreen) fullscreen = false; else expanded = !expanded; }}>
				<span class="dot" class:on={status.active}></span>
				<strong>{word('Navigateur', 'ブラウザ')}</strong>
				<span class="badge">{status.backend === 'bridge' ? 'Mia.bridge' : 'PS5'}</span>
				{#if status.backend === 'bridge' && status.browser_visible}
					<span class="badge vis">{word('Visible', '表示')}</span>
				{/if}
				{#if status.manual_control}
					<span class="badge warn">{word('Manuel', '手動')}</span>
				{:else if status.pending}
					<span class="badge warn">{word('Confirmation', '要確認')}</span>
				{/if}
			</button>
			<div class="head-actions">
				{#if status.active}
					<button type="button" class="icon-btn" disabled={busy} onclick={resetTab} title={word('Réinitialiser l’onglet', 'タブをリセット')} aria-label={word('Réinitialiser l’onglet', 'タブをリセット')}>
						<Icon name="back" size={0.9} />
					</button>
				{/if}
				{#if status.url && status.url.startsWith('http')}
					<a class="icon-btn" href={status.url} target="_blank" rel="noopener noreferrer" title={word('Ouvrir la page', 'ページを開く')} aria-label={word('Ouvrir la page', 'ページを開く')}>
						<Icon name="web" size={0.9} />
					</a>
				{/if}
				{#if expanded}
					<button type="button" class="icon-btn" onclick={() => (fullscreen = !fullscreen)} title={fullscreen ? word('Quitter le plein écran', '全画面を終了') : word('Plein écran', '全画面')} aria-label={word('Plein écran', '全画面')}>
						<Icon name="expand" size={0.9} />
					</button>
				{/if}
				{#if status.active}
					<button type="button" class="icon-btn danger" disabled={busy} onclick={stopBrowser} title={word('Fermer le navigateur', 'ブラウザを閉じる')} aria-label={word('Fermer le navigateur', 'ブラウザを閉じる')}>
						<Icon name="x" size={0.9} />
					</button>
				{/if}
			</div>
		</div>

		{#if expanded || fullscreen}
			<div class="dock-body">
				{#if status.url}
					<div class="url-bar" title={status.url}>
						<span class="page-title">{status.title || status.url}</span>
						<small>{status.url}</small>
					</div>
				{/if}

				{#if status.backend === 'bridge'}
					<div class="bridge-ctrl-bar">
						<button type="button" class="ctrl-chip" class:on={status.browser_visible} disabled={busy} onclick={toggleVisibleMode}>
							{status.browser_visible ? word('Fenêtre visible', '可視ウィンドウ') : word('Headless', 'ヘッドレス')}
						</button>
						<button type="button" class="ctrl-chip" class:warn-btn={status.manual_control} disabled={busy} onclick={toggleManualControl}>
							{status.manual_control ? word('Rendre la main à Mia', 'Miaに操作を返す') : word('Prendre la main', '手動で操作する')}
						</button>
					</div>
				{/if}

				{#if status.manual_control}
					<div class="manual-banner" role="status">
						<strong>{word('Contrôle manuel actif', '手動操作モード')}</strong>
						<p>{word('Mia est en pause. Connecte-toi ou inspecte dans Chrome, puis clique « Rendre la main à Mia » sans perdre ta session.', 'Miaは一時停止中です。Chromeでログイン後「Miaに操作を返す」を押してください。')}</p>
					</div>
				{/if}

				{#if status.pending}
					<div class="confirm-card" role="alert">
						<p class="confirm-title">{word('Confirmation requise', '操作の確認が必要です')}</p>
						<p class="confirm-desc">{status.pending.summary || status.pending.reason || status.pending.label}</p>
						<div class="confirm-actions">
							<button type="button" class="btn-ok" disabled={busy} onclick={() => approve(status!.pending!.id)}>
								{word('Autoriser', '許可する')}
							</button>
							<button type="button" class="btn-no" disabled={busy} onclick={() => refuse(status!.pending!.id)}>
								{word('Refuser', '拒否する')}
							</button>
						</div>
					</div>
				{/if}

				{#if status.has_screenshot && status.screenshot_ts > 0}
					<div class="preview-section">
						<div class="zoom-bar">
							<span>{word('Aperçu', 'プレビュー')} ({Math.round(zoom * 100)} %)</span>
							<div class="zoom-btns">
								<button type="button" onclick={() => stepZoom(-0.25)} disabled={zoom <= 1} aria-label="Zoom -">−</button>
								<button type="button" onclick={() => (zoom = 1)} disabled={zoom === 1}>1:1</button>
								<button type="button" onclick={() => stepZoom(0.25)} disabled={zoom >= 3} aria-label="Zoom +">+</button>
							</div>
						</div>
						<div class="preview-wrap" class:zoomed={zoom > 1}>
							<button type="button" class="img-trigger" onclick={() => (zoom = zoom > 1 ? 1 : 1.75)} title={word('Cliquer pour zoomer', 'クリックで拡大')}>
								<img
									src={`/api/browser/screenshot?t=${Math.floor(status.screenshot_ts * 1000)}`}
									alt={status.title || 'Aperçu navigateur'}
									style={`width:${Math.round(zoom * 100)}%;`}
								/>
							</button>
						</div>
					</div>
				{/if}

				{#if status.steps.length > 0}
					<ul class="steps">
						{#each status.steps.slice(-6) as st (st.ts + st.action + st.detail)}
							<li class:fail={!st.ok} class:antibot={st.error_kind === 'anti_bot'}>
								<span class="act">{st.action}</span>
								<span class="det" title={st.detail || st.url}>{st.detail || st.url}</span>
							</li>
						{/each}
					</ul>
				{/if}

				{#if status.downloads.length > 0}
					<div class="downloads">
						<small>{word('Téléchargements :', 'ダウンロード：')}</small>
						{#each status.downloads as dl (dl.name)}
							<a href={dl.url} download={dl.name}>{dl.name}</a>
						{/each}
					</div>
				{/if}

				{#if msg}<p class="msg">{msg}</p>{/if}
			</div>
		{/if}

		{#if desktop.current && expanded && !fullscreen}
			<div class="resize-br" onpointerdown={(e) => startResize(e, 'br')} onpointermove={moveResize} onpointerup={endResize} onpointercancel={endResize} role="presentation" title={word('Redimensionner', 'サイズ変更')}></div>
		{/if}
	</aside>
{/if}

<style>
	.browser-dock {
		position: fixed;
		z-index: 15;
		display: flex;
		flex-direction: column;
		border-radius: 1.15rem;
		border: .5px solid var(--line);
		box-shadow: 0 14px 38px rgba(0, 0, 0, .18);
		overflow: hidden;
		background: var(--glass-strong, var(--card));
		max-width: calc(100vw - 16px);
		box-sizing: border-box;
	}
	.browser-dock.collapsed {
		width: auto !important;
		height: auto !important;
		max-width: calc(100vw - 16px);
	}
	.browser-dock.fullscreen {
		inset: 12px !important;
		width: auto !important;
		height: auto !important;
		max-width: none !important;
		max-height: none !important;
		z-index: 60 !important;
		border-radius: 1.25rem;
	}
	.dock-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: .5rem;
		padding: .55rem .75rem;
		border-bottom: .5px solid var(--line);
		flex: none;
		user-select: none;
	}
	.dock-head.draggable { cursor: grab; }
	.dock-head.draggable:active { cursor: grabbing; }
	.browser-dock.collapsed .dock-head { border-bottom: none; }
	.dock-toggle { display: inline-flex; align-items: center; gap: .45rem; font-size: .82rem; color: var(--ink); cursor: pointer; min-width: 0; }
	.dot { width: .5rem; height: .5rem; border-radius: 50%; background: var(--ink-3); flex: none; }
	.dot.on { background: #2e9e5b; }
	.badge { font-size: .68rem; padding: .12rem .45rem; border-radius: 999px; background: var(--tint); color: var(--accent-ink); white-space: nowrap; }
	.badge.vis { background: rgba(46, 158, 91, .16); color: #2e9e5b; }
	.badge.warn { background: #f59e0b; color: #fff; }
	.bridge-ctrl-bar { display: flex; flex-wrap: wrap; gap: .35rem; flex: none; }
	.ctrl-chip { padding: .28rem .6rem; border-radius: .8rem; font-size: .72rem; background: var(--tint); color: var(--accent-ink); border: .5px solid var(--line); cursor: pointer; }
	.ctrl-chip.on { background: var(--fill); color: var(--on-fill); border-color: transparent; }
	.ctrl-chip.warn-btn { background: #f59e0b; color: #fff; border-color: transparent; font-weight: 600; }
	.manual-banner { padding: .55rem .65rem; border-radius: .8rem; background: rgba(46, 158, 91, .12); border: 1px solid rgba(46, 158, 91, .4); font-size: .74rem; flex: none; }
	.manual-banner p { margin: .2rem 0 0; color: var(--ink-2); line-height: 1.35; }
	.head-actions { display: flex; align-items: center; gap: .25rem; flex: none; }
	.icon-btn { width: 1.75rem; height: 1.75rem; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; color: var(--ink-2); cursor: pointer; }
	.icon-btn:hover { background: var(--tint); }
	.icon-btn.danger:hover { color: #c0392b; }

	.dock-body {
		padding: .65rem .75rem;
		overflow-y: auto;
		overflow-x: hidden;
		flex: 1;
		min-height: 0;
		display: flex;
		flex-direction: column;
		gap: .55rem;
	}
	.url-bar { display: flex; flex-direction: column; gap: .1rem; min-width: 0; }
	.page-title { font-size: .82rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
	.url-bar small { font-size: .7rem; color: var(--ink-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

	.confirm-card { padding: .65rem; border-radius: .85rem; background: rgba(245, 158, 11, .14); border: 1px solid rgba(245, 158, 11, .45); flex: none; }
	.confirm-title { font-size: .78rem; font-weight: 700; margin: 0 0 .25rem; }
	.confirm-desc { font-size: .75rem; margin: 0 0 .5rem; line-height: 1.35; overflow-wrap: anywhere; }
	.confirm-actions { display: flex; gap: .45rem; }
	.btn-ok, .btn-no { padding: .35rem .75rem; border-radius: .75rem; font-size: .75rem; font-weight: 600; cursor: pointer; }
	.btn-ok { background: var(--fill); color: var(--on-fill); }
	.btn-no { background: var(--bg); color: var(--ink-2); border: .5px solid var(--line); }

	.preview-section { display: flex; flex-direction: column; gap: .3rem; flex: 1; min-height: 200px; min-width: 0; }
	.zoom-bar { display: flex; align-items: center; justify-content: space-between; font-size: .72rem; color: var(--ink-2); flex: none; }
	.zoom-btns { display: inline-flex; gap: .25rem; }
	.zoom-btns button { padding: .15rem .45rem; border-radius: .5rem; background: var(--tint); color: var(--ink); font-size: .72rem; cursor: pointer; }
	.zoom-btns button:disabled { opacity: .4; cursor: default; }

	.preview-wrap {
		flex: 1;
		min-height: 190px;
		max-height: 100%;
		border-radius: .75rem;
		overflow: auto;
		border: .5px solid var(--line);
		background: #141414;
		max-width: 100%;
	}
	.img-trigger { display: block; width: 100%; padding: 0; margin: 0; background: none; cursor: zoom-in; text-align: left; }
	.preview-wrap.zoomed .img-trigger { cursor: zoom-out; }
	.preview-wrap img { display: block; height: auto; max-width: none; object-fit: contain; }

	.steps { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: .25rem; font-size: .72rem; color: var(--ink-2); flex: none; min-width: 0; }
	.steps li { display: flex; gap: .4rem; align-items: baseline; min-width: 0; }
	.steps li.fail { color: #c0392b; }
	.steps li.antibot { color: #b45309; }
	.act { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .68rem; padding: .08rem .35rem; border-radius: .4rem; background: var(--bg); flex: none; }
	.det { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }

	.downloads { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; font-size: .72rem; flex: none; }
	.downloads a { color: var(--accent-ink); text-decoration: underline; overflow-wrap: anywhere; }
	.msg { font-size: .73rem; color: var(--ink-2); margin: 0; flex: none; }

	.resize-left { position: absolute; left: 0; top: 2.5rem; bottom: 1rem; width: 6px; cursor: ew-resize; z-index: 2; }
	.resize-tl { position: absolute; left: 0; top: 0; width: 12px; height: 12px; cursor: nwse-resize; z-index: 3; }
	.resize-br { position: absolute; right: 2px; bottom: 2px; width: 14px; height: 14px; cursor: nwse-resize; z-index: 3; }
	.resize-br::after { content: ''; position: absolute; right: 3px; bottom: 3px; width: 7px; height: 7px; border-right: 2px solid var(--ink-3); border-bottom: 2px solid var(--ink-3); opacity: .55; }

	@media (max-width: 999px) {
		.browser-dock {
			left: 8px !important;
			right: 8px !important;
			bottom: max(8px, env(safe-area-inset-bottom)) !important;
			top: auto !important;
			width: auto !important;
			height: auto !important;
			max-height: 78dvh;
			max-width: calc(100vw - 16px) !important;
		}
		.browser-dock.collapsed { left: auto !important; width: auto !important; }
		.browser-dock.fullscreen { inset: max(8px, env(safe-area-inset-top)) 8px max(8px, env(safe-area-inset-bottom)) 8px !important; max-height: none !important; }
		.preview-section { min-height: 170px; }
	}
</style>
