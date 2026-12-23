"""Event replay (REST) and live streaming (WebSocket).

Design for unreliable networks
------------------------------
* ``GET /events?since=<seq>`` returns everything the client missed. This is the
  primary recovery path and works over plain HTTP.
* ``WS /ws/events?token=...&since=<seq>`` streams live events. On connect it
  first replays the backlog after ``since``, then streams. Because every message
  carries a monotonic ``seq``, a client can detect a gap and call the REST
  endpoint again.

Authentication on the WebSocket is the same bearer token. A browser cannot set
headers on a WebSocket handshake, so the token travels as a query parameter;
the connection is loopback or a private overlay network, never public.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.api.dependencies import AuthDep, EventsDep
from app.core.errors import AppError
from app.services.auth import AuthService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["events"])

# How long to wait for a live event before sending a keep-alive frame. Short
# enough to notice a dead peer, long enough to keep idle chatter negligible.
_KEEPALIVE_SECONDS = 25.0
_REPLAY_LIMIT = 500


@router.get("/events", summary="Replay events after a sequence number")
def replay_events(
    auth: AuthDep,
    events: EventsDep,
    since: Annotated[int, Query(ge=0, description="Return events with seq greater than this")] = 0,
    channel: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> dict[str, Any]:
    items = events.replay(since=since, channel=channel, limit=limit)
    return {
        "items": [event.to_dict() for event in items],
        "latest_seq": events.latest_seq(),
        "count": len(items),
    }


@router.websocket("/ws/events")
async def event_stream(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    since: int = Query(default=0, ge=0),
) -> None:
    """Live event stream with backlog replay on connect."""
    state = websocket.app.state

    if not token:
        await websocket.close(code=4401, reason="Missing token")
        return
    try:
        await asyncio.to_thread(AuthService(state.db).authenticate, token)
    except AppError as exc:
        logger.info("WebSocket authentication rejected: %s", exc.message)
        await websocket.close(code=4401, reason="Unauthorized")
        return

    events = state.events
    broker = events.broker
    await websocket.accept()

    queue = broker.subscribe()
    try:
        # Replay the backlog first so a reconnecting client loses nothing.
        backlog = await asyncio.to_thread(events.replay, since=since, limit=_REPLAY_LIMIT)
        for event in backlog:
            await websocket.send_json(event.to_dict())

        last_sent = backlog[-1].seq if backlog else since
        await websocket.send_json(
            {"type": "stream.ready", "since": last_sent, "latest_seq": events.latest_seq()}
        )

        while True:
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=_KEEPALIVE_SECONDS)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "latest_seq": last_sent})
                continue

            # Events published between the replay query and subscription would
            # otherwise arrive twice; the sequence number makes that detectable.
            if payload["seq"] <= last_sent:
                continue
            await websocket.send_json(payload)
            last_sent = payload["seq"]
    except WebSocketDisconnect:
        logger.debug("WebSocket client disconnected")
    except Exception:  # pragma: no cover - transport level failure
        logger.exception("WebSocket stream failed")
    finally:
        broker.unsubscribe(queue)
