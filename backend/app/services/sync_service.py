"""Real-time synchronization service and WebSocket connection hub.

Maintains active client connections per user (desktop web, mobile app) and
broadcasts state changes (reviews, queue invalidation, deck mutations, sessions)
so all client instances stay synchronized in real time.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class SyncManager:
    def __init__(self) -> None:
        # Maps user_id -> set of active WebSockets
        self._connections: dict[uuid.UUID, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        await websocket.accept()
        await self.register(user_id, websocket)

    async def register(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        """Tracks an already-accepted socket (one that authenticated in-band)."""
        async with self._lock:
            sockets = self._connections.setdefault(user_id, set())
            sockets.add(websocket)
            total = len(sockets)
        log.info("WebSocket connected for user %s (total: %d)", user_id, total)

    async def disconnect(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        async with self._lock:
            user_sockets = self._connections.get(user_id)
            if user_sockets and websocket in user_sockets:
                user_sockets.remove(websocket)
                if not user_sockets:
                    self._connections.pop(user_id, None)
        log.info("WebSocket disconnected for user %s", user_id)

    async def disconnect_user(self, user_id: uuid.UUID) -> int:
        """Closes and removes all active WebSockets for a user (e.g., on token revocation)."""
        async with self._lock:
            sockets = list(self._connections.pop(user_id, set()))
        for ws in sockets:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.close(code=4401, reason="session revoked"), timeout=1.0)
        return len(sockets)

    async def broadcast_to_user(
        self,
        user_id: uuid.UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        """Broadcasts an event message to all active sockets belonging to user_id."""
        message_str = json.dumps({
            "type": event_type,
            "data": payload,
        })
        async with self._lock:
            sockets = list(self._connections.get(user_id, set()))

        if not sockets:
            return 0

        async def _send_one(ws: WebSocket) -> bool:
            try:
                await asyncio.wait_for(ws.send_text(message_str), timeout=2.0)
                return True
            except Exception as exc:
                log.debug("Failed sending WS to user %s: %s", user_id, exc)
                return False

        outcomes = await asyncio.gather(*(_send_one(ws) for ws in sockets))
        stale = [ws for ws, ok in zip(sockets, outcomes, strict=True) if not ok]
        sent_count = sum(1 for ok in outcomes if ok)

        if stale:
            async with self._lock:
                current_set = self._connections.get(user_id)
                if current_set is not None:
                    for s in stale:
                        current_set.discard(s)
                    if not current_set:
                        self._connections.pop(user_id, None)

        return sent_count

    def active_connections_count(self, user_id: uuid.UUID | None = None) -> int:
        if user_id is not None:
            return len(self._connections.get(user_id, set()))
        return sum(len(s) for s in self._connections.values())


sync_manager = SyncManager()
