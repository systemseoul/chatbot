# chat.py - WebSocket 기반으로 완전히 재구성된 버전

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.orm import Session
import json
import re
from datetime import time as dtime, datetime

from app.deps import get_db, get_current_user_from_token
from app.models.chat_session import ChatSession
from app.models.match import Match
from app.models.user import User # New import
from app.services.nlu import openai_nlu
from app.services.kakao import resolve_place, coord_to_dong
from app.services.date_parser import parse_date_text
from app.services.match_service import (
    search_matches,
    create_match,
    get_current_capacity,
    join_match,
    update_match,
    delete_match,
    count_participating_parties,
    get_match_user_ids,
)
from app.services.facility_recommender import recommend_facilities_for_match
from app.services.contact_service import make_contact_messages
from app.services.ws_manager import manager as ws_manager
import os
import pandas as pd


router = APIRouter(prefix="/chat")

# --- 응답 모델 ---
class ChatResponse(BaseModel):
    reply: str
    state: str
    slots: dict
    options: list | None = None
    contact_bundle: dict | None = None

# --- 상수 및 헬퍼 함수 (기존과 거의 동일) ---
REQUIRED_SLOTS = [
    "sport", "date", "time_start", "time_end",
    "region", "lat", "lng",
    "current_people", "total_people"
]

SLOT_NAMES = {
    "sport": "종목",
    "region": "지역",
    "date": "날짜",
    "time_start": "시작 시간",
    "time_end": "종료 시간",
    "current_people": "현재 인원",
    "total_people": "총 인원",
}

def load_supported_sports_from_csv():
    # Using a relative path from the current file to the data file
    csv_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'KS_OPN_SCHUL_ALSFC_INFO_202507.csv')
    default_sports = ["축구", "농구", "야구", "배드민턴", "테니스", "볼링", "수영", "탁구", "골프", "러닝", "등산", "요가", "필라테스", "풋살", "줄넘기", "체조", "세팍타크로", "검도", "피구"]
    
    try:
        # The CSV has Korean characters, try to read with 'cp949' which is common on Windows
        df = pd.read_csv(csv_path, encoding='cp949')
        
        # The column with sports is 'OPER_ITEM_CN'
        # It contains comma-separated values, and might be empty (NaN)
        all_sports = set(default_sports)
        
        # Get the series, drop missing values, and iterate
        oper_items = df['OPER_ITEM_CN'].dropna()
        for item_list in oper_items:
            # Split by comma and add to the set
            sports = [s.strip() for s in item_list.split(',')]
            all_sports.update(sports)
            
        return sorted(list(all_sports))

    except Exception as e:
        print(f"--- CSV 스포츠 목록 로딩 실패: {e}. 기본 목록을 사용합니다. ---")
        # Fallback to the default list in case of any error
        return default_sports

SUPPORTED_SPORTS = load_supported_sports_from_csv()

WELCOME_MESSAGE = "안녕하세요! 저는 운동 메이트 찾기와 관련된 정보만 드릴 수 있어요. 운동 메이트가 필요하시면 언제든 말씀해주세요 😊"

def load_or_create_session(db: Session, user_id: str) -> ChatSession:
    session = db.query(ChatSession).filter(ChatSession.user_id == user_id).first()
    if not session:
        session = ChatSession(user_id=user_id, state="IDLE", slots_json=json.dumps({}))
        db.add(session)
        db.commit()
        db.refresh(session)
    return session

def save_session(db: Session, session: ChatSession, slots: dict):
    session.slots_json = json.dumps(slots, ensure_ascii=False)
    db.add(session)
    db.commit()
    db.refresh(session)

def parse_time_text(t: str | None):
    if not t: return None
    raw = t.strip()
    if not raw: return None
    s = raw.replace(" ", "")
    lower = s.lower()
    is_pm = ("오후" in s) or ("저녁" in s) or ("밤" in s) or ("pm" in lower)
    is_am = ("오전" in s) or ("새벽" in s) or ("am" in lower)
    for mark in ["오후", "오전", "저녁", "밤", "새벽", "AM", "am", "PM", "pm"]:
        s = s.replace(mark, "")
    m = re.search(r"(\d{1,2})(?:[:시](\d{1,2}))?", s)
    if not m: return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else (30 if "반" in raw else 0)
    if is_pm and hour < 12: hour += 12
    if is_am and hour == 12: hour = 0
    if not (0 <= hour < 24 and 0 <= minute < 60): return None
    return dtime(hour=hour, minute=minute)

def parse_korean_number(text: str) -> int | None:
    """'첫번째', '2번', '셋' 등 다양한 숫자 표현을 정수로 변환합니다."""
    text = text.strip().lower()

    # 바로 숫자인 경우
    if text.isdigit():
        try:
            return int(text)
        except (ValueError, TypeError):
            return None
    
    # "번째"나 "번" 같은 접미사 제거
    cleaned_text = text
    if cleaned_text.endswith("번째"):
        cleaned_text = cleaned_text[:-2]
    elif cleaned_text.endswith("번"):
        cleaned_text = cleaned_text[:-1]

    # 접미사 제거 후 숫자인지 다시 확인 (예: "3번" -> "3")
    if cleaned_text.isdigit():
        try:
            return int(cleaned_text)
        except (ValueError, TypeError):
            return None # Should not happen

    num_map = {
        "한": 1, "하나": 1, "첫": 1,
        "두": 2, "둘": 2, "두번째": 2,
        "세": 3, "셋": 3, "세번째": 3,
        "네": 4, "넷": 4, "네번째": 4,
        "다섯": 5, "다섯번째": 5,
        "여섯": 6, "여섯번째": 6,
        "일곱": 7, "일곱번째": 7,
        "여덟": 8, "여덟번째": 8,
        "아홉": 9, "아홉번째": 9,
        "열": 10, "열번째": 10,
    }
    
    # 단어(한, 두, 첫...)가 맵에 있는지 확인
    if cleaned_text in num_map:
        return num_map[cleaned_text]
    
    return None

def slot_question(slot: str):
    return {
        "sport": "어떤 종목을 하고 싶나요?",
        "region": "어디서 운동할까요? (역/학교/동 이름으로 알려줘요!)",
        "date": "언제 운동할까요? (오늘/내일/이번주 금요일 등)",
        "time_start": "시작 시간은 몇 시인가요? (예: 오후 7시, 18:30)",
        "time_end": "끝나는 시간은 몇 시인가요?",
        "current_people": "현재 몇 명이 모였나요? (본인 포함 숫자)",
        "total_people": "총 몇 명까지 모집할까요?"
    }[slot]

def get_host_matches(db: Session, user_id: str):
    return (
        db.query(Match)
        .filter(Match.host_id == user_id, Match.status == "OPEN")
        .order_by(Match.match_date, Match.time_start)
        .all()
    )


async def process_chat_message(db: Session, user_id: str, msg: str) -> ChatResponse:
    """
    기존의 상태 머신 로직을 수행하고 ChatResponse를 반환하는 함수.
    WebSocket 핸들러와 HTTP 핸들러(추후 필요시)가 모두 사용할 수 있음.
    """
    session = load_or_create_session(db, user_id)
    try:
        slots = json.loads(session.slots_json)
    except Exception:
        slots = {}

    # 상태 머신 루프
    while True:
        state = session.state
        if state == "IDLE":
            # 1. 명확한 키워드 기반 명령을 최우선으로 처리합니다.
            msg_lower = msg.lower()

            # 1-1. 인사 처리
            if msg_lower in ["안녕", "ㅎㅇ", "하이", "안녕하세요"]:
                return ChatResponse(reply=WELCOME_MESSAGE, state="IDLE", slots={})

            # 1-2. 매칭 보기 (SHOW) 의도 키워드 처리
            show_context_keywords = ["내 매칭", "내 예약", "내가 만든"]
            show_action_keywords = ["보여줘", "볼래", "확인", "목록", "뭐있지"]
            if any(ctx in msg_lower for ctx in show_context_keywords) and any(act in msg_lower for act in show_action_keywords):
                my_matches = get_host_matches(db, user_id)
                if not my_matches:
                    return ChatResponse(reply="아직 만드신 매칭이 없어요. 😢", state="IDLE", slots=slots)
                
                text = "내가 만든 매칭 목록이에요! 👇\n"
                for i, m in enumerate(my_matches, 1):
                    current_participants = get_current_capacity(db, m.id)
                    text += f"{i}) {m.sport} / {m.match_date} {m.time_start.strftime('%H:%M')}~{m.time_end.strftime('%H:%M')} / {m.region} / {current_participants}/{m.participants_total}명\n"
                return ChatResponse(reply=text, state="IDLE", slots=slots)

            # 1-3. 매칭 수정 (EDIT) 및 삭제 (DELETE) 의도 키워드 처리
            management_context_keywords = ["매칭", "매치", "예약"]
            edit_action_keywords = ["수정", "변경", "바꿀래"]
            delete_action_keywords = ["삭제", "취소"]
            
            if any(ctx in msg_lower for ctx in management_context_keywords):
                # 수정 의도 파악
                if any(act in msg_lower for act in edit_action_keywords):
                    my_matches = get_host_matches(db, user_id)
                    if not my_matches:
                        return ChatResponse(reply="수정할 수 있는 매칭이 없어요. 😢", state="IDLE", slots=slots)
                    
                    text = "어떤 매칭을 수정할까요? 번호로 알려주세요! 👇\n"
                    editable_matches = []
                    for i, m in enumerate(my_matches, 1):
                        current_participants = get_current_capacity(db, m.id)
                        text += f"{i}) {m.sport} / {m.match_date} {m.time_start.strftime('%H:%M')}~{m.time_end.strftime('%H:%M')} / {m.region} / {current_participants}/{m.participants_total}명\n"
                        editable_matches.append(m.id)

                    slots["editable_matches"] = editable_matches
                    session.state = "AWAIT_EDIT_CHOICE"
                    save_session(db, session, slots)
                    return ChatResponse(reply=text, state="AWAIT_EDIT_CHOICE", slots=slots)

                # 삭제 의도 파악
                if any(act in msg_lower for act in delete_action_keywords):
                    my_matches = get_host_matches(db, user_id)
                    if not my_matches:
                        return ChatResponse(reply="삭제할 수 있는 매칭이 없어요. 😢", state="IDLE", slots=slots)
                    
                    text = "어떤 매칭을 삭제할까요? 번호로 알려주세요! 👇\n"
                    deletable_matches = []
                    for i, m in enumerate(my_matches, 1):
                        current_participants = get_current_capacity(db, m.id)
                        text += f"{i}) {m.sport} / {m.match_date} {m.time_start.strftime('%H:%M')}~{m.time_end.strftime('%H:%M')} / {m.region} / {current_participants}/{m.participants_total}명\n"
                        deletable_matches.append(m.id)

                    slots["deletable_matches"] = deletable_matches
                    session.state = "AWAIT_DELETE_CHOICE"
                    save_session(db, session, slots)
                    return ChatResponse(reply=text, state="AWAIT_DELETE_CHOICE", slots=slots)

            # 2. 정해진 키워드가 아니면, NLU를 통해 사용자의 의도를 파악합니다.
            try:
                nlu = await openai_nlu(msg)
            except Exception:
                return ChatResponse(reply="앗, 지금 외부 서비스에 문제가 생겨서 이해를 못했어요 😢 잠시 후 다시 시도해주세요!", state="IDLE", slots=slots)
            
            intent = nlu.get("intent")
            if intent == "match_request":
                session.state = "COLLECTING"
                slots = {}
                save_session(db, session, slots)
                return ChatResponse(reply=("운동 메이트를 찾으려면 다음 정보가 필요해요!\n" "종목, 지역(역/동/학교), 날짜, 시작/끝 시간, 현재 인원, 총 인원을 알려주세요!"), state="COLLECTING", slots=slots)
            
            # 3. NLU가 의도를 파악하지 못한 경우의 기본 응답
            return ChatResponse(reply="저는 운동 메이트 찾기와 관련된 정보만 드릴 수 있어요. 운동 메이트가 필요하시면 언제든 말씀해주세요 😊", state="IDLE", slots=slots)

        if state == "COLLECTING":
            # 1. NLU 호출 (한 번만) 및 취소 확인
            nlu = {}
            if msg:
                # 1-1. 키워드로 먼저 중단/취소 확인
                cancel_keywords = ["취소", "그만", "멈춰", "중단", "초기화"]
                if any(keyword in msg.lower() for keyword in cancel_keywords):
                    session.state = "IDLE"
                    save_session(db, session, {})
                    return ChatResponse(reply="알겠습니다. 매칭 만들기를 취소했어요. 또 필요하면 불러주세요!", state="IDLE", slots={})

                # 1-2. 키워드에 없으면 NLU 호출
                try:
                    nlu = await openai_nlu(msg)
                except Exception:
                    pass # NLU 실패 시 nlu는 빈 dict

                # 1-3. NLU 결과로 중단/취소 의도 확인
                if nlu.get("intent") == "match_cancel":
                    session.state = "IDLE"
                    save_session(db, session, {})
                    return ChatResponse(reply="알겠습니다. 매칭 만들기를 취소했어요. 또 필요하면 불러주세요!", state="IDLE", slots={})

            # 2. 장소 선택지 처리 (기존의 1번)
            choice_num = parse_korean_number(msg)
            if choice_num is not None and "pending_place_options" in slots:
                idx = choice_num - 1
                options = slots["pending_place_options"]
                if 0 <= idx < len(options):
                    chosen = options[idx]
                    slots["lat"], slots["lng"] = chosen["lat"], chosen["lng"]
                    try:
                        dong = await coord_to_dong(chosen["lat"], chosen["lng"])
                    except Exception:
                        dong = None
                    slots["region"] = dong or chosen["address"]
                    slots["address"] = chosen["address"]
                    del slots["pending_place_options"]
                    # 장소 선택이 완료되었으므로, 임시 슬롯인 place_text도 삭제합니다.
                    slots.pop("place_text", None)
                    # 메시지를 소비했으므로 이후 로직에서 NLU를 다시 사용하지 않음
                    msg = ""
                    nlu = {}
            
            # 3. NLU 슬롯 추출 (기존의 2, 4번)
            extracted = nlu.get("slots", {}) or {}

            # 4. NLU가 혼란스러워하는 경우 처리 (기존의 3번)
            is_nlu_confused = not extracted
            if is_nlu_confused and msg:
                first_missing_slot = next((s for s in REQUIRED_SLOTS if s not in slots), None)
                if first_missing_slot:
                    # 'region'을 물어봤을 때 NLU가 이해하지 못했다면, 답변을 'place_text'로 간주해 장소 검색을 시도합니다.
                    if first_missing_slot == 'region':
                        slots['place_text'] = msg
                    elif first_missing_slot == 'date':
                        slots['date_text'] = msg
                    else:
                        slots[first_missing_slot] = msg
                        
                    # 특정 슬롯은 바로 소비되었음을 표시
                    if first_missing_slot in ["time_start", "time_end", "current_people", "total_people"]:
                        msg = ""
            
            # 4. NLU 추출 슬롯 병합
            for k, v in extracted.items():
                slots[k] = v
            
            # 5. 슬롯 파싱 및 정제
            if "date_text" in slots and "date" not in slots:
                d = parse_date_text(slots["date_text"])
                if d: slots["date"] = d.isoformat()
                else: slots.pop("date_text", None)
            
            # 시간 파싱 로직 개선: "11시 18시"와 같은 동시 입력 처리
            raw_time_str = slots.get("time_start")
            if raw_time_str and isinstance(raw_time_str, str):
                # "11시", "18:00" 등 시간과 관련된 표현을 모두 찾습니다.
                time_expressions = re.findall(r"(\d{1,2}(?::\d{1,2})?시?)", raw_time_str)
                
                # 찾아낸 시간 표현들을 실제 time 객체로 변환합니다.
                parsed_times = sorted([parse_time_text(expr) for expr in time_expressions if parse_time_text(expr)])

                if len(parsed_times) >= 2:
                    # 두 개 이상의 시간이 인식되면, 빠른 시간을 시작 시간, 늦은 시간을 종료 시간으로 할당합니다.
                    slots["time_start"] = parsed_times[0].strftime("%H:%M")
                    slots["time_end"] = parsed_times[1].strftime("%H:%M")
                else:
                    # 시간이 하나만 인식되면, 일반적인 시작 시간으로 처리합니다.
                    ts = parse_time_text(raw_time_str)
                    if ts:
                        slots["time_start"] = ts.strftime("%H:%M")
                    else:
                        # 파싱에 실패하면 슬롯에서 제거합니다.
                        if "time_start" in slots:
                            del slots["time_start"]
            
            # NLU가 time_end를 별도로 추출해준 경우에 대한 처리 (혹은 위 로직에서 처리 안된 경우)
            if "time_end" in slots and isinstance(slots["time_end"], str):
                te = parse_time_text(slots["time_end"])
                if te: slots["time_end"] = te.strftime("%H:%M")
                else: del slots["time_end"]

            # (New) sport 슬롯 유효성 검증
            if "sport" in slots:
                # NLU가 추출한 스포츠 이름이 문자열이어야 함
                if isinstance(slots["sport"], str):
                    # 소문자로 변환하여 비교 (정확도를 위해 미리 NLU에서 표준화하면 더 좋음)
                    normalized_sport = slots["sport"].replace(" ", "") # 공백 제거
                    
                    # 지원하는 스포츠 목록에 있는지 확인
                    if normalized_sport not in SUPPORTED_SPORTS:
                        slots.pop("sport", None) # 잘못된 스포츠 슬롯 제거
                        save_session(db, session, slots)
                        # 예시 종목을 보여줄 때 지원하는 종목 목록에서 가져와서 보여줌
                        example_sports = ", ".join(SUPPORTED_SPORTS[:3]) + "..."
                        return ChatResponse(reply=f"'{normalized_sport}'은(는) 제가 지원하는 운동 종목이 아니에요. 😢\n지원하는 종목(예: {example_sports}) 중 하나로 알려주시겠어요?", state="COLLECTING", slots=slots)
                else: # 문자열이 아닌 다른 타입으로 들어왔을 경우
                    slots.pop("sport", None) # 잘못된 스포츠 슬롯 제거
                    save_session(db, session, slots)
                    return ChatResponse(reply="운동 종목이 올바르지 않아요. 😢 다시 알려주시겠어요?", state="COLLECTING", slots=slots)
            
            if "current_people" in slots and isinstance(slots["current_people"], str):
                digits = "".join(filter(str.isdigit, slots["current_people"]))
                if digits: slots["current_people"] = int(digits)
                else: del slots["current_people"]

            if "total_people" in slots and isinstance(slots["total_people"], str):
                digits = "".join(filter(str.isdigit, slots["total_people"]))
                if digits: slots["total_people"] = int(digits)
                else: del slots["total_people"]

            # 6. 장소 검색 처리
            if "place_text" in slots and ("lat" not in slots or "lng" not in slots):
                try:
                    res = await resolve_place(slots["place_text"])
                except Exception:
                    return ChatResponse(reply="앗, 지금 외부 서비스에 문제가 생겨서 장소를 조회할 수 없어요 😢", state="COLLECTING", slots=slots)
                
                if res["status"] == "not_found":
                    failed_place = slots.pop("place_text", "알 수 없는 장소")
                    slots.pop("region", None)
                    save_session(db, session, slots)
                    return ChatResponse(reply=f"‘{failed_place}’을(를) 지도에서 찾을 수 없어요. 😢 다른 이름으로 다시 알려주시겠어요? (예: 역곡역, 부천시청)", state="COLLECTING", slots=slots)

                if res["status"] == "ambiguous":
                    options = res["payload"]
                    slots["pending_place_options"] = options
                    save_session(db, session, slots)
                    text = f"‘{slots['place_text']}’는 여러 곳에 있어요. 어느 곳인가요?\n"
                    for i, o in enumerate(options, 1): text += f"{i}) {o['name']} - {o['address']}\n"
                    text += "원하시는 장소의 숫자만 입력해주세요!"
                    return ChatResponse(reply=text, state="COLLECTING", slots=slots, options=options)

                if res["status"] == "ok":
                    payload = res["payload"]
                    slots["lat"], slots["lng"] = payload["lat"], payload["lng"]
                    slots["region"] = payload["dong"] or payload["address"]
                    slots["address"] = payload["address"]
                    # 성공적으로 장소를 찾았으므로, 임시 슬롯인 place_text는 삭제합니다.
                    slots.pop("place_text", None)
            
            # 7. 필수 슬롯 확인 및 질문 (하나씩)
            for slot_key in REQUIRED_SLOTS:
                if slot_key not in slots:
                    
                    question_slot = slot_key
                    # lat/lng이 누락된 경우, region을 다시 질문하도록 변경
                    if question_slot in ["lat", "lng"]:
                        question_slot = "region"
                        # 잠재적으로 잘못된 장소 관련 슬롯들을 정리
                        for k in ["region", "lat", "lng", "address", "place_text", "pending_place_options"]:
                            slots.pop(k, None)

                    # --- 반복 질문 방지 로직 ---
                    if slots.get("_last_question_key") == question_slot:
                        slots["_repeat_count"] = slots.get("_repeat_count", 1) + 1
                    else:
                        slots["_last_question_key"] = question_slot
                        slots["_repeat_count"] = 1
                    
                    if slots.get("_repeat_count", 1) >= 3:
                        session.state = "IDLE"
                        final_slots = {}
                        save_session(db, session, final_slots)
                        return ChatResponse(reply="죄송합니다. 대화가 원활하게 이어지지 않아 초기화되었습니다. 다시 시작하고 싶으시면 언제든 불러주세요!", state="IDLE", slots=final_slots)
                    # --- 반복 질문 방지 로직 끝 ---

                    save_session(db, session, slots)
                    return ChatResponse(reply=slot_question(question_slot), state="COLLECTING", slots=slots)
            
            # 7.5. 모든 슬롯 수집 후 유효성 검증
            try:
                start_dt = datetime.combine(datetime.fromisoformat(slots["date"]).date(), datetime.strptime(slots["time_start"], "%H:%M").time())
                end_t = datetime.strptime(slots["time_end"], "%H:%M").time()
                
                # 1. 과거 시간 검증
                if start_dt < datetime.now():
                    slots.pop("date", None)
                    slots.pop("date_text", None)
                    slots.pop("time_start", None)
                    slots.pop("_last_question_key", None) # 카운터 초기화
                    slots.pop("_repeat_count", None)      # 카운터 초기화
                    save_session(db, session, slots)
                    return ChatResponse(reply="이미 지난 날짜나 시간으로는 매칭을 만들 수 없어요. 😢 날짜와 시간을 다시 알려주시겠어요?", state="COLLECTING", slots=slots)

                # 2. 시간 역전 검증
                if end_t <= start_dt.time():
                    slots.pop("time_start", None)
                    slots.pop("time_end", None)
                    slots.pop("_last_question_key", None) # 카운터 초기화
                    slots.pop("_repeat_count", None)      # 카운터 초기화
                    save_session(db, session, slots)
                    return ChatResponse(reply="종료 시간은 시작 시간보다 나중이어야 해요. ⏰ 시작과 종료 시간을 다시 알려주시겠어요?", state="COLLECTING", slots=slots)
                    
                # 3. 인원수 초과 검증
                current_p = int(slots["current_people"])
                total_p = int(slots["total_people"])
                if current_p >= total_p:
                    slots.pop("current_people", None)
                    slots.pop("total_people", None)
                    slots.pop("_last_question_key", None) # 카운터 초기화
                    slots.pop("_repeat_count", None)      # 카운터 초기화
                    save_session(db, session, slots)
                    return ChatResponse(reply="현재 인원은 총 인원보다 적어야 해요. 현재 인원과 총 인원을 다시 알려주시겠어요?", state="COLLECTING", slots=slots)

            except (ValueError, KeyError) as e:
                # 유효성 검증 중 데이터 포맷 등에 문제가 생겼을 경우에 대한 안전장치
                session.state = "IDLE"
                save_session(db, session, {})
                return ChatResponse(reply="입력된 정보에 오류가 있어 처음부터 다시 시작할게요. 😢", state="IDLE", slots={})

            # 8. 모든 슬롯이 채워졌으면 상태 변경
            session.state = "MATCHING"
            save_session(db, session, slots)
            continue

        if state == "AWAIT_DELETE_CHOICE":
            # 반복 방지 및 취소 로직
            if msg.lower() in ["취소", "그만", "중단", "초기화"]:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="알겠습니다. 매칭 삭제를 취소하고 처음으로 돌아갑니다.", state="IDLE", slots={})

            if not msg.isdigit():
                slots["_repeat_count"] = slots.get("_repeat_count", 0) + 1
                if slots["_repeat_count"] >= 3:
                    session.state, slots = "IDLE", {}
                    save_session(db, session, slots)
                    return ChatResponse(reply="죄송합니다. 대화가 원활하게 이어지지 않아 초기화되었습니다.", state="IDLE", slots={})
                save_session(db, session, slots)
                return ChatResponse(reply="삭제할 매칭의 번호를 숫자로만 알려주세요. 😢", state="AWAIT_DELETE_CHOICE", slots=slots)
            
            slots.pop("_repeat_count", None) # 유효한 입력이 들어오면 카운터 초기화
            idx = int(msg) - 1
            match_ids = slots.get("deletable_matches", [])

            if not (0 <= idx < len(match_ids)):
                return ChatResponse(reply="잘못된 번호예요. 목록에 있는 번호 중에 골라주세요. 😢", state="AWAIT_DELETE_CHOICE", slots=slots)

            match_to_delete_id = match_ids[idx]
            result = delete_match(db=db, match_id=match_to_delete_id, user_id=user_id)

            session.state, slots = "IDLE", {}
            save_session(db, session, slots)

            if result["ok"]:
                return ChatResponse(reply="매칭을 정상적으로 삭제했어요.", state="IDLE", slots=slots)
            elif result["reason"] == "has_participants":
                return ChatResponse(reply="다른 참여자가 있는 매칭은 삭제할 수 없어요. 😢", state="IDLE", slots=slots)
            else:
                return ChatResponse(reply="앗, 알 수 없는 오류로 매칭을 삭제하지 못했어요.", state="IDLE", slots=slots)

        if state == "AWAIT_EDIT_CHOICE":
            # 반복 방지 및 취소 로직
            if msg.lower() in ["취소", "그만", "중단", "초기화"]:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="알겠습니다. 매칭 수정을 취소하고 처음으로 돌아갑니다.", state="IDLE", slots={})

            if not msg.isdigit():
                slots["_repeat_count"] = slots.get("_repeat_count", 0) + 1
                if slots["_repeat_count"] >= 3:
                    session.state, slots = "IDLE", {}
                    save_session(db, session, slots)
                    return ChatResponse(reply="죄송합니다. 대화가 원활하게 이어지지 않아 초기화되었습니다.", state="IDLE", slots={})
                save_session(db, session, slots)
                return ChatResponse(reply="수정할 매칭의 번호를 숫자로만 알려주세요. 😢", state="AWAIT_EDIT_CHOICE", slots=slots)

            slots.pop("_repeat_count", None) # 유효한 입력이 들어오면 카운터 초기화
            idx = int(msg) - 1
            match_ids = slots.get("editable_matches", [])

            if not (0 <= idx < len(match_ids)):
                return ChatResponse(reply="잘못된 번호예요. 목록에 있는 번호 중에 골라주세요. 😢", state="AWAIT_EDIT_CHOICE", slots=slots)

            match_to_edit_id = match_ids[idx]
            
            # Check for other participants before proceeding
            party_count = count_participating_parties(db, match_to_edit_id)
            if party_count > 1:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="다른 사람이 참여중인 매칭은 수정할 수 없어요. 😢", state="IDLE", slots={})

            editable_attributes = {
                "1": ("sport", "종목"),
                "2": ("date", "날짜"),
                "3": ("time_start", "시작 시간"),
                "4": ("time_end", "종료 시간"),
                "5": ("total_people", "총 모집 인원"),
                "6": ("place_text", "장소"),
            }
            
            slots = {
                'editing_match_id': match_to_edit_id,
                'editable_attributes': editable_attributes
            }
            session.state = "AWAIT_EDIT_ATTRIBUTE_CHOICE"
            save_session(db, session, slots)

            reply_text = "어떤 정보를 수정할까요? 번호로 선택해주세요. 👇\n"
            for key, (attr, name) in editable_attributes.items():
                reply_text += f"{key}) {name}\n"
            
            return ChatResponse(reply=reply_text, state="AWAIT_EDIT_ATTRIBUTE_CHOICE", slots=slots)

        if state == "AWAIT_EDIT_ATTRIBUTE_CHOICE":
            # 반복 방지 및 취소 로직
            if msg.lower() in ["취소", "그만", "중단", "초기화"]:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="알겠습니다. 매칭 수정을 취소하고 처음으로 돌아갑니다.", state="IDLE", slots={})

            choice = msg
            editable_attributes = slots.get("editable_attributes", {})

            if choice not in editable_attributes:
                slots["_repeat_count"] = slots.get("_repeat_count", 0) + 1
                if slots["_repeat_count"] >= 3:
                    session.state, slots = "IDLE", {}
                    save_session(db, session, slots)
                    return ChatResponse(reply="죄송합니다. 대화가 원활하게 이어지지 않아 초기화되었습니다.", state="IDLE", slots={})
                save_session(db, session, slots)
                return ChatResponse(reply="목록에 있는 번호를 입력해주세요. 😢", state=session.state, slots=slots)

            slots.pop("_repeat_count", None) # 유효한 입력이 들어오면 카운터 초기화
            attr_key, attr_name = editable_attributes[choice]
            
            slots['editing_attribute'] = { 'key': attr_key, 'name': attr_name }
            session.state = "AWAIT_NEW_ATTRIBUTE_VALUE"
            save_session(db, session, slots)

            question = f"새로운 '{attr_name}' 값을 입력해주세요."
            if attr_key == 'date':
                question += " (예: 내일, 12월 25일)"
            elif 'time' in attr_key:
                question += " (예: 오후 8시, 19:30)"
            elif attr_key == 'place_text':
                question += " (예: 역곡역, 부천시청)"


            return ChatResponse(reply=question, state="AWAIT_NEW_ATTRIBUTE_VALUE", slots=slots)

        if state == "AWAIT_NEW_ATTRIBUTE_VALUE":
            new_value_text = msg
            editing_match_id = slots.get("editing_match_id")
            editing_attribute = slots.get("editing_attribute")

            if not editing_match_id or not editing_attribute:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="오류가 발생했어요. 처음부터 다시 시작해주세요. 😢", state="IDLE", slots={})

            attr_key = editing_attribute['key']
            updates = {}

            try:
                if attr_key == 'place_text':
                    res = await resolve_place(new_value_text)
                    if res["status"] == "not_found":
                        return ChatResponse(reply=f"‘{new_value_text}’을(를) 지도에서 찾을 수 없어요. 😢 다른 이름으로 다시 알려주시겠어요?", state=session.state, slots=slots)

                    if res["status"] == "ambiguous":
                        options = res["payload"]
                        slots["pending_place_options_for_edit"] = options
                        session.state = "AWAIT_EDIT_PLACE_CHOICE"
                        save_session(db, session, slots)
                        text = f"‘{new_value_text}’는 여러 곳에 있어요. 어느 곳인가요?\n"
                        for i, o in enumerate(options, 1): text += f"{i}) {o['name']} - {o['address']}\n"
                        text += "원하시는 장소의 숫자만 입력해주세요!"
                        return ChatResponse(reply=text, state="AWAIT_EDIT_PLACE_CHOICE", slots=slots, options=options)
                    
                    if res["status"] == "ok":
                        payload = res["payload"]
                        updates = {
                            "lat": payload["lat"],
                            "lng": payload["lng"],
                            "region": payload["dong"] or payload["address"],
                        }
                elif attr_key == 'date':
                    parsed_value = parse_date_text(new_value_text)
                    if not parsed_value:
                        return ChatResponse(reply="날짜를 이해하지 못했어요. 😢 다시 입력해주세요. (예: 내일, 12월 25일)", state=session.state, slots=slots)
                    updates = {'match_date': parsed_value}
                elif attr_key in ['time_start', 'time_end']:
                    parsed_value = parse_time_text(new_value_text)
                    if not parsed_value:
                        return ChatResponse(reply="시간을 이해하지 못했어요. 😢 다시 입력해주세요. (예: 오후 8시, 19:30)", state=session.state, slots=slots)
                    updates = {attr_key: parsed_value}
                elif attr_key == 'total_people':
                    digits = "".join(filter(str.isdigit, new_value_text))
                    if not digits:
                        return ChatResponse(reply="총 인원은 숫자로만 알려주세요. 😢", state=session.state, slots=slots)
                    parsed_value = int(digits)
                    updates = {'participants_total': parsed_value}
                elif attr_key == 'sport':
                    normalized_sport = new_value_text.strip()
                    if normalized_sport not in SUPPORTED_SPORTS:
                        return ChatResponse(reply=f"'{normalized_sport}'은(는) 지원하지 않는 종목이에요. 😢 다시 입력해주세요.", state=session.state, slots=slots)
                    updates = {'sport': normalized_sport}
            
            except Exception as e:
                return ChatResponse(reply=f"입력 처리 중 오류가 발생했어요. 다시 입력해주세요. ({e})", state=session.state, slots=slots)
            
            result = update_match(db=db, match_id=editing_match_id, user_id=user_id, updates=updates)

            if result.get("ok"):
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="매칭 정보가 성공적으로 수정되었습니다! 🎉", state="IDLE", slots={})
            else:
                reason = result.get("reason", "unknown_error")
                detail = result.get("detail", "알 수 없는 오류로 수정을 실패했습니다.")
                reply = f"수정에 실패했습니다. ({detail})"
                if reason == 'capacity_error':
                    reply = detail
                
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply=reply, state="IDLE", slots={})

        if state == "AWAIT_EDIT_PLACE_CHOICE":
            if not msg.isdigit():
                return ChatResponse(reply="수정할 장소의 번호를 숫자로만 알려주세요. 😢", state="AWAIT_EDIT_PLACE_CHOICE", slots=slots)
            
            idx = int(msg) - 1
            options = slots.get("pending_place_options_for_edit", [])
            editing_match_id = slots.get("editing_match_id")

            if not (0 <= idx < len(options)) or not editing_match_id:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="오류가 발생했어요. 처음부터 다시 시작해주세요. 😢", state="IDLE", slots={})

            chosen = options[idx]
            updates = {
                "lat": chosen["lat"],
                "lng": chosen["lng"],
                "region": chosen["address"], # dong resolving can be added later if needed
            }

            result = update_match(db=db, match_id=editing_match_id, user_id=user_id, updates=updates)

            if result.get("ok"):
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="매칭 정보가 성공적으로 수정되었습니다! 🎉", state="IDLE", slots={})
            else:
                detail = result.get("detail", "알 수 없는 오류로 수정을 실패했습니다.")
                return ChatResponse(reply=f"수정에 실패했습니다. ({detail})", state="IDLE", slots={})


        if state == "MATCHING":
            # --- 슬롯 데이터 유효성 검증 ---
            try:
                sport = slots["sport"]
                match_date = datetime.fromisoformat(slots["date"]).date()
                start_t = datetime.strptime(slots["time_start"], "%H:%M").time()
                end_t = datetime.strptime(slots["time_end"], "%H:%M").time()
                lat = float(slots["lat"])
                lng = float(slots["lng"])
                new_people = int(slots["current_people"])
            except (ValueError, TypeError, KeyError):
                # 슬롯 데이터가 잘못된 경우, 상태를 다시 COLLECTING으로 되돌리고 잘못된 슬롯을 비움
                session.state = "COLLECTING"
                for k in ["time_start", "time_end", "date", "lat", "lng", "region", "address", "place_text", "pending_place_options"]:
                    slots.pop(k, None)
                save_session(db, session, slots)
                
                # 첫번째로 비어있는 슬롯에 대해 다시 질문
                first_missing_slot = next((s for s in REQUIRED_SLOTS if s not in slots), None)
                if first_missing_slot:
                    return ChatResponse(reply=slot_question(first_missing_slot), state="COLLECTING", slots=slots)
                else: # 이론적으로는 여기에 도달하면 안됨
                    session.state = "IDLE"
                    save_session(db, session, {})
                    return ChatResponse(reply="앗, 대화에 문제가 생겼어요. 처음부터 다시 시작할게요.", state="IDLE", slots={})

            results = search_matches(db=db, user_id=user_id, sport=sport, match_date=match_date, start_t=start_t, end_t=end_t, lat=lat, lng=lng, new_people=new_people)
            if not results:
                session.state = "CONFIRM_CREATE"
                save_session(db, session, slots)
                return ChatResponse(reply="조건에 맞는 매칭이 없어요 😢\n새로운 매칭을 만들까요? (네/아니요)", state="CONFIRM_CREATE", slots=slots)
            
            text = "근처에 가능한 매칭이 있어요! 👇\n"
            for i, (m, dist) in enumerate(results, 1):
                current = get_current_capacity(db, m.id)
                text += f"{i}) {m.sport} / {m.match_date} {m.time_start.strftime('%H:%M')}~{m.time_end.strftime('%H:%M')} / {m.region} / {current}/{m.participants_total}명 (약 {dist:.1f}km)\n"
            text += "\n참여하고 싶은 번호를 알려주세요! 원하시는 매칭이 없다면 '새로 만들기'라고 입력해주세요."
            slots["search_results"] = [m.id for m, d in results]
            session.state = "SHOWING"
            save_session(db, session, slots)
            return ChatResponse(reply=text, state="SHOWING", slots=slots)

        if state == "CONFIRM_CREATE":
            if msg.lower() in ["네", "응", "예", "그래", "넵", "ㅇㅇ", "좋아요"]:
                m = create_match(db=db, user_id=user_id, sport=slots["sport"], match_date=datetime.fromisoformat(slots["date"]).date(), start_t=datetime.strptime(slots["time_start"], "%H:%M").time(), end_t=datetime.strptime(slots["time_end"], "%H:%M").time(), region=slots["region"], lat=float(slots["lat"])
, lng=float(slots["lng"])
, current_people=int(slots["current_people"])
, total_people=int(slots["total_people"]))
                reply_msg = f"새로운 매칭을 생성했어요! 🎉\n{m.sport} / {m.match_date} {m.time_start.strftime('%H:%M')}~{m.time_end.strftime('%H:%M')}\n장소: {m.region}"

                # --- 시설 추천 로직 호출 ---
                try:
                    recommended = recommend_facilities_for_match(
                        db=db,
                        sport=slots["sport"],
                        match_date=m.match_date,
                        start_t=m.time_start,
                        end_t=m.time_end,
                        lat=m.lat,
                        lng=m.lng,
                    )
                    if recommended:
                        reply_msg += "\n\n이 근처에서 이용 가능한 추천 시설이에요! 👇\n"
                        for fac, dist in recommended:
                            reply_msg += f" - {fac.name} (약 {dist:.1f}km)\n"
                    else:
                        reply_msg += "\n\n(아쉽게도 현재 조건에 맞는 추천 시설을 찾지 못했어요 😢)"
                except Exception as e:
                    print(f"시설 추천 중 에러 발생: {e}")
                
                reply_msg += "\n즐거운 운동 되세요! 💪"
                # --- 로직 종료 ---

                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply=reply_msg, state="IDLE", slots=slots)
            else:
                session.state, slots = "IDLE", {}
                save_session(db, session, slots)
                return ChatResponse(reply="알겠어요! 또 필요하면 말씀해주세요 😊", state="IDLE", slots=slots)

        if state == "SHOWING":
            if msg in ["새로 만들기", "새로만들기"]:
                session.state = "CONFIRM_CREATE"
                save_session(db, session, slots)
                return ChatResponse(reply="새로운 매칭을 만들까요? (네/아니요)", state="CONFIRM_CREATE", slots=slots)

            if msg.isdigit():
                idx = int(msg) - 1
                result_ids = slots.get("search_results", [])
                if not (0 <= idx < len(result_ids)):
                    return ChatResponse(reply="잘못된 번호예요 😢 다시 선택해주세요!", state="SHOWING", slots=slots)
                
                chosen_match_id = result_ids[idx]
                result = join_match(db=db, match_id=chosen_match_id, user_id=user_id, new_people=int(slots["current_people"]))
                ok, just_full = result.get("ok", False), result.get("just_full", False)
                chosen_match = db.query(Match).get(chosen_match_id)

                if ok:
                    # Notify existing members
                    existing_member_ids = get_match_user_ids(db, chosen_match_id)
                    notification_msg = f"새로운 멤버가 '{chosen_match.sport}' 매칭에 참여했습니다! 🎉"
                    for member_id in existing_member_ids:
                        # Don't notify the user who just joined
                        if member_id != user_id:
                            await ws_manager.send_personal_message(member_id, notification_msg)

                    reply_text = f"참여 완료! 🎉\n{chosen_match.sport} / {chosen_match.match_date} {chosen_match.time_start.strftime('%H:%M')}~{chosen_match.time_end.strftime('%H:%M')}\n장소: {chosen_match.region}\n즐거운 운동 되세요! 💪"
                    bundle = None
                    if just_full:
                        bundle = make_contact_messages(db, chosen_match, user_id)
                        # 여기서 나(방금 참여한 사람)에게 갈 메시지를 따로 설정할 수 있음
                        my_msg = next((m for u, m in bundle.get("messages_to_send", []) if u == user_id), "매칭이 성사되었습니다!")
                        reply_text = my_msg

                    session.state, slots = "IDLE", {}
                    save_session(db, session, slots)
                    return ChatResponse(reply=reply_text, state="IDLE", slots=slots, contact_bundle=bundle if just_full else None)

                else:
                    session.state, slots = "IDLE", {}
                    save_session(db, session, slots)
                    return ChatResponse(reply=result.get("reason", "이미 마감된 매칭이거나 더 이상 참여할 수 없어요 😢"), state="IDLE", slots={})

            return ChatResponse(reply="참여하고 싶은 번호를 입력하거나 '새로 만들기'라고 말씀해주세요! 😊", state="SHOWING", slots=slots)

        # Fallback
        session.state = "IDLE"
        save_session(db, session, {})
        return ChatResponse(reply="제가 이해하지 못했어요 😢 처음부터 다시 해볼까요?", state="IDLE", slots={})


# ===================================================================
# 새로운 메인 엔드포인트 (WebSocket 방식)
# ===================================================================
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, db: Session = Depends(get_db), current_user: User = Depends(get_current_user_from_token)):
    if not current_user:
        return # The dependency already handled closing the websocket

    print(f"--- WebSocket connection attempt for user: {current_user.id} ({current_user.name}) ---")
    await ws_manager.connect(current_user.id, websocket)
    
    # Clean up session on new connection to avoid stale data from previous conversations
    session = load_or_create_session(db, current_user.id)
    if session.state != "IDLE" or session.slots_json != "{}":
        print(f"--- Clearing stale session for user: {current_user.id} ---")
        session.state = "IDLE"
        session.slots_json = json.dumps({})
        save_session(db, session, {})

    # Send initial welcome message upon connection
    initial_response = ChatResponse(reply=WELCOME_MESSAGE, state="IDLE", slots={})
    await websocket.send_json(initial_response.model_dump())

    try:
        while True:
            # 클라이언트로부터 메시지 수신 (JSON 형식 가정)
            raw_data = await websocket.receive_text()
            try:
                data = json.loads(raw_data)
                msg = data.get("text", "")
            except json.JSONDecodeError:
                msg = raw_data # JSON이 아닌 경우, 텍스트 그대로 사용
            
            # 메시지 처리 로직 호출
            response = await process_chat_message(db, current_user.id, msg)

            # 매칭이 방금 다 찼다면, 관련자 모두에게 메시지 전송
            if response.contact_bundle:
                messages_to_send = response.contact_bundle.get("messages_to_send", [])
                for target_user_id, message_text in messages_to_send:
                    await ws_manager.send_personal_message(target_user_id, message_text)
            else:
                # 그 외의 경우에는 메시지를 보낸 사람에게만 응답 전송
                await websocket.send_json(response.model_dump())

    except WebSocketDisconnect:
        ws_manager.disconnect(current_user.id, websocket)
