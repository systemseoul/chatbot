from __future__ import annotations
from datetime import date, time, datetime
from sqlalchemy import (
    Integer,
    String,
    Date,
    Time,
    Float,
    DateTime,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Match(Base):
    """
    운동 매칭 방 정보

    - 한 행 = 하나의 운동 모임(방)
    - 참가자는 별도 MatchMember 테이블에서 관리
    """

    __tablename__ = "matches"

    # PK
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # 종목 (축구, 농구, 배드민턴 등)
    sport: Mapped[str] = mapped_column(String(50), nullable=False)

    # 경기 날짜
    match_date: Mapped[date] = mapped_column(Date, nullable=False)

    # 시작 / 종료 시간
    time_start: Mapped[time] = mapped_column(Time, nullable=False)
    time_end: Mapped[time] = mapped_column(Time, nullable=False)

    # 사람 친숙한 행정동 이름 (예: "역곡동", "서교동")
    region: Mapped[str] = mapped_column(String(100), nullable=False)

    # 좌표 (카카오 API에서 받은 위/경도)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)

    # 총 모집 인원 (예: 6명)
    participants_total: Mapped[int] = mapped_column(Integer, nullable=False)

    # 방 상태: OPEN / FULL / CLOSED
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")

    # 방장 정보 (로그인 시스템과 연동되면 user_id 등으로 사용 가능)
    host_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    host_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # 매칭 소개글
    intro: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # 생성 / 수정 시각
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # 참가자 목록 (MatchMember와 1:N)
    members: Mapped[list["MatchMember"]] = relationship(
        "MatchMember",
        back_populates="match",
        cascade="all, delete-orphan",
    )
