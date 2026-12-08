"""Lightweight inference & system resource telemetry for Mia (in-memory ring buffer, ~20 KB RAM).

Tracks per-turn timings (slot wait, model load, TTFT, tool execution, total), model switches,
background preemptions, and reads live PS5 memory/PSI/zram/GTT stats on demand.
"""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from .account import admin

MAX_EVENTS = 100


class Telemetry:
    def __init__(self, max_events: int = MAX_EVENTS):
        self.turns: deque[dict[str, Any]] = deque(maxlen=max_events)
        self.events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self.counters: dict[str, int] = {
            "turns": 0,
            "model_switches": 0,
            "preemptions": 0,
            "background_yields": 0,
            "memory_extractions": 0,
            "verifications_deterministic": 0,
            "verifications_llm": 0,
            "verification_issues": 0,
            "verification_corrections": 0,
            "verification_passed": 0,
        }
        self._last_engine: str | None = None

    def record_turn(
        self,
        *,
        kind: str = "chat",
        engine: str = "",
        slot_wait_ms: float = 0.0,
        model_load_ms: float = 0.0,
        ttft_ms: float | None = None,
        tool_ms: float = 0.0,
        verification_ms: float = 0.0,
        verification_level: str = "none",
        total_ms: float = 0.0,
        rounds: int = 1,
        status: str = "done",
    ) -> None:
        switched = bool(engine and self._last_engine and engine != self._last_engine)
        if engine:
            self._last_engine = engine
        self.counters["turns"] += 1
        if switched:
            self.counters["model_switches"] += 1
        self.turns.append({
            "ts": int(time.time()),
            "kind": kind,
            "engine": engine,
            "model_switched": switched,
            "slot_wait_ms": round(slot_wait_ms, 1),
            "model_load_ms": round(model_load_ms, 1),
            "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
            "tool_ms": round(tool_ms, 1),
            "verification_ms": round(verification_ms, 1),
            "verification_level": verification_level,
            "total_ms": round(total_ms, 1),
            "rounds": rounds,
            "status": status,
        })

    def record_event(self, kind: str, **detail: Any) -> None:
        if kind in self.counters:
            self.counters[kind] += 1
        self.events.append({"ts": int(time.time()), "kind": kind, **detail})


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def system_snapshot() -> dict[str, Any]:
    """Read live Linux memory, PSI, zram, and AMD GTT/VRAM metrics (returns {} on non-Linux hosts)."""
    snap: dict[str, Any] = {}
    meminfo = _read_text("/proc/meminfo")
    if meminfo:
        kv = {}
        for line in meminfo.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                kv[parts[0].rstrip(":")] = int(parts[1])
        snap["mem_mib"] = {
            "total": round(kv.get("MemTotal", 0) / 1024, 1),
            "available": round(kv.get("MemAvailable", 0) / 1024, 1),
            "swap_total": round(kv.get("SwapTotal", 0) / 1024, 1),
            "swap_free": round(kv.get("SwapFree", 0) / 1024, 1),
        }
    psi = _read_text("/proc/pressure/memory")
    if psi:
        snap["psi_memory"] = psi.splitlines()
    mm_stat = _read_text("/sys/block/zram0/mm_stat")
    if mm_stat:
        nums = [int(x) for x in mm_stat.split()[:8]]
        if len(nums) >= 7:
            snap["zram_mib"] = {
                "orig": round(nums[0] / (1024 * 1024), 1),
                "compr": round(nums[1] / (1024 * 1024), 1),
                "mem_used_total": round(nums[2] / (1024 * 1024), 1),
                "huge_pages": nums[6],
                "huge_mib": round(nums[6] * 4 / 1024, 1),
            }
    bd_stat = _read_text("/sys/block/zram0/bd_stat")
    if bd_stat:
        nums = [int(x) for x in bd_stat.split()[:3]]
        if len(nums) == 3:
            snap["zram_writeback_mib"] = {
                "bd_count_mib": round(nums[0] * 4 / 1024, 1),
                "bd_reads_mib": round(nums[1] * 4 / 1024, 1),
                "bd_writes_mib": round(nums[2] * 4 / 1024, 1),
            }
    gtt_tot = _read_text("/sys/class/drm/card0/device/mem_info_gtt_total")
    gtt_used = _read_text("/sys/class/drm/card0/device/mem_info_gtt_used")
    if gtt_tot and gtt_used:
        snap["gtt_mib"] = {
            "total": round(int(gtt_tot) / (1024 * 1024), 1),
            "used": round(int(gtt_used) / (1024 * 1024), 1),
            "free": round((int(gtt_tot) - int(gtt_used)) / (1024 * 1024), 1),
        }
    return snap


router = APIRouter(prefix="/api/admin")


@router.get("/telemetry")
def api_telemetry(request: Request, _user=Depends(admin)):
    state = request.app.state
    tel: Telemetry = state.telemetry
    slot = state.slot
    return {
        "counters": dict(tel.counters),
        "slot": slot.stats(),
        "system": system_snapshot(),
        "recent_turns": list(tel.turns)[-20:],
        "recent_events": list(tel.events)[-20:],
    }
