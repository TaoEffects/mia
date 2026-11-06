"""The web search (lot 4), as a tool of the registry. Offered only while Internet is on for the answer (button or
« auto »); the button forces a search in the rounds before the first one (see mia.tools.offered)."""
import logging

from .. import web
from .base import Context, Result, Tool

log = logging.getLogger("mia")
NAME = "chercher_sur_internet"
BUDGET = 3  # searches per answer; after that the model must answer with what it found


async def search(ctx: Context, args: dict) -> Result:
    query = args["requete"]
    found = []
    try:
        found = await ctx.state.searcher.search(query, ctx.lang)
    except Exception as e:  # noqa: BLE001 — the model is told, the answer goes on
        log.warning("search failed: %r", e)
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
