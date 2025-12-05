from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from datetime import date, time, datetime
from typing import List

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.facility import Facility
from app.services.match_service import calc_distance_km


# -------------------------------------------------
# 요일 매핑
# -------------------------------------------------
KOR_WEEKDAY = {
    0: "월요일",
    1: "화요일",
    2: "수요일",
    3: "목요일",
    4: "금요일",
    5: "토요일",
    6: "일요일",
}


def _parse_hhmm(s: str) -> time | None:
    try:
        h, m = s.split(":")
        return time(hour=int(h), minute=int(m))
    except Exception:
        return None


# -------------------------------------------------
# 운영시간 체크
# -------------------------------------------------
def facility_is_open_for(
    facility: Facility,
    match_date: date,
    start_t: time,
    end_t: time,
) -> bool:

    raw = (facility.open_times_raw or "").strip()
    if not raw:
        return True

    target_day = KOR_WEEKDAY[match_date.weekday()]
    pattern = rf"{target_day}\s*:(\d{{2}}:\d{{2}})~(\d{{2}}:\d{{2}})"

    matches = re.findall(pattern, raw)
    if not matches:
        return False

    user_start = datetime.combine(match_date, start_t)
    user_end = datetime.combine(match_date, end_t)

    for s_str, e_str in matches:
        open_s = _parse_hhmm(s_str)
        open_e = _parse_hhmm(e_str)
        if not open_s or not open_e:
            continue

        open_start = datetime.combine(match_date, open_s)
        open_end = datetime.combine(match_date, open_e)

        latest_start = max(user_start, open_start)
        earliest_end = min(user_end, open_end)

        if (earliest_end - latest_start).total_seconds() > 0:
            return True

    return False


# -------------------------------------------------
# 문자열 유사도 체크 (85% 이상이면 동일로 판단)
# -------------------------------------------------
def is_similar(a: str, b: str) -> bool:
    return SequenceMatcher(None, a, b).ratio() >= 0.85



# -------------------------------------------------
# 시설 추천 메인 함수 (중복 제거 강화 버전)
# -------------------------------------------------
def recommend_facilities_for_match(
    db: Session,
    *,
    sport: str,
    match_date: date,
    start_t: time,
    end_t: time,
    lat: float,
    lng: float,
    radius_km: float = 10.0,
    limit: int = 5,
) -> List[tuple[Facility, float]]:

    stmt = select(Facility)
    facilities = db.scalars(stmt).all()

    results: List[tuple[Facility, float]] = []

    # -------------------------------------------------
    # 1) 기본 필터링 (종목, 운영시간, 거리)
    # -------------------------------------------------
    for fac in facilities:

        if fac.lat is None or fac.lng is None:
            continue

        # 종목 필터
        try:
            sports = json.loads(fac.sports_json or "[]")
        except:
            sports = []

        if sport not in sports:
            continue

        # 운영시간 필터
        if not facility_is_open_for(fac, match_date, start_t, end_t):
            continue

        # 거리 필터
        dist = calc_distance_km(lat, lng, fac.lat, fac.lng)
        if dist is None or dist > radius_km:
            continue

        results.append((fac, dist))

    # 거리 순 정렬
    results.sort(key=lambda x: x[1])

    # -------------------------------------------------
    # 2) 강화된 중복 제거 로직
    # -------------------------------------------------
    unique: List[tuple[Facility, float]] = []
    final: List[tuple[Facility, float]] = []

    for fac, dist in results:
        is_duplicate = False

        for (u_fac, _) in unique:

            # -----------------------------
            # 0) 좌표 거리(m)
            # -----------------------------
            d_meter = calc_distance_km(fac.lat, fac.lng, u_fac.lat, u_fac.lng) * 1000

            # -----------------------------
            # 1) 좌표가 매우 가까우면(80m 이하)
            # → 이름/주소 비교 없이 동일 시설 처리
            # -----------------------------
            if d_meter < 80:
                is_duplicate = True
                break

            # -----------------------------
            # 2) 이름 유사도 (60% 이상)
            # -----------------------------
            name_close = SequenceMatcher(None, fac.name, u_fac.name).ratio() >= 0.60

            # -----------------------------
            # 3) 주소 부분 일치 여부
            # -----------------------------
            addr_close = (
                fac.addr.replace(" ", "") in u_fac.addr.replace(" ", "") or
                u_fac.addr.replace(" ", "") in fac.addr.replace(" ", "")
            )

            # -----------------------------
            # 4) 이름 또는 주소가 비슷 + 거리 < 200m
            # -----------------------------
            if (name_close or addr_close) and d_meter < 200:
                is_duplicate = True
                break

        # 새로운 시설만 추가
        if not is_duplicate:
            unique.append((fac, dist))
            final.append((fac, dist))

    # 최종 추천 갯수 제한
    return final[:limit]


