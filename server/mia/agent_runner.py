"""Persistent bounded tool loop. A browser disconnect never owns/cancels the producer."""
import asyncio
import contextlib
import gc
import json
import math
import re
import shutil
import tempfile
import time
import urllib.parse
from collections import Counter
from pathlib import Path

import httpx

from .agent_assets import run_sandbox_command
from .agent_tools import TOOLS, VERIFIER_TOOLS, execute, browser_checks, _call_checker
from .llm import load_fully
from .router import Interrupted

SYSTEM = (Path(__file__).parent.parent / "prompts" / "agent.md").read_text()
VERIFIER_SYSTEM = (Path(__file__).parent.parent / "prompts" / "agent_verifier.md").read_text()
REFLECTION = {"quick": 256, "balanced": 1024, "deep": 3072}
# Limits of one request (Qwen4, 128k, 4/12): long jobs are allowed, a loop is caught instead.
MAX_TURNS = 200
VERIFIER_MAX_TURNS = 8
OUTPUT_BUDGET = 400_000
TIME_LIMIT_S = 4 * 3600
SAME_ACTION_LIMIT = 3
MAX_LOOP_STRIKES = 3
MAX_AUTONOMY_NUDGES = 3
MAX_VERIFY_ROUNDS = 2
MAX_STREAM_RETRIES = 2
PLAN_REMINDER_INTERVAL = 8
PSI_MODERATE_AVG10 = 10.0
PSI_CRITICAL_AVG10 = 25.0
MEM_CRITICAL_NO_SWAP_MIB = 48.0
SWAP_CRITICAL_MIB = 512.0
SWAP_MODERATE_MIB = 1024.0
MEM_MODERATE_LOW_SWAP_MIB = 120.0
HEAVY_TOOLS = frozenset({"run_checks", "capture_screenshot", "generate_image"})
ACTIVE = {"queued", "running", "awaiting_approval", "stopping"}

_PERMISSION_PATTERNS = re.compile(
    r"(?i)("
    r"souhaitez[- ]vous que je|veux[- ]tu que je|voulez[- ]vous que je|"
    r"puis[- ]je (continuer|poursuivre|passer|commencer|lancer)|"
    r"dois[- ]je (continuer|poursuivre|passer)|"
    r"est[- ]ce que je (continue|poursuis|passe)|"
    r"tu veux que je (continue|poursuive|passe)|"
    r"valides?[- ]tu|confirmez?[- ]vous|autorises?[- ]tu|"
    r"pr[eê]t(?:e)? (?:pour|à passer à) la (?:phase|étape|suite)|"
    r"on passe à la (?:phase|étape|suite)\s*\?|"
    r"je continue\s*\?|je poursuis\s*\?|"
    r"do you want me to (?:continue|proceed)|shall i (?:continue|proceed)|"
    r"would you like me to (?:continue|proceed)"
    r")"
)

_AUTONOMY_HINTS = re.compile(
    r"(?i)(autonom|sans demander|ne demande pas|jusqu'au bout|de a [àa] z|"
    r"toutes les (?:phases|étapes)|encha[iî]ne|complet|compl[eè]te|tout faire)"
)

_REMAINING_HINTS = re.compile(r"(?i)(travail restant|t[âa]ches? restantes?|[àa] faire|\[\s\]|phase\s*\d|étape\s*\d)")


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content or "")


def strip_images(messages: list[dict], *, keep_last_n: int = 0) -> list[dict]:
    """Replace base64 image_url blocks in older messages so neither context nor SQLite bloats."""
    image_indices = [
        i for i, m in enumerate(messages)
        if isinstance(m.get("content"), list) and any(
            isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"]
        )
    ]
    keep = set(image_indices[-keep_last_n:]) if keep_last_n > 0 else set()
    cleaned = []
    for i, m in enumerate(messages):
        if i in image_indices and i not in keep:
            text = _text_of(m["content"]).strip()
            note = "[capture d'écran précédente retirée pour alléger le contexte]"
            cleaned.append({**m, "content": f"{text}\n{note}".strip()})
        else:
            cleaned.append(m)
    return cleaned


def estimate(messages):
    """Conservative planning estimate; image_url blocks are counted as ~1024 tokens instead of raw base64."""
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            parts = []
            for p in content:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    total += 1024
                else:
                    parts.append(p)
            slim = {**m, "content": parts}
            total += math.ceil(len(json.dumps(slim, ensure_ascii=False).encode()) / 2)
        else:
            total += math.ceil(len(json.dumps(m, ensure_ascii=False).encode()) / 2)
    return total


def _extract_saved_notes(messages: list[dict]) -> str:
    last = ""
    for m in messages:
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if fn.get("name") == "save_notes":
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                    if isinstance(args.get("notes"), str) and args["notes"].strip():
                        last = args["notes"].strip()
                except (ValueError, TypeError):
                    pass
    return last


def format_plan(tasks: list[dict] | None) -> str:
    if not tasks:
        return ""
    marks = {"done": "[x]", "in_progress": "[~]", "blocked": "[!]", "pending": "[ ]"}
    lines = []
    for t in tasks:
        mark = marks.get(t.get("status", "pending"), "[ ]")
        note = f" — {t['note']}" if t.get("note") else ""
        lines.append(f"{mark} ({t.get('id', '?')}) {t.get('title', '')}{note}")
    return "\n".join(lines)


def _compact_tool_for_llm(tool_name: str, result: dict) -> dict:
    """Strip bulky redundant snapshot/diff blobs before putting tool feedback into LLM context."""
    if tool_name == "naviguer_web":
        snap = result.get("snapshot") if isinstance(result.get("snapshot"), dict) else {}
        out: dict = {"ok": bool(result.get("ok"))}
        if result.get("text"):
            out["text"] = str(result["text"])[:4500]
        if result.get("error"):
            out["error"] = str(result["error"])[:800]
        for k in (
            "error_kind", "anti_bot", "cached_block", "requires_confirmation",
            "hard_confirm", "pending_action", "permission_denied", "executed_on",
            "loop_detected", "recovered",
        ):
            if k in result:
                out[k] = result[k]
        if snap.get("url"):
            out["url"] = snap["url"]
        if snap.get("title"):
            out["title"] = snap["title"]
        if snap.get("http_status") is not None:
            out["http_status"] = snap["http_status"]
        return out
    return {k: v for k, v in result.items() if k != "diff"}


def _compact_event_result(tool_name: str, result: dict) -> dict:
    """Store a compact, UI-friendly summary in SQLite `events` instead of 18 KB web snapshots."""
    if tool_name == "naviguer_web":
        snap = result.get("snapshot") if isinstance(result.get("snapshot"), dict) else {}
        elems = snap.get("elements") if isinstance(snap.get("elements"), list) else []
        url = str(snap.get("url") or result.get("url") or "")[:240]
        title = str(snap.get("title") or result.get("title") or "")[:140]
        out: dict = {
            "ok": bool(result.get("ok")),
            "url": url,
            "title": title,
            "elements_count": len(elems),
        }
        if snap.get("http_status") is not None:
            out["http_status"] = snap["http_status"]
        if result.get("error"):
            out["error"] = str(result["error"])[:500]
        if result.get("error_kind"):
            out["error_kind"] = result["error_kind"]
        if result.get("anti_bot"):
            out["anti_bot"] = True
        if result.get("requires_confirmation"):
            out["requires_confirmation"] = True
        if title or url:
            out["summary"] = f"{title} ({url})" if title and url else (title or url)
        return out
    if tool_name == "chercher_sur_internet":
        sources = result.get("sources") if isinstance(result.get("sources"), list) else []
        count = int(result.get("count") if result.get("count") is not None else len(sources))
        out = {
            "query": str(result.get("query") or "")[:200],
            "count": count,
            "sources": sources[:6],
            "summary": f"{count} résultat(s)" if count else "Aucun résultat",
        }
        if result.get("error"):
            out["error"] = str(result["error"])[:400]
        return out
    return result


class TaskWorkingMemory:
    """Structured research/browsing state that survives compaction and interruptions."""
    MARKER = "\n\n[MÉMOIRE NAVIGATION PERSISTANTE]"

    def __init__(self):
        self.blocked_domains: dict[str, str] = {}
        self.visited_urls: list[tuple[str, str]] = []
        self.url_counts: dict[str, int] = {}
        self.searches_done: list[tuple[str, int]] = []
        self.empty_search_streak: int = 0
        self.blocked_retry_streak: int = 0

    def _norm(self, url: str) -> str:
        try:
            p = urllib.parse.urlparse(url.strip())
            if not p.scheme or not p.netloc:
                return url.strip()
            kept = [
                (k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
                if not k.lower().startswith(("utm_", "fbclid", "gclid", "referrer", "ref_", "track"))
            ]
            return urllib.parse.urlunparse((p.scheme.lower(), p.netloc.lower(), p.path or "/", "", urllib.parse.urlencode(kept), ""))
        except Exception:
            return url.strip()

    def record_browser(self, args: dict, raw_result: dict) -> str | None:
        action = str(args.get("action") or "")
        snap = raw_result.get("snapshot") if isinstance(raw_result.get("snapshot"), dict) else {}
        url = str(snap.get("url") or args.get("url") or "").strip()
        host = (urllib.parse.urlparse(url).hostname or "").lower() if url else ""
        if raw_result.get("anti_bot") or raw_result.get("error_kind") == "anti_bot":
            reason = str(raw_result.get("error") or "anti-bot")[:90]
            if host:
                if host in self.blocked_domains:
                    self.blocked_retry_streak += 1
                else:
                    self.blocked_domains[host] = reason
            if self.blocked_retry_streak >= 2:
                return f"domaine déjà bloqué ({host}) retenté de manière répétée"
            return None
        if raw_result.get("error_kind") == "permanent" and host:
            self.blocked_domains[host] = str(raw_result.get("error") or "bloqué")[:90]
            return None
        if raw_result.get("ok") and action in ("open", "new_tab") and url and url.lower() != "about:blank":
            self.blocked_retry_streak = 0
            nu = self._norm(url)
            cnt = self.url_counts.get(nu, 0) + 1
            self.url_counts[nu] = cnt
            title = str(snap.get("title") or "")[:70]
            if not any(u == nu for u, _ in self.visited_urls):
                self.visited_urls.append((nu, title))
                if len(self.visited_urls) > 25:
                    self.visited_urls = self.visited_urls[-25:]
            if cnt >= 3:
                return f"URL déjà consultée {cnt} fois ({nu[:80]})"
        return None

    def record_search(self, args: dict, raw_result: dict) -> str | None:
        q = str(args.get("requete") or raw_result.get("query") or "").strip()
        sources = raw_result.get("sources") if isinstance(raw_result.get("sources"), list) else []
        cnt = int(raw_result.get("count") if raw_result.get("count") is not None else len(sources))
        if q:
            self.searches_done.append((q[:80], cnt))
            if len(self.searches_done) > 20:
                self.searches_done = self.searches_done[-20:]
        if cnt == 0:
            self.empty_search_streak += 1
        else:
            self.empty_search_streak = 0
        if self.empty_search_streak >= 4:
            return f"{self.empty_search_streak} recherches web consécutives sans résultat"
        return None

    def has_data(self) -> bool:
        return bool(self.blocked_domains or self.visited_urls or self.searches_done)

    def render(self) -> str:
        if not self.has_data():
            return ""
        parts = []
        if self.blocked_domains:
            parts.append("Sites bloqués (NE PLUS RETENTER) : " + ", ".join(sorted(self.blocked_domains)[:10]))
        if self.visited_urls:
            lines = [f"- {u}" + (f" ({t})" if t else "") for u, t in self.visited_urls[-15:]]
            parts.append("URLs déjà explorées :\n" + "\n".join(lines))
        if self.searches_done:
            s_lines = [f"- {q!r} -> {c} rés." for q, c in self.searches_done[-10:]]
            parts.append("Recherches effectuées :\n" + "\n".join(s_lines))
        return "\n".join(parts)

    def merge_into_notes(self, notes: str) -> str:
        base = (notes or "").split(self.MARKER, 1)[0].strip()
        block = self.render()
        if not block:
            return base
        max_block = 1400
        block = block[:max_block]
        max_base = 5800 - len(self.MARKER) - len(block) - 2
        if len(base) > max_base:
            base = base[:max(0, max_base)]
        return (base + self.MARKER + "\n" + block).strip()

    @classmethod
    def from_notes(cls, notes: str) -> "TaskWorkingMemory":
        mem = cls()
        if cls.MARKER not in (notes or ""):
            return mem
        tail = notes.split(cls.MARKER, 1)[1]
        for line in tail.splitlines():
            line = line.strip()
            if line.startswith("Sites bloqués"):
                rhs = line.split(":", 1)[-1]
                for dom in rhs.split(","):
                    d = dom.strip()
                    if d:
                        mem.blocked_domains[d] = "bloqué précédemment"
            elif line.startswith("- http"):
                url_part = line[2:].split(" (", 1)[0].strip()
                mem.visited_urls.append((url_part, ""))
                mem.url_counts[url_part] = 1
        return mem


def compact(messages, keep=8, *, notes: str = "", files: list[str] | None = None, plan: list[dict] | None = None,
            working_memory: str = ""):
    """Compact older turns while strictly preserving initial requirements, technical decisions, plan, and remaining tasks."""
    messages = strip_images(messages, keep_last_n=0)
    groups = []
    for message in messages:
        if message["role"] == "tool" and groups:
            groups[-1].append(message)
        else:
            groups.append([message])

    earlier_groups = groups[:-keep] if keep > 0 else groups
    earlier_msgs = [m for g in earlier_groups for m in g]
    earlier_users = [m for m in earlier_msgs if m["role"] == "user"]

    # Always preserve the very first real user requirement + recent user directions.
    sections = []
    if earlier_users:
        first_req = _text_of(earlier_users[0].get("content", "")).strip()
        sections.append("Exigences initiales (à préserver impérativement) :\n" + first_req[:2000])
        followups = [
            _text_of(m.get("content", "")).strip()[:900]
            for m in earlier_users[1:][-6:]
            if _text_of(m.get("content", "")).strip()
        ]
        if followups:
            sections.append("Précisions et demandes suivantes :\n" + "\n---\n".join(followups))

    plan_text = format_plan(plan)
    if plan_text:
        sections.append("Plan persistant (tâches terminées et restantes) :\n" + plan_text[:2500])

    effective_notes = (notes or "").strip() or _extract_saved_notes(earlier_msgs)
    if effective_notes:
        sections.append("Décisions techniques et travail restant (mémoire du projet) :\n" + effective_notes[:3500])

    if working_memory.strip():
        sections.append("Mémoire de travail persistante (sites bloqués, URLs et recherches déjà faites) :\n" + working_memory.strip()[:2200])

    # Keep the last concise assistant milestone from the compacted part if available.
    earlier_assistants = [
        _text_of(m.get("content", "")).strip()
        for m in earlier_msgs
        if m["role"] == "assistant" and _text_of(m.get("content", "")).strip()
    ]
    if earlier_assistants:
        sections.append("Dernier point d'avancement avant compaction :\n" + earlier_assistants[-1][:900])

    if files:
        sections.append("Fichiers actuels du projet : " + ", ".join(files)[:1500])

    summary = "Résumé structuré après compaction (relis les fichiers pour leur état exact) :\n\n" + "\n\n".join(sections)

    retained = []
    for group in (groups[-keep:] if keep > 0 else []):
        for message in group:
            if message["role"] == "tool" and len(str(message.get("content", ""))) > 2400:
                # Keep every call/result pairing, but ask the model to reread long old contents.
                try:
                    data = json.loads(message["content"])
                except (ValueError, TypeError):
                    data = {}
                label = data.get("path", "") if isinstance(data, dict) else ""
                message = {**message, "content": json.dumps({
                    "path": label, "compacted": True,
                    "notice": "Ancienne sortie longue allégée. Relis le fichier ou relance le contrôle si nécessaire."},
                    ensure_ascii=False)}
            retained.append(message)
    return ([{"role": "user", "content": summary}] if sections else []) + retained


def repair_history(messages):
    """Repair interrupted tool exchanges, drop orphan tool messages, and strip stale images."""
    messages = strip_images(messages, keep_last_n=0)
    repaired = []
    pending_ids: set[str] = set()
    for i, message in enumerate(messages):
        role = message.get("role")
        if role == "tool":
            call_id = message.get("tool_call_id")
            if call_id not in pending_ids:
                continue  # orphan tool result
            pending_ids.discard(call_id)
            repaired.append(message)
            continue
        # Flush any still-open tool calls before a non-tool message
        for missing_id in sorted(pending_ids):
            repaired.append({"role": "tool", "tool_call_id": missing_id,
                             "content": "Exécution interrompue ; relis les fichiers avant de reprendre."})
        pending_ids.clear()
        repaired.append(message)
        if message.get("tool_calls"):
            pending_ids = {call["id"] for call in message["tool_calls"] if isinstance(call, dict) and call.get("id")}
    for missing_id in sorted(pending_ids):
        repaired.append({"role": "tool", "tool_call_id": missing_id,
                         "content": "Exécution interrompue ; relis les fichiers avant de reprendre."})
    return repaired


class LoopDetector:
    """Detects exact repeats, alternating cycles (period 2-4), repeated identical failing checks, and tool error streaks."""

    def __init__(self, exact_limit: int = SAME_ACTION_LIMIT, max_strikes: int = MAX_LOOP_STRIKES):
        self.exact_limit = exact_limit
        self.max_strikes = max_strikes
        self.history: list[str] = []
        self.check_failures: list[str] = []
        self.consecutive_failures = 0
        self.strikes = 0

    def record(self, signature: str, *, check_fail_sig: str | None = None, all_failed: bool = False) -> tuple[str | None, int]:
        """Returns (loop_reason, strikes) if a loop is detected, else (None, strikes)."""
        self.history.append(signature)
        if len(self.history) > 20:
            self.history = self.history[-20:]

        if all_failed:
            self.consecutive_failures += 1
        else:
            self.consecutive_failures = 0

        if check_fail_sig is not None:
            self.check_failures.append(check_fail_sig)
            if len(self.check_failures) > 10:
                self.check_failures = self.check_failures[-10:]

        reason = None

        # 1. Exact consecutive repeats: A, A, A
        exact = 1
        for prev in reversed(self.history[:-1]):
            if prev == signature:
                exact += 1
            else:
                break
        if exact >= self.exact_limit:
            reason = f"action identique répétée {exact} fois de suite"

        # 2. Alternating cycles of length 2, 3, or 4 (e.g. A, B, A, B, A, B or A, B, C, A, B, C)
        if reason is None:
            for period in (2, 3, 4):
                needed = period * (3 if period == 2 else 2)
                if len(self.history) >= needed:
                    tail = self.history[-needed:]
                    unit = tail[:period]
                    if len(set(unit)) > 1 and all(tail[i] == unit[i % period] for i in range(needed)):
                        reason = f"cycle répétitif de {period} actions détecté"
                        break

        # 3. Same failing run_checks repeated >= 4 times in recent window
        if reason is None and check_fail_sig:
            counts = Counter(self.check_failures)
            if counts[check_fail_sig] >= 4:
                reason = f"même échec de vérification répété {counts[check_fail_sig]} fois"

        # 4. Streak of failing tool calls (>= 5 turns in a row)
        if reason is None and self.consecutive_failures >= 5:
            reason = f"{self.consecutive_failures} tours consécutifs d'échecs d'outils"

        if reason:
            self.strikes += 1
            return reason, self.strikes
        return None, self.strikes


def wants_permission_to_continue(text: str) -> bool:
    if not text or not text.strip():
        return False
    tail = text.strip()[-600:]
    return bool(_PERMISSION_PATTERNS.search(tail))


def user_wants_autonomy(messages: list[dict], notes: str, plan: list[dict] | None = None) -> bool:
    if plan and any(t.get("status") in {"pending", "in_progress"} for t in plan):
        return True
    for m in messages:
        if m.get("role") == "user" and _AUTONOMY_HINTS.search(_text_of(m.get("content", ""))):
            return True
    if notes and _REMAINING_HINTS.search(notes):
        return True
    return False


def classify_memory_pressure(
    avail_mib: float | None,
    swap_free_mib: float | None,
    psi_full_avg10: float | None,
) -> str:
    """Classify real memory pressure using PSI + SwapFree + MemAvailable (not MemAvailable alone).

    With Qwen4 loaded in GPU/GTT on PS5, MemAvailable routinely sits around 50-150 MiB while
    SwapFree is ~10 GiB and PSI full avg10 is ~0%. Secondary tools (Chromium) can safely run
    using swap in that regime without threatening llama-server.
    """
    if psi_full_avg10 is not None and psi_full_avg10 >= PSI_CRITICAL_AVG10:
        return "critical"
    if (
        avail_mib is not None
        and swap_free_mib is not None
        and avail_mib < MEM_CRITICAL_NO_SWAP_MIB
        and swap_free_mib < SWAP_CRITICAL_MIB
    ):
        return "critical"
    if psi_full_avg10 is not None and psi_full_avg10 >= PSI_MODERATE_AVG10:
        return "moderate"
    if (
        avail_mib is not None
        and swap_free_mib is not None
        and swap_free_mib < SWAP_MODERATE_MIB
        and avail_mib < MEM_MODERATE_LOW_SWAP_MIB
    ):
        return "moderate"
    return "normal"


def memory_pressure() -> tuple[str, dict]:
    """Return ('normal' | 'moderate' | 'critical', metrics) from /proc/meminfo & /proc/pressure/memory."""
    avail_mib: float | None = None
    swap_free_mib: float | None = None
    psi_full_avg10: float | None = None
    psi_some_avg10: float | None = None
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    avail_mib = round(int(line.split()[1]) / 1024.0, 1)
                elif line.startswith("SwapFree:"):
                    swap_free_mib = round(int(line.split()[1]) / 1024.0, 1)
    except (OSError, ValueError, IndexError):
        pass
    try:
        psi = Path("/proc/pressure/memory")
        if psi.is_file():
            for line in psi.read_text().splitlines():
                m = re.search(r"avg10=([0-9.]+)", line)
                if not m:
                    continue
                if line.startswith("full "):
                    psi_full_avg10 = float(m.group(1))
                elif line.startswith("some "):
                    psi_some_avg10 = float(m.group(1))
    except (OSError, ValueError):
        pass
    level = classify_memory_pressure(avail_mib, swap_free_mib, psi_full_avg10)
    return level, {
        "available_mib": avail_mib,
        "swap_free_mib": swap_free_mib,
        "psi_full_avg10": psi_full_avg10,
        "psi_some_avg10": psi_some_avg10,
    }


def build_plan_reminder(plan: list[dict] | None, *, reason: str) -> str | None:
    """Build a concise reminder for the model to update_plan ONLY for actually verified steps."""
    if not plan:
        return None
    remaining = [t for t in plan if t.get("status") in {"pending", "in_progress"}]
    if not remaining:
        return None
    done_count = sum(1 for t in plan if t.get("status") == "done")
    total = len(plan)
    preview = ", ".join(f"({t.get('id', '?')}) {t.get('title', '')}" for t in remaining[:3])
    return (
        f"RAPPEL PLAN ({reason}) : le plan indique actuellement {done_count}/{total} étapes terminées "
        f"(en attente/en cours : {preview}). "
        "Appelle update_plan pour actualiser les statuts (done / in_progress / blocked) "
        "UNIQUEMENT pour les étapes que tu as réellement vérifiées ; ne marque jamais une étape comme terminée sans vérification."
    )


def _extract_initial_request(prompt: str) -> str:
    """Avoid recursively nesting 'Demande initiale interrompue :' across consecutive resumes."""
    raw = (prompt or "").strip()
    marker = "Demande initiale interrompue :"
    while marker in raw:
        after = raw.split(marker, 1)[1].strip()
        for stop in ("\n\nRaison de l'interruption :", "\n\nPlan persistant :", "\n\nMémoire du projet :", "\n\nFichiers déjà présents :"):
            if stop in after:
                after = after.split(stop, 1)[0].strip()
        if not after or after == raw:
            break
        raw = after
    return raw


def build_resume_prompt(project_info: dict, files: list[str], last_job: dict | None, plan: list[dict] | None = None,
                        *, guidance: str | None = None) -> str:
    parts = ["Reprends la tâche précédente là où elle s'est arrêtée, sans refaire ce qui est déjà en place."]
    if guidance and guidance.strip():
        parts.append(f"Consigne de l'utilisateur pour débloquer la reprise : {guidance.strip()[:1500]}")
    if last_job:
        initial = _extract_initial_request(last_job.get("prompt", ""))
        parts.append(f"Demande initiale interrompue : {initial[:1200]}")
        if last_job.get("error"):
            parts.append(f"Raison de l'interruption : {last_job['error'][:400]}")
    plan_text = format_plan(plan)
    if plan_text:
        parts.append("Plan persistant :\n" + plan_text[:2000])
    if project_info.get("notes"):
        parts.append("Mémoire du projet :\n" + project_info["notes"][:2500])
    if files:
        parts.append("Fichiers déjà présents : " + ", ".join(files)[:1500])
    parts.append("Relis rapidement l'état des fichiers concernés, actualise update_plan pour ce qui est déjà vérifié, termine les étapes restantes et vérifie le résultat.")
    return "\n\n".join(parts)


def parse_verdict(text: str) -> dict:
    """Extract structured JSON verdict from the independent verifier's final answer."""
    raw = (text or "").strip()
    candidates = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    candidates.append(raw)
    for cand in candidates:
        start = cand.find("{")
        end = cand.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(cand[start:end + 1])
                if isinstance(data, dict) and data.get("verdict") in {"pass", "fail"}:
                    issues = data.get("issues")
                    if not isinstance(issues, list):
                        issues = [str(issues)] if issues else []
                    return {
                        "verdict": data["verdict"],
                        "passed": data["verdict"] == "pass",
                        "summary": str(data.get("summary") or "")[:1200],
                        "issues": [str(i)[:400] for i in issues[:12]],
                    }
            except (ValueError, TypeError):
                continue
    # Conservative fallback: if the verifier didn't return a clear pass JSON, treat as fail so nothing slips through.
    return {
        "verdict": "fail",
        "passed": False,
        "summary": raw[:600] or "Le vérificateur indépendant n'a pas rendu de verdict structuré.",
        "issues": ["Verdict structuré absent ; revérifie visuellement et fonctionnellement le projet."],
    }


def _strip_screenshots_for_storage(result: dict) -> tuple[dict, dict[str, str]]:
    """Separate base64 screenshots from a tool result so SQLite stays lightweight."""
    screenshots = result.get("screenshots")
    if not isinstance(screenshots, dict) or not screenshots:
        return result, {}
    clean = {k: v for k, v in result.items() if k != "screenshots"}
    clean["screenshots_captured"] = list(screenshots.keys())
    return clean, {k: v for k, v in screenshots.items() if isinstance(v, str) and v.startswith("data:image/")}


def _vision_message(screenshots: dict[str, str], label: str = "run_checks") -> dict:
    content = [{
        "type": "text",
        "text": (
            f"Captures d'écran réelles du navigateur ({label} : {', '.join(screenshots)}). "
            "Inspecte visuellement ces images : des pixels non uniformes ne suffisent PAS à prouver une scène fonctionnelle. "
            "Vérifie concrètement que la scène 3D/canvas, l'éclairage, les éléments clés, les textes et la mise en page "
            "s'affichent comme demandé, sans écran vide/noir ni artefact, puis corrige tout défaut visible."
        ),
    }]
    for _, url in list(screenshots.items())[:2]:
        content.append({"type": "image_url", "image_url": {"url": url}})
    return {"role": "user", "content": content}


def _check_failure_signature(result: dict) -> str | None:
    if result.get("passed"):
        return None
    failed = [
        f"{r.get('name', '')}:{str(r.get('error', ''))[:120]}"
        for r in result.get("results", [])
        if isinstance(r, dict) and not r.get("pass")
    ]
    if failed:
        return "|".join(failed)
    if result.get("error"):
        return str(result["error"])[:200]
    return "failed"


class AgentRunner:
    def __init__(self, state):
        self.state = state
        self.store = state.agent_store
        self.running = {}
        self.thoughts: dict[str, str] = {}  # job id -> end of the current reasoning (live, never saved)
        self.live: dict[str, dict] = {}  # job id -> live display metadata (thought_started, streaming_text)
        self._last_thinking_s: dict[str, float] = {}
        self._shutting_down: set[str] = set()
        self._approval_events: dict[str, asyncio.Event] = {}
        self.checker = browser_checks
        self.terminal = run_sandbox_command

    def notify_approval(self, job_id: str) -> None:
        ev = self._approval_events.get(job_id)
        if ev is not None:
            ev.set()

    def launch(self, job, owner, model):
        task = asyncio.create_task(self.run(job, owner, model))
        self.running[job["id"]] = task
        self.state.tasks.add(task)
        def finished(t):
            self.running.pop(job["id"], None)
            self.state.tasks.discard(t)
            try:
                if not t.cancelled():
                    t.exception()
                elif self.store.job(job["id"])["state"] in ACTIVE:
                    if job["id"] in self._shutting_down:
                        self.store.update_job(job["id"], state="interrupted", error="Serveur redémarré pendant la tâche. Les fichiers sont conservés.")
                    else:
                        self.store.update_job(job["id"], state="stopped", error="Arrêt demandé.")
            finally:
                self._shutting_down.discard(job["id"])
        task.add_done_callback(finished)

    def cancel_all_for_shutdown(self) -> int:
        """Cancel active agent jobs on server shutdown so relancer.sh never hangs on multi-minute tasks."""
        count = 0
        for job_id, task in list(self.running.items()):
            if task and not task.done():
                self._shutting_down.add(job_id)
                task.cancel()
                count += 1
        return count

    def stop(self, job):
        task = self.running.get(job["id"])
        if task and not task.done():
            self.store.update_job(job["id"], state="stopping")
            task.cancel()
        return self.store.job(job["id"])

    async def _stream_with_retry(self, outgoing, model, options, owner, job_id, event_fn, on_text=None):
        """Stream a model turn with automatic retry on transient connection/stream drops."""
        last_exc = None
        for attempt in range(MAX_STREAM_RETRIES + 1):
            text, thinking, calls, metrics = "", "", [], {}
            try:
                from .llm import PRIORITY_AGENT
                async with self.state.slot.hold(owner, priority=PRIORITY_AGENT):
                    event_fn("loading" if await self.state.backend.state(model.engine) != "ready" else "thinking")
                    await load_fully(self.state.backend, model.engine)
                    event_fn("thinking")
                    self.thoughts[job_id] = ""
                    self.live[job_id] = {"thought_started": None, "streaming_text": ""}
                    thought_t0: float | None = None
                    thought_t1: float | None = None
                    async with contextlib.aclosing(self.state.backend.stream(outgoing, model, options)) as stream:
                        async for piece in stream:
                            if piece.kind == "text":
                                if thought_t0 is not None and thought_t1 is None:
                                    thought_t1 = time.monotonic()
                                text += piece.text
                                self.live[job_id]["streaming_text"] = text[-8000:]
                                if on_text:
                                    on_text(text)
                            elif piece.kind == "thinking":
                                if thought_t0 is None:
                                    thought_t0 = time.monotonic()
                                    self.live[job_id]["thought_started"] = time.time()
                                thinking += piece.text
                                self.thoughts[job_id] = thinking[-4000:]
                            elif piece.kind == "tool":
                                if thought_t0 is not None and thought_t1 is None:
                                    thought_t1 = time.monotonic()
                                calls.extend(json.loads(piece.text))
                            elif piece.kind == "metrics":
                                metrics = json.loads(piece.text)
                    if thought_t0 is not None:
                        self._last_thinking_s[job_id] = max(0.1, (thought_t1 or time.monotonic()) - thought_t0)
                    else:
                        self._last_thinking_s[job_id] = 0.0
                return text, thinking, calls, metrics
            except (Interrupted, httpx.HTTPError) as exc:
                last_exc = exc
                if attempt < MAX_STREAM_RETRIES:
                    event_fn("retry_model", attempt=attempt + 1, ok=False)
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                raise
        raise last_exc  # pragma: no cover

    async def run_independent_verification(self, project: str, owner: str, model, job: dict,
                                           requirements: str, event_fn, usage: dict) -> dict:
        """Run the same model in a completely fresh context (read-only tools) to inspect & test before delivery."""
        store = self.store
        files = store.files(project)
        reader = getattr(self.state, "reader", None)
        v_messages = [{
            "role": "user",
            "content": (
                f"Exigences de l'utilisateur à vérifier :\n{requirements[:3000]}\n\n"
                f"Fichiers présents dans le projet : {', '.join(files) or '(aucun)'}\n\n"
                "Inspecte le code clé, exécute run_checks / capture_screenshot, examine les captures visuellement "
                "et rends ton verdict JSON (pass ou fail)."
            ),
        }]
        event_fn("verify", state="running")
        final_text = ""
        for v_turn in range(VERIFIER_MAX_TURNS):
            # Keep only the latest screenshot in verifier context
            v_messages = strip_images(v_messages, keep_last_n=1)
            outgoing = [{"role": "system", "content": VERIFIER_SYSTEM}, *v_messages]
            options = {
                "tools": VERIFIER_TOOLS if v_turn < VERIFIER_MAX_TURNS - 1 else [],
                "réflexion": True,
                "agent_metrics": True,
                "reasoning_budget_tokens": min(REFLECTION.get(job["reflection"], 1024), 1024),
                "max_tokens": min(4096, max(512, OUTPUT_BUDGET - usage["output_tokens"])),
            }
            text, thinking, calls, metrics = await self._stream_with_retry(
                outgoing, model, options, owner, job["id"], event_fn
            )
            stats = metrics.get("usage", {})
            usage["calls"] += 1
            usage["input_tokens"] += stats.get("prompt_tokens", estimate(outgoing))
            usage["output_tokens"] += stats.get("completion_tokens", max(1, estimate([{"text": text, "calls": calls}])))
            if calls and v_turn < VERIFIER_MAX_TURNS - 1:
                valid = []
                for idx, call in enumerate(calls[:4]):
                    try:
                        if not isinstance(call, dict) or not isinstance(call.get("name"), str):
                            raise ValueError("nom d'outil manquant")
                        args = json.loads(call.get("arguments") or "{}")
                        if not isinstance(args, dict):
                            raise ValueError("arguments invalides")
                        valid.append(({**call, "id": f"mia-verify-{v_turn}-{idx}"}, args))
                    except (ValueError, TypeError):
                        valid = []
                        break
                if not valid:
                    v_messages.append({"role": "user", "content": "Appel d'outil invalide. Réessaie ou rends ton verdict JSON."})
                    continue
                v_messages.append({"role": "assistant", "content": text, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(a)}} for c, a in valid]})
                pending_shots: dict[str, str] = {}
                for call, args in valid:
                    try:
                        raw_res = await execute(store, project, call["name"], args, self.checker,
                                                reader=reader, read_only=True)
                    except (ValueError, KeyError, TypeError, OSError) as exc:
                        raw_res = {"error": str(exc)[:1000]}
                    clean_res, shots = _strip_screenshots_for_storage(raw_res)
                    if shots:
                        pending_shots.update(shots)
                    v_messages.append({"role": "tool", "tool_call_id": call["id"],
                                       "content": json.dumps(clean_res, ensure_ascii=False)[:16000]})
                if pending_shots and getattr(model, "vision", False):
                    v_messages.append(_vision_message(pending_shots, "vérification indépendante"))
                continue
            final_text = text
            break

        verdict = parse_verdict(final_text)
        event_fn("verify", ok=verdict["passed"], result=verdict)
        return verdict

    async def run(self, job, owner, model):
        store, state, id, project = self.store, self.state, job["id"], job["project"]
        reader = getattr(state, "reader", None)
        messages = repair_history(store.history(project))
        messages.append({"role": "user", "content": job["prompt"]})
        events, answer = [], ""
        usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": None,
                 "reasoning_tokens": 0, "reasoning_estimated": False, "estimated": False,
                 "context_tokens": 0, "context_estimated": True, "context_limit": model.context,
                 "calls": 0, "turn": 0, "max_turns": MAX_TURNS, "duration_s": 0, "decode_tokens_s": None}
        predicted, decode_ms = 0, 0
        started = time.monotonic()
        last_check, changes_since_check = None, True
        check_steps = []
        check_error = ""
        retries = 0
        autonomy_nudges = 0
        verify_rounds = 0
        invalid_tool_streak = 0
        last_auto_cp_turn = -10
        last_plan_update_turn = -1
        last_plan_reminder_turn = -10
        work_since_plan_update = False
        memory_defer_streak = 0
        file_edits_made = bool(store.files(project))
        used_web_tools = False
        reported_approval_ids: set[str] = set()
        working_mem = TaskWorkingMemory.from_notes(store.project(owner, project).get("notes", ""))
        loop_detector = LoopDetector()

        def save():
            usage["duration_s"] = round(time.monotonic()-started, 1)
            usage["history_messages"] = len(messages)
            store.update_job(id, answer=answer, events=events[-260:], usage=usage)
            # Never persist raw base64 screenshots in SQLite history.
            store.save_history(project, strip_images(messages, keep_last_n=0))

        def event(name, **details):
            events.append({"name": name, "at": time.time(), **details})
            save()

        def receive():
            additions = store.consume(project, messages)
            for prompt in additions:
                event("direction", text=prompt)
            return bool(additions)

        try:
            # No task writes until run() starts, including immediate cancellation in the queue.
            store.update_job(id, state="running")
            async with asyncio.timeout(TIME_LIMIT_S):
                for turn in range(MAX_TURNS):
                    usage["turn"] = turn + 1
                    usage["max_turns"] = MAX_TURNS
                    receive()
                    person = state.store.user_by_id(owner)
                    if person is None or not person["active"]:
                        raise ValueError("compte indisponible")
                    if usage["output_tokens"] >= OUTPUT_BUDGET:
                        raise ValueError(f"budget de {OUTPUT_BUDGET:,} tokens de sortie atteint ; les fichiers sont conservés".replace(",", " "))
                    info = store.project(owner, project)
                    is_bridge = info.get("workspace_mode") == "bridge"
                    files = store.files(project)
                    current_plan = store.plan(project)
                    perm_level = state.store.get_settings(owner).get("permission_level", "ask")
                    perm_desc = {
                        "read_only": "Lecture seule (consultation uniquement ; toute écriture, commande ou saisie sur page sera refusée)",
                        "ask": "Demander l'approbation (confirmation requise avant action sensible ; si une action retourne requires_confirmation, poursuis TOUTES les autres actions indépendantes avant de faire une pause)",
                        "full_auto": "Autonomie complète dans le périmètre autorisé (seuls paiements, suppressions de compte ou changements de sécurité demandent confirmation)",
                    }.get(perm_level, perm_level)
                    header = SYSTEM + "\nMémoire du projet (données) :\n" + info["notes"]
                    header += f"\nNiveau de permissions actuel : {perm_level} — {perm_desc}."
                    if is_bridge:
                        header += (
                            "\nEspace de travail : Mia.bridge (dossier local sur le Mac/PC de l'utilisateur). "
                            "Utilise list_files / read_file / search_code / file_outline / write_file / replace_text / create_dir / delete_file / "
                            "run_terminal / local_server / run_checks / capture_screenshot qui s'exécutent directement sur le Mac/PC autorisé (jamais sur la PS5 en silence)."
                        )
                    plan_text = format_plan(current_plan)
                    if plan_text:
                        header += "\nPlan persistant du projet :\n" + plan_text
                    header += "\nLangue : " + (person["locale"] if "locale" in person.keys() else "fr-FR")
                    header += "\nFichiers disponibles (extrait ; list_files donne la liste complète) : " + ", ".join(files)[:4000]
                    # Keep at most the most recent screenshot in the active prompt to avoid vision bloat.
                    messages = strip_images(messages, keep_last_n=1)
                    outgoing = [{"role": "system", "content": header}, *messages]
                    if estimate(outgoing) > model.context - 10000:
                        if working_mem.has_data():
                            store.notes(project, working_mem.merge_into_notes(info["notes"]))
                            info = store.project(owner, project)
                        wm_text = working_mem.render()
                        messages = compact(messages, keep=6, notes=info["notes"], files=files, plan=current_plan, working_memory=wm_text)
                        if current_plan and (turn - last_plan_update_turn >= 2):
                            reminder = build_plan_reminder(current_plan, reason="avant poursuite après compaction")
                            if reminder:
                                messages.append({"role": "user", "content": reminder})
                                last_plan_reminder_turn = turn
                        outgoing = [{"role": "system", "content": header}, *messages]
                        event("compact", automatic=True)
                        if estimate(outgoing) > model.context - 8500:
                            messages = compact(messages, keep=2, notes=info["notes"], files=files, plan=current_plan, working_memory=wm_text)
                            outgoing = [{"role": "system", "content": header}, *messages]
                    if estimate(outgoing) > model.context - 8500:
                        raise ValueError("contexte presque plein : utilise /compact ou une demande plus courte")
                    usage.update(context_tokens=estimate(outgoing), context_estimated=True)
                    event("waiting")
                    last_saved = time.monotonic()

                    def on_text(chunk_text):
                        nonlocal last_saved
                        if time.monotonic() - last_saved > .5:
                            store.update_job(id, answer=(answer + "\n\n" + chunk_text).strip()[-24000:])
                            last_saved = time.monotonic()

                    options = {"tools": TOOLS, "réflexion": True, "agent_metrics": True,
                               "reasoning_budget_tokens": REFLECTION[job["reflection"]],
                               "max_tokens": min(8192, OUTPUT_BUDGET - usage["output_tokens"])}
                    text, thinking, calls, metrics = await self._stream_with_retry(
                        outgoing, model, options, owner, id, event, on_text=on_text
                    )
                    stats, timings = metrics.get("usage", {}), metrics.get("timings", {})
                    prompt_tokens = stats.get("prompt_tokens", estimate(outgoing))
                    generated = stats.get("completion_tokens")
                    if generated is None:
                        generated = max(1, estimate([{"text": text, "thinking": thinking, "calls": calls}]))
                        usage["estimated"] = True
                    usage["calls"] += 1
                    usage["input_tokens"] += prompt_tokens
                    usage["output_tokens"] += generated
                    usage.update(context_tokens=prompt_tokens, context_estimated="prompt_tokens" not in stats)
                    cached = (stats.get("prompt_tokens_details") or {}).get("cached_tokens")
                    if cached is not None:
                        usage["cached_tokens"] = (usage["cached_tokens"] or 0) + cached
                    reason = (stats.get("completion_tokens_details") or {}).get("reasoning_tokens")
                    usage["reasoning_tokens"] += reason if reason is not None else math.ceil(len(thinking.encode())/3)
                    usage["reasoning_estimated"] |= reason is None
                    predicted += timings.get("predicted_n", 0)
                    decode_ms += timings.get("predicted_ms", 0)
                    if decode_ms:
                        usage["decode_tokens_s"] = round(predicted/(decode_ms/1000), 1)
                    answer = (answer + "\n\n" + text).strip()[-24000:]
                    # Clear live streaming buffers and persist chronological thought & message blocks.
                    thinking_s = round(self._last_thinking_s.pop(id, 0.0), 1)
                    self.thoughts[id] = ""
                    self.live[id] = {}
                    if thinking.strip():
                        event("thought", text=thinking.strip()[-3000:], duration_s=thinking_s)
                    if text.strip():
                        event("message", text=text.strip()[:8000])
                    if calls:
                        valid = []
                        bad_reason = ""
                        for index, call in enumerate(calls[:8]):
                            try:
                                if not isinstance(call, dict) or not isinstance(call.get("name"), str):
                                    raise ValueError("nom d'outil manquant")
                                call = {**call, "id": f"mia-agent-{turn}-{index}"}
                                args = json.loads(call.get("arguments") or "{}")
                                if not isinstance(args, dict):
                                    raise ValueError("arguments attendus sous forme d'objet")
                                valid.append((call, args))
                            except (ValueError, TypeError) as exc:
                                bad_reason = str(exc)[:200]
                                valid = []
                                break
                        if not valid:
                            invalid_tool_streak += 1
                            if invalid_tool_streak >= 4:
                                raise ValueError("appels d'outils invalides répétés ; les fichiers sont conservés")
                            messages.append({"role": "user", "content":
                                f"Appel d'outil tronqué ou invalide ({bad_reason}). Aucun outil exécuté. "
                                "Fais un appel plus court ou découpe ton écriture en plusieurs petits fichiers."})
                            event("invalid_tool", ok=False)
                            continue
                        invalid_tool_streak = 0
                        messages.append({"role": "assistant", "content": text, "tool_calls": [
                            {"id": c["id"], "type": "function",
                             "function": {"name": c["name"], "arguments": json.dumps(a)}} for c, a in valid]})
                        turn_all_failed = True
                        turn_memory_deferred = False
                        turn_check_fail_sig = None
                        semantic_warnings: list[str] = []
                        pending_screenshots: dict[str, str] = {}
                        for call, args in valid:
                            # Automatic checkpoint ONLY on real file modifications on PS5 (bridge handles its own local checkpoints).
                            pre_term_tmp = None
                            if not is_bridge and files and (turn - last_auto_cp_turn >= 3):
                                if call["name"] == "write_file" and isinstance(args.get("path"), str) and args["path"] in files:
                                    try:
                                        existing_bytes = store.read_bytes(project, args["path"])
                                        new_content = args.get("content")
                                        if len(existing_bytes) >= 400 and isinstance(new_content, str) and new_content.encode("utf-8", errors="replace") != existing_bytes:
                                            cp = store.create_checkpoint(project, f"avant réécriture de {args['path']}", auto=True)
                                            last_auto_cp_turn = turn
                                            event("checkpoint", ok=True, result={"checkpoint": cp})
                                    except OSError:
                                        pass
                                elif call["name"] == "run_terminal":
                                    pre_term_tmp = tempfile.TemporaryDirectory(prefix="mia-pre-term-")
                                    shutil.copytree(store.work(project), Path(pre_term_tmp.name) / "work", symlinks=False)

                            tool_path = str(args.get("path", args.get("name", args.get("command", args.get("query", args.get("requete", args.get("url", args.get("action", ""))))))))[:200]
                            tool_t0 = time.monotonic()
                            event(call["name"], state="running", path=tool_path)
                            deferred_result = None
                            if call["name"] in HEAVY_TOOLS:
                                pressure, mem_info = memory_pressure()
                                if pressure == "critical":
                                    # Bounded wait (up to 3 x 4s = 12s) to let transient PSI spikes settle before deferring.
                                    for _ in range(3):
                                        gc.collect()
                                        await asyncio.sleep(4.0)
                                        pressure, mem_info = memory_pressure()
                                        if pressure != "critical":
                                            break
                                if pressure == "critical":
                                    memory_defer_streak += 1
                                    turn_memory_deferred = True
                                    event("memory_pressure", ok=False, result={
                                        "level": pressure, **mem_info, "deferred_tool": call["name"],
                                    })
                                    alt_hint = (
                                        "Passe à une stratégie alternative sans navigateur : vérifie la syntaxe avec "
                                        "run_terminal (`node --check ...`), relis le code ciblé, puis poursuis les autres étapes."
                                        if memory_defer_streak >= 2
                                        else "Poursuis une étape légère (édition ou vérification syntaxique `node --check`) avant de relancer le navigateur."
                                    )
                                    deferred_result = {
                                        "deferred": True,
                                        "available": False,
                                        "memory_metrics": mem_info,
                                        "error": (
                                            f"Pression mémoire critique persistante (PSI={mem_info.get('psi_full_avg10')}%, "
                                            f"RAM={mem_info.get('available_mib')} MiB, Swap libre={mem_info.get('swap_free_mib')} MiB) : "
                                            f"{call['name']} différé après attente bornée pour préserver le modèle en RAM. {alt_hint}"
                                        ),
                                    }
                                elif pressure == "moderate":
                                    memory_defer_streak = 0
                                    gc.collect()
                                    await asyncio.sleep(1.0)
                                    if call["name"] == "capture_screenshot" and args.get("viewport") == "both":
                                        args = {**args, "viewport": "ordinateur"}
                                else:
                                    memory_defer_streak = 0
                            if deferred_result is not None:
                                raw_result, ok = deferred_result, False
                            else:
                                def _on_app_wait(aid: str, summ: str) -> None:
                                    store.update_job(id, state="awaiting_approval")
                                    event("awaiting_approval", scope="bridge", approval_id=aid, summary=summ)

                                def _on_app_done(aid: str, status: str) -> None:
                                    store.update_job(id, state="running")

                                try:
                                    raw_result = await execute(
                                        store, project, call["name"], args, self.checker,
                                        reader=reader, state=state, owner=owner, model=model, terminal=self.terminal,
                                        job_id=id, on_approval_wait=_on_app_wait, on_approval_done=_on_app_done,
                                    )
                                    ok = bool(raw_result.get("passed")) if call["name"] == "run_checks" else not raw_result.get("error")
                                except (ValueError, KeyError, TypeError, OSError) as exc:
                                    raw_result, ok = {"error": str(exc)[:1000]}, False
                            if ok or raw_result.get("requires_confirmation") or raw_result.get("permission_denied"):
                                if ok or raw_result.get("requires_confirmation"):
                                    turn_all_failed = False
                            if raw_result.get("requires_confirmation"):
                                event(
                                    "approval_pending",
                                    ok=True,
                                    result={
                                        "requires_confirmation": True,
                                        "pending_action": raw_result.get("pending_action"),
                                    },
                                )
                            result, shots = _strip_screenshots_for_storage(raw_result)
                            if shots:
                                pending_screenshots.update(shots)
                            if call["name"] == "update_plan" and ok:
                                last_plan_update_turn = turn
                                work_since_plan_update = False
                            if call["name"] in {"write_file", "replace_text", "install_library", "generate_image", "blender_asset"} and ok:
                                file_edits_made = True
                                changes_since_check = True
                                work_since_plan_update = True
                            if call["name"] in {"naviguer_web", "chercher_sur_internet"}:
                                used_web_tools = True
                                work_since_plan_update = True
                                if call["name"] == "naviguer_web":
                                    sw = working_mem.record_browser(args, raw_result)
                                else:
                                    sw = working_mem.record_search(args, raw_result)
                                if sw:
                                    semantic_warnings.append(sw)
                            if call["name"] == "run_terminal" and result.get("changed_files"):
                                file_edits_made = True
                                changes_since_check = True
                                work_since_plan_update = True
                                if pre_term_tmp is not None:
                                    cp = store.create_checkpoint(
                                        project,
                                        f"avant terminal ({str(args.get('command', ''))[:40]})",
                                        auto=True,
                                        source_dir=Path(pre_term_tmp.name) / "work",
                                    )
                                    last_auto_cp_turn = turn
                                    event("checkpoint", ok=True, result={"checkpoint": cp})
                            if pre_term_tmp is not None:
                                pre_term_tmp.cleanup()
                                pre_term_tmp = None
                            if call["name"] == "run_checks" and "available" in result:
                                last_check, changes_since_check = result, False
                                check_steps = args.get("steps", [])
                                check_error = ""
                                turn_check_fail_sig = _check_failure_signature(result)
                                work_since_plan_update = True
                            elif call["name"] == "run_checks":
                                check_error = result.get("error", "paramètres de vérification invalides")
                            # Strip bulky snapshot/diff blobs for LLM context AND store compact summaries in SQLite events.
                            feedback = _compact_tool_for_llm(call["name"], result)
                            messages.append({"role": "tool", "tool_call_id": call["id"],
                                             "content": json.dumps(feedback, ensure_ascii=False)[:16000]})
                            event_res = _compact_event_result(call["name"], result)
                            event(call["name"], ok=ok, path=tool_path, duration_s=round(time.monotonic() - tool_t0, 2), result=event_res)

                        if pending_screenshots and getattr(model, "vision", False):
                            messages.append(_vision_message(pending_screenshots, valid[-1][0]["name"]))

                        if semantic_warnings:
                            messages.append({"role": "user", "content": (
                                "ALERTE RECHERCHE / NAVIGATION RÉPÉTITIVE (" + "; ".join(semantic_warnings[:2]) + "). "
                                "Ne revisite plus les sites bloqués ni les mêmes URLs/requêtes déjà tentées. "
                                "Si les autres sources sont épuisées, conclus proprement avec les résultats partiels déjà obtenus."
                            )})
                            event("loop", reason=semantic_warnings[0], strikes=loop_detector.strikes)

                        # Periodic & phase-transition reminder to update_plan (never auto-marking steps as done).
                        latest_plan = store.plan(project)
                        if latest_plan and (turn - last_plan_reminder_turn >= 3):
                            plan_reason = None
                            if any(c["name"] == "run_checks" for c, _ in valid) and last_check and last_check.get("passed") and (turn - last_plan_update_turn >= 2):
                                plan_reason = "changement de phase après vérification réussie"
                            elif work_since_plan_update and (turn - last_plan_update_turn >= PLAN_REMINDER_INTERVAL):
                                plan_reason = f"rappel périodique (tour {turn + 1})"
                            if plan_reason:
                                reminder = build_plan_reminder(latest_plan, reason=plan_reason)
                                if reminder:
                                    messages.append({"role": "user", "content": reminder})
                                    last_plan_reminder_turn = turn

                        # Advanced loop guard: never penalize infrastructure memory deferrals as model failures/loops.
                        if not turn_memory_deferred:
                            signature = json.dumps([(c["name"], a) for c, a in valid], sort_keys=True, ensure_ascii=False)
                            loop_reason, strikes = loop_detector.record(
                                signature, check_fail_sig=turn_check_fail_sig, all_failed=turn_all_failed
                            )
                        else:
                            loop_reason, strikes = None, loop_detector.strikes
                        if loop_reason:
                            event("loop", reason=loop_reason, strikes=strikes)
                            if strikes >= MAX_LOOP_STRIKES:
                                raise ValueError(f"la tâche tournait en boucle ({loop_reason}) ; les fichiers sont conservés")
                            messages.append({"role": "user", "content":
                                f"ALERTE BOUCLE ({loop_reason}). Tu répètes une stratégie qui n'aboutit pas. "
                                "Change immédiatement d'approche : inspecte la capture d'écran avec capture_screenshot, "
                                "vérifie les erreurs JS/console, utilise install_library si tu réimplémentes une lib, "
                                "ou simplifie le problème au lieu de refaire la même chose."})
                        save()
                        continue

                        messages.append({"role": "assistant", "content": text})
                    if receive():
                        changes_since_check = True
                        continue

                    # Pending confirmation gate: NEVER finish a task while required approvals are pending.
                    pending_reqs = store.pending_approvals(owner, project=project, job=id)
                    if pending_reqs:
                        ev = self._approval_events.get(id)
                        if ev is None:
                            ev = asyncio.Event()
                            self._approval_events[id] = ev
                        ev.clear()
                        # Re-check immediately in case an approval resolved concurrently before clear
                        still_pending = store.pending_approvals(owner, project=project, job=id)
                        if still_pending:
                            event(
                                "awaiting_approval",
                                count=len(still_pending),
                                approvals=[{"id": p["id"], "scope": p["scope"], "action": p["action"], "summary": p["summary"]} for p in still_pending],
                            )
                            store.update_job(id, state="awaiting_approval", answer=answer)
                            try:
                                await asyncio.wait_for(ev.wait(), timeout=600.0)
                            except TimeoutError:
                                store.update_job(
                                    id,
                                    state="review",
                                    error="Confirmation utilisateur en attente dépassée (10 min). Approuve dans l'interface puis reprends la tâche.",
                                )
                                break
                            store.update_job(id, state="running")
                        resolved_items = [
                            a for a in store.list_job_approvals(owner, id)
                            if a["status"] in ("approved", "denied") and a["id"] not in reported_approval_ids
                        ]
                        if resolved_items:
                            updates = []
                            shots_after: dict[str, str] = {}
                            for item in resolved_items:
                                reported_approval_ids.add(item["id"])
                                if item["status"] == "approved":
                                    res_obj = item.get("result") or {}
                                    clean_res, s_map = _strip_screenshots_for_storage(res_obj)
                                    shots_after.update(s_map)
                                    compact_res = _compact_tool_for_llm(
                                        "naviguer_web" if item["scope"] == "browser" else item["action"],
                                        clean_res,
                                    )
                                    updates.append(
                                        f"- Action AUTORISÉE et exécutée ({item['scope']}:{item['action']} — {item['summary']}) : "
                                        + json.dumps(compact_res, ensure_ascii=False)[:4000]
                                    )
                                    event("approval_resolved", ok=bool(res_obj.get("ok", True)), result={"status": "approved", "action": item["action"], "summary": item["summary"]})
                                else:
                                    updates.append(
                                        f"- Action REFUSÉE par l'utilisateur ({item['scope']}:{item['action']} — {item['summary']}). "
                                        "Adapte ta stratégie : n'insiste plus sur cette action refusée, poursuis le reste ou conclus proprement."
                                    )
                                    event("approval_resolved", ok=False, result={"status": "denied", "action": item["action"], "summary": item["summary"]})
                            messages.append({
                                "role": "user",
                                "content": "Mise à jour des confirmations utilisateur :\n" + "\n".join(updates) + "\n\nReprends la suite en conséquence.",
                            })
                            if shots_after and getattr(model, "vision", False):
                                messages.append(_vision_message(shots_after, "après approbation"))
                            save()
                            continue

                    # Autonomy guard: do not pause to ask permission between phases when autonomous execution applies.
                    if autonomy_nudges < MAX_AUTONOMY_NUDGES and wants_permission_to_continue(text) and user_wants_autonomy(messages, info["notes"], current_plan):
                        autonomy_nudges += 1
                        event("autonomy_continue", count=autonomy_nudges)
                        messages.append({"role": "user", "content":
                            "Continue directement la suite de manière autonome sans demander d'autorisation entre les phases. "
                            "Termine toutes les étapes restantes puis vérifie le résultat."})
                        save()
                        continue

                    if check_error:
                        if retries >= 2:
                            answer = "Les fichiers sont enregistrés, mais les vérifications n'ont pas été exécutées correctement."
                            store.update_job(id, state="review", error=check_error)
                            break
                        retries += 1
                        messages.append({"role": "user", "content":
                            "Ton appel run_checks a été refusé ; aucun test n'a été exécuté. "
                            "Relance-le avec au maximum 12 étapes : " + check_error})
                        save()
                        continue
                    # Skip website `run_checks` on index.html for pure web research/browsing tasks with no project files.
                    has_project_files = file_edits_made or bool(store.files(project))
                    if used_web_tools and not has_project_files:
                        store.update_job(id, state="done")
                        break
                    # The server verifies completion, not the model's claim.
                    if changes_since_check or last_check is None:
                        if is_bridge or info.get("tools_mode") == "bridge":
                            raw_check = await execute(
                                store, project, "run_checks", {"steps": check_steps}, self.checker,
                                reader=reader, state=state, owner=owner, model=model, terminal=self.terminal, job_id=id,
                            )
                        else:
                            raw_check = await _call_checker(self.checker, store.work(project), check_steps, capture_screenshots=True)
                        last_check, shots = _strip_screenshots_for_storage(raw_check)
                        changes_since_check = False
                        event("run_checks", ok=bool(last_check.get("passed")), result=last_check)
                        if shots and not last_check.get("passed") and getattr(model, "vision", False):
                            messages.append(_vision_message(shots, "vérification finale"))
                    if receive():
                        changes_since_check = True
                        continue
                    if last_check.get("passed"):
                        # Optional independent verification with a fresh context before delivery.
                        if job.get("verify"):
                            first_user = next((_text_of(m.get("content", "")) for m in messages if m.get("role") == "user"), job["prompt"])
                            req_text = first_user if first_user == job["prompt"] else f"{first_user}\n\nDernière demande : {job['prompt']}"
                            verdict = await self.run_independent_verification(project, owner, model, job, req_text, event, usage)
                            if not verdict["passed"]:
                                if verify_rounds < MAX_VERIFY_ROUNDS:
                                    verify_rounds += 1
                                    changes_since_check = True
                                    issues_txt = "\n".join(f"- {iss}" for iss in verdict["issues"]) or verdict["summary"]
                                    messages.append({"role": "user", "content":
                                        "La vérification indépendante (contexte vierge) a relevé des problèmes avant livraison :\n"
                                        f"{issues_txt}\n\nCorrige ces points, relance run_checks et vérifie visuellement le rendu."})
                                    save()
                                    continue
                                answer = (answer + "\n\n**Vérification indépendante :** " + verdict["summary"]).strip()[-24000:]
                                store.update_job(id, state="review",
                                                 error="La vérification indépendante signale encore des points à corriger : " + "; ".join(verdict["issues"])[:800])
                                break
                        store.update_job(id, state="done")
                        break
                    if not last_check.get("available"):
                        answer = "Les fichiers sont enregistrés. Le navigateur n'a pas pu confirmer le résultat."
                        store.update_job(id, state="review", error="Fichiers enregistrés ; vérification navigateur indisponible.")
                        break
                    if retries >= 2:
                        answer = "Les fichiers sont enregistrés, mais des vérifications échouent encore. Consulte l'activité."
                        store.update_job(id, state="review", error="Des vérifications échouent encore. Les fichiers sont conservés.")
                        break
                    retries += 1
                    messages.append({"role": "user", "content": "Les vérifications échouent. Corrige puis revérifie : " +
                                     json.dumps(last_check, ensure_ascii=False)[:12000]})
                    save()
                else:
                    raise ValueError(f"limite de {MAX_TURNS} tours atteinte ; tu peux poursuivre dans une nouvelle demande")
        except asyncio.CancelledError:
            if id in self._shutting_down:
                store.update_job(id, state="interrupted", error="Serveur redémarré pendant la tâche. Les fichiers sont conservés.")
            else:
                store.update_job(id, state="stopped", error="Arrêt demandé. Les modifications déjà enregistrées sont conservées.")
        except Exception as exc:
            # Do not persist upstream exception bodies, which can contain private prompts/credentials.
            message = str(exc) if isinstance(exc, ValueError) else "La tâche s'est interrompue. Les fichiers sont conservés."
            store.update_job(id, state="failed", error=message[:1200])
        finally:
            self._shutting_down.discard(id)
            self._approval_events.pop(id, None)
            if working_mem.has_data():
                try:
                    cur_notes = store.project(owner, project).get("notes", "")
                    store.notes(project, working_mem.merge_into_notes(cur_notes))
                except Exception:
                    pass
            self.thoughts.pop(id, None)
            self.live.pop(id, None)
            self._last_thinking_s.pop(id, None)
            # Also runs after Stop; a subsequent job can repair any incomplete tool exchange.
            save()
            store.snapshot(project, id, "after")
