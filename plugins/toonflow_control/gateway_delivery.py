"""Gateway-bound delivery adapter for durable Toonflow monitoring."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from .tracking import TrackingRecord


class GatewayDeliveryError(RuntimeError):
    """The captured gateway origin cannot currently accept delivery."""


@dataclass(frozen=True, slots=True)
class GatewayOrigin:
    platform: str
    chat_id: str
    thread_id: str
    adapter: Any = field(repr=False, compare=False)
    loop: asyncio.AbstractEventLoop | None = field(
        repr=False,
        compare=False,
        default=None,
    )


class GatewayDeliveryRegistry:
    """Bind an inbound gateway event to the later Hermes session identifier."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pending: dict[str, deque[GatewayOrigin]] = defaultdict(deque)
        self._by_session: dict[str, GatewayOrigin] = {}
        self._by_platform: dict[str, GatewayOrigin] = {}

    def capture(self, event: Any, gateway: Any) -> GatewayOrigin | None:
        origin = self.register_gateway(event, gateway)
        text = str(getattr(event, "text", "") or "")
        if origin is None or not text.strip():
            return None
        with self._lock:
            self._pending[_message_digest(text)].append(origin)
        return origin

    def register_gateway(
        self,
        event: Any,
        gateway: Any,
    ) -> GatewayOrigin | None:
        source = getattr(event, "source", None)
        platform_value = getattr(getattr(source, "platform", None), "value", "")
        chat_id = str(getattr(source, "chat_id", "") or "")
        if not platform_value or not chat_id:
            return None
        adapter_getter = getattr(gateway, "_adapter_for_source", None)
        adapter = adapter_getter(source) if callable(adapter_getter) else None
        if adapter is None:
            adapters = getattr(gateway, "adapters", {})
            adapter = adapters.get(getattr(source, "platform", None))
        if adapter is None:
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        origin = GatewayOrigin(
            platform=str(platform_value),
            chat_id=chat_id,
            thread_id=str(getattr(source, "thread_id", "") or ""),
            adapter=adapter,
            loop=loop,
        )
        with self._lock:
            self._by_platform[origin.platform] = origin
        return origin

    def bind_session(
        self,
        *,
        user_message: Any,
        session_id: Any,
    ) -> GatewayOrigin | None:
        normalized_session = str(session_id or "").strip()
        text = _message_text(user_message)
        if not normalized_session or not text:
            return None
        digest = _message_digest(text)
        with self._lock:
            pending = self._pending.get(digest)
            if not pending:
                return self._by_session.get(normalized_session)
            origin = pending.popleft()
            if not pending:
                self._pending.pop(digest, None)
            self._by_session[normalized_session] = origin
            return origin

    def origin_for(self, session_id: str) -> GatewayOrigin | None:
        with self._lock:
            return self._by_session.get(str(session_id or "").strip())

    async def send_update(
        self,
        record: TrackingRecord,
        message: str,
    ) -> str:
        origin = self._require_origin(record)
        metadata = _thread_metadata(origin)
        result = await _on_origin_loop(
            origin,
            origin.adapter.send(
                chat_id=origin.chat_id,
                content=message,
                metadata=metadata or None,
            ),
        )
        _require_success(result)
        return _receipt_id(record, "update", result)

    async def send_video(
        self,
        record: TrackingRecord,
        *,
        path: str,
        caption: str,
    ) -> str:
        origin = self._require_origin(record)
        metadata = _thread_metadata(origin)
        result = await _on_origin_loop(
            origin,
            origin.adapter.send_video(
                chat_id=origin.chat_id,
                video_path=path,
                caption=caption,
                metadata=metadata or None,
            ),
        )
        _require_success(result)
        return _receipt_id(record, "video", result)

    def _require_origin(self, record: TrackingRecord) -> GatewayOrigin:
        origin = self.origin_for(record.session_id)
        if origin is None:
            with self._lock:
                platform_origin = self._by_platform.get(record.platform)
            if platform_origin is not None:
                origin = GatewayOrigin(
                    platform=record.platform,
                    chat_id=record.chat_id,
                    thread_id=record.thread_id,
                    adapter=platform_origin.adapter,
                    loop=platform_origin.loop,
                )
            else:
                raise GatewayDeliveryError(
                    "The originating gateway delivery context is unavailable."
                )
        if (
            origin.platform != record.platform
            or origin.chat_id != record.chat_id
            or origin.thread_id != record.thread_id
        ):
            raise GatewayDeliveryError(
                "The originating gateway delivery context does not match the run."
            )
        return origin


async def _on_origin_loop(origin: GatewayOrigin, coroutine: Any) -> Any:
    loop = origin.loop
    if loop is None or loop is asyncio.get_running_loop():
        return await coroutine
    if loop.is_closed():
        coroutine.close()
        raise GatewayDeliveryError("The originating gateway loop is closed.")
    future = asyncio.run_coroutine_threadsafe(coroutine, loop)
    return await asyncio.wrap_future(future)


def _thread_metadata(origin: GatewayOrigin) -> dict[str, str]:
    return {"thread_id": origin.thread_id} if origin.thread_id else {}


def _require_success(result: Any) -> None:
    success = (
        result.get("success")
        if isinstance(result, dict)
        else getattr(result, "success", True)
    )
    if success is False:
        error = (
            result.get("error")
            if isinstance(result, dict)
            else getattr(result, "error", "")
        )
        raise GatewayDeliveryError(str(error or "Gateway delivery failed."))


def _receipt_id(
    record: TrackingRecord,
    kind: str,
    result: Any,
) -> str:
    raw = (
        result.get("raw_response")
        if isinstance(result, dict)
        else getattr(result, "raw_response", None)
    )
    public_ids: list[str] = []
    if isinstance(raw, dict):
        file_value = raw.get("file")
        if isinstance(file_value, dict) and file_value.get("id"):
            public_ids.append(str(file_value["id"]))
        files_value = raw.get("files")
        if isinstance(files_value, list):
            public_ids.extend(
                str(item["id"])
                for item in files_value
                if isinstance(item, dict) and item.get("id")
            )
        for key in ("ts", "message_ts"):
            if raw.get(key):
                public_ids.append(str(raw[key]))
    source = json.dumps(
        {
            "run_id": record.run_id,
            "sha256": record.selected_sha256,
            "kind": kind,
            "native_ids": sorted(set(public_ids)),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"{kind}-{hashlib.sha256(source.encode('utf-8')).hexdigest()[:24]}"


def _message_digest(value: str) -> str:
    normalized = " ".join(value.casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(
            part
            for key in ("text", "content")
            if (part := _message_text(value.get(key)))
        )
    if isinstance(value, (list, tuple)):
        return "\n".join(
            part for item in value if (part := _message_text(item))
        )
    return ""
