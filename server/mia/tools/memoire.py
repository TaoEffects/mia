"""Explicit persistent memory tools: memoriser_souvenir and oublier_souvenir.

Both tools are strictly scoped to `context.user_id`, marked `private=True`, and respect
the per-user `memory_enabled` toggle and sensitive-data filter.
"""
from __future__ import annotations

from .. import memory
from .base import Context, Result, Tool, ToolError


async def memoriser_souvenir(context: Context, args: dict) -> Result:
    store = context.state.store
    if not memory.memory_enabled(store, context.user_id):
        msg = (
            "La mémoire persistante est désactivée dans tes réglages : je n'ai rien enregistré."
            if context.lang == "fr" else "長期メモリがオフのため保存しませんでした。"
        )
        return Result(msg, error=ToolError("disabled", msg))
    content = (args.get("contenu") or "").strip()
    category = (args.get("categorie") or "preference").strip()
    replaces = (args.get("remplace") or "").strip() or None
    saved = memory.save_memory(
        store,
        context.user_id,
        content,
        category=category,
        source="explicit",
        source_chat=context.chat_id,
        replaces=replaces,
    )
    if saved is None:
        msg = (
            "Je ne peux pas enregistrer ce souvenir (donnée sensible ou texte invalide : mots de passe, codes, IBAN et infos confidentielles ne sont jamais mémorisés)."
            if context.lang == "fr" else
            "パスワードや口座番号などの機密情報はメモリに保存できません。"
        )
        return Result(msg, error=ToolError("rejected_sensitive", msg))
    if context.lang == "fr":
        return Result(f"Souvenir enregistré ({saved['category']}) : « {saved['content']} ».")
    return Result(f"メモリに保存しました（{saved['category']}）：「{saved['content']}」。")


async def oublier_souvenir(context: Context, args: dict) -> Result:
    store = context.state.store
    query = (args.get("requete") or "").strip()
    removed = memory.forget_matching(store, context.user_id, query)
    if not removed:
        msg = (
            f"Aucun souvenir correspondant à « {query} » n'a été trouvé dans ta mémoire."
            if context.lang == "fr" else f"「{query}」に該当するメモリは見つかりませんでした。"
        )
        return Result(msg)
    summary = ", ".join(f"« {r['content']} »" for r in removed[:3])
    if context.lang == "fr":
        return Result(f"Souvenir(s) oublié(s) ({len(removed)}) : {summary}.")
    return Result(f"メモリを削除しました（{len(removed)}件）：{summary}。")


async def chercher_memoire(context: Context, args: dict) -> Result:
    """Complementary mid-conversation memory search: lets the model recall memories on a new topic
    in a long chat via an append-only tool call, without ever mutating messages[0] / KV cache."""
    store = context.state.store
    if not memory.memory_enabled(store, context.user_id):
        return Result("La mémoire personnelle est désactivée." if context.lang == "fr" else "長期メモリはオフです。")
    query = (args.get("requete") or "").strip()
    items = memory.select_relevant(store, context.user_id, query, limit=6)
    if not items:
        return Result(
            f"Aucun souvenir enregistré trouvé pour « {query} »."
            if context.lang == "fr" else f"「{query}」に該当するメモリはありません。"
        )
    lines = [f"- [{it['category']}] {it['content']}" for it in items]
    header = "Souvenirs pertinents retrouvés :" if context.lang == "fr" else "関連するメモリ："
    return Result(header + "\n" + "\n".join(lines))


SAVE = Tool(
    name="memoriser_souvenir",
    feature="memory",
    description=(
        "Enregistre ou met à jour un souvenir durable sur l'utilisateur (préférence, habitude, projet, "
        "information personnelle utile ou correction). À utiliser quand la personne demande explicitement "
        "de retenir quelque chose (« retiens que… », « n'oublie pas… », « dorénavant… ») ou corrige une "
        "information durable. Ne JAMAIS enregistrer de mots de passe, codes, IBAN, données bancaires, "
        "factures ponctuelles ou données confidentielles de clients."
    ),
    parameters={
        "type": "object",
        "properties": {
            "contenu": {
                "type": "string",
                "maxLength": 280,
                "description": "Phrase courte, claire et factuelle à retenir (ex. « Préfère le thé vert au café »).",
            },
            "categorie": {
                "type": "string",
                "enum": list(memory.CATEGORIES),
                "description": "Catégorie du souvenir : preference, habit, project, profile ou correction.",
            },
            "remplace": {
                "type": "string",
                "maxLength": 200,
                "description": "Optionnel : texte ou mot-clé d'un ancien souvenir devenu obsolète à remplacer.",
            },
        },
        "required": ["contenu"],
    },
    budget=2,
    status="thinking",
    prompt="memoire",
    run=memoriser_souvenir,
    private=True,
)

FORGET = Tool(
    name="oublier_souvenir",
    feature="memory",
    description=(
        "Supprime un souvenir enregistré dans la mémoire personnelle de l'utilisateur lorsqu'il demande "
        "d'oublier ou d'effacer une information (« oublie que… », « supprime ça de ta mémoire »)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "requete": {
                "type": "string",
                "maxLength": 200,
                "description": "Mot-clé ou phrase décrivant le souvenir à supprimer.",
            },
        },
        "required": ["requete"],
    },
    budget=2,
    status="thinking",
    prompt="memoire",
    run=oublier_souvenir,
    private=True,
)

SEARCH = Tool(
    name="chercher_memoire",
    feature="memory",
    description=(
        "Recherche des souvenirs personnels enregistrés sur un sujet précis qui n'apparaît pas dans "
        "le résumé initial de la conversation (utile lorsqu'un nouveau sujet survient dans un long échange)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "requete": {
                "type": "string",
                "maxLength": 200,
                "description": "Mots-clés du nouveau sujet à vérifier dans la mémoire personnelle.",
            },
        },
        "required": ["requete"],
    },
    budget=2,
    status="thinking",
    prompt="memoire",
    run=chercher_memoire,
    private=True,
)
