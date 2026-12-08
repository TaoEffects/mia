"""Modular ContextBuilder for Mia chat: assembles System + Memory (extension hook) + WorkingState + History.

Replaces brittle character-only truncation with smart history fitting that trims verbose older tool
outputs first before dropping user/assistant turns, while preserving tool_call/tool result pairing.
"""
from __future__ import annotations

from typing import Callable

from . import files
from .family import Model
from .working_state import WorkingState

HISTORY_SHARE = 0.6
CHARS_PER_TOKEN = 3
OLD_TOOL_TRIM = 1200  # compress older tool outputs beyond this length when nearing context budget

MemoryProvider = Callable[[str, str], str]


def fit_history(history: list[dict], model: Model) -> list[dict]:
    """Fit conversation history within the model's context budget.
    1. If history exceeds budget, first compact verbose tool results from older turns (all except the last 4 messages).
    2. Then drop oldest messages while never splitting a tool_calls / tool result pair."""
    budget = int(model.context * HISTORY_SHARE * CHARS_PER_TOKEN)
    total = sum(files.size_of(m.get("content", "")) for m in history)

    working = history
    if total > budget and len(history) > 4:
        compacted: list[dict] = []
        cutoff = len(history) - 4
        for idx, m in enumerate(history):
            if idx < cutoff and m.get("role") == "tool" and isinstance(m.get("content"), str) and len(m["content"]) > OLD_TOOL_TRIM:
                compacted.append({**m, "content": m["content"][:OLD_TOOL_TRIM] + "\n[… extrait raccourci]"})
            else:
                compacted.append(m)
        working = compacted

    remaining = budget
    kept: list[dict] = []
    for m in reversed(working):
        remaining -= files.size_of(m.get("content", ""))
        if remaining < 0 and kept:
            break
        kept.append(m)
    kept.reverse()
    # Never start on a tool result cut from its call (or a call cut from its result)
    while len(kept) > 1 and (kept[0].get("role") == "tool" or kept[0].get("tool_calls")):
        kept.pop(0)
    return kept


class ContextBuilder:
    """Assembles the message list for a chat turn from 4 clean, independent layers."""

    def __init__(self, memory_provider: MemoryProvider | None = None):
        self._memory_provider = memory_provider

    def build_messages(
        self,
        *,
        system: str,
        store,
        branch: list[dict],
        model: Model,
        lang: str,
        user_id: str = "",
        asked: str = "",
        working_state: WorkingState | None = None,
    ) -> list[dict]:
        budget = int(model.context * HISTORY_SHARE * CHARS_PER_TOKEN)
        sys_parts: list[str] = []
        if system and system.strip():
            sys_parts.append(system.strip())
        if self._memory_provider and user_id:
            try:
                mem = (self._memory_provider(user_id, asked) or "").strip()
                if mem:
                    sys_parts.append(mem)
            except Exception:
                pass
        raw_history = files.for_model(store, branch, model, lang, budget)
        history = fit_history(raw_history, model)
        # Note: WorkingState handles (doc_1, doc_2...) are embedded deterministically inside
        # files.for_model() on the turns that created them, so we NEVER mutate messages[0] or
        # inject transient prefixes into history[-1] that would disappear on the next turn and
        # invalidate llama.cpp's SWA/recurrent KV-cache checkpoints.
        # Any future memory_provider must likewise return a conversation-pinned snapshot.
        final_system = "\n\n".join(sys_parts)
        return ([{"role": "system", "content": final_system}] if final_system else []) + history
