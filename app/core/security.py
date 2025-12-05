from datetime import datetime, timedelta
from typing import Any, Union
from jose import jwt, JWTError

from app.core.config import settings

ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7 # 7 days

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """
    JWT Access Token을 생성합니다.
    data: 토큰에 포함될 payload (예: {"sub": user_id, "name": name, "contact": contact})
    """
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt

def decode_access_token(token: str) -> dict[str, Any] | None:
    """
    JWT Access Token을 디코딩하고 검증합니다.
    유효하지 않은 토큰인 경우 None을 반환합니다.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError:
        return None