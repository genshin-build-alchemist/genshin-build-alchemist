"""챗봇 API (FR-07). 질문을 받아 답·경로·근거·데이터 존재 여부를 돌려준다.

실행 (프로젝트 루트에서):
    pip install -r requirements.txt && uvicorn api.main:app --reload
확인:
    http://127.0.0.1:8000/docs  (브라우저에서 바로 질문을 보내 볼 수 있는 화면)

답변기는 환경변수 GBA_ANSWERER로 고른다 (설명: core/llm.py 맨 위)
    mock (기본) : 규칙 기반 모의 답변기. GPU·torch 없이 로컬 PC에서 화면·API를 개발할 때
    llm         : 실제 모델(Qwen2.5-3B, rag_v5_data = rag_v4 프롬프트 + '조건 모두 만족' 근거 + 후처리, 조건 검색은 근거 그대로)
실제 모델로 실행 (맥·리눅스, 프로젝트 루트에서):
    pip install -r requirements.txt -r requirements-llm.txt && GBA_ANSWERER=llm uvicorn api.main:app
"""
# TODO(D) 서비스. 위에서부터 순서대로, 끝나면 [ ] -> [x]
#  1. [x] Neon(neon.com)에 DB 만들기 -> 접속 주소를 A에게 DM (채널에 올리지 않기). 표 만들기는 A가 주는 코랩 셀로
#  2. [x] 프로젝트 루트 .env 파일에 DATABASE_URL=... 넣고 로컬에서 접속 확인 (.env는 깃에 안 올라감)
#  3. [x] 아래 ask()에서 대화 기록을 chat_logs 표에 저장 (칸 설명: db/schema.sql 4번)
#  4. [x] 웹 화면 고르기: Gradio 또는 Streamlit. 질문 입력 -> message, 근거(evidence), 응답 시간 보여 주기
#  5. [x] 코랩 + ngrok으로 실제 모델(Qwen) API 띄우기 -> 웹 화면에서 접속 (README '실제 모델로 API 실행하기')
#         API는 GBA_ANSWERER=llm 이면 실제 모델을 쓴다 (core/llm.py). D는 코랩에서 띄우고 ngrok 주소만 연결하면 된다
#  6. [ ] 전후 비교 대시보드: dashboard/README.md
#  막히면: A에게 질문
import time
from typing import Optional   # str | None 은 파이썬 3.10부터라 3.9(맥 기본 python3)에서 깨진다

from fastapi import BackgroundTasks, FastAPI
from pydantic import BaseModel, Field

from api import chat_log
from core.kb import load_kb
from core.llm import answerer_from_env
from core.pipeline import Chatbot

app = FastAPI(title="Genshin Build Alchemist", version="0.1.0")
bot = Chatbot(load_kb(), answerer_from_env())


class AskRequest(BaseModel):
    """POST /ask 로 받는 요청 본문. 예: {"question": "알베도 원소가 뭐야?"}
    글자 수가 1~300자를 벗어나면 FastAPI가 자동으로 422 오류를 돌려준다."""
    question: str = Field(..., min_length=1, max_length=300, examples=["알베도 원소가 뭐야?"])
    # 바로 앞 사용자 질문 (심화 2-2 후속 질문). 있으면 '그럼 카치나는?'을 '카치나 명의 자리 알려줘'처럼 다시 써서 찾는다
    previous: Optional[str] = Field(None, max_length=300, examples=["푸리나 명의 자리 알려줘"])


class Evidence(BaseModel):
    """답의 근거 1개. kind = 근거 종류(character, patch, build_card 등), title = 이름, text = 근거 내용."""
    kind: str
    title: str
    text: str
    doc_id: Optional[str] = None   # 검색용 문서 id (예: character:albedo). 빌드 카드·재확인 표시는 null


class AskResponse(BaseModel):
    """POST /ask 응답 형식 (팀 고정 형식, 칸 이름을 바꾸지 않는다: README "API 응답 형식").
    answer = 채점용 목록, message = 화면에 보여 줄 문장, found = 근거를 찾았는지."""
    question: str
    search_question: Optional[str] = None   # 심화 2-2: 후속 질문을 다시 쓴 질문 (칸 추가만, 기존 칸은 그대로)
    answered_by: Optional[str] = None       # 'data'(근거 그대로) / 'model'(모델이 쓴 문장이 들어감). 화면 배지용 (12/16)
    phrased_by: Optional[str] = None        # 화면 문장(message)을 누가 썼는지: 'template'(문구 틀) / 'model'(모델이 다시 씀, 12/16)
    route: str
    answer: list[str]
    message: str
    evidence: list[Evidence]
    found: bool
    needs_recheck: bool
    model: str
    method: str
    data_version: str


@app.get("/health")
def health():
    """서버 상태 확인: 불러온 데이터 수, 모델·답 방식. 코랩 서버가 떴는지 볼 때 쓴다."""
    kb = bot.kb
    return {"status": "ok", "characters": len(kb.characters), "patch_versions": kb.versions,
            "build_cards": len(kb.build_cards), "model": bot.answerer.name,
            "method": getattr(bot.answerer, "method", "rag"),
            "postprocess": getattr(bot.answerer, "postprocess", False)}


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, background_tasks: BackgroundTasks):
    """질문을 받아 챗봇 답을 돌려준다. 걸린 시간을 재고, 대화 기록 저장은 응답 뒤에 따로 한다."""
    # 대화 기록 저장 (FR-09): api/chat_log.py
    #  - seconds: 답을 만드는 데 걸린 시간 (DB 저장 시간은 넣지 않는다)
    #  - 저장은 응답을 보낸 뒤 실행 (Neon이 깨어나는 동안 사용자가 기다리지 않게)
    #  - 저장이 실패해도 답에는 영향 없음 (log_chat_safely 안에서 오류만 출력)
    #  - retrieved_doc_ids: 응답 근거(evidence)의 doc_id 목록 (api/chat_log.py)
    start = time.perf_counter()                          # 시간 재기 시작 (perf_counter = 짧은 시간 재는 정밀한 시계)
    response = bot.ask(req.question, previous=req.previous)   # (후속 다시 쓰기) -> 경로 판별 -> 근거 검색 -> 답 (core/pipeline.py)
    seconds = round(time.perf_counter() - start, 4)
    # add_task: 지금 바로 실행하지 않고, return 으로 응답을 보낸 "뒤에" 실행하도록 예약한다
    background_tasks.add_task(chat_log.log_chat_safely, response, seconds)
    return response
