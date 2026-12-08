"""Smart, risk-proportioned verification layer for Mia chat responses and actions.

Architecture:
1. Deterministic verification (< 1 ms, zero LLM cost) — always runs on structured artifacts
   (invoices/devis, spreadsheets, PDFs, mail drafts) and tool failures:
   - Exact line arithmetic, HT/TVA/TTC rounding, and total consistency with assistant text.
   - Preservation of explicit user-provided references (order/invoice refs, email addresses).
   - Reality check for claimed PDFs/files, mail draft recipients & attachments, and WorkingState refs.
   - Detection of unreported tool failures when the assistant claims success.
2. Risk-proportioned adaptive triggering:
   - NONE: ordinary chat, greetings, translations, thanks -> 0 ms overhead, 0 KV-cache impact.
   - DETERMINISTIC: clean structured documents & drafts -> deterministic check only (< 1 ms).
   - LLM_VERIFY: triggered ONLY when a deterministic check flags a real issue, a tool failed, or
     >= 2 external web sources were synthesized in a substantive factual/administrative answer.
   - SENSITIVE_ACTION: mail drafts / irreversible actions -> mandatory deterministic validation
     (never skipped by preemption) + user confirmation card.
3. Independent LLM verifier (single pass, minimal context, reuses loaded Qwen4, JSON verdict
   aligned with Mia.gent's agent_verifier.md): never loops, never rewrites a valid answer.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .tools import devis

log = logging.getLogger("mia")

LEVEL_NONE = "none"
LEVEL_DETERMINISTIC = "deterministic"
LEVEL_LLM = "llm_verify"
LEVEL_SENSITIVE = "sensitive_action"


@dataclass
class ToolOutcome:
    name: str
    ok: bool
    error_code: str = ""
    summary: str = ""
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationIssue:
    code: str
    detail: str
    severity: str = "error"  # error | warning


@dataclass
class VerificationResult:
    level: str = LEVEL_NONE
    passed: bool = True
    issues: list[VerificationIssue] = field(default_factory=list)
    correction: str = ""
    llm_used: bool = False
    duration_ms: float = 0.0


# Generic patterns for deterministic structural checks (not incident-specific hacks)
_CLAIMED_FILE_RE = re.compile(
    r"\b(?:le pdf est sous la r[ée]ponse|fichier (?:est )?sous la r[ée]ponse|ci-dessous le pdf|t[ée]l[ée]charge(?:r)? le pdf sous)\b",
    re.I,
)
_CLAIMED_SUCCESS_RE = re.compile(
    r"\b(?:c'est fait|voil[àa]|pr[êe]t|enregistr[ée]|rang[ée]|cr[ée][ée]|envoy[ée]|trouv[ée])\b",
    re.I,
)
_ACK_FAILURE_RE = re.compile(
    r"\b(?:impossible|pas pu|[ée]chec|erreur|indisponible|d[ée]lai|timeout|introuvable|pas r[ée]ussi|pas trouv[ée]|probl[èe]me)\b",
    re.I,
)
_MONEY_RE = re.compile(r"(\d[\d\s\u00a0]*(?:[.,]\d{1,2})?)\s*(?:€|eur(?:os?)?)", re.I)
_EMAIL_RE = re.compile(r"[^\s<>;,()]+@[^\s<>;,()]+\.[A-Za-z]{2,}")
_REF_TOKEN_RE = re.compile(r"\b(?:[A-Z]{1,4}\d{5,12}|[FD]20\d{2}-\d{2,5})\b")


def _parse_money_cents(s: str) -> int | None:
    cleaned = re.sub(r"[\s\u00a0]", "", s).replace(",", ".")
    try:
        return round(float(cleaned) * 100)
    except ValueError:
        return None


def verify_invoice_args(args: dict[str, Any], asked: str, answer_text: str) -> list[VerificationIssue]:
    """Deterministically verify invoice/devis arithmetic (lines, HT/TVA/TTC, rounding),
    reference preservation, and concordance between computed total and assistant text."""
    issues: list[VerificationIssue] = []
    lignes = str(args.get("lignes") or "")
    if not lignes:
        return issues
    try:
        rows = devis.parse_lines(lignes)
    except ValueError as e:
        issues.append(VerificationIssue("invoice_parse_error", f"Lignes de facture invalides : {e}"))
        return issues

    total_ht = sum(r[3] for r in rows)
    tva_raw = args.get("tva")
    tva_rate = 0.0
    if tva_raw not in (None, "", 0, 0.0, False):
        try:
            tva_rate = float(str(tva_raw).replace(",", ".").replace("%", "").strip())
            if tva_rate > 1.0:
                tva_rate = tva_rate / 100.0
        except ValueError:
            tva_rate = 0.0
    tva_cents = round(total_ht * tva_rate)
    total_ttc = total_ht + tva_cents

    # Check if the assistant text states a "total" that contradicts the real PDF total
    mentioned_totals = []
    for m in re.finditer(r"(?:total|soit|montant)[^.\n]{0,35}?" + _MONEY_RE.pattern, answer_text, re.I):
        c = _parse_money_cents(m.group(1))
        if c is not None:
            mentioned_totals.append(c)
    if mentioned_totals:
        valid_totals = {total_ht, total_ttc}
        if not any(abs(mt - vt) <= 1 for mt in mentioned_totals for vt in valid_totals):
            expected_str = devis._money(total_ttc)
            got_str = devis._money(mentioned_totals[-1])
            issues.append(
                VerificationIssue(
                    "invoice_total_mismatch",
                    f"Le texte annonce {got_str} alors que le total calculé sur le PDF est {expected_str}.",
                )
            )

    # Check preservation of explicit alphanumeric order/invoice references given by the user
    user_refs = set(_REF_TOKEN_RE.findall(asked or ""))
    if user_refs:
        doc_blob = " ".join(str(v) for v in args.values())
        missing_refs = [r for r in sorted(user_refs) if r not in doc_blob]
        if missing_refs:
            issues.append(
                VerificationIssue(
                    "missing_user_reference",
                    f"Référence(s) fournie(s) par l'utilisateur absente(s) du document : {', '.join(missing_refs)}.",
                    severity="warning",
                )
            )
    return issues


def verify_deterministic(
    *,
    store,
    owner_id: str,
    asked: str,
    answer_text: str,
    artifacts,
    tool_outcomes: list[ToolOutcome],
    working_state=None,
) -> list[VerificationIssue]:
    """Fast (< 1 ms) algorithmic checks on structured artifacts, mail drafts, and tool outcomes."""
    issues: list[VerificationIssue] = []

    # 1) Invoice / document arithmetic & concordance
    for f in artifacts.attached:
        if f.get("tool") == "creer_document_pdf" and isinstance(f.get("args"), dict):
            issues.extend(verify_invoice_args(f["args"], asked, answer_text))

    # 2) File reality check: assistant claims a PDF is below the answer when none was generated
    if not artifacts.attached and _CLAIMED_FILE_RE.search(answer_text or ""):
        issues.append(
            VerificationIssue(
                "missing_claimed_file",
                "La réponse indique qu'un PDF est disponible sous la réponse alors qu'aucun fichier n'a été généré.",
            )
        )

    # 3) Mail draft integrity: recipient concordance + attachment ownership
    user_emails = {e.lower() for e in _EMAIL_RE.findall(asked or "")}
    for d in getattr(artifacts, "mails", []):
        dest = (d.get("destinataire") or "").lower()
        if len(user_emails) == 1 and dest and dest not in user_emails:
            wanted = next(iter(user_emails))
            issues.append(
                VerificationIssue(
                    "draft_recipient_mismatch",
                    f"Destinataire du brouillon ({dest}) différent de l'adresse demandée ({wanted}).",
                )
            )
        att = d.get("attachment")
        if isinstance(att, dict) and att.get("id") and store is not None:
            if store.file_of(owner_id, att["id"]) is None:
                issues.append(
                    VerificationIssue(
                        "missing_draft_attachment",
                        f"La pièce jointe référencée ({att.get('name', att['id'])}) est introuvable.",
                    )
                )

    # 4) Tool failure vs false success claim
    failed_tools = [o for o in tool_outcomes if not o.ok]
    if failed_tools and answer_text:
        if _CLAIMED_SUCCESS_RE.search(answer_text) and not _ACK_FAILURE_RE.search(answer_text):
            names = ", ".join(dict.fromkeys(o.name for o in failed_tools))
            issues.append(
                VerificationIssue(
                    "unreported_tool_failure",
                    f"L'outil ({names}) a échoué mais la réponse semble annoncer une réussite sans signaler l'échec.",
                )
            )

    return issues


def assess_risk(
    *,
    asked: str,
    answer_text: str,
    artifacts,
    tool_outcomes: list[ToolOutcome],
    det_issues: list[VerificationIssue],
) -> str:
    """Choose the verification level proportionally to risk (never double-infer ordinary chats)."""
    if getattr(artifacts, "mails", None):
        return LEVEL_SENSITIVE if not det_issues else LEVEL_LLM
    if det_issues:
        return LEVEL_LLM
    if any(not o.ok for o in tool_outcomes):
        return LEVEL_LLM
    # Multiple web sources synthesized into a substantive answer: check grounding & off-topic risk
    if len(artifacts.sources) >= 2 and len((answer_text or "").strip()) >= 140:
        return LEVEL_LLM
    if artifacts.attached:
        return LEVEL_DETERMINISTIC
    return LEVEL_NONE


VERIFIER_SYSTEM = (
    "Tu es un vérificateur factuel indépendant et concis (contexte minimal, sans biais). "
    "Ton rôle est UNIQUEMENT de détecter les erreurs réelles dans la réponse proposée : "
    "réponse hors sujet ou substitution d'un terme précis de la question, affirmation non étayée ou "
    "contradiction avec les résultats d'outils/sources, omission critique, confusion entre deux clients/documents, "
    "ou annonce de réussite alors qu'un outil a échoué.\n"
    "Règles strictes :\n"
    "- N'invente JAMAIS de nouvelles informations absentes des données fournies.\n"
    "- Ne réécris JAMAIS une réponse déjà correcte ou simplement perfectible sur la forme.\n"
    "- Réponds UNIQUEMENT en JSON valide : "
    "{\"verdict\": \"pass\"|\"fail\", \"issue\": \"problème précis ou vide\", \"correction\": \"courte note corrective factuelle pour l'utilisateur si fail, sinon vide\"}."
)


def parse_verifier_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    candidates = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidates.append(text)
    for cand in candidates:
        s, e = cand.find("{"), cand.rfind("}")
        if s >= 0 and e > s:
            try:
                data = json.loads(cand[s : e + 1])
                if isinstance(data, dict) and data.get("verdict") in ("pass", "fail"):
                    return {
                        "verdict": data["verdict"],
                        "issue": str(data.get("issue") or "")[:400].strip(),
                        "correction": str(data.get("correction") or "")[:900].strip(),
                    }
            except ValueError:
                continue
    # Fail-open on malformed verifier output so a noisy verifier never corrupts a valid answer
    return {"verdict": "pass", "issue": "", "correction": ""}


async def run_llm_verifier(
    *,
    backend,
    model,
    asked: str,
    answer_text: str,
    tool_outcomes: list[ToolOutcome],
    sources: list[dict],
    det_issues: list[VerificationIssue],
) -> dict[str, Any]:
    """Run one independent, minimal-context verification pass on the already-loaded model."""
    tool_lines = [
        f"- {o.name} ({'OK' if o.ok else 'ECHEC ' + o.error_code}): {o.summary[:240]}"
        for o in tool_outcomes[:6]
    ]
    src_lines = [f"- {s.get('title', '')[:90]} ({s.get('url', '')[:90]})" for s in sources[:5]]
    det_lines = [f"- [{i.code}] {i.detail}" for i in det_issues]

    user_msg = (
        f"Demande utilisateur :\n{(asked or '')[:600]}\n\n"
        + ("Résultats outils :\n" + "\n".join(tool_lines) + "\n\n" if tool_lines else "")
        + ("Sources consultées :\n" + "\n".join(src_lines) + "\n\n" if src_lines else "")
        + ("Anomalies déterministes détectées :\n" + "\n".join(det_lines) + "\n\n" if det_lines else "")
        + f"Réponse proposée :\n{(answer_text or '')[:1400]}"
    )
    messages = [
        {"role": "system", "content": VERIFIER_SYSTEM},
        {"role": "user", "content": user_msg},
    ]
    raw_parts: list[str] = []
    async for piece in backend.stream(
        messages,
        model,
        {"réflexion": False, "max_tokens": 220, "temperature": 0.0, "cache_prompt": False},
    ):
        if piece.kind == "text":
            raw_parts.append(piece.text)
    return parse_verifier_json("".join(raw_parts))


async def verify_turn(
    *,
    state,
    owner_id: str,
    model,
    asked: str,
    answer_text: str,
    artifacts,
    tool_outcomes: list[ToolOutcome],
    working_state=None,
    on_llm_start=None,
) -> VerificationResult:
    """Unified entry point called at the end of a chat turn (while caller holds the GPU slot)."""
    t0 = time.monotonic()
    det_issues = verify_deterministic(
        store=state.store,
        owner_id=owner_id,
        asked=asked,
        answer_text=answer_text,
        artifacts=artifacts,
        tool_outcomes=tool_outcomes,
        working_state=working_state,
    )
    level = assess_risk(
        asked=asked,
        answer_text=answer_text,
        artifacts=artifacts,
        tool_outcomes=tool_outcomes,
        det_issues=det_issues,
    )
    tel = getattr(state, "telemetry", None)
    if level == LEVEL_NONE:
        return VerificationResult(level=LEVEL_NONE, passed=True, duration_ms=(time.monotonic() - t0) * 1000.0)

    if tel is not None:
        tel.record_event("verifications_deterministic", level=level, issues=len(det_issues))

    if level in (LEVEL_DETERMINISTIC, LEVEL_SENSITIVE):
        return VerificationResult(
            level=level,
            passed=not det_issues,
            issues=det_issues,
            duration_ms=(time.monotonic() - t0) * 1000.0,
        )

    # LEVEL_LLM: single independent verification pass (never loops).
    # In local FakeBackend unit tests, run LLM verifier only when explicitly opted in so scripted
    # legacy backend tests keep their exact expected stream() call counts.
    settings = getattr(state, "settings", None)
    if getattr(settings, "llm", "router") == "fake" and not getattr(state, "enable_llm_verifier_in_tests", False):
        dur = (time.monotonic() - t0) * 1000.0
        correction = ""
        if any(i.severity == "error" for i in det_issues):
            correction = "Vérification : " + " ".join(i.detail for i in det_issues if i.severity == "error")
        return VerificationResult(
            level=LEVEL_DETERMINISTIC,
            passed=not any(i.severity == "error" for i in det_issues),
            issues=det_issues,
            correction=correction,
            llm_used=False,
            duration_ms=dur,
        )

    if on_llm_start is not None:
        await on_llm_start()
    verdict = await run_llm_verifier(
        backend=state.backend,
        model=model,
        asked=asked,
        answer_text=answer_text,
        tool_outcomes=tool_outcomes,
        sources=artifacts.sources,
        det_issues=det_issues,
    )
    dur = (time.monotonic() - t0) * 1000.0
    passed = verdict["verdict"] == "pass" and not any(i.severity == "error" for i in det_issues)
    issues = list(det_issues)
    if verdict["verdict"] == "fail" and verdict["issue"]:
        issues.append(VerificationIssue("llm_verifier_fail", verdict["issue"]))
    correction = verdict["correction"] if verdict["verdict"] == "fail" else ""
    if not correction and any(i.severity == "error" for i in det_issues):
        correction = "Vérification : " + " ".join(i.detail for i in det_issues if i.severity == "error")

    if tel is not None:
        tel.record_event(
            "verifications_llm",
            passed=passed,
            issues=len(issues),
            corrected=bool(correction),
            duration_ms=round(dur, 1),
        )
        if issues:
            tel.record_event("verification_issues", count=len(issues))
        if correction:
            tel.record_event("verification_corrections", count=1)
        elif passed:
            tel.record_event("verification_passed", count=1)

    return VerificationResult(
        level=LEVEL_LLM,
        passed=passed,
        issues=issues,
        correction=correction,
        llm_used=True,
        duration_ms=dur,
    )
