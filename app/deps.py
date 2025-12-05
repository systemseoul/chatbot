from fastapi import Depends, HTTPException, status, Header, WebSocket, Query
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.core.config import settings
from app.core.security import decode_access_token
from app.models.user import User
from app.schemas.user import UserCreate


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


async def verify_internal_secret(x_internal_secret: str = Header(...)):
    """
    서버 간 통신에서 사용하는 비밀 키를 검증하는 의존성.
    이 키가 일치하지 않으면 요청을 거부합니다.
    """
    if x_internal_secret != settings.INTERNAL_API_SECRET:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid internal secret",
        )


async def get_current_user_from_token(
    websocket: WebSocket,
    token: str | None = Query(None),
    db: Session = Depends(get_db)
) -> User:
    """
    WebSocket 연결 시 쿼리 파라미터로 전달된 JWT 토큰을 검증하고
    유효한 경우 user_id, name, contact를 추출하여 User 객체를 반환합니다.
    데이터베이스에 User가 없으면 생성하고, 있으면 정보를 업데이트(upsert) 합니다.
    토큰이 없거나 유효하지 않으면 연결을 거부합니다.
    """
    if token is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Token not provided")
        return None

    payload = decode_access_token(token)
    if payload is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token or token expired")
        return None

    user_id: str | None = payload.get("sub")
    name: str | None = payload.get("name")
    contact: str | None = payload.get("contact")

    if not all([user_id, name, contact]):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Missing user info in token payload")
        return None

    # Upsert user into database
    user = db.query(User).filter(User.id == user_id).first()
    if user:
        # Update existing user's name and contact if changed
        if user.name != name or user.contact != contact:
            user.name = name
            user.contact = contact
            db.add(user)
            db.commit()
            db.refresh(user)
    else:
        # Create new user
        user_in = UserCreate(id=user_id, name=name, contact=contact)
        user = User(**user_in.model_dump())
        db.add(user)
        db.commit()
        db.refresh(user)
    
    return user
