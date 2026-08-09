"""ToonFlow extension registration; no gateway runtime dependency."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from .monitor import ContinuationStore


def _capabilities(_args: dict[str, Any]) -> str:
    return '{"success":true,"mode":"plugin"}'


def _run_status(args: dict[str, Any]) -> str:
    """Poll a public monitor endpoint or resume the last durable observation.

    This is intentionally an offline-safe control surface: a monitor request
    needs explicit ``no_spend`` and is limited to loopback so the plugin cannot
    become a hidden provider invocation path.
    """
    run_id = str(args.get("run_id") or "").strip()
    state_path = args.get("state_path")
    if not run_id or not isinstance(state_path, str) or not state_path:
        return json.dumps({"success": False, "status": "unavailable", "reason": "run_id and state_path required"})
    store = ContinuationStore(Path(state_path))
    monitor_url = args.get("monitor_url")
    if isinstance(monitor_url, str) and monitor_url:
        parsed = urlparse(monitor_url)
        if args.get("no_spend") is not True or parsed.hostname not in {"127.0.0.1", "localhost"}:
            return json.dumps({"success": False, "status": "unavailable", "reason": "offline loopback monitor required"})
        with urlopen(monitor_url, timeout=2) as response:  # nosec B310 - loopback checked above
            payload = json.loads(response.read())
        status = payload.get("status") if isinstance(payload, dict) else None
        if not isinstance(status, str) or not status:
            return json.dumps({"success": False, "status": "unavailable", "reason": "monitor status missing"})
        store.record(run_id, status)
    try:
        resumed = store.resume(run_id)
    except (OSError, ValueError, json.JSONDecodeError):
        return json.dumps({"success": False, "status": "unavailable", "reason": "no durable continuation"})
    return json.dumps({"success": True, **resumed, "no_spend": args.get("no_spend") is True})


def register(ctx: Any) -> None:
    for name, handler in (("toonflow_capabilities", _capabilities), ("toonflow_run_status", _run_status)):
        ctx.register_tool(name=name, toolset="toonflow", schema={"name": name}, handler=handler)
