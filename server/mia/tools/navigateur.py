"""Structured interactive browser tool for Mia chat and Mia.gent (MCP / subagent-ready schema)."""
from __future__ import annotations

from .base import Context, Result, Tool, ToolError


async def naviguer_web(context: Context, args: dict) -> Result:
    bm = getattr(context.state, "browser", None)
    if bm is None:
        return Result("Le navigateur interactif n'est pas activé sur ce serveur.", error=ToolError("unavailable", "browser disabled"))
    res = await bm.execute_action(context.user_id, args)
    if res.get("requires_confirmation"):
        return Result(
            res["text"],
            error=ToolError("confirmation_required", res["text"]),
        )
    if not res.get("ok"):
        err = res.get("error") or "Erreur navigateur."
        if res.get("loop_detected"):
            code = "loop_detected"
        elif res.get("error_kind") in ("anti_bot", "permanent", "recoverable"):
            code = str(res["error_kind"])
        else:
            code = "browser_error"
        return Result(err, error=ToolError(code, err), retryable=(code == "recoverable"))
    snap = res.get("snapshot") or {}
    sources = []
    if snap.get("url", "").startswith(("http://", "https://")):
        sources.append({"title": snap.get("title") or snap["url"], "url": snap["url"]})
    return Result(res.get("text", ""), sources=sources)


TOOL = Tool(
    name="naviguer_web",
    feature="browser",
    description=(
        "Contrôle un véritable navigateur web isolé (ouvrir une URL, cliquer sur e1/e2…, remplir un champ, "
        "sélectionner une option, défiler, gérer les onglets, télécharger un fichier). "
        "À utiliser UNIQUEMENT lorsqu'une interaction réelle avec un site dynamique, un formulaire ou plusieurs pages "
        "est nécessaire ; pour une simple recherche d'information, privilégie chercher_sur_internet (beaucoup plus rapide). "
        "Ne contourne jamais un CAPTCHA ni une connexion sans autorisation. Les actions sensibles (envoi définitif, "
        "paiement, publication, suppression, upload) demandent automatiquement confirmation à l'utilisateur."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "open", "click", "fill", "select", "scroll", "wait", "back",
                    "tabs", "new_tab", "switch_tab", "close_tab", "screenshot", "upload",
                    "reset", "restart", "close",
                ],
                "description": "Action navigateur à exécuter (reset=nouvel onglet vierge, restart=redémarre le contexte en gardant la session).",
            },
            "url": {"type": "string", "maxLength": 2000, "description": "URL HTTP/HTTPS pour action='open' ou 'new_tab'."},
            "element": {"type": "string", "maxLength": 20, "description": "Identifiant d'élément (ex. 'e1', 'e4') retourné par l'observation précédente."},
            "texte": {"type": "string", "maxLength": 4000, "description": "Texte à saisir pour action='fill'."},
            "valeur": {"type": "string", "maxLength": 500, "description": "Valeur d'option pour action='select'."},
            "direction": {"type": "string", "enum": ["down", "up"], "description": "Direction pour action='scroll'."},
            "onglet": {"type": "integer", "minimum": 0, "maximum": 10, "description": "Index d'onglet pour action='switch_tab'."},
            "fichier": {"type": "string", "maxLength": 200, "description": "Nom de fichier autorisé pour action='upload'."},
            "sensible": {"type": "boolean", "description": "Mettre à true avant toute soumission définitive, paiement ou suppression."},
        },
        "required": ["action"],
    },
    budget=10,
    status="searching",
    detail="url",
    prompt="navigateur",
    run=naviguer_web,
    outbound=True,
    timeout=45.0,
)
