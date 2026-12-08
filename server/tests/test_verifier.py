"""Tests for Mia's deterministic + adaptive independent LLM verification layer."""
import asyncio
import json
from types import SimpleNamespace

from mia import verifier
from mia.family import Model
from mia.llm import Piece
from mia.runtime import TurnArtifacts
from mia.telemetry import Telemetry


def test_ordinary_chat_triggers_no_verification():
    art = TurnArtifacts(parts=["Salut ! Comment vas-tu ?"])
    level = verifier.assess_risk(
        asked="Salut Mia",
        answer_text="Salut ! Comment vas-tu ?",
        artifacts=art,
        tool_outcomes=[],
        det_issues=[],
    )
    assert level == verifier.LEVEL_NONE


def test_deterministic_invoice_arithmetic_ht_tva_ttc_and_reference_preservation():
    # Exact 2-line invoice: 10*15€ = 150€ + 5*12.50€ = 62.50€ -> HT 212.50€, TVA 10% = 21.25€, TTC = 233.75€
    args = {
        "client": "Mairie de Toulouse",
        "lignes": "10 | Plateaux repas | 15\n5 | Desserts | 12.50",
        "tva": "10%",
        "objet": "Commande E2987168",
    }
    ok_issues = verifier.verify_invoice_args(
        args,
        asked="Fais la facture pour la commande E2987168",
        answer_text="La facture est prête pour un total de 233,75 € TTC.",
    )
    assert ok_issues == []

    # Intentional arithmetic error in text (says 250 € instead of 233,75 €) + dropped reference
    bad_args = {**args, "objet": "Prestation traiteur"}
    bad_issues = verifier.verify_invoice_args(
        bad_args,
        asked="Fais la facture pour la commande E2987168",
        answer_text="La facture est prête pour un total de 250 € TTC.",
    )
    codes = {i.code for i in bad_issues}
    assert "invoice_total_mismatch" in codes
    assert "missing_user_reference" in codes


def test_deterministic_checks_catch_missing_pdf_bad_recipient_and_unreported_failure():
    # 1) Claimed PDF without file
    art1 = TurnArtifacts(parts=["Le PDF est sous la réponse."])
    i1 = verifier.verify_deterministic(store=None, owner_id="u1", asked="fais un pdf", answer_text="Le PDF est sous la réponse.", artifacts=art1, tool_outcomes=[])
    assert any(i.code == "missing_claimed_file" for i in i1)

    # 2) Draft recipient mismatch
    art2 = TurnArtifacts(parts=["Brouillon prêt."], mails=[{"destinataire": "wrong@exemple.fr", "attachment": None}])
    i2 = verifier.verify_deterministic(store=None, owner_id="u1", asked="Envoie à exact@exemple.fr", answer_text="Brouillon prêt.", artifacts=art2, tool_outcomes=[])
    assert any(i.code == "draft_recipient_mismatch" for i in i2)

    # 3) Tool failed but model claims success
    art3 = TurnArtifacts(parts=["C'est fait, j'ai bien trouvé la fiche."])
    i3 = verifier.verify_deterministic(
        store=None, owner_id="u1", asked="Cherche la fiche",
        answer_text="C'est fait, j'ai bien trouvé la fiche.",
        artifacts=art3,
        tool_outcomes=[verifier.ToolOutcome(name="demarche_officielle", ok=False, error_code="timeout", summary="timeout")],
    )
    assert any(i.code == "unreported_tool_failure" for i in i3)


def test_adaptive_llm_verifier_pass_vs_fail_and_telemetry():
    seen_opts = []

    class MockBackend:
        def __init__(self, verdict_payload):
            self.payload = verdict_payload
        async def stream(self, messages, model, options):
            seen_opts.append(options)
            yield Piece("text", json.dumps(self.payload, ensure_ascii=False))

    tel = Telemetry()
    model = Model(id="q", name="Qwen", engine="qwen4")
    art = TurnArtifacts(
        parts=["Selon les sources, la démarche se fait sur le portail officiel avec le code A1 pour une facture classique de fournisseur vers une collectivité territoriale."],
        sources=[{"title": "Chorus Pro", "url": "https://chorus-pro.gouv.fr"}, {"title": "AIFE", "url": "https://aife.economie.gouv.fr"}],
    )

    # 1) PASS verdict -> no rewrite, cache_prompt=False, telemetry recorded
    st_pass = SimpleNamespace(
        store=None, backend=MockBackend({"verdict": "pass", "issue": "", "correction": ""}),
        telemetry=tel, settings=SimpleNamespace(llm="router"),
    )
    r_pass = asyncio.run(verifier.verify_turn(
        state=st_pass, owner_id="u1", model=model,
        asked="Cadre de facturation Chorus Pro ?",
        answer_text=art.parts[0], artifacts=art, tool_outcomes=[],
    ))
    assert r_pass.passed is True and r_pass.llm_used is True and r_pass.correction == ""
    assert seen_opts[-1]["cache_prompt"] is False
    assert tel.counters["verifications_llm"] == 1 and tel.counters["verification_passed"] == 1

    # 2) FAIL verdict -> concise correction returned, single pass, telemetry updated
    st_fail = SimpleNamespace(
        store=None, backend=MockBackend({
            "verdict": "fail",
            "issue": "Confusion entre cadre de facturation et adresse de facturation.",
            "correction": "Précision : le champ « cadre de facturation » attend un code (ex. A1) et non une adresse postale.",
        }),
        telemetry=tel, settings=SimpleNamespace(llm="router"),
    )
    r_fail = asyncio.run(verifier.verify_turn(
        state=st_fail, owner_id="u1", model=model,
        asked="Cadre de facturation je mets quoi ?",
        answer_text="Dans le cadre Adresse de facturation, il faut renseigner l'adresse postale complète de la Mairie de Toulouse, Capitole 31000 Toulouse, afin que le service comptable reçoive la facture.",
        artifacts=art, tool_outcomes=[],
    ))
    assert r_fail.passed is False and "A1" in r_fail.correction
    assert tel.counters["verification_corrections"] == 1
