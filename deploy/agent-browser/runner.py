"""Trusted checker inside a disposable, networkless, memory-limited rootless container.

Only /work is mounted (read-only). No credentials, Mia data, host socket or home.
Test steps are data, not Python/JavaScript to evaluate.
"""
import base64
import functools
import http.server
import json
import sys
import threading
from playwright.sync_api import sync_playwright, expect


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(
    ("127.0.0.1", 0), functools.partial(Handler, directory="/work"))
threading.Thread(target=server.serve_forever, daemon=True).start()
origin = f"http://127.0.0.1:{server.server_port}"
request = json.load(sys.stdin)
steps = request.get("steps", [])[:12]
capture_screenshots = bool(request.get("capture_screenshots", True))
full_page = bool(request.get("full_page", False))
requested_viewports = request.get("viewports") or ["ordinateur", "mobile"]
all_viewports = [("ordinateur", 1280, 800), ("mobile", 390, 844)]
viewports = [v for v in all_viewports if v[0] in requested_viewports] or all_viewports[:1]

results = []
screenshots = {}
console_errors = []


def check(name, fn):
    try:
        fn()
        results.append({"name": name, "pass": True})
    except Exception as exc:
        results.append({"name": name, "pass": False, "error": str(exc)[:1200]})


def require(value, message):
    if not value:
        raise AssertionError(message)


def has_visible_content(page):
    """True if the page has visible text OR a rendered non-zero canvas/svg/img."""
    return page.evaluate("""() => {
        const text = (document.body && document.body.innerText || '').trim();
        if (text.length >= 10) return { ok: true, kind: 'text', chars: text.length };
        const visuals = Array.from(document.querySelectorAll('canvas, svg, img'));
        for (const el of visuals) {
            const r = el.getBoundingClientRect();
            const style = getComputedStyle(el);
            if (r.width >= 40 && r.height >= 40 && style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity || '1') > 0.05) {
                return { ok: true, kind: el.tagName.toLowerCase(), width: Math.round(r.width), height: Math.round(r.height) };
            }
        }
        return { ok: false, kind: 'empty', chars: text.length };
    }""")


def inspect_canvases(page):
    """Inspect visible <canvas> elements: dimensions + pixel variance (when readable)."""
    return page.evaluate("""() => {
        const canvases = Array.from(document.querySelectorAll('canvas'));
        const items = [];
        for (const c of canvases) {
            const r = c.getBoundingClientRect();
            const style = getComputedStyle(c);
            if (r.width < 40 || r.height < 40 || style.display === 'none' || style.visibility === 'hidden') continue;
            const entry = { width: Math.round(r.width), height: Math.round(r.height), readable: false, uniform: null };
            try {
                const probe = document.createElement('canvas');
                probe.width = 24; probe.height = 24;
                const ctx = probe.getContext('2d', { willReadFrequently: true });
                ctx.drawImage(c, 0, 0, 24, 24);
                const data = ctx.getImageData(0, 0, 24, 24).data;
                let nonZero = 0;
                const colors = new Set();
                for (let i = 0; i < data.length; i += 4) {
                    if (data[i+3] > 0) nonZero++;
                    colors.add((data[i] >> 4) + ',' + (data[i+1] >> 4) + ',' + (data[i+2] >> 4));
                }
                if (nonZero > 0) {
                    entry.readable = true;
                    entry.distinct_buckets = colors.size;
                    entry.uniform = colors.size <= 2;
                }
            } catch (_) {}
            items.push(entry);
        }
        return items;
    }""")


def wait_frames(page):
    try:
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    except Exception:
        pass
    page.wait_for_timeout(250)


with sync_playwright() as p:
    # Software WebGL (SwiftShader) so Three.js / 3D / WebGL canvases actually render in headless Chromium.
    browser = p.chromium.launch(args=[
        "--disable-dev-shm-usage",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-webgl",
        "--ignore-gpu-blocklist",
    ])
    for label, width, height in viewports:
        context = browser.new_context(viewport={"width": width, "height": height},
                                      service_workers="block", accept_downloads=False)
        errors, missing, blocked = [], [], []

        def route_request(route, blocked=blocked):
            if route.request.url.startswith(origin + "/") or route.request.url.startswith("data:") or route.request.url.startswith("blob:"):
                route.continue_()
            else:
                blocked.append(route.request.url[:200])
                route.abort()

        context.route("**/*", route_request)
        page = context.new_page()
        page.on("pageerror", lambda error, errors=errors: errors.append(str(error)[:600]))
        page.on("console", lambda msg, console_errors=console_errors: (
            console_errors.append(f"[{label}] {msg.text[:300]}") if msg.type == "error" and len(console_errors) < 12 else None
        ))
        page.on("response", lambda r, missing=missing: missing.append(r.url.removeprefix(origin))
                if r.status >= 400 else None)
        page.set_default_timeout(2500)
        check(label + " : ouverture", lambda: require(
            page.goto(origin + "/index.html", wait_until="load", timeout=10000).status == 200,
            "index.html introuvable"))
        wait_frames(page)
        check(label + " : titre", lambda: require(bool(page.title().strip()), "titre manquant"))

        def check_content():
            info = has_visible_content(page)
            require(info.get("ok"), "page vide (aucun texte ni canvas/svg visible)")

        check(label + " : contenu", check_content)
        for i, step in enumerate(steps):
            def action(step=step):
                op = step.get("action")
                selector = str(step.get("selector", ""))[:300]
                value = str(step.get("value", ""))[:1000]
                target = page.locator(selector) if selector else None
                if op == "click":
                    target.click()
                elif op == "fill":
                    target.fill(value)
                elif op == "press":
                    target.press(value)
                elif op == "reload":
                    page.reload(wait_until="load")
                    wait_frames(page)
                elif op == "wait":
                    ms = max(50, min(3000, int(value or "500")))
                    page.wait_for_timeout(ms)
                elif op == "expect_visible":
                    expect(target).to_be_visible(timeout=2500)
                elif op == "expect_text":
                    expect(target).to_contain_text(value, timeout=2500)
                elif op == "expect_count":
                    expect(target).to_have_count(int(value), timeout=2500)
                else:
                    raise ValueError("action de test inconnue")
            check(f"{label} : {step.get('name') or 'étape ' + str(i+1)}", action)

        wait_frames(page)
        check(label + " : largeur", lambda: require(page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"), "débordement horizontal"))
        check(label + " : JavaScript", lambda: require(not errors, "\n".join(errors)))
        check(label + " : fichiers", lambda: require(not missing, "fichiers absents : " + str(missing[:8])))
        check(label + " : autonome", lambda: require(not blocked, "dépendances extérieures : " + str(blocked[:5])))

        try:
            canvases = inspect_canvases(page)
            if canvases:
                uniform_only = [c for c in canvases if c.get("readable") and c.get("uniform")]
                if uniform_only:
                    results.append({
                        "name": f"{label} : rendu canvas",
                        "pass": False,
                        "error": f"canvas uniforme/vide détecté ({uniform_only[0]['width']}x{uniform_only[0]['height']}) ; inspecte visuellement la capture et vérifie le rendu WebGL/2D.",
                    })
                else:
                    results.append({"name": f"{label} : rendu canvas", "pass": True})
        except Exception:
            pass

        if capture_screenshots:
            try:
                raw = page.screenshot(type="jpeg", quality=68, full_page=full_page, timeout=8000)
                screenshots[label] = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
            except Exception as exc:
                results.append({"name": f"{label} : capture", "pass": False, "error": str(exc)[:300]})
        context.close()
    browser.close()

out = {
    "available": True,
    "passed": all(r["pass"] for r in results),
    "results": results,
}
if console_errors:
    out["console_errors"] = console_errors[:10]
if screenshots:
    out["screenshots"] = screenshots
print(json.dumps(out, ensure_ascii=False))
