from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict

from app.core.security import create_access_token

router = APIRouter(prefix="/dev")

class TokenRequest(BaseModel):
    user_id: str
    name: str
    contact: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

@router.post("/login", response_model=TokenResponse, summary="[DEV ONLY] Generate test JWT token")
async def dev_login(request: TokenRequest):
    """
    개발 환경에서 테스트용 JWT 토큰을 발급받는 엔드포인트입니다.
    `user_id`, `name`, `contact`를 입력하면 유효한 액세스 토큰을 반환합니다.
    **운영 환경에서는 절대 사용해서는 안 됩니다.**
    """
    data_to_encode = {
        "sub": request.user_id,
        "name": request.name,
        "contact": request.contact
    }
    access_token = create_access_token(data_to_encode)
    return TokenResponse(access_token=access_token)

