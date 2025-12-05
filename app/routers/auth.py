from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.deps import verify_internal_secret, get_db
from app.schemas.user import UserCreate
from app.models.user import User

router = APIRouter()

@router.post("/token", summary="Issue a new access token for a user (internal only)")
async def issue_access_token(
    user_info: UserCreate, # Expect user_id, name, contact
    internal_secret_verified: bool = Depends(verify_internal_secret),
    db: Session = Depends(get_db) # Not directly used for token creation, but good practice to have db access if needed for future validation
) -> dict:
    """
    내부적으로 사용자를 위한 새로운 JWT 액세스 토큰을 발급합니다.
    이 엔드포인트는 X-Internal-Secret 헤더로 보호됩니다.
    웹사이트 백엔드에서 사용자 ID, 이름, 연락처를 제공하면,
    챗봇 시스템에서 사용할 수 있는 JWT 토큰을 반환합니다.
    """
    # Find existing user or create a new one (upsert)
    user = db.query(User).filter(User.id == user_info.id).first()
    if user:
        user.name = user_info.name
        user.contact = user_info.contact
    else:
        user = User(id=user_info.id, name=user_info.name, contact=user_info.contact)
    
    db.add(user)
    db.commit()
    db.refresh(user)

    # Create payload for the token using the provided user_info
    token_payload = {
        "sub": user.id,
        "name": user.name,
        "contact": user.contact
    }
    access_token = create_access_token(token_payload)
    return {"accessToken": access_token, "tokenType": "bearer"}


@router.post("/token/public", summary="Issue a new access token for a user (public, insecure)")
async def issue_public_access_token(
    user_info: UserCreate, # Expect user_id, name, contact
    db: Session = Depends(get_db)
) -> dict:
    """
    [보안 주의] 공개적으로 사용자를 위한 새로운 JWT 액세스 토큰을 발급합니다.
    이 엔드포인트는 별도의 인증 없이, 제공된 사용자 정보로 토큰을 생성하므로
    클라이언트 측에서 위변조된 요청을 보낼 수 있는 위험이 있습니다.
    """
    # Find existing user or create a new one (upsert)
    user = db.query(User).filter(User.id == user_info.id).first()
    if user:
        user.name = user_info.name
        user.contact = user_info.contact
    else:
        user = User(id=user_info.id, name=user_info.name, contact=user_info.contact)
    
    db.add(user)
    db.commit()
    db.refresh(user)

    # Create payload for the token using the provided user_info
    token_payload = {
        "sub": user.id,
        "name": user.name,
        "contact": user.contact
    }
    access_token = create_access_token(token_payload)
    return {"accessToken": access_token, "tokenType": "bearer"}