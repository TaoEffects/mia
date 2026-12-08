"""Centralized permission levels & persistent approval orchestration for Mia.

Shared policy engine reused across:
- Browser (`naviguer_web`)
- Mia.bridge (`bridge` local workspace / commands / visible browser)
- Mia.gent workspace & terminal tools
- Future MCP tools and subagents (without implementing them here)

Three Codex-like permission levels (stored per account in `settings`):
- `read_only`: consultation without modifying files, state, or remote forms.
- `ask` (default): confirmation before sensitive / mutating / external actions.
- `full_auto`: autonomous execution within explicitly authorized scope, while ALWAYS
  preserving folder isolation, SSRF rules, account boundaries, and mandatory confirmations
  for payments, security changes, and irreversible actions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .auth import current_user

PERMISSION_LEVELS = ("read_only", "ask", "full_auto")
DEFAULT_PERMISSION_LEVEL = "ask"

HARD_CONFIRM_BROWSER_RE = re.compile(
    r"(?:\b(?:payer|paiement|commander|acheter|valider la commande|confirmer le paiement|checkout|"
    r"purchase|pay now|virement|transferer|supprimer le compte|fermer mon compte|delete account|"
    r"remove account|changer le mot de passe|2fa|autoriser l'acc[eè]s)\b|"
    r"決済|購入|支払|退会|アカウント削除)",
    re.I,
)
SOFT_CONFIRM_BROWSER_RE = re.compile(
    r"(?:\b(?:publier|poster|envoyer|soumettre|submit|supprimer|effacer|delete|inscrire)\b|登録|送信)",
    re.I,
)
PASSWORD_FIELD_RE = re.compile(r"(?:password|mot de passe|passwort|パスワード|暗証番号)", re.I)

BROWSER_READ_ACTIONS = frozenset({
    "open", "scroll", "wait", "back", "tabs", "new_tab", "switch_tab",
    "close_tab", "screenshot", "snapshot", "reset", "restart", "close",
})
WORKSPACE_READ_TOOLS = frozenset({
    "list_files", "read_file", "search_code", "file_outline", "list_checkpoints",
    "chercher_sur_internet", "run_checks", "capture_screenshot", "update_plan", "save_notes",
})
BRIDGE_READ_ACTIONS = frozenset({
    "list_files", "read_file", "search_code", "file_outline", "list_checkpoints",
    "browser_check", "browser_action", "ping", "local_server_status", "local_server_logs",
})
BRIDGE_MUTATING_ACTIONS = frozenset({
    "write_file", "replace_text", "create_dir", "delete_file",
    "create_checkpoint", "restore_checkpoint", "run_command",
    "local_server", "local_server_start", "local_server_stop",
})


@dataclass(frozen=True)
class PermissionDecision:
    decision: Literal["allow", "confirm", "deny"]
    reason: str = ""
    hard_confirm: bool = False
    level: str = DEFAULT_PERMISSION_LEVEL
    scope: str = ""
    action: str = ""


def normalize_level(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in PERMISSION_LEVELS else DEFAULT_PERMISSION_LEVEL


def _element_label(element_info: dict | None) -> str:
    if not isinstance(element_info, dict):
        return ""
    return " ".join(
        str(element_info.get(k) or "").strip()
        for k in ("label", "name", "placeholder", "aria_label")
        if element_info.get(k)
    ).strip()


def evaluate(
    level: Any,
    scope: str,
    action: str,
    *,
    element_info: dict | None = None,
    explicit_sensitive: bool = False,
    irreversible: bool = False,
    bridge_perms: dict | None = None,
    workspace_mode: str = "ps5",
) -> PermissionDecision:
    """Evaluate a centralized permission check for any subsystem scope."""
    lvl = normalize_level(level)
    act = str(action or "").strip()
    sc = str(scope or "").strip()

    # 1) Irreversible / payment / security hard guardrails ALWAYS require explicit confirmation
    #    (and are denied in read_only).
    if sc == "browser":
        label = _element_label(element_info)
        tag = str((element_info or {}).get("tag") or "").lower()
        etype = str((element_info or {}).get("type") or "").lower()
        is_hard = bool(irreversible) or (act in {"click", "submit"} and bool(HARD_CONFIRM_BROWSER_RE.search(label)))
        if lvl == "read_only":
            if act in BROWSER_READ_ACTIONS:
                return PermissionDecision("allow", level=lvl, scope=sc, action=act)
            if act == "click" and tag == "a" and not explicit_sensitive and not is_hard and not SOFT_CONFIRM_BROWSER_RE.search(label):
                return PermissionDecision("allow", level=lvl, scope=sc, action=act)
            return PermissionDecision(
                "deny",
                reason="Mode Lecture seule actif : modification, saisie ou soumission sur la page refusée.",
                hard_confirm=is_hard,
                level=lvl,
                scope=sc,
                action=act,
            )
        if is_hard:
            return PermissionDecision(
                "confirm",
                reason=f"Confirmation obligatoire (action irréversible/sécurité/paiement : « {label or act} »).",
                hard_confirm=True,
                level=lvl,
                scope=sc,
                action=act,
            )
        is_pwd = act == "fill" and (etype == "password" or bool(PASSWORD_FIELD_RE.search(label)))
        is_soft_click = act == "click" and bool(SOFT_CONFIRM_BROWSER_RE.search(label))
        is_upload = act == "upload"
        if lvl == "ask":
            if explicit_sensitive:
                return PermissionDecision("confirm", reason="Action marquée comme sensible.", level=lvl, scope=sc, action=act)
            if is_upload:
                return PermissionDecision("confirm", reason="Transmission d'un fichier local vers un site externe.", level=lvl, scope=sc, action=act)
            if is_pwd:
                return PermissionDecision("confirm", reason=f"Saisie dans un champ mot de passe (« {label or 'password'} »).", level=lvl, scope=sc, action=act)
            if is_soft_click:
                detail = f"Soumission sensible détectée (« {label} »)." if etype == "submit" else f"Action potentiellement irréversible (« {label} »)."
                return PermissionDecision("confirm", reason=detail, level=lvl, scope=sc, action=act)
        # In full_auto, soft browser actions inside the task proceed unless hard_confirm or upload/irreversible
        if is_upload and explicit_sensitive:
            return PermissionDecision("confirm", reason="Transmission de fichier sensible.", hard_confirm=True, level=lvl, scope=sc, action=act)
        return PermissionDecision("allow", level=lvl, scope=sc, action=act)

    if sc == "bridge":
        perms = bridge_perms or {}
        if act == "run_command" and perms.get("allow_exec") == "deny":
            return PermissionDecision(
                "deny",
                reason="L'exécution de commandes locales est désactivée dans les permissions Mia.bridge (désactivée par défaut sur Windows faute de sandbox).",
                level=lvl,
                scope=sc,
                action=act,
            )
        if act == "delete_file" and perms.get("allow_delete") == "deny":
            return PermissionDecision(
                "deny",
                reason="La suppression de fichiers locaux est désactivée dans les permissions Mia.bridge.",
                level=lvl,
                scope=sc,
                action=act,
            )
        if lvl == "read_only":
            if act in BRIDGE_READ_ACTIONS:
                return PermissionDecision("allow", level=lvl, scope=sc, action=act)
            return PermissionDecision(
                "deny",
                reason=f"Mode Lecture seule actif : action locale « {act} » refusée.",
                level=lvl,
                scope=sc,
                action=act,
            )
        if irreversible:
            return PermissionDecision(
                "confirm",
                reason=f"Confirmation obligatoire avant action locale irréversible (« {act} »).",
                hard_confirm=True,
                level=lvl,
                scope=sc,
                action=act,
            )
        if lvl == "full_auto":
            return PermissionDecision("allow", level=lvl, scope=sc, action=act)
        # lvl == "ask"
        if act in BRIDGE_READ_ACTIONS:
            return PermissionDecision("allow", level=lvl, scope=sc, action=act)
        if act in {"write_file", "replace_text", "create_dir", "create_checkpoint"}:
            if perms.get("allow_write") == "ask":
                return PermissionDecision("confirm", reason=f"Confirmation requise avant modification locale (« {act} »).", level=lvl, scope=sc, action=act)
            return PermissionDecision("allow", level=lvl, scope=sc, action=act)
        if act in {"run_command", "delete_file", "restore_checkpoint", "local_server", "local_server_start", "local_server_stop"}:
            return PermissionDecision("confirm", reason=f"Approbation requise avant « {act} » sur le dossier local.", level=lvl, scope=sc, action=act)
        return PermissionDecision("confirm", reason=f"Approbation requise pour « {act} ».", level=lvl, scope=sc, action=act)

    if sc in {"workspace", "terminal"}:
        if lvl == "read_only":
            if act in WORKSPACE_READ_TOOLS or act == "blender_asset:status":
                return PermissionDecision("allow", level=lvl, scope=sc, action=act)
            return PermissionDecision(
                "deny",
                reason=f"Mode Lecture seule actif : modification ou exécution « {act} » refusée.",
                level=lvl,
                scope=sc,
                action=act,
            )
        if irreversible:
            return PermissionDecision(
                "confirm",
                reason=f"Confirmation obligatoire avant opération irréversible (« {act} »).",
                hard_confirm=True,
                level=lvl,
                scope=sc,
                action=act,
            )
        if lvl == "ask" and act in {"delete_file", "restore_checkpoint", "local_server_start"} and workspace_mode == "ps5":
            return PermissionDecision("confirm", reason=f"Confirmation requise pour « {act} ».", level=lvl, scope=sc, action=act)
        return PermissionDecision("allow", level=lvl, scope=sc, action=act)

    if sc in {"mcp", "subagent"}:
        read_like = act.startswith(("read", "list", "get", "search", "inspect", "status"))
        if lvl == "read_only":
            if read_like:
                return PermissionDecision("allow", level=lvl, scope=sc, action=act)
            return PermissionDecision("deny", reason=f"Mode Lecture seule actif : action {sc} « {act} » refusée.", level=lvl, scope=sc, action=act)
        if irreversible or explicit_sensitive:
            return PermissionDecision("confirm", reason=f"Confirmation obligatoire ({sc} : « {act} »).", hard_confirm=bool(irreversible), level=lvl, scope=sc, action=act)
        if lvl == "ask" and not read_like:
            return PermissionDecision("confirm", reason=f"Approbation requise pour l'action {sc} « {act} ».", level=lvl, scope=sc, action=act)
        return PermissionDecision("allow", level=lvl, scope=sc, action=act)

    # Unknown scope defaults conservatively
    if lvl == "read_only":
        return PermissionDecision("deny", reason="Mode Lecture seule actif.", level=lvl, scope=sc, action=act)
    if lvl == "ask" or irreversible:
        return PermissionDecision("confirm", reason=f"Confirmation requise ({sc}:{act}).", hard_confirm=bool(irreversible), level=lvl, scope=sc, action=act)
    return PermissionDecision("allow", level=lvl, scope=sc, action=act)


def merged_pending_approvals(store, agent_store, owner: str, *, project: str | None = None) -> list[dict]:
    """Return persistent SQLite approvals enriched cleanly without duplicates."""
    from . import bridge as bridge_mod

    rows = agent_store.pending_approvals(owner, project=project)
    seen_bridge_ids = {r.get("payload", {}).get("bridge_job_id") for r in rows if r.get("scope") == "bridge"}
    # Include any direct bridge pending_approvals not already mirrored in approvals table
    bst = bridge_mod.device_status(agent_store, owner)
    for b in bst.get("pending_approvals") or []:
        if project and b.get("project") and b.get("project") != project:
            continue
        if b["id"] not in seen_bridge_ids:
            rows.append({
                "id": b["id"],
                "owner": owner,
                "project": b.get("project") or "",
                "job": "",
                "scope": "bridge",
                "action": b["action"],
                "summary": b.get("summary") or b["action"],
                "reason": "Approbation locale Mia.bridge requise.",
                "payload": {**(b.get("payload") or {}), "bridge_job_id": b["id"]},
                "hard_confirm": False,
                "status": "pending",
                "created": b.get("created") or 0,
            })
    return rows


# ---------------------------------------------------------------- REST API

router = APIRouter(prefix="/api/permissions")


class PermissionLevelBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    permission_level: Literal["read_only", "ask", "full_auto"]


@router.get("")
def get_permissions(request: Request, user=Depends(current_user)):
    state = request.app.state
    stored = state.store.get_settings(user["id"])
    return {
        "permission_level": normalize_level(stored.get("permission_level")),
        "browser_visible": bool(stored.get("browser_visible", False)),
        "levels": list(PERMISSION_LEVELS),
        "pending_approvals": merged_pending_approvals(state.store, state.agent_store, user["id"]),
    }


@router.put("")
def put_permissions(body: PermissionLevelBody, request: Request, user=Depends(current_user)):
    state = request.app.state
    state.store.update_settings(user["id"], lambda cur: {**cur, "permission_level": body.permission_level})
    stored = state.store.get_settings(user["id"])
    return {
        "permission_level": normalize_level(stored.get("permission_level")),
        "browser_visible": bool(stored.get("browser_visible", False)),
        "pending_approvals": merged_pending_approvals(state.store, state.agent_store, user["id"]),
    }


@router.get("/approvals")
def list_approvals(request: Request, project: str | None = None, user=Depends(current_user)):
    state = request.app.state
    return {"approvals": merged_pending_approvals(state.store, state.agent_store, user["id"], project=project)}


@router.post("/approvals/{approval_id}/approve")
async def approve_action(approval_id: str, request: Request, user=Depends(current_user)):
    state = request.app.state
    agent_store = state.agent_store
    item = agent_store.get_approval(user["id"], approval_id)
    if item is None:
        # Fallback: direct bridge job ID not mirrored
        with agent_store.connect() as c:
            cur = c.execute(
                "update bridge_jobs set status='queued', updated=? where id=? and owner=? and status='pending_approval'",
                (__import__("time").time(), approval_id, user["id"]),
            )
            if cur.rowcount == 0:
                raise HTTPException(404, "Demande d'approbation introuvable ou déjà traitée.")
        return {"ok": True, "status": "approved"}

    if item["status"] != "pending":
        raise HTTPException(409, "Cette demande a déjà été traitée.")

    result_payload: dict[str, Any] = {"ok": True}
    if item["scope"] == "browser":
        bm = state.browser
        st = bm._get(user["id"])
        raw_args = dict((item.get("payload") or {}).get("raw_args") or {})
        expected_url = str((item.get("payload") or {}).get("url") or "")
        expected_backend = str((item.get("payload") or {}).get("backend") or st.backend)
        if expected_url != st.last_snapshot.get("url", "") or expected_backend != st.backend:
            agent_store.resolve_approval(user["id"], approval_id, "denied", {"error": "La page ou la cible a changé : confirmation annulée par sécurité."})
            if item.get("job"):
                state.agent_runner.notify_approval(item["job"])
            raise HTTPException(409, "La page ou la cible a changé : confirmation annulée par sécurité.")
        res = await bm.execute_action(user["id"], raw_args, confirmed_id=approval_id, project=item.get("project") or "", job_id=item.get("job") or "")
        if res.get("requires_confirmation"):
            raise HTTPException(409, "La cible a changé : confirmation annulée par sécurité.")
        result_payload = res
        agent_store.resolve_approval(user["id"], approval_id, "approved", res)
    elif item["scope"] == "bridge":
        bj_id = (item.get("payload") or {}).get("bridge_job_id") or approval_id
        with agent_store.connect() as c:
            c.execute(
                "update bridge_jobs set status='queued', updated=? where id=? and owner=? and status='pending_approval'",
                (__import__("time").time(), bj_id, user["id"]),
            )
        agent_store.resolve_approval(user["id"], approval_id, "approved", {"ok": True, "queued": bj_id})
    else:
        agent_store.resolve_approval(user["id"], approval_id, "approved", {"ok": True})

    if item.get("job"):
        state.agent_runner.notify_approval(item["job"])
    return {
        "ok": True,
        "status": "approved",
        "result": result_payload,
        "pending_approvals": merged_pending_approvals(state.store, agent_store, user["id"], project=item.get("project") or None),
    }


@router.post("/approvals/{approval_id}/deny")
def deny_action(approval_id: str, request: Request, user=Depends(current_user)):
    state = request.app.state
    agent_store = state.agent_store
    item = agent_store.get_approval(user["id"], approval_id)
    if item is None:
        with agent_store.connect() as c:
            cur = c.execute(
                "update bridge_jobs set status='denied', error='Refusé par l''utilisateur.', updated=? "
                "where id=? and owner=? and status='pending_approval'",
                (__import__("time").time(), approval_id, user["id"]),
            )
            if cur.rowcount == 0:
                raise HTTPException(404, "Demande d'approbation introuvable ou déjà traitée.")
        return {"ok": True, "status": "denied"}

    if item["status"] != "pending":
        raise HTTPException(409, "Cette demande a déjà été traitée.")

    if item["scope"] == "browser":
        st = state.browser._get(user["id"])
        if st.pending and st.pending.id == approval_id:
            st.pending = None
    elif item["scope"] == "bridge":
        bj_id = (item.get("payload") or {}).get("bridge_job_id") or approval_id
        with agent_store.connect() as c:
            c.execute(
                "update bridge_jobs set status='denied', error='Refusé par l''utilisateur.', updated=? "
                "where id=? and owner=? and status='pending_approval'",
                (__import__("time").time(), bj_id, user["id"]),
            )

    agent_store.resolve_approval(user["id"], approval_id, "denied", {"denied": True, "error": "Refusé par l'utilisateur."})
    if item.get("job"):
        state.agent_runner.notify_approval(item["job"])
    return {
        "ok": True,
        "status": "denied",
        "pending_approvals": merged_pending_approvals(state.store, agent_store, user["id"], project=item.get("project") or None),
    }
