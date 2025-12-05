from tqdm import tqdm
import csv
import json
import time
import requests
from sqlalchemy.orm import Session
from app.db.session import SessionLocal
from app.models.facility import Facility
from app.core.config import settings


# ============================
# Kakao API - 주소 → 위경도 변환
# ============================
def geocode_address(address: str):
    url = "https://dapi.kakao.com/v2/local/search/address.json"
    headers = {
        "Authorization": f"KakaoAK {settings.KAKAO_REST_API_KEY}"
    }
    params = {"query": address}

    try:
        res = requests.get(url, headers=headers, params=params, timeout=5)
        data = res.json()

        if "documents" in data and len(data["documents"]) > 0:
            doc = data["documents"][0]
            return float(doc["y"]), float(doc["x"])

        return None, None

    except Exception:
        return None, None


# ============================
# 운영시간 파싱 → JSON 변환
# ============================
def parse_oper_time(raw: str):
    days_map = {
        "월": "mon", "화": "tue", "수": "wed",
        "목": "thu", "금": "fri",
        "토": "sat", "일": "sun"
    }

    result = {v: [] for v in days_map.values()}

    if not raw:
        return result

    parts = raw.replace(" ", "").split("요일:")

    for p in parts:
        if not p:
            continue

        day_kor = p[0]
        times = p[1:]

        if "~" in times:
            start, end = times.split("~")
            eng = days_map.get(day_kor)
            if eng:
                result[eng].append(f"{start}-{end}")

    return result


# ============================
# 시설 데이터 INSERT (중복 제거)
# ============================
def import_csv(csv_path: str):
    db: Session = SessionLocal()

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)

        inserted = 0
        skipped = 0

        for row in tqdm(reader, desc="시설 데이터 Importing"):

            name = row.get("SCHUL_NM", "").strip()
            addr = row.get("ALSFC_ADDR", "").strip()

        

            # 이름/주소 없는 경우 제외
            if not name or not addr:
                skipped += 1
                continue

            # ========== ⭐ 중복 체크 (가장 중요) ==========
            exists = (
                db.query(Facility)
                .filter(Facility.name == name)
                .filter(Facility.addr == addr)
                .first()
            )

            if exists:
                skipped += 1
                continue  # 중복 시설은 skip

            # -------- 종목 파싱 --------
            sports_raw = row.get("OPER_ITEM_CN", "")
            sports = [s.strip() for s in sports_raw.split(",") if s.strip()]

            # -------- 운영시간 --------
            oper_time_raw = row.get("OPER_TIME_CN", "")
            oper_times_json = parse_oper_time(oper_time_raw)

            # -------- 위경도 검색 --------
            lat, lng = geocode_address(addr)
            time.sleep(0.2)

            # 위경도 없으면 skip
            if lat is None or lng is None:
                skipped += 1
                continue

            # -------- INSERT --------
            fac = Facility(
                name=name,
                addr=addr,
                lat=lat,
                lng=lng,
                sports_json=json.dumps(sports, ensure_ascii=False),
                open_times_raw=oper_time_raw
            )

            db.add(fac)
            inserted += 1

        db.commit()
        print(f"\n🎉 최종 {inserted}개의 시설이 DB에 저장되었습니다! (중복 {skipped}개 제외)")

# ============================
# 실행
# ============================
if __name__ == "__main__":
    print("📥 CSV 파일 경로를 입력하세요:")
    path = input("> ").strip()
    import_csv(path)
