# app/services/contact_service.py

import json
from typing import List, Dict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.match import Match
from app.models.match_member import MatchMember
from app.models.user import User


def get_match_user_ids(db: Session, match_id: int) -> List[str]:
    """특정 매칭에 참여한 모든 user_id들을 반환"""
    stmt = (
        select(MatchMember.user_id)
        .where(MatchMember.match_id == match_id)
    )
    return db.scalars(stmt).all()


def get_user_profile(db: Session, user_id: str) -> dict | None:
    """
    user_id 로 User 정보를 조회하여 프로필을 반환한다.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if user:
        return {
            "id": user.id,
            "name": user.name,
            "phone": user.contact
        }
    
    # 사용자를 찾지 못한 경우, 이전의 더미 데이터 형식과 유사하게 ID 기반으로라도 반환
    return {
        "id": user_id,
        "name": f"사용자_{user_id[-4:]}",
        "phone": "정보 없음"
    }





def make_contact_messages(db: Session, match: Match, current_user_id: str):
    """
    매칭이 FULL이 되는 순간 호출됨.
    모든 참가자에게 보낼 메시지 목록을 생성하여 반환합니다.
    - 반환:
      {
        "messages_to_send": [(user_id, message_text), ...]
      }
    """
    host_id = match.host_id
    user_ids = get_match_user_ids(db, match.id)
    host_profile = get_user_profile(db, host_id)
    
    participants = [p for p in [get_user_profile(db, uid) for uid in user_ids] if p and p["id"] != host_id]

    messages_to_send = []

    # 1. 방장에게 보낼 메시지 생성
    host_msg_lines = ["매칭이 모두 찼어요! 🎉\n\n참가자 연락처 목록 👇"]
    if not participants:
        host_msg_lines.append("(참가자가 없습니다.)")
    else:
        for p in participants:
            host_msg_lines.append(f"- {p['name']} / {p['phone']}")
    messages_to_send.append((host_id, "\n".join(host_msg_lines)))

    # 2. 참가자들에게 보낼 메시지 생성
    part_msg = ""
    if not host_profile:
        part_msg = "매칭이 모두 찼어요! 🎉\n(방장 정보를 찾을 수 없습니다.)"
    else:
        part_msg = f"매칭이 모두 찼어요! 🎉\n\n방장 연락처 👇\n- {host_profile['name']} / {host_profile['phone']}"

    for p in participants:
        messages_to_send.append((p["id"], part_msg))
    
    return {"messages_to_send": messages_to_send}
