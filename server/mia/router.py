"""The real backend: the llama.cpp router of the PS5 (model states and loading, port 8080) and the
waiting line in front of it (answers, port 8081, server/ps5-llm-file in src/llm).

The router holds one model at a time (models-max 1). Open WebUI uses it too until the switch-over:
its requests can change the loaded model at any time, so states are always read from the router.
"""
import asyncio
import json
import time
from collections.abc import AsyncIterator

import httpx

from .family import Model
from .llm import ASLEEP, LOADING, READY, WAITING, Piece

STATES = {"loaded": READY, "loading": LOADING}  # anything else (unloaded, failed…) is asleep
LOAD_TIMEOUT = 360  # seconds: a model loads in ~40 s, more if another one is finishing an answer
POLL = 1.0
TEMPERATURE = 0.6  # as in Open WebUI


class LoadError(Exception):
    pass


class Interrupted(Exception):
    """The model's answer stream ended before the model said it was over (connection cut, crash)."""


class RouterBackend:
    def __init__(self, router_url: str, queue_url: str, api_key: str, transport: httpx.AsyncBaseTransport | None = None):
        headers = {"Authorization": f"Bearer {api_key}"}
        self._router = httpx.AsyncClient(base_url=router_url, headers=headers, timeout=30, transport=transport)
        self._queue = httpx.AsyncClient(base_url=queue_url, headers=headers, timeout=httpx.Timeout(30, read=900),
                                        transport=transport)
        self._waiting: str | None = None  # engine whose load the router refused for now (model limit reached)

    async def _states(self) -> dict[str, str]:
        r = await self._router.get("/models")
        r.raise_for_status()
        return {m["id"]: STATES.get((m.get("status") or {}).get("value"), ASLEEP) for m in r.json()["data"]}

    async def state(self, engine: str) -> str:
        try:
            state = (await self._states()).get(engine, ASLEEP)
        except httpx.HTTPError:
            return ASLEEP
        return WAITING if state == ASLEEP and self._waiting == engine else state

    async def load(self, engine: str) -> None:
        """Asks the router to load `engine` and waits until it is loaded (the caller holds the slot)."""
        end = time.monotonic() + LOAD_TIMEOUT
        try:
            while True:
                state = (await self._states()).get(engine, ASLEEP)
                if state == READY:
                    return
                if state == ASLEEP:  # not (or no longer) loading: ask, again if Open WebUI took the GPU meanwhile
                    r = await self._router.post("/models/load", json={"model": engine})
                    if r.status_code >= 400 and b"limit" in r.content:
                        self._waiting = engine  # another answer is being written: asked again next round
                    elif r.status_code >= 400:
                        raise LoadError(f"router refused to load {engine}: {r.status_code} {r.text[:200]}")
                    else:
                        self._waiting = None
                if time.monotonic() > end:
                    raise LoadError(f"{engine} not loaded after {LOAD_TIMEOUT} s")
                await asyncio.sleep(POLL)
        finally:
            if self._waiting == engine:
                self._waiting = None

    async def stream(self, messages: list[dict], model: Model, options: dict) -> AsyncIterator[Piece]:
        from contextlib import aclosing
        from .llm import drain_stream, wait_out
        if options.get("agent_metrics"):
            finished = False
            try:
                async with aclosing(self._stream(messages, model, options)) as generation:
                    async for piece in generation:
                        yield piece
                finished = True
            finally:
                if not finished:
                    # Only explicit Stop/shutdown owns this producer; browser requests returned 202.
                    # Closing its relay connection cancels its upstream generation. Keep the GPU
                    # slot until the router confirms completion instead of handing it off early.
                    idle = asyncio.create_task(self._agent_idle(model.engine))
                    await wait_out(idle)
            return
        async with aclosing(drain_stream(self._stream(messages, model, options))) as stream:
            async for piece in stream:
                yield piece

    async def _agent_idle(self, engine):
        while True:
            try:
                r = await self._router.get("/models")
                r.raise_for_status()
                model = next((m for m in r.json()["data"] if m["id"] == engine), None)
                if model is None or model.get("status", {}).get("value") not in {"loaded", "loading"}:
                    return
                args = model["status"].get("args", [])
                if "--port" in args and model["status"]["value"] == "loaded":
                    port = int(args[args.index("--port")+1])
                    host = self._router.base_url.host
                    # The worker port comes from the trusted router, never a project/tool argument.
                    slots = await self._router.get(f"http://{host}:{port}/slots")
                    slots.raise_for_status()
                    if not any(slot.get("is_processing") for slot in slots.json()):
                        return
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                pass
            await asyncio.sleep(.2)

    async def _stream(self, messages: list[dict], model: Model, options: dict) -> AsyncIterator[Piece]:
        """The answer, piece by piece. llama.cpp ends a complete answer with a chunk carrying a
        finish_reason (stop, length…) and then « data: [DONE] ». Either one counts as the end; if the stream
        stops before both, the answer was cut: Interrupted is raised, so it is never saved as complete."""
        temp = options.get("temperature", TEMPERATURE)
        body = {
            "model": model.engine,
            "messages": messages,
            "stream": True,
            "max_tokens": min(options.get("max_tokens", 4096), 4096),
            "temperature": temp,  # 0 for a tool's exact reading (OCR)
            "chat_template_kwargs": {"enable_thinking": bool(options.get("réflexion"))},
        }
        # Conversational chat sampling: min_p trims low-probability foreign-token intrusions on Qwen MoE,
        # while a mild presence_penalty reduces repetitive phrasings without disturbing JSON/tools or OCR.
        if not options.get("agent_metrics") and temp > 0:
            body["top_p"] = options.get("top_p", 0.85)
            body["min_p"] = options.get("min_p", 0.05)
            if not options.get("tools") or options.get("tool_choice") != "required":
                body["presence_penalty"] = options.get("presence_penalty", 0.15)
        if options.get("agent_metrics"):
            body["max_tokens"] = min(options.get("max_tokens", 8192), 8192)
            body["stream_options"] = {"include_usage": True}
            body["reasoning_budget_tokens"] = options.get("reasoning_budget_tokens", 1024)
        if options.get("tools"):
            body["tools"] = options["tools"]
            body["tool_choice"] = options.get("tool_choice", "auto")
        calls: dict[int, dict] = {}  # tool calls arrive in pieces: id and name first, then the arguments
        async with self._queue.stream("POST", "/v1/chat/completions", json=body) as r:
            if r.status_code >= 400:
                raise RuntimeError(f"model error {r.status_code}")  # upstream bodies can echo private instructions
            finished = False
            metrics = {}
            async for line in r.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:].strip()
                if data == "[DONE]":
                    finished = True
                    break
                chunk = json.loads(data)
                for key in ("usage", "timings"):
                    if chunk.get(key):
                        metrics[key] = chunk[key]
                if "error" in chunk:
                    raise RuntimeError(str(chunk["error"].get("message", chunk["error"])))
                choice = (chunk.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content"):
                    yield Piece("thinking", delta["reasoning_content"])
                if delta.get("content"):
                    yield Piece("text", delta["content"])
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    call["id"] = part.get("id") or call["id"]
                    fn = part.get("function") or {}
                    call["name"] += fn.get("name") or ""
                    call["arguments"] += fn.get("arguments") or ""
                if choice.get("finish_reason"):
                    finished = True
                    metrics["finish_reason"] = choice["finish_reason"]
            if not finished:
                raise Interrupted("the model's answer was cut off")
            if calls:
                yield Piece("tool", json.dumps([calls[i] for i in sorted(calls)]))
            if options.get("agent_metrics"):
                yield Piece("metrics", json.dumps(metrics))
