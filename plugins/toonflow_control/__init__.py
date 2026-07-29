"""Optional Hermes supervision of Toonflow through Control Contract 1.0."""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any

from . import schemas, tools
from .client import ToonflowControlClient
from .gateway_delivery import GatewayDeliveryRegistry
from .monitor import ToonflowRunMonitor
from .tracking import RunTrackerStore, TrackingRecord

_DELIVERY_REGISTRY = GatewayDeliveryRegistry()
_TRACKER_STORE: RunTrackerStore | None = None
_RUN_MONITOR: ToonflowRunMonitor | None = None
_RUNTIME_LOCK = threading.Lock()
_MONITORED_GATEWAYS: set[int] = set()

_TOOL_DEFINITIONS = (
    (
        "toonflow_capabilities",
        schemas.TOONFLOW_CAPABILITIES_SCHEMA,
        tools.toonflow_capabilities,
    ),
    (
        "toonflow_create_project",
        schemas.TOONFLOW_CREATE_PROJECT_SCHEMA,
        tools.toonflow_create_project,
    ),
    ("toonflow_run", schemas.TOONFLOW_RUN_SCHEMA, tools.toonflow_run),
    (
        "toonflow_run_status",
        schemas.TOONFLOW_RUN_STATUS_SCHEMA,
        tools.toonflow_run_status,
    ),
    (
        "toonflow_cancel_run",
        schemas.TOONFLOW_CANCEL_RUN_SCHEMA,
        tools.toonflow_cancel_run,
    ),
    (
        "toonflow_select_artifact",
        schemas.TOONFLOW_SELECT_ARTIFACT_SCHEMA,
        tools.toonflow_select_artifact,
    ),
)

_EXPLICIT_TOONFLOW_MARKERS = (
    "請用toonflow",
    "请用toonflow",
    "用toonflow",
    "使用toonflow",
    "透過toonflow",
    "通过toonflow",
    "走toonflow",
    "交給toonflow",
    "交给toonflow",
    "由toonflow",
    "讓toonflow",
    "让toonflow",
    "toonflow幫我",
    "toonflow帮我",
)
_TOONFLOW_OPTOUT_MARKERS = (
    "不要用toonflow",
    "不要使用toonflow",
    "不使用toonflow",
    "別用toonflow",
    "别用toonflow",
    "請勿使用toonflow",
    "请勿使用toonflow",
    "勿用toonflow",
    "勿使用toonflow",
)
_TOONFLOW_TURN_CLAIM_LIMIT = 1024
_TOONFLOW_TURN_CLAIMS: OrderedDict[tuple[str, str], bool] = OrderedDict()
_TOONFLOW_TURN_CLAIMS_LOCK = threading.Lock()


def check_toonflow_configured() -> tuple[bool, str]:
    """Validate local configuration without contacting Toonflow."""

    try:
        client = ToonflowControlClient()
    except ValueError as exc:
        return False, str(exc)
    if not client.configured:
        return (
            False,
            "TOONFLOW_CONTROL_TOKEN or TOONFLOW_CONTROL_TOKEN_FILE is not configured",
        )
    return True, "configured"


def is_toonflow_configured() -> bool:
    """Boolean availability gate used by the Hermes tool registry."""

    return check_toonflow_configured()[0]


def _serialized(
    handler: Callable[..., dict[str, Any]],
) -> Callable[..., str]:
    def wrapped(args: dict[str, Any], **kwargs: Any) -> str:
        result = handler(args, **kwargs)
        if handler is tools.toonflow_run:
            _enroll_successful_run(result, kwargs)
        return json.dumps(
            result,
            ensure_ascii=False,
        )

    wrapped.__name__ = handler.__name__
    return wrapped


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        parts = [
            _message_text(value.get(key))
            for key in ("text", "content")
            if value.get(key) is not None
        ]
        return "\n".join(part for part in parts if part)
    if isinstance(value, (list, tuple)):
        return "\n".join(part for item in value if (part := _message_text(item)))
    return ""


def _explicit_toonflow_request(user_message: Any) -> bool:
    text = _message_text(user_message).lower()
    compact = re.sub(r"[\s_-]+", "", text)
    if any(marker in compact for marker in _TOONFLOW_OPTOUT_MARKERS):
        return False
    toonflow_name = r"toon[\s_-]*flow\b"
    english_optout_patterns = (
        rf"\b(?:do\s+not|don't|never)\s+(?:use|using)\s+{toonflow_name}",
        rf"\b(?:do\s+not|don't|never)\s+"
        rf"(?:make|create|generate|produce|build|run)\b[^.!?;；\n]*"
        rf"\b(?:with|via|through|using)\s+{toonflow_name}",
        rf"\bwithout\s+(?:using\s+)?{toonflow_name}",
    )
    if any(re.search(pattern, text) for pattern in english_optout_patterns):
        return False
    if any(marker in compact for marker in _EXPLICIT_TOONFLOW_MARKERS):
        return True
    if re.search(
        r"\b(?:use|using|via|through|run)\s+toon[\s_-]*flow\b",
        text,
    ):
        return True
    if re.search(
        r"(?:^|\n)\s*toon[\s_-]*flow\b[\s,，:：-]*(?:please\s+)?"
        r"(?:make|create|generate|produce|build|run)\b",
        text,
    ):
        return True
    return bool(
        re.search(r"\bwith\s+toon[\s_-]*flow\b", text)
        and re.search(
            r"\b(?:make|create|generate|produce|build|run)\b",
            text,
        )
    )


def _turn_key(session_id: Any, turn_id: Any) -> tuple[str, str] | None:
    key = (str(session_id or "").strip(), str(turn_id or "").strip())
    return key if all(key) else None


def _remember_turn_claim(
    *,
    session_id: Any,
    turn_id: Any,
    configured: bool,
) -> None:
    key = _turn_key(session_id, turn_id)
    if key is None:
        return
    with _TOONFLOW_TURN_CLAIMS_LOCK:
        _TOONFLOW_TURN_CLAIMS[key] = configured
        _TOONFLOW_TURN_CLAIMS.move_to_end(key)
        while len(_TOONFLOW_TURN_CLAIMS) > _TOONFLOW_TURN_CLAIM_LIMIT:
            _TOONFLOW_TURN_CLAIMS.popitem(last=False)


def _claimed_turn_configuration(
    *,
    session_id: Any,
    turn_id: Any,
) -> bool | None:
    key = _turn_key(session_id, turn_id)
    if key is None:
        return None
    with _TOONFLOW_TURN_CLAIMS_LOCK:
        return _TOONFLOW_TURN_CLAIMS.get(key)


def _claim_explicit_toonflow_turn(
    *,
    user_message: Any = "",
    session_id: Any = "",
    turn_id: Any = "",
    **_: Any,
) -> dict[str, Any] | None:
    if not _explicit_toonflow_request(user_message):
        return None

    _DELIVERY_REGISTRY.bind_session(
        user_message=user_message,
        session_id=session_id,
    )
    configured, setup_message = check_toonflow_configured()
    if configured:
        context = (
            "TOONFLOW_WORKFLOW_ROUTE. The user explicitly selected ToonFlow, "
            "which owns project creation, story/script/storyboard execution, "
            "shot generation, assembly, and artifact selection for this turn. "
            "Call toonflow_capabilities first, then use only toonflow_* control "
            "tools to create and run the requested project and report its status. "
            "Do not call visual_agent_generate, visual_engine_generate, a media "
            "provider, or a browser provider directly."
        )
    else:
        context = (
            "TOONFLOW_WORKFLOW_ROUTE_SETUP_REQUIRED. The user explicitly selected "
            f"ToonFlow, but its control route is unavailable: {setup_message}. "
            "Report this setup requirement. Do not fall back to visual_agent_generate, "
            "visual_engine_generate, another media provider, or a browser provider."
        )
    _remember_turn_claim(
        session_id=session_id,
        turn_id=turn_id,
        configured=configured,
    )
    return {
        "context": context,
        "turn_control": {
            "mode": "external_workflow",
            "completion_policy": "toonflow_control",
            "route": {
                "owner": "toonflow",
                "bypass_base_llm": False,
                "configured": configured,
            },
        },
    }


def _capture_toonflow_gateway_origin(
    *,
    event: Any = None,
    gateway: Any = None,
    **_: Any,
) -> None:
    if (
        event is None
        or gateway is None
    ):
        return None
    if not check_toonflow_configured()[0]:
        return None
    authorizer = getattr(gateway, "_is_user_authorized", None)
    if not callable(authorizer):
        return None
    try:
        if not authorizer(getattr(event, "source", None)):
            return None
    except Exception:
        return None
    if _DELIVERY_REGISTRY.register_gateway(event, gateway) is None:
        return None
    _ensure_gateway_monitor(gateway)
    if _explicit_toonflow_request(getattr(event, "text", "")):
        _DELIVERY_REGISTRY.capture(event, gateway)
    return None


def _runtime_components() -> tuple[RunTrackerStore, ToonflowRunMonitor]:
    global _TRACKER_STORE, _RUN_MONITOR
    with _RUNTIME_LOCK:
        if _TRACKER_STORE is None:
            from hermes_constants import get_hermes_home

            _TRACKER_STORE = RunTrackerStore(
                get_hermes_home()
                / "runtime"
                / "toonflow-control"
                / "tracking.sqlite3"
            )
        if _RUN_MONITOR is None:
            _RUN_MONITOR = ToonflowRunMonitor(
                _TRACKER_STORE,
                ToonflowControlClient(),
                _DELIVERY_REGISTRY,
            )
        return _TRACKER_STORE, _RUN_MONITOR


def _ensure_gateway_monitor(gateway: Any) -> None:
    gateway_key = id(gateway)
    with _RUNTIME_LOCK:
        if gateway_key in _MONITORED_GATEWAYS:
            return
        spawner = getattr(gateway, "_spawn_supervised", None)
        if not callable(spawner):
            return
        _MONITORED_GATEWAYS.add(gateway_key)
    try:
        _store, monitor = _runtime_components()
        spawner(
            lambda: monitor.run(),
            "toonflow-run-monitor",
            restart=True,
        )
    except Exception:
        with _RUNTIME_LOCK:
            _MONITORED_GATEWAYS.discard(gateway_key)
        raise


def _enroll_successful_run(
    result: dict[str, Any],
    kwargs: dict[str, Any],
) -> None:
    if result.get("success") is not True:
        return
    run = result.get("toonflow")
    session_id = str(kwargs.get("session_id") or "").strip()
    origin = _DELIVERY_REGISTRY.origin_for(session_id)
    if not isinstance(run, dict) or origin is None:
        result["tracking"] = {
            "mode": "unavailable",
            "message": (
                "The ToonFlow run was accepted without a gateway delivery "
                "origin; poll toonflow_run_status manually."
            ),
        }
        return
    try:
        run_id = str(run["run_id"])
        project_id = int(run["project_id"])
        store, _monitor = _runtime_components()
        record = store.enroll(
            TrackingRecord.new(
                run_id=run_id,
                project_id=project_id,
                session_id=session_id,
                platform=origin.platform,
                chat_id=origin.chat_id,
                thread_id=origin.thread_id,
            )
        )
        result["tracking"] = {
            "mode": "durable",
            "state": record.state.value,
            "run_id": record.run_id,
            "project_id": record.project_id,
            "message": (
                "Tracking continues independently after this conversation "
                "turn ends."
            ),
        }
    except (KeyError, TypeError, ValueError, OSError):
        result["tracking"] = {
            "mode": "unavailable",
            "message": (
                "The ToonFlow run was accepted, but durable tracking could "
                "not be enrolled; poll toonflow_run_status manually."
            ),
        }


def _enforce_toonflow_turn_ownership(
    *,
    tool_name: str = "",
    session_id: Any = "",
    turn_id: Any = "",
    **_: Any,
) -> dict[str, str] | None:
    configured = _claimed_turn_configuration(
        session_id=session_id,
        turn_id=turn_id,
    )
    if configured is None:
        return None
    if configured and str(tool_name or "").startswith("toonflow_"):
        return None
    reason = (
        "ToonFlow control is not configured for this explicitly selected workflow."
        if not configured
        else "This turn is owned by the explicitly selected ToonFlow workflow."
    )
    return {
        "action": "block",
        "message": (
            f"{reason} Tool '{tool_name}' was blocked; no provider or workflow "
            "fallback is allowed."
        ),
    }


def register(ctx: Any) -> None:
    """Register six low-coupling supervisory tools."""

    for name, schema, handler in _TOOL_DEFINITIONS:
        ctx.register_tool(
            name=name,
            toolset="toonflow",
            schema=schema,
            handler=_serialized(handler),
            check_fn=is_toonflow_configured,
        )
    ctx.register_hook("pre_llm_call", _claim_explicit_toonflow_turn)
    ctx.register_hook("pre_tool_call", _enforce_toonflow_turn_ownership)
    ctx.register_hook(
        "pre_gateway_dispatch",
        _capture_toonflow_gateway_origin,
    )
