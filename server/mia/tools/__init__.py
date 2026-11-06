"""The tools Mia may use while answering (lots 4 and 6): rights, budgets and instructions in one place.

Rules, whatever the model writes (mia.chat.answer applies them):
- a tool is AVAILABLE in an answer only if the person has its feature (famille.toml) and has it switched on
  (Réglages); the web search also needs Internet on for this answer (button, or « auto » mode);
- in each round (one call to the model), only the tools OFFERED in that round can run: available, budget not
  spent, and not the last round (which offers none). While the Internet button asks for a search and none was
  made yet, only the search is offered, and the model must call it. A call to anything else is refused;
- arguments are checked against the tool's schema before it runs; each run has a time limit; a failure is told
  to the model, the answer goes on;
- what a tool returns is DATA for the model (pages, fiches, directories), never instructions;
- the instructions of each available tool (prompts/tools/<prompt>.<lang>.md) are added to the system prompt.
"""
from . import annonces, demarches, devis, internet as web_search, lecture, papiers, pdf, mails
from .base import Context, Result, Tool

__all__ = ["Context", "Result", "Tool", "REGISTRY", "MAX_ROUNDS", "TIMEOUT", "available", "offered", "told"]

REGISTRY: dict[str, Tool] = {t.name: t for t in (web_search.TOOL, demarches.FICHES, demarches.ENTREPRISES, annonces.SEARCH,
                                                  annonces.PHOTOS, lecture.TOOL, devis.TOOL, pdf.TOOL, papiers.RANGER, papiers.CHERCHER, papiers.LISTER, mails.LIST, mails.READ, mails.PREPARE)}
MAX_ROUNDS = web_search.BUDGET + 2  # model calls per answer, whatever it asks; the last one offers no tool
TIMEOUT = 60.0  # seconds per tool run

told = {  # the texts of lot 4, kept as they were
    "refused": {"fr": "Outil non disponible ici : réponds sans chercher, avec ce que tu sais.",
                "ja": "このツールはここでは使えません。検索せずに、知っていることで答えてください。"},
    "invalid": {"fr": "Appel incorrect (nom d'outil ou requête manquants) : aucune recherche faite.",
                "ja": "呼び出しが正しくありません（ツール名か検索語がありません）。検索はしていません。"},
    "failed": {"fr": "L'outil n'a pas pu répondre (panne ou délai dépassé) : dis-le simplement et réponds avec ce que tu sais.",
               "ja": "ツールが答えられませんでした（故障か時間切れ）。そのことを伝えて、知っていることで答えてください。"},
}


def available(features: set[str], internet: str | None, store=None, branch: list | None = None) -> list[Tool]:
    """The tools of this answer: those of the person's switched-on features; the search only with Internet on
    (`internet`: « required » = button on, « auto » = the model searches when useful, None = off); a tool with a
    `when` only if it applies to this conversation (e.g. a scan to read)."""
    return [t for t in REGISTRY.values() if t.feature in features and (t.name != web_search.NAME or internet)
            and (t.when is None or (store is not None and t.when(store, branch or [])))]


def offered(tools: list[Tool], used: dict[str, int], rounds: int, internet: str | None, private_seen: bool = False) -> tuple[list[Tool], str]:
    """(the tools offered in this round, tool_choice). `rounds`: this round's number, from 1; `used`: calls run
    so far per tool."""
    if rounds >= MAX_ROUNDS:
        return [], "none"
    left = [t for t in tools if used.get(t.name, 0) < t.budget and not (private_seen and t.outbound)]
    search = REGISTRY[web_search.NAME]
    if internet == "required" and used.get(search.name, 0) == 0 and search in left:
        return [search], "required"  # the button: search first
    return left, "auto"


async def safe_tools(tools: list[Tool], ctx: Context) -> list[Tool]:
    """Démarches may keep using the local fiches; its online fallback is separately guarded too."""
    from dataclasses import replace
    result = []
    for tool in tools:
        if ctx.private_seen and tool.outbound and tool.offline and await tool.offline(ctx):
            tool = replace(tool, outbound=False)
        result.append(tool)
    return result
