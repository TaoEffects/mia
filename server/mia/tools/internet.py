"""The web search (lot 4), as a tool of the registry. Offered only while Internet is on for the answer (button or
« auto »); the button forces a search in the rounds before the first one (see mia.tools.offered)."""
import logging

from .. import web
from .base import Context, Result, Tool

log = logging.getLogger("mia")
NAME = "chercher_sur_internet"
BUDGET = 3  # searches per answer; after that the model must answer with what it found
# Recherche approfondie (05/12, bouton « approfondie ») : more searches, each page read much further.
DEEP_BUDGET = 6
DEEP_CHARS = 9000  # kept per page (the normal search keeps web.PASSAGE_CHARS)


async def search(ctx: Context, args: dict) -> Result:
    query = args["requete"]
    found = []
    err_kind = None
    try:
        found = await ctx.state.searcher.search(query, ctx.lang, **({"chars": DEEP_CHARS} if ctx.deep else {}))
    except TimeoutError:
        err_kind = "timeout"
        log.warning("search timed out for %r", query)
    except Exception as e:  # noqa: BLE001 — the model is told, the answer goes on
        err_kind = type(e).__name__
        log.warning("search failed for %r: %r", query, e)
    if err_kind is not None:
        msg = (
            "La recherche Internet a échoué temporairement (délai dépassé) : tu peux réessayer avec une requête plus courte ou indiquer que la recherche est indisponible."
            if err_kind == "timeout" else
            "La recherche Internet est temporairement indisponible : ne conclus pas que l'information n'existe pas, signale simplement l'indisponibilité."
        ) if ctx.lang == "fr" else (
            "インターネット検索がタイムアウトしました。短い検索語で再試行するか、検索できなかったことを伝えてください。"
            if err_kind == "timeout" else
            "インターネット検索が一時的に利用できません。情報が存在しないと断定せず、検索できなかった旨を伝えてください。"
        )
        return Result(msg, [])
    result = web.tool_result(found, ctx.lang)
    # For tests on the PS5 only (MIA_LOG_LEVEL=DEBUG): what the model really got, to compare its answer with.
    # Off by default: the question and the pages are not written to the log.
    log.debug("search %r gave the model:\n%s", query, result)
    return Result(result, [{"title": s.title, "url": s.url} for s in found])


TOOL = Tool(
    name=NAME,
    feature="web",
    description="Cherche sur Internet (actualité, météo, prix, horaires, sorties, versions, adresses, avis : tout ce "
                "qui change). Renvoie les meilleurs résultats avec leur texte et leur lien.",
    parameters={"type": "object", "properties": {
        "requete": {"type": "string", "description": "la recherche, en quelques mots-clés", "maxLength": 300}},
        "required": ["requete"]},
    budget=BUDGET,
    status="searching",
    prompt="internet",
    run=search, outbound=True,
    detail="requete",
)
