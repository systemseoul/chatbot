from datetime import datetime, timedelta, date
import re

WEEKDAY_MAP = {
    "월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6
}

def parse_date_text(date_text: str):
    """
    지원:
    - 오늘/내일/모레
    - 이번주 월~일
    - 다음주 월~일  (너가 원한 '다음주 금요일까지' 포함)
    - 1월 7일 / 1/7 / 2025-01-07
    반환: datetime.date or None
    """
    if not date_text:
        return None

    t = date_text.strip()
    today = datetime.now().date()

    if "오늘" in t:
        return today
    if "내일" in t:
        return today + timedelta(days=1)
    if "모레" in t:
        return today + timedelta(days=2)

    # 이번주/다음주 요일
    m = re.search(r"(이번주|다음주)\s*([월화수목금토일])요일?", t)
    if m:
        which = m.group(1)   # 이번주 or 다음주
        wd = WEEKDAY_MAP[m.group(2)]
        # 이번주 월요일 기준
        monday = today - timedelta(days=today.weekday())
        if which == "이번주":
            target = monday + timedelta(days=wd)
        else:
            target = monday + timedelta(days=7+wd)
        return target

    # 2025-01-07
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        y, mo, d = map(int, m.groups())
        return date(y, mo, d)

    # 1월 7일 or 1/7
    m = re.search(r"(\d{1,2})월\s*(\d{1,2})일", t)
    if m:
        mo, d = map(int, m.groups())
        y = today.year
        return date(y, mo, d)

    m = re.search(r"(\d{1,2})/(\d{1,2})", t)
    if m:
        mo, d = map(int, m.groups())
        y = today.year
        return date(y, mo, d)

    return None
