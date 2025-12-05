# app/services/ws_manager.py
from typing import Dict, Set
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: Dict[str, Set[WebSocket]] = {}

    async def connect(self, user_id: str, websocket: WebSocket):
        await websocket.accept()
        if user_id not in self.active_connections:
            self.active_connections[user_id] = set()
        self.active_connections[user_id].add(websocket)

    def disconnect(self, user_id: str, websocket: WebSocket):
        conns = self.active_connections.get(user_id)
        if not conns:
            return
        if websocket in conns:
            conns.remove(websocket)
        if not conns:
            del self.active_connections[user_id]

    async def send_personal_message(self, user_id: str, message: str):
        conns = self.active_connections.get(user_id)
        if not conns:
            return

        dead = []

        for ws in list(conns):
            try:
                await ws.send_text(message)

            except WebSocketDisconnect:
                # 정상적으로 소켓이 끊김 → 제거
                dead.append(ws)

            except Exception:
                # 예상 못한 에러도 모두 제거
                dead.append(ws)

        # 끊긴 소켓 모두 제거
        for ws in dead:
            self.disconnect(user_id, ws)

manager = ConnectionManager()

