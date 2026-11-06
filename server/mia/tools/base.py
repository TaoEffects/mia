"""What a tool is: its right (a feature of famille.toml), its budget, its instructions and what it runs."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


@dataclass
class Result:
    text: str  # what the model reads (data, never instructions: each tool says so in its text)
    sources: list[dict] = field(default_factory=list)  # {"title", "url"}: shown under the answer
    cards: list[dict] = field(default_factory=list)  # {title, url, image: file id or None, facts}
    files: list[dict] = field(default_factory=list)  # owned file references shown under the answer
    mails: list[dict] = field(default_factory=list)


@dataclass
class Context:
    """What a tool may use: the app's services (state), the answer's language, the person's own last message,
    and the model writing the answer. That model is loaded and its GPU slot is held by the answer: a tool that
    asks it something uses it as it is and never takes the slot again (it could not: the slot is not reentrant)."""
    state: Any
    lang: str
    asked: str
    model: Any
    user_id: str = ""
    web_files: list[str] = field(default_factory=list)  # created during this answer, including an interrupted tool
    document_files: list[str] = field(default_factory=list)  # PDFs created during this answer
    branch: list = field(default_factory=list)  # the conversation up to the person's message (store.branch)
    paper_files: set[str] = field(default_factory=set)  # papers already returned under this answer
    chat_id: str = ""
    answer_id: str = ""
    private_seen: bool = False
    allowed_urls: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Tool:
    name: str  # what the model calls
    feature: str  # the famille.toml feature that gives the right, switched on/off in Réglages
    description: str
    parameters: dict  # JSON schema of an object; properties of type string (maxLength) or integer (minimum/maximum)
    budget: int  # calls per answer
    status: str  # status code shown while it runs
    prompt: str  # prompts/tools/<prompt>.<lang>.md, added to the instructions when the tool is available
    run: Callable[[Context, dict], Awaitable[Result]]
    detail: str = ""  # the argument shown with the status (e.g. the search words)
    timeout: float | None = None  # seconds for one run; None: mia.tools.TIMEOUT
    when: Callable[[Any, list], bool] | None = None  # (store, branch) -> offered in this conversation at all

    private: bool = False  # reads account data beyond what the person wrote
    outbound: bool = False  # model-selected parameters leave for the public network

    offline: Callable[[Context], Awaitable[bool]] | None = None  # a verified local-only implementation

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}

    def arguments(self, raw: str | None) -> dict | None:
        """The call's arguments checked against the schema, or None: nothing runs. Strings are stripped and cut
        to their maxLength, integers kept within their bounds, other keys dropped; a required one missing or
        empty is an invalid call."""
        try:
            given = json.loads(raw or "{}")
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(given, dict):
            return None
        out = {}
        for key, schema in self.parameters.get("properties", {}).items():
            value = given.get(key)
            if value is None:
                continue
            if schema["type"] == "string":
                if not isinstance(value, (str, int, float)):
                    return None
                value = str(value).strip()[: schema.get("maxLength", 300)]
                if not value:
                    continue
            elif schema["type"] == "boolean":
                if not isinstance(value, bool):
                    return None
            elif schema["type"] == "integer":
                if isinstance(value, bool):
                    return None
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    return None
                value = max(schema.get("minimum", value), min(value, schema.get("maximum", value)))
            else:
                raise ValueError(f"unsupported schema type {schema['type']!r} in {self.name}")
            out[key] = value
        if any(k not in out for k in self.parameters.get("required", [])):
            return None
        return out
