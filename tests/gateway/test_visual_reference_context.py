"""Slack attachment references must remain scoped to their thread session."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.slack.adapter import SlackAdapter


@pytest.mark.asyncio
async def test_slack_visual_reference_is_bound_to_current_thread(tmp_path, monkeypatch):
    """An image attached in thread A cannot enter thread B's session context."""
    monkeypatch.setattr(
        "gateway.platforms.base.DOCUMENT_CACHE_DIR", tmp_path / "document-cache"
    )
    adapter = SlackAdapter(PlatformConfig(enabled=True, token="xoxb-test-token"))
    adapter._app = MagicMock()
    adapter._app.client = AsyncMock()
    adapter._bot_user_id = "U_BOT"
    adapter._running = True
    received = []
    handle_message = AsyncMock(side_effect=received.append)
    download_slack_file = AsyncMock(
        return_value="/tmp/reference-thread-a.png"
    )

    thread_a = {
        "channel": "C_TEST",
        "channel_type": "channel",
        "user": "U_USER",
        "text": "<@U_BOT> use this reference",
        "ts": "1000.002",
        "thread_ts": "1000.001",
        "files": [
            {
                "mimetype": "image/png",
                "name": "reference.png",
                "url_private_download": "https://files.invalid/reference.png",
            }
        ],
    }
    thread_b = {
        "channel": "C_TEST",
        "channel_type": "channel",
        "user": "U_USER",
        "text": "<@U_BOT> new thread without a reference",
        "ts": "2000.002",
        "thread_ts": "2000.001",
    }

    with (
        patch.object(adapter, "handle_message", new=handle_message),
        patch.object(adapter, "_download_slack_file", new=download_slack_file),
        patch.object(adapter, "_resolve_user_name", new=AsyncMock(return_value="user")),
        patch.object(adapter, "_resolve_channel_name", new=AsyncMock(return_value="test")),
        patch.object(adapter, "_fetch_thread_parent_text", new=AsyncMock(return_value=None)),
    ):
        await adapter._handle_slack_message(thread_a)
        await adapter._handle_slack_message(thread_b)

    assert len(received) == 2
    reference_event, other_thread_event = received
    assert reference_event.media_urls == ["/tmp/reference-thread-a.png"]
    assert other_thread_event.media_urls == []
    assert build_session_key(reference_event.source) != build_session_key(
        other_thread_event.source
    )
