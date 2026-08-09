"""ToonFlow extension registration; no gateway runtime dependency."""

from __future__ import annotations

from typing import Any
from .monitor import ContinuationStore


def _capabilities(_args: dict[str, Any]) -> str:
    return '{"success":true,"mode":"plugin"}'


def _run_status(_args: dict[str, Any]) -> str:
    path = _args.get("state_path")
    if path:
        return __import__("json").dumps({"success": True, **ContinuationStore(__import__("pathlib").Path(path)).resume(str(_args["run_id"]))})
    return '{"success":true,"status":"continuation-ready"}'


def register(ctx: Any) -> None:
    for name, handler in (("toonflow_capabilities", _capabilities), ("toonflow_run_status", _run_status)):
        ctx.register_tool(name=name, toolset="toonflow", schema={"name": name}, handler=handler)
