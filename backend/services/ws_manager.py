import json
import logging
import uuid

from fastapi import WebSocket

logger = logging.getLogger("ws_manager")


class ConnectionManager:
    def __init__(self) -> None:
        self.connections: list[dict] = []

    async def connect(
        self,
        websocket: WebSocket,
        *,
        role: str,
        user_id: uuid.UUID,
    ) -> None:
        await websocket.accept()
        self.connections.append(
            {"websocket": websocket, "role": role, "user_id": user_id}
        )
        logger.info("WS connected (role=%s, active=%d)", role, len(self.connections))

    def disconnect(self, websocket: WebSocket) -> None:
        self.connections = [c for c in self.connections if c["websocket"] != websocket]
        logger.info("WS disconnected (active=%d)", len(self.connections))

    async def broadcast(self, data: dict) -> None:
        message = json.dumps(data)
        for conn in list(self.connections):
            try:
                await conn["websocket"].send_text(message)
            except Exception:
                self.disconnect(conn["websocket"])

    async def send_to_user(
        self,
        role: str,
        user_id: uuid.UUID | None,
        data: dict,
    ) -> None:
        if user_id is None:
            return
        message = json.dumps(data)
        for conn in list(self.connections):
            if conn["role"] == role and conn["user_id"] == user_id:
                try:
                    await conn["websocket"].send_text(message)
                except Exception:
                    self.disconnect(conn["websocket"])


ws_manager = ConnectionManager()
