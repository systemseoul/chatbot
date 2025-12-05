from __future__ import annotations
from datetime import datetime
from sqlalchemy import (
    Integer,
    String,
    DateTime,
    ForeignKey,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base


class MatchMember(Base):
    """
    매칭 참가자 테이블
    - match_id: 어떤 매칭(방)에 참가했는지
    - user_id: 참가자의 고유 ID (login system의 user id와 동일)
    - joined_at: 참여한 시간 (자동)
    """

    __tablename__ = "match_members"

    # PK
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # 어떤 매칭에 참여했는지
    match_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("matches.id", ondelete="CASCADE"), nullable=False
    )

    # 참가자 user_id
    user_id: Mapped[str] = mapped_column(String(50), nullable=False)

    # 이 참가자가 대표하는 인원 수
    num_participants: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # 참여 시간
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
    )

    # 관계: Many-to-One → Match
    match: Mapped["Match"] = relationship("Match", back_populates="members")
