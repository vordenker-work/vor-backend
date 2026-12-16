import json
import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from core.database import SessionLocal
from core.security import decode_token_claims
from models import models
from services.ws_manager import ws_manager

logger = logging.getLogger("ws_router")
router = APIRouter(tags=["WebSocket"])


def _extract_token(websocket: WebSocket, query_token: str | None) -> str | None:
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        header_token = auth_header[7:].strip()
        if header_token:
            return header_token
    if query_token and query_token.strip():
        return query_token.strip()
    return None


def _authenticate_websocket_user(token: str | None) -> tuple[str, uuid.UUID] | None:
    if not token:
        return None
    try:
        subject_id, role = decode_token_claims(token)
    except ValueError:
        return None

    if role not in ("student", "recruiter"):
        return None

    db = SessionLocal()
    try:
        if role == "recruiter":
            exists = (
                db.query(models.Recruiter.id)
                .filter(models.Recruiter.id == subject_id)
                .first()
            )
        else:
            exists = (
                db.query(models.Student.id)
                .filter(models.Student.id == subject_id)
                .first()
            )
        return (role, subject_id) if exists else None
    finally:
        db.close()


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str | None = None,
):
    raw_token = _extract_token(websocket, token)
    identity = _authenticate_websocket_user(raw_token)
    if identity is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    role, user_id = identity
    await ws_manager.connect(websocket, role=role, user_id=user_id)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
                if data.get("type") == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
            except Exception as exc:
                logger.warning("Ignored malformed WS payload: %s", exc)
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
