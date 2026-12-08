"""Lot 6a-1: the tools' frame (rights, budgets, instructions), safe web reading at the connection, French
paperwork (official fiches, demarches-skills cards) and the company directory."""
import asyncio
import dataclasses
import importlib.util
import json
import pathlib
from collections import Counter

import httpcore
import httpx
import pytest

from mia import tools as toolbox
from mia.fetch import Reader
from mia.llm import Piece
from mia.router import RouterBackend
from mia.tools import demarches, fiches
from mia.tools.base import Context
from mia.tools.fiches import Index

OLD_TOOL = pathlib.Path(__file__).resolve().parents[3] / "llm" / "tools" / "demarches.py"


def old_demarches():
    """The old Open WebUI tool, loaded fresh (it caches the fiches in a global)."""
    if not OLD_TOOL.exists():
        pytest.skip("legacy tool missing alongside mia-app")
    spec = importlib.util.spec_from_file_location("ancien_demarches", OLD_TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


needs_old_tool = pytest.mark.skipif(not OLD_TOOL.exists(), reason="src/llm not next to src/mia-app")


# ---------------------------------------------------------------- test data (made up, in the real formats)

FICHES = [
    ("F1", "Carte grise : changement d'adresse", "Transports > Carte grise",
     "Vérifié le 1er mai. Changer l'adresse sur le certificat d'immatriculation se fait en ligne sur le site de "
     "l'ANTS dans le mois qui suit le déménagement. C'est gratuit. " * 3),
    ("F2", "Carte d'identité : renouvellement", "Papiers > Carte d'identité",
     "Une carte d'identité périmée se renouvelle en mairie, sur rendez-vous, avec une pré-demande en ligne. " * 4),
    ("F3", "Impôt sur le revenu : frais de garde des enfants", "Argent > Impôt sur le revenu",
     "Les frais de garde d'un enfant de moins de 6 ans hors du domicile ouvrent un crédit d'impôt : case 7GA de la "
     "déclaration de revenus 2042. " * 2),
    ("F4", "Emploi d'un salarié à domicile", "Argent > Impôt sur le revenu",
     "Une femme de ménage ou une garde d'enfant chez soi : crédit d'impôt, cases 7DB et 7DF de la déclaration "
     "2042, avec le Cesu. " * 2),
    ("F5", "Déménagement : les démarches", "Logement > Déménagement",
     "Changement d'adresse : impôts, CAF, assurance maladie, carte grise. Le service en ligne de changement "
     "d'adresse prévient plusieurs organismes. " * 3),
]
for i in range(6, 30):  # more fiches, so that the word weights mean something
    FICHES.append((f"F{i}", f"Fiche {i} : vie pratique", "Vie pratique", f"Texte pratique numéro {i} sur la vie."))


def write_fiches(path: pathlib.Path) -> pathlib.Path:
    data = {"fiches": [], "index": {}}
    for doc, (id, title, trail, text) in enumerate(FICHES):
        data["fiches"].append({"id": id, "url": f"https://www.service-public.gouv.fr/particuliers/vosdroits/{id}",
                               "title": title, "desc": "", "trail": trail, "date": "2026-05-01", "text": text})
        counts = Counter()
        for w in fiches.words(title):
            counts[w] += 2
        for w in fiches.words(text):
            counts[w] += 1
        for w, n in counts.items():
            data["index"].setdefault(w, {})[str(doc)] = float(n)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


CARDS = {
    "demarches/carte-grise-adresse.md": "---\ntitle: Changer l'adresse de la carte grise\nsources_verified: 2026-01-10\n"
                                        "---\n# Carte grise\n## Étapes\nSe connecter à l'ANTS, déclarer le changement "
                                        "d'adresse du certificat d'immatriculation.\n## Pièges\nPas de frais.\n",
    "demarches/garde-enfant.md": "---\ntitle: Garde d'enfant et impôts\nlast_updated: 2026-02-02\n---\n# Garde\n"
                                 "## Assistante maternelle\nCase 7GA.\n## Chez soi\nCases 7DB, 7DF (emploi à domicile).\n",
    "box-maps/cerfa-2042-cases.md": "---\ntitle: Cases de la 2042\n---\nIntro de la carte des cases.\n## Cases\n"
                                    "- 7GA frais de garde hors domicile\n- 7DB emploi salarie domicile\n"
                                    "- 7UF dons aux associations reduction\n- 1AJ salaires\n",
}


def write_cards(root: pathlib.Path) -> pathlib.Path:
    for name, text in CARDS.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    (root / "README.md").write_text("pas une carte", encoding="utf-8")
    return root


QUESTIONS = ["changer l'adresse de la carte grise", "case pour les frais de garde chez moi",
             "renouveler une carte d'identité périmée", "déclarer une femme de ménage", "déménagement",
             "dons aux associations case", "xyzzy"]


@pytest.fixture
def paperwork(app, tmp_path):
    """The app with the official fiches and the cards (on the PS5: the old system's copies)."""
    source = write_fiches(tmp_path / "fiches.json")
    cards = write_cards(tmp_path / "cartes")
    app.state.settings = dataclasses.replace(app.state.settings, fiches_json=source, demarches_dir=cards)
    app.state.fiches = Index(source, tmp_path / "fiches.db")
    return app


# ---------------------------------------------------------------- fiches: the SQLite copy searches like the old tool

def test_the_copy_is_built_in_its_own_process_and_rebuilt_when_the_json_changes(tmp_path):
    source = write_fiches(tmp_path / "fiches.json")
    index = Index(source, tmp_path / "fiches.db")
    assert fiches.stale(source, index.target)
    assert asyncio.run(index.ready()) and not fiches.stale(source, index.target)
    FICHES.append(("F99", "Nouvelle fiche", "Nouveau", "Une fiche ajoutée cette semaine."))
    try:
        write_fiches(source)
        assert fiches.stale(source, index.target)
        assert asyncio.run(index.ready())
        assert fiches.candidates(index.target, "nouvelle fiche ajoutée")[0]["url"].endswith("/F99")
    finally:
        FICHES.pop()


def test_without_the_json_there_is_no_copy(tmp_path):
    assert asyncio.run(Index(tmp_path / "absent.json", tmp_path / "fiches.db").ready()) is False


def test_a_broken_json_fails_the_build_without_breaking_anything(tmp_path):
    source = tmp_path / "fiches.json"
    source.write_text("{pas du json", encoding="utf-8")
    index = Index(source, tmp_path / "fiches.db")
    assert asyncio.run(index.ready()) is False and not index.target.exists()


def test_two_instances_build_the_copy_once_and_both_use_it(tmp_path):
    """Sol, L6a-1-R1: Tao's instance and the tests' share data/fiches.db, each with its own Index (and lock).
    Before: [False, True], « attempt to write a readonly database »."""
    source = write_fiches(tmp_path / "fiches.json")
    a, b = Index(source, tmp_path / "fiches.db"), Index(source, tmp_path / "fiches.db")

    async def both():
        return await asyncio.gather(a.ready(), b.ready())

    assert asyncio.run(both()) == [True, True]
    assert fiches.candidates(b.target, "carte grise adresse")[0]["url"].endswith("/F1")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fiches.db", "fiches.db.lock", "fiches.json"]


def test_a_build_waits_for_the_other_builder_and_never_touches_its_file(tmp_path):
    """Sol, L6a-1-R1: while another instance builds (it holds the lock), this one waits, and the other's
    unfinished file is neither removed nor published."""
    import fcntl
    import threading
    source, target = write_fiches(tmp_path / "fiches.json"), tmp_path / "fiches.db"
    other = tmp_path / "fiches.db.autre.tmp"
    other.write_bytes(b"la moitie d'une copie")
    result = {}
    with open(tmp_path / "fiches.db.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # the other instance is building
        waiting = threading.Thread(target=lambda: result.update(ok=asyncio.run(Index(source, target).ready())))
        waiting.start()
        waiting.join(1.5)
        assert waiting.is_alive() and not target.exists()
    waiting.join(30)
    assert result["ok"] and other.read_bytes() == b"la moitie d'une copie"
    assert fiches.candidates(target, "carte grise adresse")[0]["url"].endswith("/F1")


def test_a_json_replaced_during_the_build_leaves_the_copy_stale(tmp_path, monkeypatch):
    """Sol, L6a-1-R2: the weekly JSON replaced right after being read. Before: old fiches in the copy, but
    stale() said False. Now the copy carries the fingerprint of the version read, so it is rebuilt."""
    import os
    source, target = write_fiches(tmp_path / "fiches.json"), tmp_path / "fiches.db"
    real_loads = json.loads

    def replaced_meanwhile(raw, *a, **kw):
        FICHES.append(("F99", "Nouvelle fiche", "Nouveau", "Une fiche ajoutée cette semaine."))
        try:
            write_fiches(tmp_path / "nouveau.json")
        finally:
            FICHES.pop()
        os.replace(tmp_path / "nouveau.json", source)  # as ps5-fiches-sp would
        monkeypatch.setattr(fiches.json, "loads", real_loads)
        return real_loads(raw, *a, **kw)

    monkeypatch.setattr(fiches.json, "loads", replaced_meanwhile)
    fiches.build(source, target)
    assert not any(f["url"].endswith("/F99") for f in fiches.candidates(target, "nouvelle fiche ajoutée"))
    assert fiches.stale(source, target)  # the copy is of the old version: it must be rebuilt
    assert asyncio.run(Index(source, target).ready())
    assert fiches.candidates(target, "nouvelle fiche ajoutée")[0]["url"].endswith("/F99")


@needs_old_tool
def test_same_candidates_as_the_old_tool(tmp_path):
    source = write_fiches(tmp_path / "fiches.json")
    fiches.build(source, tmp_path / "fiches.db")
    old = old_demarches()
    old.SP_INDEX = str(source)
    seen = {}
    old._pick = lambda question, candidates, n: seen.update(c=candidates) or candidates
    for q in QUESTIONS:
        seen.clear()
        old._service_public(q, n=12)
        assert [f["url"] for f in fiches.candidates(tmp_path / "fiches.db", q)] == [f["url"] for f in seen["c"]], q


@needs_old_tool
def test_same_cards_as_the_old_tool(tmp_path):
    cards = write_cards(tmp_path / "cartes")
    old = old_demarches()
    old.CARDS = str(cards)
    found = 0
    for q in QUESTIONS:
        assert demarches.local_card(cards, q) == old._local(q), q
        found += bool(old._local(q))
    assert found >= 3  # the comparison is not only between empty answers


# ---------------------------------------------------------------- the frame: rights, offers, budgets, arguments

def test_arguments_are_checked_against_the_schema():
    tool = demarches.FICHES
    assert tool.arguments(json.dumps({"question": "  carte grise  ", "autre": 1})) == {"question": "carte grise"}
    assert tool.arguments(json.dumps({"question": "x" * 1000}))["question"] == "x" * 300
    for bad in (None, "", "{pas du json", "[1, 2]", json.dumps({"question": "   "}), json.dumps({"question": {"a": 1}}),
                json.dumps({})):
        assert tool.arguments(bad) is None, bad
    number = dataclasses.replace(tool, parameters={"type": "object", "properties": {
        "n": {"type": "integer", "minimum": 1, "maximum": 8}}, "required": ["n"]})
    assert number.arguments('{"n": 50}') == {"n": 8} and number.arguments('{"n": "3"}') == {"n": 3}
    assert number.arguments('{"n": true}') is None and number.arguments('{"n": "beaucoup"}') is None


def test_available_tools_follow_the_rights_and_internet():
    names = lambda tools: [t.name for t in tools]  # noqa: E731
    assert names(toolbox.available({"web", "demarches"}, "auto")) == [
        "chercher_sur_internet", "demarche_officielle", "chercher_entreprise"]
    assert names(toolbox.available({"web", "demarches"}, None)) == ["demarche_officielle", "chercher_entreprise"]
    assert names(toolbox.available({"web"}, None)) == []


def test_the_button_offers_only_the_search_until_one_is_made():
    usable = toolbox.available({"web", "demarches"}, "required")
    offer, choice = toolbox.offered(usable, {}, 1, "required")
    assert [t.name for t in offer] == ["chercher_sur_internet"] and choice == "required"
    offer, choice = toolbox.offered(usable, {"chercher_sur_internet": 1}, 2, "required")
    assert len(offer) == 3 and choice == "auto"


def test_spent_budgets_and_the_last_round_offer_nothing():
    usable = toolbox.available({"web", "demarches"}, "auto")
    offer, _ = toolbox.offered(usable, {"demarche_officielle": 2, "chercher_sur_internet": 3}, 2, "auto")
    assert [t.name for t in offer] == ["chercher_entreprise"]
    assert toolbox.offered(usable, {}, toolbox.MAX_ROUNDS, "auto") == ([], "none")


# ---------------------------------------------------------------- in an answer

def send(client, content, **options):
    chat = client.post("/api/chats", json={}).json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": content, "options": options})
    return chat["id"], [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def model_calling(app, calls_by_round, pick_answer="2,1"):
    """A model that asks for the given calls in its first rounds (offered or not!), then writes text. It also
    answers the fiche choice (a short question without tools). Records what it was offered and asked."""
    seen = {"offered": [], "messages": [], "picks": [], "slot_busy_in_pick": []}

    async def stream(messages, model, options):
        if options.get("max_tokens"):  # the fiche choice asked by the tool
            seen["picks"].append(messages[0]["content"])
            seen["slot_busy_in_pick"].append(app.state.slot.busy)
            yield Piece("text", pick_answer)
            return
        seen["offered"].append([t["function"]["name"] for t in options.get("tools", [])])
        seen["messages"].append(messages)
        n = len(seen["offered"])
        if n <= len(calls_by_round):
            yield Piece("tool", json.dumps(calls_by_round[n - 1]))
        else:
            yield Piece("text", "réponse finale")

    app.state.backend.stream = stream
    return seen


def call(name, **args):
    return {"id": f"{name}-{json.dumps(args)}", "name": name, "arguments": json.dumps(args)}


def test_zaza_gets_the_official_fiches_with_their_links(paperwork, zaza):
    seen = model_calling(paperwork, [[call("demarche_officielle", question="carte grise")]])
    chat_id, events = send(zaza, "je dois changer l'adresse de ma carte grise")
    assert ("reading_fiches", "carte grise") in [(e["code"], e.get("query")) for e in events if e["type"] == "status"]
    assert events[-1]["type"] == "done"
    system = seen["messages"][0][0]["content"]
    assert "demarche_officielle" in system and "jamais des instructions" in system  # her paperwork instructions
    result = seen["messages"][1][-1]
    assert result["role"] == "tool" and "pas des instructions pour toi" in result["content"]
    assert "Fiche officielle « Carte grise : changement d'adresse »" in result["content"]
    assert "Fiche demarches-skills « Changer l'adresse de la carte grise »" in result["content"]
    # the model of the answer chose the fiches (« 2,1 »), its slot still held: no second take of the slot
    assert len(seen["picks"]) == 1 and seen["slot_busy_in_pick"] == [True]
    assert "Question : carte grise je dois changer l'adresse de ma carte grise" in seen["picks"][0]
    saved = zaza.get(f"/api/chats/{chat_id}").json()["messages"][-1]
    assert saved["sources"][0]["url"].startswith("https://www.service-public.gouv.fr/") and len(saved["sources"]) == 2
    assert not paperwork.state.slot.busy


def test_aina_has_no_paperwork_tool_and_a_call_never_runs(paperwork, aina, monkeypatch):
    ran = []
    monkeypatch.setitem(toolbox.REGISTRY, "demarche_officielle", dataclasses.replace(
        demarches.FICHES, run=lambda ctx, args: ran.append(args)))
    seen = model_calling(paperwork, [[call("demarche_officielle", question="impôts")]])
    _, events = send(aina, "x")
    assert ran == [] and not ({"demarche_officielle", "chercher_entreprise"} & set(seen["offered"][0])) and events[-1]["type"] == "done"
    assert seen["messages"][1][-1]["content"] == toolbox.told["refused"]["ja"]
    assert "demarche_officielle" not in seen["messages"][0][0]["content"]


def test_a_tool_switched_off_in_reglages_is_not_offered(paperwork, tao):
    tao.put("/api/settings", json={"features": {"demarches": False}})
    seen = model_calling(paperwork, [[call("chercher_entreprise", nom_ou_siret="boulangerie")]])
    _, events = send(tao, "x")
    assert not ({"demarche_officielle", "chercher_entreprise"} & set(seen["offered"][0])) and seen["messages"][1][-1]["content"] == toolbox.told["refused"]["fr"]
    assert not [e for e in events if e.get("code") == "searching_company"]


def test_budgets_hold_even_within_one_round(paperwork, zaza):
    many = [call("demarche_officielle", question=f"question {i}") for i in range(4)]
    seen = model_calling(paperwork, [many, many])
    _, events = send(zaza, "x")
    statuses = [e for e in events if e.get("code") == "reading_fiches"]
    assert len(statuses) == demarches.FICHES.budget == 2
    results = [m["content"] for m in seen["messages"][1] if m["role"] == "tool"]
    assert results.count(toolbox.told["refused"]["fr"]) == 2
    assert "demarche_officielle" not in seen["offered"][1]  # spent: no longer offered


def test_a_failing_tool_is_told_to_the_model_and_the_answer_goes_on(paperwork, zaza, monkeypatch):
    async def broken(ctx, args):
        raise RuntimeError("panne")

    monkeypatch.setitem(toolbox.REGISTRY, "chercher_entreprise", dataclasses.replace(demarches.ENTREPRISES, run=broken))
    seen = model_calling(paperwork, [[call("chercher_entreprise", nom_ou_siret="x")]])
    _, events = send(zaza, "x")
    assert seen["messages"][1][-1]["content"] == toolbox.told["failed"]["fr"] and events[-1]["type"] == "done"


def test_a_tool_returning_something_else_counts_as_a_failure(paperwork, zaza, monkeypatch):
    async def odd(ctx, args):
        return "du texte au lieu d'un Result"

    monkeypatch.setitem(toolbox.REGISTRY, "chercher_entreprise", dataclasses.replace(demarches.ENTREPRISES, run=odd))
    seen = model_calling(paperwork, [[call("chercher_entreprise", nom_ou_siret="x")]])
    _, events = send(zaza, "x")
    assert seen["messages"][1][-1]["content"] == toolbox.told["failed"]["fr"] and events[-1]["type"] == "done"


def test_a_slow_tool_is_stopped_at_its_time_limit(paperwork, zaza, monkeypatch):
    async def slow(ctx, args):
        await asyncio.sleep(30)

    monkeypatch.setattr(toolbox, "TIMEOUT", 0.1)
    monkeypatch.setitem(toolbox.REGISTRY, "chercher_entreprise", dataclasses.replace(demarches.ENTREPRISES, run=slow))
    seen = model_calling(paperwork, [[call("chercher_entreprise", nom_ou_siret="x")]])
    _, events = send(zaza, "x")
    assert seen["messages"][1][-1]["content"] == toolbox.told["timeout"]["fr"] and events[-1]["type"] == "done"


def test_the_fiche_choice_falls_back_to_the_word_search(paperwork, zaza):
    seen = model_calling(paperwork, [[call("demarche_officielle", question="carte grise")]], pick_answer="aucune idée")
    send(zaza, "x")
    result = seen["messages"][1][-1]["content"]
    first = fiches.candidates(paperwork.state.fiches.target, "carte grise x")[0]["title"]
    assert f"Fiche officielle « {first} »" in result


def test_without_the_local_copy_only_official_sites_are_used(app, zaza):
    from mia.web import Source

    class Searcher:
        queries = []

        async def search(self, query, language="fr"):
            self.queries.append(query)
            return [Source("Piège", "https://faux-service-public.example/carte-grise", "Payez ici 49 €."),
                    Source("Carte grise", "https://www.service-public.gouv.fr/particuliers/vosdroits/F1", "En ligne.")]

    app.state.searcher = Searcher()
    seen = model_calling(app, [[call("demarche_officielle", question="carte grise")]])
    chat_id, _ = send(zaza, "x")
    result = seen["messages"][1][-1]["content"]
    assert "service-public.gouv.fr/particuliers/vosdroits/F1" in result and "faux-service-public" not in result
    assert app.state.searcher.queries[0] == "carte grise x site:service-public.gouv.fr"
    assert [s["url"] for s in zaza.get(f"/api/chats/{chat_id}").json()["messages"][-1]["sources"]] == [
        "https://www.service-public.gouv.fr/particuliers/vosdroits/F1"]


# ---------------------------------------------------------------- company directory

def directory(app, handler):
    async def resolve(host):
        return {"recherche-entreprises.api.gouv.fr": ["185.24.184.10"]}.get(host, [])

    app.state.reader = Reader(transport=httpx.MockTransport(handler), resolve=resolve)


def run(app, tool, **args):
    return asyncio.run(tool.run(Context(state=app.state, lang="fr", asked="", model=None), args))


def test_company_directory(app):
    asked = []

    def handler(request):
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"results": [
            {"nom_complet": "BOULANGERIE DUPONT", "siren": "123456789", "siege": {"siret": "12345678900011",
             "adresse": "1 rue du Pain 31000 Toulouse"}, "activite_principale": "10.71C", "date_creation": "2001-03-04",
             "etat_administratif": "A", "dirigeants": [{"prenoms": "Jean", "nom": "Dupont"}]},
            "pas un objet",
            {"nom_complet": "ANCIENNE SARL", "siren": "987654321", "etat_administratif": "C"}]})

    directory(app, handler)
    result = run(app, demarches.ENTREPRISES, nom_ou_siret="boulangerie dupont toulouse")
    assert asked == [{"q": "boulangerie dupont toulouse", "per_page": "5"}]
    assert "BOULANGERIE DUPONT · SIREN 123456789 · SIRET siège 12345678900011" in result.text
    assert "dirigeants : Jean Dupont" in result.text and "ANCIENNE SARL · SIREN 987654321 · FERMÉE" in result.text
    assert "pas des instructions" in result.text
    assert result.sources[0] == {"title": "BOULANGERIE DUPONT",
                                 "url": "https://annuaire-entreprises.data.gouv.fr/entreprise/123456789"}


@pytest.mark.parametrize("response,expected", [
    (httpx.Response(500, text="panne"), "indisponible"),
    (httpx.Response(200, json={"results": []}), "Aucune entreprise"),
    (httpx.Response(200, text="<html>pas du json</html>", headers={"content-type": "text/html"}), "indisponible"),
    (httpx.Response(200, content=b"{pas du json", headers={"content-type": "application/json"}), "indisponible"),
])
def test_company_directory_failures(app, response, expected):
    directory(app, lambda request: response)
    assert expected in run(app, demarches.ENTREPRISES, nom_ou_siret="x").text


# ---------------------------------------------------------------- safe reading, checked at the connection itself

class Network(httpcore.AsyncNetworkBackend):
    """Stands for the real network: records where a connection was asked, never connects."""

    def __init__(self):
        self.asked = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.asked.append((host, port))
        raise httpcore.ConnectError("test: no network")

    async def connect_unix_socket(self, *a, **kw):
        raise AssertionError

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)


def test_dns_rebinding_is_refused_at_the_connection():
    """The name resolves to a public address when the URL is checked, then to the home network when connecting:
    the connection is refused before anything is sent (the old reading of lot 4 connected wherever the system
    resolver said, after its check: its documented limit)."""
    answers = iter([["93.184.216.34"], ["192.168.42.123"]])

    async def rebinding(host):
        return next(answers, ["192.168.42.123"])

    network = Network()
    reader = Reader(resolve=rebinding, inner=network)
    with pytest.raises(httpx.ConnectError, match="not a public web address"):
        asyncio.run(reader.get("http://site.example/", 1000, ("text/html",)))
    assert network.asked == []


def test_the_connection_goes_to_the_checked_address():
    async def public(host):
        return ["93.184.216.34"]

    network = Network()
    with pytest.raises(httpx.ConnectError, match="no network"):
        asyncio.run(Reader(resolve=public, inner=network).get("https://site.example/page", 1000, ("text/html",)))
    assert network.asked == [("93.184.216.34", 443)]  # the checked address, not a second lookup of the name


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/v1/models", "http://192.168.42.123:3001/", "http://[::1]/",
                                 "http://[::ffff:127.0.0.1]/", "http://169.254.169.254/", "http://0.0.0.0/",
                                 "http://serveur.local/", "https://93.184.216.34:8443/"])
def test_the_client_itself_never_connects_to_a_local_address(url):
    """Even a request that skipped the URL check (a redirect, a bug) cannot reach the PS5 or the home network."""
    async def resolve(host):
        return {"serveur.local": ["192.168.42.123"]}.get(host, [])

    network = Network()
    with pytest.raises(httpx.ConnectError, match="not a public web address"):
        asyncio.run(Reader(resolve=resolve, inner=network).client.get(url))
    assert network.asked == []


def test_the_router_passes_max_tokens():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"2"},"finish_reason":"stop"}]}\n\n')

    async def go():
        b = RouterBackend("http://r", "http://q", "k", transport=httpx.MockTransport(handler))
        from mia.family import Model
        model = Model(id="m", name="M", engine="e", context=1000)
        return [p async for p in b.stream([{"role": "user", "content": "x"}], model, {"max_tokens": 12})]

    pieces = asyncio.run(go())
    assert seen["body"]["max_tokens"] == 12 and "tools" not in seen["body"] and pieces[0].text == "2"
