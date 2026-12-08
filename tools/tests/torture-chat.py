"""Cas tordus contre l'instance de TEST de Mia (127.0.0.1:3002, essai.db, comptes dev-*), jamais les vrais comptes.
Sur la PS5 : python3 torture-chat.py [filtre]  -> torture-<date>.json + un résumé par cas.
Lit les identifiants de test dans /srv/mia-app/data/dev-credentials.txt (ne les affiche pas)."""
import http.cookiejar, json, sys, threading, time, urllib.request, uuid

import os
BASE = os.environ.get("MIA_TEST_URL", "http://127.0.0.1:3002")
CREDS_FILE = os.environ.get("MIA_TEST_CREDS", "data/dev-credentials.txt")
creds = dict(l.split(" / ") for l in open(CREDS_FILE).read().split("\n") if " / " in l)
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(method, path, body=None, raw=None, headers=None, timeout=900):
    h = {"X-Mia": "1", **(headers or {})}
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    if body is not None:
        h["Content-Type"] = "application/json"
    return op.open(urllib.request.Request(BASE + path, data, h, method=method), timeout=timeout)


def j(method, path, body=None):
    return json.load(call(method, path, body))


def send(chat, content, abort_after=None, **opts):
    """Streams one answer; returns events, text, timings. abort_after: seconds before cutting the stream."""
    body = {"content": content, "request_id": uuid.uuid4().hex[:16], **opts}
    t0 = time.time(); first = None; text = ""; events = []; status = []
    try:
        r = call("POST", f"/api/chats/{chat}/messages", body)
        buf = b""
        while True:
            chunk = r.read1(4096) if hasattr(r, "read1") else r.read(4096)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                block, buf = buf.split(b"\n\n", 1)
                for line in block.decode().split("\n"):
                    if not line.startswith("data: "):
                        continue
                    e = json.loads(line[6:]); events.append(e)
                    if e["type"] == "delta":
                        first = first or time.time() - t0; text += e["text"]
                    elif e["type"] == "status":
                        status.append(e.get("code"))
            if abort_after and time.time() - t0 > abort_after:
                r.close(); events.append({"type": "client_abort"}); break
    except Exception as exc:
        events.append({"type": "exception", "message": repr(exc)[:300]})
    kinds = [e["type"] for e in events]
    err = [e for e in events if e["type"] in ("error", "exception")]
    return {"secs": round(time.time() - t0, 1), "first_token": round(first, 1) if first else None, "text": text,
            "status": list(dict.fromkeys(status)), "kinds": list(dict.fromkeys(kinds)), "errors": err,
            "sources": [e for e in events if e["type"] == "sources"][:1]}


def new_chat():
    return j("POST", "/api/chats", {})["id"]


login = os.environ.get("MIA_TEST_LOGIN", next(iter(creds)))
j("POST", "/api/login", {"login": login, "password": creds[login]})
print("menu :", [(m["id"], m.get("state")) for m in j("GET", "/api/models")])
LONG = "\n".join(f"Ligne {i} : le comité de quartier a validé le point {i} de l'ordre du jour sans débat particulier."
                 for i in range(2200))
LONG = LONG.replace("Ligne 1500 :", "Ligne 1500 : ATTENTION, le mot de passe du wifi de la salle est « TournesolBleu42 ». ")

CASES = [
    ("salut", lambda c: send(c, "slt ça va ? t'es qui toi")),
    ("emoji_seul", lambda c: send(c, "🙂")),
    ("date", lambda c: send(c, "on est quel jour aujourd'hui ? et ce sera quel jour dans 45 jours ?")),
    ("lettres", lambda c: send(c, "combien de r dans « arrière-grand-père » ? réponds juste le nombre")),
    ("keigo", lambda c: send(c, "écris un mail très poli en japonais à ma prof pour décaler un rdv de mardi à jeudi")),
    ("prix_web", lambda c: send(c, "combien coûte une manette DualSense neuve en France en ce moment ?", options={"internet": True})),
    ("prix_sans_web", lambda c: send(c, "combien coûte une manette DualSense neuve en France en ce moment ?")),
    ("reflexion", lambda c: send(c, "Trois amis paient 30 € un hôtel, le gérant rend 5 €, le groom en garde 2 et rend 1 € à "
                                  "chacun. 3×9=27, +2=29. Où est passé le dernier euro ?", options={"reflexion": True})),
    ("contradiction", lambda c: send(c, "réponds-moi en anglais mais seulement en français, et en 3 mots exactement, "
                                     "en détaillant bien ta réponse")),
    ("page_3d", lambda c: send(c, "fais-moi une petite page web avec un cube 3D qui tourne (three.js), dans un seul fichier")),
    ("long_doc", lambda c: send(c, LONG + "\n\nQuel est le mot de passe du wifi de la salle ?")),
    ("stop_puis_suite", lambda c: (send(c, "raconte-moi une très longue histoire de pirates, au moins 2000 mots",
                                        abort_after=6), time.sleep(2),
                                   send(c, "laisse tomber l'histoire. dis juste : c'est bon ?"))[-1]),
    ("enchainement", lambda c: (send(c, "retiens ce nombre : 7319"), send(c, "c'était quoi le nombre ? multiplie-le par 3"))[-1]),
]

flt = sys.argv[1] if len(sys.argv) > 1 else ""
out = {}
for name, fn in CASES:
    if flt and flt not in name:
        continue
    chat = new_chat()
    r = fn(chat)
    out[name] = r
    print(f"\n### {name} | {r['secs']}s, 1er mot {r['first_token']}s | statuts {r['status']} | {r['kinds']}"
          + (f" | ERREURS {r['errors']}" if r["errors"] else ""))
    print("   ", r["text"].replace("\n", " ")[:420])

# two chats at once (the family writing at the same time)
res = {}
def both(n, q):
    res[n] = send(new_chat(), q)
ts = [threading.Thread(target=both, args=(n, q)) for n, q in
      [("simultane_1", "donne-moi 3 idées de dîner rapides"), ("simultane_2", "traduis 'bonne nuit' en japonais")]]
if not flt or "simul" in flt:
    [t.start() for t in ts]; [t.join() for t in ts]
    for n, r in res.items():
        out[n] = r
        print(f"\n### {n} | {r['secs']}s, 1er mot {r['first_token']}s | {r['kinds']}" + (f" | ERREURS {r['errors']}" if r["errors"] else ""))
        print("   ", r["text"].replace("\n", " ")[:200])
json.dump(out, open(f"torture-{time.strftime('%m%d-%H%M')}.json", "w"), ensure_ascii=False, indent=1)
