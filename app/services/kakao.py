import httpx
from app.core.config import settings

KAKAO_SEARCH_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
KAKAO_REGION_URL = "https://dapi.kakao.com/v2/local/geo/coord2regioncode.json"

def _headers():
    return {"Authorization": f"KakaoAK {settings.KAKAO_REST_API_KEY}"}

async def search_place(keyword: str, size: int = 3):
    params = {"query": keyword, "size": size}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(KAKAO_SEARCH_URL, headers=_headers(), params=params)
        r.raise_for_status()
        data = r.json()
    return data.get("documents", [])

async def coord_to_dong(lat: float, lng: float):
    params = {"x": lng, "y": lat}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(KAKAO_REGION_URL, headers=_headers(), params=params)
        r.raise_for_status()
        data = r.json()

    docs = data.get("documents", [])
    if not docs:
        return None
    # 행정동(region_type='H') 우선
    for d in docs:
        if d.get("region_type") == "H":
            return d.get("region_3depth_name")
    return docs[0].get("region_3depth_name")

async def resolve_place(place_text: str):
    """
    반환:
    - status = "ok"
      payload = {lat,lng,dong,address,name}
    - status = "ambiguous"
      payload = top3 list [{name,address,lat,lng}]
    - status = "not_found"
    """
    docs = await search_place(place_text, size=3)

    if len(docs) == 0:
        return {"status": "not_found", "payload": None}

    # top3 후보 리스트 만들기
    candidates = []
    for d in docs:
        candidates.append({
            "name": d.get("place_name"),
            "address": d.get("road_address_name") or d.get("address_name"),
            "lat": float(d.get("y")),
            "lng": float(d.get("x"))
        })

    # 2개 이상이면 ambiguous 처리 (네 요구)
    if len(candidates) >= 2:
        return {"status": "ambiguous", "payload": candidates}

    # 1개면 확정
    c = candidates[0]
    dong = await coord_to_dong(c["lat"], c["lng"])
    return {
        "status": "ok",
        "payload": {
            **c,
            "dong": dong
        }
    }
