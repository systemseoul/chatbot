from __future__ import annotations

from datetime import datetime, date, time
from typing import List, Tuple

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models.match import Match
from app.models.match_member import MatchMember


# ===============================
# 거리 계산 (Haversine)
# ===============================

def calc_distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    from math import radians, sin, cos, atan2, sqrt

    R = 6371.0  # km

    phi1 = radians(lat1)
    phi2 = radians(lat2)
    d_phi = radians(lat2 - lat1)
    d_lambda = radians(lng2 - lng1)

    a = sin(d_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(d_lambda / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))

    return R * c


# ===============================
# 현재 인원 = num_participants의 합계
# ===============================

def get_current_capacity(db: Session, match_id: int) -> int:
    stmt = select(func.sum(MatchMember.num_participants)).where(
        MatchMember.match_id == match_id
    )
    # 결과가 None일 경우 0을 반환
    return db.scalar(stmt) or 0


def count_participating_parties(db: Session, match_id: int) -> int:
    """매칭에 참여한 그룹(파티)의 수를 계산합니다."""
    stmt = select(func.count(MatchMember.id)).where(MatchMember.match_id == match_id)
    return db.scalar(stmt) or 0


# ===============================
# 매칭 참가
# ===============================

def join_match(
    db: Session,
    *,
    match_id: int,
    user_id: str,
    new_people: int,
) -> dict:
    """
    매칭 참가 처리
    - new_people: 대표자가 데리고 오는 인원 수 (본인 포함)
    """

    match = db.get(Match, match_id, with_for_update=True)
    if not match:
        return {"ok": False, "just_full": False, "reason": "Match not found"}

    # 방 상태 확인
    if match.status.lower() != "open":
        return {"ok": False, "just_full": False, "reason": "Match is not open"}

    # 중복 참가 확인
    exists_stmt = (
        select(MatchMember)
        .where(MatchMember.match_id == match_id, MatchMember.user_id == user_id)
    )
    existing_member = db.execute(exists_stmt).scalar_one_or_none()

    if existing_member:
        return {"ok": False, "just_full": False, "reason": "User already joined"}

    # 현재 인원
    now = get_current_capacity(db, match_id)
    total_cap = match.participants_total

    # 자리 부족 → 참가 불가
    if now + new_people > total_cap:
        return {"ok": False, "just_full": False, "reason": "Not enough capacity"}

    # 참가자 추가 (데려온 인원 수 포함)
    member = MatchMember(
        match_id=match_id,
        user_id=user_id,
        num_participants=new_people,
    )
    db.add(member)

    # FULL 판정
    new_now = now + new_people
    just_full = False
    if new_now >= total_cap:
        match.status = "FULL"
        just_full = True

    db.add(match)
    db.commit()

    return {"ok": True, "just_full": just_full}



# ===============================
# 시간 겹침 계산
# ===============================

def overlap_minutes(start1: datetime, end1: datetime, start2: datetime, end2: datetime) -> float:
    latest_start = max(start1, start2)
    earliest_end = min(end1, end2)
    diff = (earliest_end - latest_start).total_seconds()
    if diff <= 0:
        return 0.0
    return diff / 60.0


# ===============================
# 매칭 검색
# ===============================

def search_matches(
    db: Session,
    *,
    user_id: str,
    sport: str,
    match_date: date,
    start_t: time,
    end_t: time,
    lat: float,
    lng: float,
    new_people: int,
    radius_km: float = 5.0,
    limit: int = 5,
) -> List[Tuple[Match, float]]:

    user_start = datetime.combine(match_date, start_t)
    user_end = datetime.combine(match_date, end_t)

    stmt = (
        select(Match)
        .where(
            Match.host_id != user_id,
            Match.sport == sport,
            Match.match_date == match_date,
            Match.status.ilike("open"),
        )
    )

    candidates = db.scalars(stmt).all()
    results = []

    for m in candidates:
        match_start = datetime.combine(m.match_date, m.time_start)
        match_end = datetime.combine(m.match_date, m.time_end)

        # 시간 겹침 (60분 이상)
        if overlap_minutes(user_start, user_end, match_start, match_end) < 60:
            continue

        # 인원 조건
        current = get_current_capacity(db, m.id)
        if current + new_people > m.participants_total:
            continue

        # 거리 조건
        dist = calc_distance_km(lat, lng, m.lat, m.lng)
        if dist > radius_km:
            continue

        results.append((m, dist))

    # 가까운 순 정렬
    results.sort(key=lambda x: x[1])
    return results[:limit]


# ===============================
# 매칭 생성
# ===============================

def create_match(
    db: Session,
    *,
    user_id: str,
    sport: str,
    match_date: date,
    start_t: time,
    end_t: time,
    region: str,
    lat: float,
    lng: float,
    current_people: int,
    total_people: int,
    intro: str | None = None,
    host_phone: str | None = None,
) -> Match:

    match = Match(
        sport=sport,
        match_date=match_date,
        time_start=start_t,
        time_end=end_t,
        region=region,
        lat=lat,
        lng=lng,
        participants_total=total_people,
        status="OPEN",
        host_id=user_id,
        host_phone=host_phone,
        intro=intro,
    )

    db.add(match)
    db.commit()
    db.refresh(match)

    # 호스트를 참가자로 추가 (데려온 인원 수 포함)
    member = MatchMember(
        match_id=match.id,
        user_id=user_id,
        num_participants=current_people
    )
    db.add(member)

    db.commit()
    return match

# -------------------------------------------------------------------
# 매칭 수정 (참여자가 1명 이상이면 수정 불가)
# -------------------------------------------------------------------
def update_match(db: Session, match_id: int, user_id: str, updates: dict):
    match = db.query(Match).filter(Match.id == match_id).with_for_update().first()
    if not match:
        return {"ok": False, "reason": "not_found"}

    # 호스트만 수정 가능
    if match.host_id != user_id:
        return {"ok": False, "reason": "not_host"}

    # 다른 참여자 그룹이 있으면 수정 불가
    party_count = count_participating_parties(db, match_id)
    if party_count > 1:
        return {"ok": False, "reason": "has_participants", "detail": "다른 사람이 참여중인 매칭은 수정할 수 없어요."}

    # (신규) 총 인원 수정 시, 현재 인원보다 작게 설정하는 것 방지
    if "participants_total" in updates:
        new_total = int(updates["participants_total"])
        current_participants = get_current_capacity(db, match_id)
        if new_total < current_participants:
            return {
                "ok": False,
                "reason": "capacity_error",
                "detail": f"이미 {current_participants}명이 참여 중이라 {new_total}명으로 줄일 수 없어요!",
            }

    # 업데이트 적용
    for key, value in updates.items():
        if hasattr(match, key):
            setattr(match, key, value)

    db.add(match)
    db.commit()
    db.refresh(match)

    return {"ok": True, "match": match}


# -------------------------------------------------------------------
# 매칭 삭제 (참여자가 1명 이상이면 삭제 불가)
# -------------------------------------------------------------------
def delete_match(db: Session, match_id: int, user_id: str):
    match = db.query(Match).filter(Match.id == match_id).with_for_update().first()
    if not match:
        return {"ok": False, "reason": "not_found"}

    # 호스트만 삭제 가능
    if match.host_id != user_id:
        return {"ok": False, "reason": "not_host"}

    # 다른 참여자 그룹이 있으면 삭제 불가
    party_count = count_participating_parties(db, match_id)
    if party_count > 1:
        return {"ok": False, "reason": "has_participants"}

    db.delete(match)
    db.commit()

    return {"ok": True}

def get_match_user_ids(db: Session, match_id: int) -> list[int]:
    """특정 매칭에 참여한 user_id들을 모두 가져오기"""
    stmt = (
        select(MatchMember.user_id)
        .where(MatchMember.match_id == match_id)
    )
    return db.scalars(stmt).all()

