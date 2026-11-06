"""Lot 8 (server part): colours Tao may pick, list style, automatic réflexion and images."""
import json

import pytest

from mia import auto


@pytest.mark.parametrize("text", ["dessine-moi un chat roux", "fais une image d'un coucher de soleil",
                                  "génère une illustration pour l'anniversaire", "crée un logo pour la boulangerie",
                                  "猫の絵を描いて"])
def test_drawing_is_asked(text):
    assert auto.wants_drawing(text, with_photo=False)


@pytest.mark.parametrize("text", ["explique cette image", "quelle image de marque pour une boulangerie ?",
                                  "le dessin de mon fils est-il bien ?", "fais-moi un résumé", "bonjour"])
def test_drawing_is_not_asked(text):
    assert not auto.wants_drawing(text, with_photo=False)


def test_a_photo_is_retouched_only_when_asked():
    assert auto.wants_drawing("mets-la en style ghibli", with_photo=True)
    assert not auto.wants_drawing("qu'est-ce que tu vois sur cette photo ?", with_photo=True)


@pytest.mark.parametrize("text,think", [("combien font 37 * 48 ?", True), ("explique-moi pourquoi le ciel est bleu", True),
                                        ("réfléchis bien avant de répondre", True), ("bonjour mia", False),
                                        ("quelle heure est-il à tokyo ?", False), ("x" * 700, True)])
def test_thinking(text, think):
    assert auto.wants_thinking(text) is think


def send(client, content, **extra):
    chat = client.post("/api/chats", json={}).json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": content, **extra})
    return r, [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def test_automatic_images_draw_for_this_message_only(app, lina):
    assert lina.put("/api/settings", json={"image_mode": "auto"}).json()["image_mode"] == "auto"
    _, events = send(lina, "dessine-moi un chat roux")
    assert any(e.get("code") == "drawing" for e in events) and app.state.painter.calls
    assert lina.get("/api/settings").json()["model"] == "mia-ou"  # the saved model did not change
    calls = len(app.state.painter.calls)
    send(lina, "et raconte-moi une histoire")
    assert len(app.state.painter.calls) == calls


def test_button_mode_never_draws_by_itself(app, lina):
    send(lina, "dessine-moi un chat roux")
    assert app.state.painter.calls == []


def test_automatic_reflexion(app, lina):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(o.get("réflexion")) or real(m, model, o)
    lina.put("/api/settings", json={"reflexion_mode": "auto"})
    send(lina, "bonjour")
    send(lina, "combien font 37 * 48 ?")
    assert seen[0] is False and seen[-1] is True


def test_everyone_picks_a_colour(tao, lina):
    s = tao.get("/api/settings").json()
    assert [c["id"] for c in s["colours"]] == ["violet", "prune", "encre", "klein", "brique"] and s["colour"] == ""
    assert tao.put("/api/settings", json={"colour": "encre"}).status_code == 200
    assert tao.get("/api/me").json()["color"] == "#3B4596"
    assert tao.put("/api/settings", json={"colour": "rose"}).status_code == 403
    assert lina.get("/api/settings").json()["colours"] == s["colours"]
    assert lina.put("/api/settings", json={"colour": "encre"}).status_code == 200
    assert lina.get("/api/me").json()["color"] == "#3B4596"
    assert lina.put("/api/settings", json={"colour": ""}).status_code == 200
    assert lina.get("/api/me").json()["color"] == "#F5C518"  # her colour, as famille.toml says


def test_list_style(lina):
    assert lina.get("/api/settings").json()["list_style"] == "groups"
    assert lina.put("/api/settings", json={"list_style": "flat"}).json()["list_style"] == "flat"
    assert lina.put("/api/settings", json={"list_style": "n'importe"}).status_code == 400


def test_each_person_has_their_own_welcome(tao, lina):
    me = tao.get("/api/me").json()
    assert me["hello"] == ["bonjour"] and me["display_name"] == "Tao"
    me = lina.get("/api/me").json()
    assert me["display_name"] == "ミカ" and me["hello"] == ["こんにちは"] and len(me["hello_sub"]) == 3


def test_the_model_calls_lina_by_her_name(app, lina):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m[0]["content"]) or real(m, model, o)
    send(lina, "こんにちは")
    assert "ミカ" in seen[0]
