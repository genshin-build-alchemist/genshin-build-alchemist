"""운영 현황 탭: Neon 대화 기록(chat_logs)을 실시간으로 읽어 집계한다.

- database_url(): 접속 주소 찾기 (st.secrets -> 환경변수 -> 프로젝트 루트 .env). 주소는 절대 출력하지 않는다.
- fetch_rows(since): DB 조회 1번 (10분 캐시). 질문·답 내용은 가져오지 않는다.
- summarize(rows): 집계만 하는 순수 함수 (DB·Streamlit 없이 돈다 -> tests/test_ops_metrics.py).
- 접속 실패·주소 없음은 예외를 밖으로 올린다. 화면(app.py render_ops)에서 잡아 이 탭에만 안내한다.

loader.py(결과 JSON 읽기 전용)와 일부러 나눴다: loader는 파일만, 이 모듈은 DB만 다룬다.
"""
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent.parent    # lib/ -> dashboard/ -> 프로젝트 루트
ENV_FILE = ROOT / ".env"
KST = ZoneInfo("Asia/Seoul")
CONNECT_TIMEOUT = 10     # 초. Neon 무료 플랜은 잠들었다 깨어나는 데 몇 초 걸린다 (api/chat_log.py 와 같게)

# 조회는 이 한 문장만 쓴다. question · answer · evidence · message 는 글이 길어서 가져오지 않는다 (전송량)
SELECT_SQL = """
SELECT asked_at, route, found, seconds, answered_by, phrased_by
FROM chat_logs WHERE asked_at >= %s ORDER BY asked_at
"""

# 기간 칩: 키 -> (화면 글자, 오늘 포함 며칠). None = 전체
PERIODS = {"today": ("오늘", 1), "7d": ("7일", 7), "30d": ("30일", 30), "all": ("전체", None)}
DEFAULT_PERIOD = "7d"
ALL_SINCE = datetime(2000, 1, 1, tzinfo=KST)    # '전체'일 때 쓰는 아주 이른 날짜

# 경로 이름: 화면에는 '한국어 (코드)'. 표에 없는 경로는 코드 그대로 보여 준다
ROUTE_KO = {"lookup": "캐릭터 조회", "filter": "조건 검색", "patch": "패치", "build": "빌드 추천",
            "item": "무기·성유물", "doc": "문서 검색", "info": "비경·재료", "unknown": "데이터 없음"}
# 답 출처 / 답 생성 값 -> 화면 글자 (웹 화면의 출처 칩과 같은 말)
SOURCE_KO = {"answered_by": {"data": "데이터", "model": "모델"},
             "phrased_by": {"template": "기본 문장", "model": "모델"}}


# ---------- 접속 ----------

def database_url():
    """DATABASE_URL 찾기: st.secrets -> 환경변수 -> 프로젝트 루트 .env. 없으면 None.
    api/chat_log.py 의 같은 함수와 순서를 맞췄다 (배포 화면만 st.secrets 가 맨 앞에 더 있다).
    주소에는 비밀번호가 들어 있어서 이 값을 화면·로그에 절대 출력하지 않는다."""
    try:
        url = st.secrets.get("DATABASE_URL")     # Streamlit Cloud 설정 화면의 Secrets, 로컬은 .streamlit/secrets.toml
    except Exception:                            # secrets 파일 자체가 없으면 오류가 난다 -> 다음 순서로
        url = None
    if url:
        return url
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    if ENV_FILE.exists():
        from dotenv import dotenv_values         # .env 에서 이 값 하나만 읽는다 (다른 값은 건드리지 않음)
        return dotenv_values(ENV_FILE).get("DATABASE_URL")
    return None


def since_of(period, today=None):
    """기간 칩 -> 조회 시작 시각 (한국 시간 그날 0시).
    '지금부터 7일 전'(초 단위)이 아니라 '날짜'로 자르는 이유: fetch_rows 의 캐시는 since 값이 같을 때만 다시 쓴다.
    초 단위로 바뀌면 누를 때마다 새 조회가 되어 캐시가 소용없다. 날짜로 자르면 하루 동안 값이 같다."""
    days = PERIODS.get(period, PERIODS[DEFAULT_PERIOD])[1]
    if days is None:
        return ALL_SINCE
    today = today or datetime.now(KST).date()
    return datetime.combine(today - timedelta(days=days - 1), time(0), tzinfo=KST)


# ttl=600(10분)인 이유:
#   Neon 무료 플랜은 5분 동안 요청이 없어야 컴퓨트(DB 서버)가 잠들고, 잠든 동안은 사용 시간(비용)이 쌓이지 않는다.
#   5분보다 짧은 간격으로 조회하면 DB가 영영 잠들지 못한다. 그래서 같은 조회는 10분 동안 기억해 둔 결과를 다시 쓴다.
#   자동 새로고침은 넣지 않는다. 바로 보고 싶으면 화면의 '지금 다시 조회' 버튼(st.cache_data.clear())을 누른다.
# 예외(접속 실패 등)는 캐시에 남지 않는다 -> 다음에 다시 시도한다.
@st.cache_data(ttl=600, show_spinner="대화 기록을 불러오는 중이에요…")
def fetch_rows(since):
    """since 이후 대화 기록 -> {"rows": [행 dict, ...], "fetched_at": 조회 시각(한국 시간)}.
    주소가 없거나 접속에 실패하면 예외를 그대로 올린다 (화면에서 잡는다). 예외 글에 주소를 넣지 않는다."""
    url = database_url()
    if not url:
        raise RuntimeError("DATABASE_URL 이 설정되지 않았어요.")
    import psycopg                       # 설치 안 된 환경에서도 다른 탭은 열리게 여기서 불러온다
    from psycopg.rows import dict_row    # 행을 {"칸 이름": 값} dict 로 받는다
    with psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT, row_factory=dict_row) as conn:
        rows = conn.execute(SELECT_SQL, (since,)).fetchall()
    return {"rows": rows, "fetched_at": datetime.now(KST)}


# ---------- 집계 (순수 함수) ----------

def route_label(route):
    """'lookup' -> '캐릭터 조회 (lookup)'. 표에 없는 경로는 코드 그대로."""
    ko = ROUTE_KO.get(route)
    return f"{ko} ({route})" if ko else str(route)


def source_label(field, value):
    """답 출처·답 생성 값 -> 화면 글자 ('data' -> '데이터'). 모르는 값은 그대로."""
    return SOURCE_KO.get(field, {}).get(value, str(value))


def kst_date(dt):
    """asked_at -> 한국 날짜. 시간대가 없는 값(테스트용)은 한국 시간으로 본다."""
    return (dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)).date()


def _rate(part, whole):
    """비율 0~1. 분모가 0이면 None (화면에는 '기록 없음')."""
    return part / whole if whole else None


def _time_stats(values):
    """응답 시간 목록 -> 평균 · 중앙값 · 최대 (없으면 모두 None)."""
    if not values:
        return {"avg": None, "median": None, "max": None, "n": 0}
    return {"avg": mean(values), "median": median(values), "max": max(values), "n": len(values)}


def _source(rows, field):
    """답 출처(answered_by) 또는 답 생성(phrased_by) 집계.
    값이 None 인 행(칸을 추가하기 전 기록)은 분모에서 뺀다: missing 으로 따로 센다."""
    counts = {}
    for r in rows:
        v = r.get(field)
        if v is not None:
            counts[v] = counts.get(v, 0) + 1
    known = sum(counts.values())
    return {"counts": counts, "known": known, "missing": len(rows) - known,
            "rates": {v: c / known for v, c in counts.items()}}


def summarize(rows, start=None, end=None):
    """대화 기록 행 목록 -> 지표 6개 dict. DB 없이 돈다.

    rows : [{asked_at, route, found, seconds, answered_by, phrased_by}, ...]
    start, end : 날짜(date). 주면 그 사이 질문이 없는 날도 0개로 채운다 (날짜별 그래프에 빈 날이 보이게)

    돌려주는 값
      n, refused, refusal_rate   질문 수 / 답변 거절(found=false) 수 / 답변 거절 비율
      routes                     경로별 [{route, label, n, share, refused, refusal_rate, avg_seconds}] (많은 순)
      answered_by, phrased_by    {counts, known, missing, rates}  None 행은 분모에서 뺌
      seconds                    {avg, median, max, n}  응답 시간이 없는 행은 뺌
      slowest                    가장 느린 답의 {date, route} (없으면 None)
      daily                      날짜별 [{date, n, refused, avg_seconds, median_seconds, max_seconds}]
      per_day                    하루 평균 질문 수
    """
    n = len(rows)
    refused = sum(1 for r in rows if r.get("found") is False)

    # 경로별
    groups = {}
    for r in rows:
        groups.setdefault(r.get("route"), []).append(r)
    routes = []
    for route, rs in groups.items():
        sec = [r["seconds"] for r in rs if r.get("seconds") is not None]
        ref = sum(1 for r in rs if r.get("found") is False)
        routes.append({"route": route, "label": route_label(route), "n": len(rs), "share": _rate(len(rs), n),
                       "refused": ref, "refusal_rate": _rate(ref, len(rs)),
                       "avg_seconds": mean(sec) if sec else None})
    routes.sort(key=lambda x: (-x["n"], str(x["route"])))    # 많은 순, 같으면 이름순

    # 응답 시간 (전체 · 가장 느린 답)
    timed = [r for r in rows if r.get("seconds") is not None]
    seconds = _time_stats([r["seconds"] for r in timed])
    top = max(timed, key=lambda r: r["seconds"]) if timed else None
    slowest = {"date": kst_date(top["asked_at"]), "route": top.get("route")} if top else None

    # 날짜별
    by_day = {}
    for r in rows:
        by_day.setdefault(kst_date(r["asked_at"]), []).append(r)
    if start and end:
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    else:
        days = sorted(by_day)
    daily = []
    for d in days:
        rs = by_day.get(d, [])
        t = _time_stats([r["seconds"] for r in rs if r.get("seconds") is not None])
        daily.append({"date": d, "n": len(rs), "refused": sum(1 for r in rs if r.get("found") is False),
                      "avg_seconds": t["avg"], "median_seconds": t["median"], "max_seconds": t["max"]})

    return {
        "n": n, "refused": refused, "refusal_rate": _rate(refused, n),
        "routes": routes,
        "answered_by": _source(rows, "answered_by"),
        "phrased_by": _source(rows, "phrased_by"),
        "seconds": seconds, "slowest": slowest,
        "daily": daily, "per_day": _rate(n, len(daily)),
    }


def date_range(period, rows, today=None):
    """날짜별 그래프의 (시작, 끝) 날짜. '전체'는 첫 기록 날짜부터. 기록이 없으면 (None, None)."""
    today = today or datetime.now(KST).date()
    if PERIODS.get(period, PERIODS[DEFAULT_PERIOD])[1] is None:
        if not rows:
            return None, None
        return kst_date(rows[0]["asked_at"]), today
    return since_of(period, today).date(), today


def short_date(d):
    """date -> '12/21' (그래프 x축)."""
    return f"{d.month}/{d.day}" if isinstance(d, date) else str(d)
