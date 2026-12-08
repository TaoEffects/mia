"""Lot 2: what each person may have (famille.toml), their Réglages, the model menu and preloading."""
import json

import pytest

from mia.family import Family


def menu_ids(client):
    return [m["id"] for m in client.get("/api/settings").json()["menu"]]


def put(client, **patch):
    return client.put("/api/settings", json=patch)


def answer_text(response) -> str:
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    return "".join(e["text"] for e in events if e["type"] == "delta")


def test_defaults_follow_famille_toml(zaza, aina, tao):
    z = zaza.get("/api/settings").json()
    assert z["features"] == {"web": True, "pdf": True, "mail": True, "files": True, "photos": True, "demarches": True, "annonces": True, "lecture": True, "devis": True, "papiers": True}
    assert z["web_mode"] == "auto" and z["extra_models"] == [] and z["model"] == "mia-ou"
    assert [m["id"] for m in z["menu"]] == ["mia-ou", "mao"]
    a = aina.get("/api/settings").json()
    assert a["features"]["reflexion"] and a["features"]["images"] and a["web_mode"] == "button"
    assert "demarches" not in a["features"]  # French paperwork does not concern her (as in the old system)
    assert tao.get("/api/settings").json()["features"]["demarches"] is True
    assert [m["id"] for m in a["menu"]] == ["mia-ou", "mao", "mao-code", "images"]
    assert menu_ids(tao) == ["mia-ou", "mao", "mao-code", "images"]


def test_colours_come_with_the_account(zaza, tao):
    assert {k: zaza.get("/api/me").json()[k] for k in ("color", "fill", "on_color")} == \
        {"color": "#C8A97E", "fill": "#C8A97E", "on_color": "#3B2E1E"}
    assert tao.get("/api/me").json()["fill"] == "#7C4DEE"


def test_nobody_gets_what_they_may_not_have(zaza, aina):
    assert put(zaza, features={"reflexion": True}).status_code == 403
    assert put(zaza, features={"images": True}).status_code == 403
    assert put(zaza, model="images").status_code == 403
    assert put(zaza, model="mao-code").status_code == 403
    assert put(aina, extra_models={"ministral": True}).status_code == 403  # Tao's only
    assert put(aina, web_mode="toujours").status_code == 400
    assert put(aina, couleur="rouge").status_code == 422  # unknown setting


def test_switching_things_off_and_on(aina, zaza):
    r = put(aina, model="images")
    assert r.status_code == 200 and r.json()["model"] == "images"
    r = put(aina, features={"images": False}, web_mode="auto")
    assert r.json()["features"]["images"] is False and r.json()["web_mode"] == "auto"
    assert "images" not in [m["id"] for m in r.json()["menu"]]
    assert r.json()["model"] == "mia-ou"  # the chosen model left the menu: back to the first one
    assert aina.get("/api/settings").json()["web_mode"] == "auto"  # saved
    assert zaza.get("/api/settings").json()["web_mode"] == "auto"  # Zaza's own default, untouched
    assert put(aina, features={"images": True}).json()["features"]["images"] is True


def test_tao_switches_his_extra_models(tao):
    r = put(tao, extra_models={"ministral": False})
    assert [m["on"] for m in r.json()["extra_models"]] == [False, False, False]
    assert "ministral" not in menu_ids(tao)
    assert put(tao, model="ministral").status_code == 403
    assert put(tao, extra_models={"ministral": True}, model="ministral").json()["model"] == "ministral"


def test_messages_use_the_chosen_model_and_options(app, aina, zaza):
    chat = aina.post("/api/chats", json={}).json()
    send = lambda **body: aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", **body})  # noqa: E731
    assert answer_text(send()) == "Réponse simulée (le Mia.ou) : x"
    assert answer_text(send(model="mao", options={"internet": True, "reflexion": True})) == \
        "Réponse simulée (le Mao, internet, réflexion) [1 recherche(s)] : x"  # button on: it searched first
    drawn = send(model="images")  # the image model draws (lot 5b) instead of writing
    assert '"type": "files"' in drawn.text and app.state.painter.calls[-1] == ("x", 0)
    models = [m["model"] for m in aina.get(f"/api/chats/{chat['id']}").json()["messages"] if m["role"] == "assistant"]
    assert models == ["mia-ou", "mao", "images"]
    put(aina, model="mao-code")
    assert answer_text(send()) == "Réponse simulée (Mao code) : x"  # the menu's choice by default

    zchat = zaza.post("/api/chats", json={}).json()
    zsend = lambda **body: zaza.post(f"/api/chats/{zchat['id']}/messages", json={"content": "x", **body})  # noqa: E731
    assert answer_text(zsend()) == "Réponse simulée (le Mia.ou, internet) : x"  # automatic Internet
    assert zsend(options={"reflexion": True}).status_code == 403
    assert zsend(model="images").status_code == 403
    assert zsend(model="ministral").status_code == 403
    put(zaza, features={"web": False})
    assert answer_text(zsend()) == "Réponse simulée (le Mia.ou) : x"
    assert zsend(options={"internet": True}).status_code == 403
    assert len(zaza.get(f"/api/chats/{zchat['id']}").json()["messages"]) == 4  # refused ones left no trace


def test_waking_is_announced_only_when_the_model_sleeps(aina):
    chat = aina.post("/api/chats", json={}).json()

    def statuses():
        r = aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"})
        return [json.loads(l[6:]).get("code") for l in r.text.splitlines() if '"status"' in l]

    assert statuses() == ["waking"]
    assert statuses() == []


def test_famille_toml_mistakes_are_caught():
    base = {"models": {"a": {"name": "A", "engine": "e"}}, "defaults": {"models": ["a"]}}
    Family({**base, "people": {"x@example.org": {"color": "#000", "on_color": "#fff"}}})
    with pytest.raises(ValueError):
        Family({**base, "people": {"x@example.org": {"color": "#000", "on_color": "#fff", "features": ["teleportation"]}}})
    with pytest.raises(ValueError):
        Family({**base, "people": {"x@example.org": {"color": "#000", "on_color": "#fff", "models": ["b"]}}})
    with pytest.raises(ValueError):
        Family({"models": {"a": {"name": "A", "engine": "e", "kind": "son"}}})


def test_icons_only_display(zaza, aina):
    assert aina.get("/api/settings").json()["icons_only"] is False
    assert put(aina, icons_only=True).json()["icons_only"] is True
    assert aina.get("/api/settings").json()["icons_only"] is True
    assert zaza.get("/api/settings").json()["icons_only"] is False  # each person their own
    assert put(aina, icons_only="oui").status_code == 422


def test_extra_model_descriptions_follow_catalogue_even_when_off(app, tao):
    settings = put(tao, extra_models={"ministral": False}).json()
    extras = settings["extra_models"]
    person = app.state.family.person("tao@example.org")
    assert [m["id"] for m in extras] == list(person.extra_models)
    for extra in extras:
        model = app.state.family.models[extra["id"]]
        assert extra["about"] == model.about and extra["about"]
        assert extra["about_ja"] == model.about_ja and extra["about_ja"]
    assert extras[0]["on"] is False


def test_text_size_defaults_persistence_and_account_isolation(zaza, aina, tao):
    assert zaza.get('/api/settings').json()['text_size'] == 'grand'
    assert zaza.get('/api/me').json()['text_size'] == 'grand'
    assert aina.get('/api/me').json()['text_size'] == 'normal'
    for size in ('tres-grand', 'normal', 'grand'):
        assert put(zaza, text_size=size).json()['text_size'] == size
        assert zaza.get('/api/settings').json()['text_size'] == size
        # Bootstrap has the saved size before the chat's separate settings fetch.
        assert zaza.get('/api/me').json()['text_size'] == size
    assert put(tao, text_size='tres-grand').json()['text_size'] == 'tres-grand'
    assert aina.get('/api/settings').json()['text_size'] == 'normal'
    assert zaza.get('/api/settings').json()['text_size'] == 'grand'
    for invalid in ('huge', '', '23px'):
        assert put(zaza, text_size=invalid).status_code == 400
    assert put(zaza, text_size={}).status_code == 422
    assert zaza.get('/api/me').json()['text_size'] == 'grand'


def test_family_text_size_validation_and_defaults():
    base = {'defaults': {'text_size': 'grand'}, 'people': {
        'x@example.org': {'color': '#000', 'on_color': '#fff'},
        'y@example.org': {'color': '#000', 'on_color': '#fff', 'text_size': 'normal'},
    }}
    family = Family(base)
    assert family.person('x@example.org').text_size == 'grand'
    assert family.person('y@example.org').text_size == 'normal'
    with pytest.raises(ValueError, match='text_size'):
        Family({'defaults': {'text_size': 'huge'}})
