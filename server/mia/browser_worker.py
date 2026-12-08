"""Persistent stdio JSON-RPC Playwright worker running inside `localhost/mia-agent-browser:1`.

Security & reliability:
- Persistent per-user profile mounted at /profile (cookies/sessions stay inside the container).
- Controlled downloads mounted at /downloads; authorized upload staging at /uploads (read-only).
- Network route interceptor blocks loopback, link-local, private LAN IPs, *.local, and file://.
- Safe internal reset via about:blank without weakening SSRF protection for any external URL.
- Tracks crashed/closed pages and automatically recovers a fresh live page (or relaunches persistent context).
- Extracts compact interactive elements with stable handles (`e1`, `e2`...) + HTTP status + text summary.
- Never returns password field values or cookies to stdout.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

from playwright.sync_api import sync_playwright

MAX_TABS = 5
MAX_ELEMENTS = 60
MAX_TEXT_CHARS = 3200
PROFILE_DIR = Path(os.environ.get("MIA_BROWSER_PROFILE", "/profile"))
DOWNLOADS_DIR = Path(os.environ.get("MIA_BROWSER_DOWNLOADS", "/downloads"))
UPLOADS_DIR = Path(os.environ.get("MIA_BROWSER_UPLOADS", "/uploads"))

CHROMIUM_ARGS = [
    "--no-first-run",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-translate",
    "--js-flags=--max-old-space-size=256",
]

EXTRACT_JS = r"""() => {
  const isVisible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05;
  };
  const sel = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [role="tab"], [role="menuitem"], [role="checkbox"], [role="radio"]';
  const nodes = Array.from(document.querySelectorAll(sel));
  document.querySelectorAll('[data-mia-ref]').forEach(n => n.removeAttribute('data-mia-ref'));
  const items = [];
  let idx = 0;
  for (const el of nodes) {
    if (items.length >= 60) break;
    if (!isVisible(el)) continue;
    idx += 1;
    const ref = 'e' + idx;
    el.setAttribute('data-mia-ref', ref);
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button' : tag);
    const label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.innerText ||
      el.getAttribute('title') ||
      el.getAttribute('name') ||
      ''
    ).replace(/\s+/g, ' ').trim().slice(0, 90);
    const isPassword = type === 'password';
    let val = '';
    if (!isPassword && (tag === 'input' || tag === 'textarea' || tag === 'select')) {
      if (type === 'checkbox' || type === 'radio') val = el.checked ? 'checked' : 'unchecked';
      else val = String(el.value || '').slice(0, 80);
    }
    const href = tag === 'a' ? String(el.getAttribute('href') || '').slice(0, 120) : '';
    items.push({ ref, role, tag, type, label, value: val, href, is_submit: type === 'submit' || (tag === 'button' && (!type || type === 'submit')) });
  }
  const bodyText = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').trim().slice(0, 3200);
  return {
    url: location.href,
    title: (document.title || '').slice(0, 160),
    elements: items,
    text: bodyText,
  };
}"""


def _is_blocked_url(url: str) -> bool:
    if url.strip().lower() == "about:blank":
        return False
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return True
    if p.scheme in ("data", "blob"):
        return False
    if p.scheme not in ("http", "https"):
        return True
    host = (p.hostname or "").strip().lower()
    if not host or host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".lan")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return True
    except ValueError:
        pass
    return False


def _is_crash_error(exc: Exception | str) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in (
        "page crashed", "target closed", "has been closed", "browser closed",
        "crashed", "connection closed", "broken pipe", "protocol error",
    ))


def _snapshot(context, page, *, http_status: int | None = None, take_shot: bool = True) -> dict:
    try:
        data = page.evaluate(EXTRACT_JS)
    except Exception:
        data = {"url": page.url if not page.is_closed() else "", "title": "", "elements": [], "text": ""}
    tabs = []
    for i, pg in enumerate(context.pages):
        try:
            tabs.append({"index": i, "url": pg.url[:160], "title": (pg.title() or "")[:80], "active": pg == page})
        except Exception:
            tabs.append({"index": i, "url": "", "title": "", "active": pg == page})
    data["tabs"] = tabs
    if http_status is not None:
        data["http_status"] = http_status
    if take_shot:
        try:
            DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(DOWNLOADS_DIR / "_latest.jpg"), type="jpeg", quality=72, full_page=False)
            data["has_screenshot"] = True
        except Exception:
            data["has_screenshot"] = False
    return data


def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    headless = os.environ.get("MIA_BROWSER_HEADLESS", "1") != "0"

    with sync_playwright() as pw:
        downloads_log: list[dict] = []
        crashed_pages: set[int] = set()
        context = None
        page = None

        def _attach_page(pg):
            pid = id(pg)
            pg.on("crash", lambda: crashed_pages.add(pid))
            pg.on("close", lambda: crashed_pages.add(pid))

            def _on_dl(dl):
                try:
                    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", dl.suggested_filename or "download")[:120]
                    dest = DOWNLOADS_DIR / safe
                    dl.save_as(str(dest))
                    downloads_log.append({"name": safe, "size": dest.stat().st_size})
                except Exception:
                    pass
            pg.on("download", _on_dl)

        def _launch_context():
            nonlocal context, page
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            crashed_pages.clear()
            context = pw.chromium.launch_persistent_context(
                str(PROFILE_DIR),
                headless=headless,
                accept_downloads=True,
                viewport={"width": 1280, "height": 800},
                args=CHROMIUM_ARGS,
            )

            def _route_guard(route):
                if _is_blocked_url(route.request.url):
                    route.abort("blockedbyclient")
                else:
                    route.continue_()

            context.route("**/*", _route_guard)
            for existing in context.pages:
                _attach_page(existing)
            page = context.pages[0] if context.pages else context.new_page()
            if id(page) not in {id(p) for p in context.pages}:
                _attach_page(page)
            else:
                _attach_page(page)

        def _page_dead(pg) -> bool:
            if pg is None:
                return True
            if id(pg) in crashed_pages:
                return True
            try:
                return pg.is_closed()
            except Exception:
                return True

        def _ensure_live_page(force_new: bool = False):
            nonlocal context, page
            if context is None:
                _launch_context()
                return page
            if force_new or _page_dead(page):
                old = page
                try:
                    fresh = context.new_page()
                    _attach_page(fresh)
                    page = fresh
                    if old is not None and not old.is_closed():
                        try:
                            old.close()
                        except Exception:
                            pass
                except Exception:
                    _launch_context()
            return page

        def _run_action(req: dict) -> tuple[dict, int | None]:
            nonlocal context, page
            action = req.get("action", "")
            http_status: int | None = None

            if action == "restart":
                _launch_context()
                return _snapshot(context, page, take_shot=False), None

            if action == "reset":
                pg = _ensure_live_page(force_new=True)
                try:
                    pg.goto("about:blank", wait_until="domcontentloaded", timeout=10000)
                except Exception:
                    _launch_context()
                return _snapshot(context, page, take_shot=True), None

            pg = _ensure_live_page()

            if action == "open":
                url = str(req.get("url", "")).strip()
                if url.lower() == "about:blank":
                    pg = _ensure_live_page(force_new=True)
                    pg.goto("about:blank", wait_until="domcontentloaded", timeout=10000)
                    return _snapshot(context, page, take_shot=True), None
                if _is_blocked_url(url):
                    raise ValueError("URL bloquée par la politique réseau")
                resp = pg.goto(url, wait_until="domcontentloaded", timeout=25000)
                http_status = resp.status if resp else None
                pg.wait_for_timeout(450)
            elif action == "click":
                ref = req["element"]
                pg.locator(f'[data-mia-ref="{ref}"]').first.click(timeout=10000)
                pg.wait_for_timeout(450)
            elif action == "fill":
                ref = req["element"]
                val = req.get("texte", "")
                pg.locator(f'[data-mia-ref="{ref}"]').first.fill(val, timeout=10000)
            elif action == "select":
                ref = req["element"]
                val = req.get("valeur", "")
                pg.locator(f'[data-mia-ref="{ref}"]').first.select_option(val, timeout=10000)
            elif action == "scroll":
                direction = req.get("direction", "down")
                delta = -600 if direction == "up" else 600
                pg.mouse.wheel(0, delta)
                pg.wait_for_timeout(300)
            elif action == "wait":
                ms = min(5000, max(200, int(req.get("ms", 1200))))
                pg.wait_for_timeout(ms)
            elif action == "back":
                resp = pg.go_back(wait_until="domcontentloaded", timeout=15000)
                http_status = resp.status if resp else None
                pg.wait_for_timeout(300)
            elif action == "new_tab":
                live_pages = [p for p in context.pages if not _page_dead(p)]
                if len(live_pages) >= MAX_TABS:
                    raise ValueError(f"Limite de {MAX_TABS} onglets atteinte")
                page = context.new_page()
                _attach_page(page)
                url = str(req.get("url") or "").strip()
                if url and url.lower() != "about:blank":
                    if _is_blocked_url(url):
                        raise ValueError("URL bloquée par la politique réseau")
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    http_status = resp.status if resp else None
            elif action == "switch_tab":
                idx = int(req.get("onglet", 0))
                if not (0 <= idx < len(context.pages)):
                    raise ValueError("Onglet introuvable")
                target = context.pages[idx]
                if _page_dead(target):
                    raise RuntimeError("Page crashed (onglet mort, utilise reset ou switch_tab)")
                page = target
                page.bring_to_front()
            elif action == "close_tab":
                if len(context.pages) > 1:
                    page.close()
                    page = context.pages[-1]
                    if _page_dead(page):
                        _ensure_live_page(force_new=True)
            elif action == "upload":
                ref = req["element"]
                fname = Path(req.get("fichier", "")).name
                fpath = UPLOADS_DIR / fname
                if not fpath.is_file():
                    raise ValueError("Fichier non autorisé ou introuvable")
                pg.locator(f'[data-mia-ref="{ref}"]').first.set_input_files(str(fpath), timeout=10000)
            elif action in ("tabs", "screenshot", "snapshot"):
                pass
            else:
                raise ValueError(f"Action inconnue : {action}")

            return _snapshot(context, page, http_status=http_status, take_shot=True), http_status

        _launch_context()
        print(json.dumps({"ready": True}), flush=True)

        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                action = req.get("action", "")
                if action == "close":
                    print(json.dumps({"ok": True, "closed": True}), flush=True)
                    break

                try:
                    snap, _ = _run_action(req)
                except Exception as exc:
                    if not _is_crash_error(exc):
                        raise
                    # Auto-recover crashed page/context without losing /profile cookies
                    recovered_ok = False
                    try:
                        _ensure_live_page(force_new=True)
                        if action in ("open", "new_tab"):
                            snap, _ = _run_action(req)
                            recovered_ok = True
                    except Exception:
                        try:
                            _launch_context()
                        except Exception:
                            pass
                    if not recovered_ok:
                        print(json.dumps({
                            "ok": False,
                            "error_kind": "recoverable",
                            "recovered": True,
                            "error": f"L'onglet Chromium a planté ({str(exc)[:180]}). Un nouvel onglet sain a été recréé automatiquement.",
                        }, ensure_ascii=False), flush=True)
                        continue

                snap["downloads"] = downloads_log[-10:]
                print(json.dumps({"ok": True, "snapshot": snap}, ensure_ascii=False), flush=True)
            except Exception as exc:
                kind = "recoverable" if (_is_crash_error(exc) or "timeout" in str(exc).lower()) else "error"
                print(json.dumps({"ok": False, "error_kind": kind, "error": str(exc)[:400]}, ensure_ascii=False), flush=True)

        if context is not None:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
