from sqlalchemy import String, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base

from sqlalchemy import Text

class ChatSession(Base):
    __tablename__ = "chat_sessions"

    user_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    state: Mapped[str] = mapped_column(String(30), nullable=False, default="IDLE")
    slots_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True),
                                               server_default=func.now(),
                                               onupdate=func.now())
