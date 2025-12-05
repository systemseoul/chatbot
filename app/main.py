from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routers.chat import router as chat_router
from app.routers.dev import router as dev_router # New import
from app.routers.auth import router as auth_router # New import
from app.core.config import settings

# 테이블 자동 생성을 위해 import
from app.db.session import engine
from app.db.base import Base


app = FastAPI()

# ✅ CORS 설정 추가
app.add_middleware(
    CORSMiddleware,
    # For development, allow all origins. For production, lock this down to the actual website domain.
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat_router)
app.include_router(dev_router) # New line
app.include_router(auth_router, prefix="/auth", tags=["Auth"]) # New line

@app.on_event("startup")
def startup():
    from app.db.base import Base
    from app.db.session import engine
    Base.metadata.create_all(bind=engine)
