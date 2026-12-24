"""경로 확정: 라우터가 이름만 보고 고른 경로가 불확실하면, 설명으로도 검색해 보고 더 맞는 쪽을 고른다.

라우터(core/router.py)는 먼저 맞는 규칙 하나로 보낸다. 그래서 '근육의 힘을 맹신하는 성질 나쁜 츄츄족 전사 뭐야?'가
'츄츄족' 이름에 걸려 일반 츄츄족 문서로 갔다 (중간발표 피드백: 분기가 틀리면 되돌릴 수 없음).

  1. 확신도 = 질문 글자 중 이름과 묻는 말(뭐야, 어디서, 드랍 ...)이 차지하는 비율
     '영겁의 드레이크 잡으면 뭐 나와?' 1.0  /  '근육의 힘을 ... 츄츄족 전사 뭐야?' 0.4
  2. 확신도가 CONFIDENT 이상이면 그대로 간다 (검색을 더 하지 않는다)
  3. 낮으면 질문에서 이름을 빼고 남은 설명만으로 같은 종류의 문서를 찾는다. 이름을 빼는 이유: 이름이 들어 있으면
     그 이름의 문서가 늘 1등이라 비교가 안 된다
  4. 설명만으로 찾은 1등이 다른 문서이고 점수가 MIN_DESC_SCORE 이상이면 그 문서로 바꾼다. 아니면 이름 경로 그대로

기준값은 search_v1·v2 개발용과 직접 만든 질문 14개로 정했다 (12/24): 다른 문서를 묻는 질문은 38~65점,
이름 문서가 맞는 질문은 23점 아래. 예가 적어서 route_v1 개발용이 오면 다시 본다.
"""
import re

from core.doc_search import judge_evidence, search_docs

CONFIDENT = 0.7
MIN_DESC_SCORE = 30.0
DECIDE_KINDS = ("domain", "enemy", "material")      # 이름으로 문서 1개를 고르는 info 질문만
# 설명이 아니라 묻는 말·조사. 이 글자는 '설명된 것'으로 센다
ASK_RE = re.compile(r"알려 ?줘|알려|설명해 ?줘|설명|뭐야|뭐예요|뭔가요|뭐임|뭐|무엇|어떤|누구야|누구|정보|효과|어디서|어디에서|어디|"
                    r"드랍|드롭|파밍|구해|얻어|얻|나와|나오는|나오|있어|이야|인가요|해|그럼|잡으면|주는|거|게|좀|"
                    r"은|는|이|가|을|를|의|도|에서|에|\W")


def without_name(router, text, name):
    """질문에서 이름을 뺀 나머지. 이름을 못 찾으면 None."""
    for full, _, pattern in router.info_patterns:
        if full == name:
            m = pattern.search(text)
            if m:
                rest = re.sub(r"^(?:은|는|이|가|을|를|의)\s", "", text[m.end():])
                return f"{text[:m.start()]} {rest}".strip()
    return None


def confidence(router, text, name):
    """이름과 묻는 말이 질문을 얼마나 설명하는지 (0~1). 1에 가까울수록 이름만 묻는 질문."""
    rest = without_name(router, text, name)
    total = len(re.sub(r"\W", "", text))
    if rest is None or not total:
        return 1.0
    return round(1 - len(ASK_RE.sub("", rest)) / total, 2)


def decide(router, rr):
    """RouteResult -> 확정한 RouteResult. 바꿀 때는 경로를 doc으로 하고 찾은 문서를 rr.docs에 담는다."""
    if rr.route != "info" or rr.info_kind not in DECIDE_KINDS or not rr.question:
        return rr
    rr.confidence = confidence(router, rr.question, rr.info_name)
    if rr.confidence >= CONFIDENT:
        return rr
    desc = without_name(router, rr.question, rr.info_name)
    ok, _, docs = judge_evidence(desc, search_docs(desc, kinds=(rr.info_kind,)), min_score=MIN_DESC_SCORE)
    if ok and docs[0]["data"].get("name") != rr.info_name:
        rr.route, rr.doc_kinds, rr.docs = "doc", (rr.info_kind,), docs
        rr.info_kind = rr.info_name = None
    return rr
