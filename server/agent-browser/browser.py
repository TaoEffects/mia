"""Trusted checker inside a disposable, networkless, memory-limited rootless container.

Only /work is mounted (read-only). No credentials, Mia data, host socket or home.
Test steps are data, not Python/JavaScript to evaluate.
"""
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
results = []


def check(name, fn):
    try:
        fn()
        results.append({"name": name, "pass": True})
    except Exception as exc:
        results.append({"name": name, "pass": False, "error": str(exc)[:1200]})


def require(value, message):
    if not value:
        raise AssertionError(message)


with sync_playwright() as p:
    # The outer container provides isolation even when this browser sandbox is unavailable.
    browser = p.chromium.launch(args=["--disable-gpu", "--disable-dev-shm-usage"])
    for label, width, height in [("ordinateur", 1440, 900), ("mobile", 390, 844)]:
        context = browser.new_context(viewport={"width": width, "height": height},
                                      service_workers="block", accept_downloads=False)
        errors, missing, blocked = [], [], []
        def route_request(route):
            if route.request.url.startswith(origin + "/"):
                route.continue_()
            else:
                blocked.append(route.request.url[:200])
                route.abort()
        context.route("**/*", route_request)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)[:600]))
        page.on("response", lambda r: missing.append(r.url.removeprefix(origin))
                if r.status >= 400 else None)
        page.set_default_timeout(1800)
        check(label + " : ouverture", lambda: require(
            page.goto(origin + "/index.html", wait_until="load", timeout=10000).status == 200,
            "index.html introuvable"))
        page.wait_for_timeout(150)
        check(label + " : titre", lambda: require(bool(page.title().strip()), "titre manquant"))
        check(label + " : contenu", lambda: require(
            len(page.locator("body").inner_text().strip()) >= 10, "page vide"))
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
                elif op == "expect_visible":
                    expect(target).to_be_visible(timeout=1800)
                elif op == "expect_text":
                    expect(target).to_contain_text(value, timeout=1800)
                elif op == "expect_count":
                    expect(target).to_have_count(int(value), timeout=1800)
                else:
                    raise ValueError("action de test inconnue")
            check(f"{label} : {step.get('name') or 'étape ' + str(i+1)}", action)
        check(label + " : largeur", lambda: require(page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"), "débordement horizontal"))
        check(label + " : JavaScript", lambda: require(not errors, "\n".join(errors)))
        check(label + " : fichiers", lambda: require(not missing, "fichiers absents : " + str(missing[:8])))
        check(label + " : autonome", lambda: require(not blocked, "dépendances extérieures : " + str(blocked[:5])))
        context.close()
    browser.close()
print(json.dumps({"available": True, "passed": all(r["pass"] for r in results), "results": results},
                 ensure_ascii=False))
