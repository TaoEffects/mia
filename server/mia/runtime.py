"""Generic, tool-agnostic chat execution runtime for Mia.

Coordinates:
- WorkingState + ContextBuilder (System + Memory hook + WorkingState + smart History fitting)
- Streaming LLM rounds + tool dispatch via JSON Schema & ToolError
- Generic `once_per_answer` artifact guard (prevents post-PDF loops without hardcoding tool names)
- Generic `terminal_reply` & `retryable` tool outcomes (no hardcoded `if is_mail` / `if pdf_guard` branches)
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from . import memory, tools as toolbox, verifier
from .context import ContextBuilder
from .family import Model
from .llm import READY, load_fully
from .working_state import WorkingState

log = logging.getLogger("mia")
GONE_CHECK = 2.0
THOUGHT_CHARS = 4000
THOUGHT_EVERY = 0.4


class ChatGone(Exception):
    """The chat was deleted (from another tab) while its answer was waiting or being written."""


@dataclass
class TurnArtifacts:
    parts: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    cards: list[dict] = field(default_factory=list)
    attached: list[dict] = field(default_factory=list)
    mails: list[dict] = field(default_factory=list)
    web_files: list[str] = field(default_factory=list)
    document_files: list[str] = field(default_factory=list)
    verification_ms: float = 0.0
    verification_level: str = "none"


def _event(kind: str, **data) -> str:
    return "data: " + json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n\n"


async def run_chat_turn(
    *,
    state,
    chat_id: str,
    answer_id: str,
    owner_id: str,
    branch: list[dict],
    model: Model,
    options: dict,
    system: str,
    lang: str,
    usable: list[toolbox.Tool],
    artifacts: TurnArtifacts,
    context_builder: ContextBuilder | None = None,
) -> AsyncIterator[str]:
    """Run the tool-calling streaming loop for a single assistant turn (caller holds GPU Slot)."""
    store, backend = state.store, state.backend
    asked = branch[-1]["content"] if branch else ""
    working_state = WorkingState.build(store, owner_id, chat_id, branch)
    builder = context_builder or ContextBuilder(
        memory_provider=lambda uid, q: memory.prompt_block_for_chat(store, uid, chat_id, q, lang)
    )
    messages = builder.build_messages(
        system=system,
        store=store,
        branch=branch,
        model=model,
        lang=lang,
        user_id=owner_id,
        asked=asked,
        working_state=working_state,
    )

    # Respect explicit user refusal of mail preparation (« sans l'envoyer », « juste le texte »)
    mail_refused = bool(asked and toolbox.mails.NEGATIVE.search(toolbox.mails._normalized(asked)))

    checked = time.monotonic()
    thought, thought_sent, thought_new = "", 0.0, False
    used: dict[str, int] = {}
    completed_once_tools: set[str] = set()
    tool_outcomes: list[verifier.ToolOutcome] = []
    rounds = 0

    ctx = toolbox.Context(
        state=state,
        lang=lang,
        asked=asked,
        model=model,
        branch=branch,
        user_id=owner_id,
        web_files=artifacts.web_files,
        document_files=artifacts.document_files,
        chat_id=chat_id,
        answer_id=answer_id,
        deep=bool(options.get("profonde")),
        working_state=working_state,
    )
    last_round = toolbox.max_rounds(ctx.deep)

    while True:
        rounds += 1
        safe = await toolbox.safe_tools(usable, ctx)
        offer, choice = toolbox.offered(safe, used, rounds, options.get("internet"), ctx.private_seen, ctx.deep)
        if completed_once_tools:
            offer = [t for t in offer if not (t.once_per_answer and t.name in completed_once_tools)]
        if mail_refused:
            offer = [t for t in offer if t.name not in (toolbox.mails.PREPARE.name, toolbox.mails.UPDATE_DRAFT.name)]
        if not offer:
            choice = "none"

        round_options = {k: v for k, v in options.items() if k not in ("tools", "tool_choice")}
        if model.temperature is not None:
            round_options["temperature"] = model.temperature
        if offer:
            round_options |= {"tools": [tool.spec() for tool in offer], "tool_choice": choice}

        offered = {tool.name: tool for tool in offer}
        calls: list[dict] = []
        said: list[str] = []
        thinking = False
        round_started_text = False

        async with contextlib.aclosing(backend.stream(messages, model, round_options)) as generation:
            async for piece in generation:
                if piece.kind == "thinking":
                    if not thinking:
                        thinking = True
                        yield _event("status", code="thinking")
                    thought, thought_new = (thought + piece.text)[-THOUGHT_CHARS:], True
                    if time.monotonic() - thought_sent > THOUGHT_EVERY:
                        thought_sent, thought_new = time.monotonic(), False
                        yield _event("thinking", text=thought)
                    continue
                if thought_new:
                    thought_sent, thought_new = time.monotonic(), False
                    yield _event("thinking", text=thought)
                if piece.kind == "tool":
                    calls = json.loads(piece.text)
                    continue
                said.append(piece.text)
                if not round_started_text:
                    round_started_text = True
                    if artifacts.parts and not "".join(artifacts.parts).endswith(("\n", " ")) and not piece.text.startswith(("\n", " ")):
                        artifacts.parts.append("\n\n")
                        yield _event("delta", text="\n\n")
                artifacts.parts.append(piece.text)
                yield _event("delta", text=piece.text)
                if time.monotonic() - checked > GONE_CHECK:
                    checked = time.monotonic()
                    if not store.message_exists(answer_id):
                        raise ChatGone

        if not calls:
            break
        if rounds >= last_round:
            log.warning("model kept calling tools after %d rounds", rounds)
            break

        ran = sum(used.values())
        messages = messages + [{
            "role": "assistant",
            "content": "".join(said),
            "tool_calls": [
                {
                    "id": c.get("id") or f"appel-{ran + i}",
                    "type": "function",
                    "function": {"name": c.get("name", ""), "arguments": c.get("arguments", "")},
                }
                for i, c in enumerate(calls)
            ],
        }]
        asked_calls = messages[-1]["tool_calls"]
        terminal_reply: str | None = None

        for i, call in enumerate(calls):
            tool = offered.get(call.get("name", ""))
            if tool and ctx.private_seen and tool.outbound:
                safe_call = await toolbox.safe_tools([tool], ctx)
                tool = safe_call[0]
            raw_args = call.get("arguments")
            args = tool.arguments(raw_args) if tool else None

            if tool is not None and tool.once_per_answer and tool.name in completed_once_tools:
                result_text = toolbox.devis.ALREADY_MADE[lang]
            elif tool is None or used.get(tool.name, 0) >= tool.budget or (ctx.private_seen and tool.outbound):
                result_text = toolbox.told["refused"][lang]
            elif args is None:
                missing = tool.missing_required(raw_args)
                detail = f" ({tool.name}" + (f", requis : {', '.join(missing)}" if missing else "") + ")"
                result_text = toolbox.told["invalid"][lang] + detail
            else:
                ctx.private_seen |= tool.private
                used[tool.name] = used.get(tool.name, 0) + 1
                shown = {"query": str(args[tool.detail])} if args.get(tool.detail) else {}
                yield _event("status", code=tool.status, **shown)
                tool_ok = True
                err_code = ""
                try:
                    limit = tool.timeout if tool.timeout is not None else toolbox.TIMEOUT
                    done = await asyncio.wait_for(tool.run(ctx, args), limit)
                    if not isinstance(done, toolbox.Result):
                        raise TypeError(f"{tool.name} returned {type(done).__name__}, not a Result")
                    if done.error is not None:
                        tool_ok = False
                        err_code = done.error.code
                except TimeoutError:
                    log.warning("tool %s timed out after %.1fs", tool.name, limit)
                    tool_ok, err_code = False, "timeout"
                    done = toolbox.Result(toolbox.told["timeout"][lang])
                except Exception as e:  # noqa: BLE001
                    log.warning("tool %s failed: %r", tool.name, e)
                    tool_ok, err_code = False, type(e).__name__
                    done = toolbox.Result(toolbox.told["failed"][lang])

                tool_outcomes.append(verifier.ToolOutcome(
                    name=tool.name, ok=tool_ok, error_code=err_code, summary=done.text[:300], args=args,
                ))
                if await backend.state(model.engine) != READY:
                    await load_fully(backend, model.engine)

                ctx.allowed_urls.update(s["url"] for s in done.sources + done.cards if s.get("url"))
                if done.mails:
                    artifacts.mails += done.mails
                    yield _event("mails", items=done.mails)
                if done.files:
                    artifacts.attached += [{**f, "tool": tool.name, "args": args} for f in done.files]
                    if tool.once_per_answer:
                        completed_once_tools.add(tool.name)
                known = {s["url"] for s in artifacts.sources}
                artifacts.sources += [s for s in done.sources if s["url"] not in known]
                artifacts.cards += [c for c in done.cards if toolbox.annonces.web_url(c.get("url", ""))]
                yield _event("sources", items=artifacts.sources)
                if done.cards:
                    yield _event("cards", items=artifacts.cards)
                if done.files:
                    yield _event("files", items=artifacts.attached)
                if done.terminal_reply is not None and not done.retryable:
                    terminal_reply = done.terminal_reply
                result_text = done.text

            messages.append({"role": "tool", "tool_call_id": asked_calls[i]["id"], "content": result_text})
            if terminal_reply is not None:
                break

        if terminal_reply is not None:
            # Replace any speculative pre-tool text with the authoritative server confirmation
            artifacts.parts.clear()
            artifacts.parts.append(terminal_reply)
            yield _event("delta", text=terminal_reply)
            break

        if not store.message_exists(answer_id):
            raise ChatGone

    # Risk-proportioned verification (deterministic < 1ms; adaptive independent LLM pass only when warranted)
    final_text = "".join(artifacts.parts)
    if final_text.strip():
        verifying_sent = False

        async def _emit_verifying():
            nonlocal verifying_sent
            verifying_sent = True

        vres = await verifier.verify_turn(
            state=state,
            owner_id=owner_id,
            model=model,
            asked=asked,
            answer_text=final_text,
            artifacts=artifacts,
            tool_outcomes=tool_outcomes,
            working_state=working_state,
            on_llm_start=_emit_verifying,
        )
        artifacts.verification_ms = vres.duration_ms
        artifacts.verification_level = vres.level
        if verifying_sent:
            yield _event("status", code="verifying")
        if vres.correction and not vres.passed:
            note = "\n\n" + vres.correction.strip()
            artifacts.parts.append(note)
            yield _event("delta", text=note)
