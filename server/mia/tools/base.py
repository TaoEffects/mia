"""What a tool is: its right (a feature of famille.toml), its budget, its instructions, JSON Schema validation,
and structured results (including terminal confirmations and bounded review retries)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


@dataclass
class ToolError:
    """Structured error returned to the model so it can recover cleanly without opaque generic messages."""
    code: str  # e.g. 'invalid_args', 'not_found', 'review_failed', 'timeout', 'unavailable'
    message: str
    hint: str = ""
    candidates: list[str] = field(default_factory=list)

    def format(self, lang: str = "fr") -> str:
        parts = [self.message]
        if self.candidates:
            label = "Options disponibles" if lang == "fr" else "利用可能な候補"
            parts.append(f"{label} : {', '.join(self.candidates)}.")
        if self.hint:
            parts.append(self.hint)
        return " ".join(p.strip() for p in parts if p and p.strip())


@dataclass
class Result:
    text: str  # what the model reads (data, never instructions: each tool says so in its text)
    sources: list[dict] = field(default_factory=list)  # {"title", "url"}: shown under the answer
    cards: list[dict] = field(default_factory=list)  # {title, url, image: file id or None, facts}
    files: list[dict] = field(default_factory=list)  # owned file references shown under the answer
    mails: list[dict] = field(default_factory=list)
    error: ToolError | None = None
    # When set, the runtime finishes the turn immediately with this exact server-authored reply
    # (e.g. a frozen mail confirmation card so the model can never invent a sent status).
    terminal_reply: str | None = None
    # When True and budget remains, the runtime lets the model self-correct on the next round.
    retryable: bool = False


@dataclass
class Context:
    """What a tool may use: the app's services (state), the answer's language, the person's own last message,
    the explicit WorkingState of this conversation, and the model writing the answer."""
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
    deep: bool = False  # recherche approfondie: more searches, pages read further (tools/internet.py)
    working_state: Any = None  # WorkingState instance for explicit doc/draft/upload references


def _validate_value(value: Any, schema: dict, tool_name: str, depth: int = 0) -> tuple[bool, Any]:
    """Validate and normalize a JSON value against a subset of JSON Schema (string, integer, number,
    boolean, array, object, enum). Returns (ok, normalized_value)."""
    if depth > 6:
        return False, None
    kind = schema.get("type")
    if kind == "string":
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            return False, None
        s = str(value).strip()[: schema.get("maxLength", 300)]
        if not s:
            return True, ""
        enum = schema.get("enum")
        if enum is not None and s not in enum:
            return False, None
        return True, s
    if kind == "boolean":
        return (isinstance(value, bool), value)
    if kind == "integer":
        if isinstance(value, bool):
            return False, None
        try:
            n = int(value)
        except (TypeError, ValueError):
            return False, None
        n = max(schema.get("minimum", n), min(n, schema.get("maximum", n)))
        return True, n
    if kind == "number":
        if isinstance(value, bool):
            return False, None
        try:
            f = float(value)
        except (TypeError, ValueError):
            return False, None
        if schema.get("minimum") is not None:
            f = max(float(schema["minimum"]), f)
        if schema.get("maximum") is not None:
            f = min(float(schema["maximum"]), f)
        return True, f
    if kind == "array":
        if not isinstance(value, list):
            return False, None
        item_schema = schema.get("items", {"type": "string"})
        max_items = schema.get("maxItems", 100)
        out_list = []
        for item in value[:max_items]:
            ok, norm = _validate_value(item, item_schema, tool_name, depth + 1)
            if not ok:
                return False, None
            out_list.append(norm)
        return True, out_list
    if kind == "object":
        if not isinstance(value, dict):
            return False, None
        props = schema.get("properties", {})
        out_obj = {}
        for k, sub in props.items():
            v = value.get(k)
            if v is None:
                continue
            ok, norm = _validate_value(v, sub, tool_name, depth + 1)
            if not ok:
                return False, None
            if sub.get("type") == "string" and norm == "":
                continue
            out_obj[k] = norm
        if any(req not in out_obj for req in schema.get("required", [])):
            return False, None
        return True, out_obj
    raise ValueError(f"unsupported schema type {kind!r} in {tool_name}")


@dataclass(frozen=True)
class Tool:
    name: str  # what the model calls
    feature: str  # the famille.toml feature that gives the right, switched on/off in Réglages
    description: str
    parameters: dict  # JSON schema of an object (string, integer, number, boolean, array, object, enum)
    budget: int  # calls per answer
    status: str  # status code shown while it runs
    prompt: str  # prompts/tools/<prompt>.<lang>.md, added to the instructions when the tool is available
    run: Callable[[Context, dict], Awaitable[Result]]
    detail: str = ""  # the argument shown with the status (e.g. the search words)
    timeout: float | None = None  # seconds for one run; None: mia.tools.TIMEOUT
    when: Callable[[Any, list], bool] | None = None  # (store, branch) -> offered in this conversation at all

    private: bool = False  # reads account data beyond what the person wrote
    outbound: bool = False  # model-selected parameters leave for the public network
    once_per_answer: bool = False  # if True, once this tool produces files/artifacts, stop offering it in this turn

    offline: Callable[[Context], Awaitable[bool]] | None = None  # a verified local-only implementation

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}

    def arguments(self, raw: str | None) -> dict | None:
        """The call's arguments checked against the schema, or None: nothing runs."""
        try:
            given = json.loads(raw or "{}")
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(given, dict):
            return None
        ok, out = _validate_value(given, {"type": "object", **self.parameters}, self.name)
        return out if ok else None

    def missing_required(self, raw: str | None) -> list[str]:
        try:
            given = json.loads(raw or "{}")
        except (json.JSONDecodeError, TypeError):
            given = {}
        if not isinstance(given, dict):
            given = {}
        return [k for k in self.parameters.get("required", []) if not given.get(k)]
