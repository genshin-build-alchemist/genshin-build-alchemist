"""후속 질문 다시 쓰기 (심화 2-2, 규칙 버전).

'그럼 카치나는?'처럼 앞 질문이 있어야 뜻이 통하는 질문을 혼자서도 통하는 질문으로 바꾼다.
  앞: '푸리나 명의 자리 알려줘' + 지금: '그럼 카치나는?'      -> '카치나 명의 자리 알려줘'   (주어 바꾸기)
  앞: '나히다 원소 스킬 알려줘' + 지금: '그 캐릭터 명의 자리는?' -> '나히다 명의 자리는?'      (주어 채우기)
  앞: '6.0 콜레이 명의 자리 변경점 알려줘' + 지금: '그때 고유 특성도 바뀌었어?'
                                                         -> '6.0 콜레이 고유 특성도 바뀌었어?'  (버전도 채우기)
바꾼 질문이 경로를 못 찾으면(unknown) 지금처럼 '앞 질문 + 지금 질문'을 그대로 쓴다.
주어(이름)를 찾는 데는 라우터의 이름 정규식(캐릭터·무기·성유물·비경·적·재료)을 그대로 쓴다.
"""
import re

from core.multi import character_group
from core.router import OUT_OF_DATA_RE

FILTER_NOUN_RE = re.compile(r"캐릭|누구|누가|알려|목록|있어")
# 앞 질문과의 관계를 묻는 말: 혼자 완결된 질문이 아니다 (12/16 준규님: '같은 입구에서 수요일에 열리는 비경은?'을 새 질문으로 판단)
RELATION_RE = re.compile(r"같은|다음 ?단계|이전 ?단계|그 ?다음|반대|비슷한")
from dataclasses import dataclass

# 앞 질문을 가리키는 말. 지우고 그 자리에 앞 질문의 주어를 넣는다
POINTER_RE = re.compile(r"(?:^|\s)(그럼|그러면|그리고|그때|그거|그것|그건|걔|얘|"
                        r"그 ?(?:캐릭터|캐릭|세트|무기|성유물|비경|적|몹|보스|재료|책|소재))(?=\s|$|[은는이가도을를의])")
BUILD_TOPIC_RE = re.compile(r"^(무기|성유물|주옵션|파티|조합)\s*(?:은|는|도|는요|은요)?\s*[?？]*$")
THING_POINTER_RE = re.compile(r"그 ?(책|재료|소재)")
VERSION_RE = re.compile(r"(?<![\d.])\d+\.\d+(?![\d.])")
# 앞 질문의 버전(7.2 등)은 지금 질문이 '변경'을 물을 때만 이어 받는다.
# 12/21 수현님: '7.2 패치 신규 캐릭터' 뒤의 '청록색 그림자 4세트 효과는?'·'좋아하는 음식은?'·'카즈하 원소'에
# 7.2가 붙어 패치 기록만 나왔고, 다시 쓴 질문이 다음 턴의 앞 질문이 되어 7.2가 끝까지 따라다녔다
CHANGE_RE = re.compile(r"바뀌|바뀐|바꼈|달라진|달라졌|변경|수정|추가|너프|버프|상향|하향|패치|그때")
# 버전과 '바뀐 거'만 있는 질문('7.0 바뀐 거는?', '7.2에서는 뭐 바뀌었어?'): 무엇의 변경인지 말하지 않았다.
# '7.0 패치 내용은?', '7.0 바뀐 캐릭터는?'처럼 패치 전체를 묻는 말이 있으면 해당하지 않는다
BARE_CHANGE_RE = re.compile(r"^(?:그럼|그러면|그리고)?\s*\d+\.\d+\s*(?:버전)?\s*(?:에서|에|때)?\s*(?:은|는|도)?\s*(?:뭐가?|뭔가)?\s*"
                            r"(?:바뀐|바뀌었|바꼈|변경된|변경)\s*(?:거|것|게|건|점|어|나|니)?\s*(?:은|는|이|도)?\s*"
                            r"(?:요|뭐야|뭐예요|있어|있어요|알려 ?줘)?\s*[?？.!]*$")
# 이름만 남은 질문('카치나는?', '그럼 북풍의 고리는?')인지 볼 때 이름 뒤에 붙어도 되는 말
BARE_TAIL_RE = re.compile(r"^\s*(?:은|는|도|이랑|랑|하고)?\s*(?:어때|어때요|뭐야|는요|요)?\s*[?？.!]*\s*$")


@dataclass
class Rewrite:
    question: str        # 검색·라우팅에 쓸 질문
    method: str          # 'original'(앞 질문 없음) / 'swap'(주어 바꾸기) / 'fill'(주어 채우기) / 'concat'(앞+지금, 대체)


def find_subject(router, text):
    """질문에서 주어(이름)를 찾는다 -> (정식 이름, 질문에 쓰인 글자) 또는 (None, None).
    캐릭터·아이템·정보 이름 중 가장 길게 맞은 것 (예: '대지를 유랑하는 악단'이 '악단'보다 먼저)."""
    best = (None, None)
    patterns = ([(full, p) for full, p in router.name_patterns] + [(full, p) for full, _, p in router.item_patterns]
                + [(full, p) for full, _, p in router.info_patterns])
    for full, pattern in patterns:
        m = pattern.search(text)
        if not m:
            continue
        span = m.group().lstrip(" \"'“‘(「")       # 이름 뒤는 미리보기(lookahead)라 앞 경계 글자만 뗀다
        span = re.sub(r"\s?비경$", "", span) if span.endswith("비경") and full not in text else span
        if best[1] is None or len(span) > len(best[1]):
            best = (full, span)
    # 나란히 부른 이름은 한 덩어리로: '카즈하랑 벤티 원소' + '무기는?' -> '카즈하랑 벤티 무기는?'
    group = character_group(router, text)
    if group and best[0] in dict(group[0]):
        return best[0], text[group[1]:group[2]]
    return best


def _strip_pointers(text):
    return re.sub(r"\s+", " ", POINTER_RE.sub(" ", text)).strip()


def subject_from_search(router, previous):
    """앞 질문에 이름이 없으면, 앞 질문이 스킬·명의 자리 설명 질문일 때 찾은 1등 문서의 캐릭터를 주어로.
    '적에게 스칸다 씨앗을 새기는 스킬이 뭐야?' -> 나히다 (그래야 다음 턴 '원소 폭발은?'이 나히다로 이어진다).
    근거가 부족하면(근거 부족 판정에서 거절) None."""
    from core.doc_search import judge_evidence, search_docs
    rr = router.route(previous)
    if rr.route != "doc" or rr.character or not set(rr.doc_kinds) & {"talent", "constellation"}:
        return None
    ok, _, docs = judge_evidence(previous, search_docs(previous, kinds=rr.doc_kinds, slot=rr.slot))
    return (docs[0]["data"].get("name") or None) if ok else None


def is_standalone(router, question, previous):
    """주어도 지시어도 없지만 혼자서 완결된 새 질문인지 (그대로 두고 앞 질문을 붙이지 않는다).
    12/16 수현님: '7.0에서 사유 뭐 바뀌었어?' 뒤의 '나타 출신 4성 캐릭터'가 '7.0 사유 나타 출신 4성 캐릭터'가 됨.
    혼자 경로가 잡혀도 후속인 질문이 있어서 경로별로 본다:
      filter : 조건만 덧붙인 짧은 말('5성만')은 후속, '캐릭터·누구' 같은 말이 있거나 조건이 2개 이상이면 새 질문
      item   : '무기는?'처럼 짧으면 후속, 설명이 붙은 긴 질문('치명타 올려주는 활 뭐야?')이면 새 질문
      doc    : 혼자 찾아도 근거가 충분하면(근거 부족 판정 통과) 새 질문, '고유 특성 1은?'처럼 근거가 약하면 후속
      info   : 이름이 든 질문이라 새 질문"""
    from core.doc_search import judge_evidence, search_docs
    if RELATION_RE.search(question):
        return False
    alone = router.route(question)
    compact = re.sub(r"\s", "", question)
    if alone.route == "info":
        return True
    if alone.route == "patch" and VERSION_RE.search(question):
        return True          # 버전을 직접 말한 패치 질문('7.2 패치에서 새로 추가된 캐릭터는?')은 새 질문
    if alone.route == "filter":
        refine = re.search(r"만\s*[?？.!]*$", question) and router.route(previous).route == "filter"
        return not refine and (bool(FILTER_NOUN_RE.search(question)) or len(alone.conditions) >= 2)
    if alone.route == "item":
        return len(compact) > 8
    if alone.route == "doc" and not alone.character:
        ok, _, _ = judge_evidence(question, search_docs(question, kinds=alone.doc_kinds, slot=alone.slot))
        return ok
    return False


def rewrite_followup(router, previous, question):
    """앞 질문 + 지금 질문 -> Rewrite. 앞 질문이 없으면 그대로."""
    question = str(question).strip()
    previous = str(previous or "").strip()
    if not previous:
        return Rewrite(question, "original")

    concat = Rewrite(f"{previous} {question}", "concat")
    # 데이터 밖 질문('좋아하는 음식은?')은 unknown이 정답이라 앞 질문을 이어 붙이지 않는다.
    # 이어 붙이면 앞 질문의 낱말이 살아나 엉뚱한 답이 나온다 (12/16 수현님:
    # '라이덴 무기는?' -> '그럼 스킬은?' -> '좋아하는 음식은?'이 '라이덴 스킬은? 좋아하는 음식은?'으로 스킬 문서를 찾음)
    if OUT_OF_DATA_RE.search(question):
        concat = Rewrite(question, "original")
    if router.route(previous).route == "filter" and router.route(question).route == "filter" \
            and not is_standalone(router, question, previous):
        # 조건을 바꾸는 후속 질문: '몬드 출신 5성' + '4성만' -> '몬드 출신 4성'
        replaced = router.replace_conditions(previous, question)
        if replaced:
            return Rewrite(replaced, "swap")
    prev_name, prev_span = find_subject(router, previous)
    if not prev_span:
        prev_name = prev_span = subject_from_search(router, previous)
    characters = {full for full, _ in router.name_patterns}
    if OUT_OF_DATA_RE.search(question) and prev_name not in characters and not find_subject(router, question)[0]:
        # 데이터 밖 질문('좋아하는 음식은?')은 캐릭터에만 이어 붙인다 ('청록색 그림자 좋아하는 음식은?'은 뜻이 없다)
        return Rewrite(question, "original")
    q_name, q_span = find_subject(router, question)
    # 버전을 이어 받는 경우: 변경을 묻는 질문이거나, 앞 질문이 패치 질문이고 지금 질문에 자기 주어가 없을 때
    # ('6.0 닐루 명의 자리 변경점 알려줘' + '고유 특성은?' -> '6.0 닐루 고유 특성은?')
    carry = CHANGE_RE.search(question) or (not q_name and router.route(previous).route == "patch")
    prev_version = VERSION_RE.search(previous) if carry else None
    rest = _strip_pointers(question)
    # '나히다 무기는?' 뒤의 '7.0 바뀐 거는?'은 나히다의 7.0 변경을 묻는다 (버전을 말해도 새 질문이 아니다)
    asks_same_character = prev_name in characters and BARE_CHANGE_RE.match(question)
    if not asks_same_character and not q_name and not POINTER_RE.search(question) and not THING_POINTER_RE.search(question) \
            and is_standalone(router, question, previous):
        return Rewrite(question, "original")           # 혼자 완결된 새 질문: 앞 질문을 붙이지 않는다
    # '그 책·그 재료·그 소재'는 앞 주어(캐릭터)가 아니라 그 캐릭터의 재료를 가리킨다
    # '푸리나 특성 재료 알려줘' + '그 책 나오는 비경은 어디야?' -> '푸리나 특성 책 나오는 비경은 어디야?' (12/14 DEV domain-05)
    # 빌드 추천 뒤에 추천 항목만 바꾼 질문: '카즈하 성유물 추천해줘' + '그럼 무기는?' -> '카즈하 무기 추천해줘'
    # (기획안 2-2 예시. 그냥 주어를 채우면 '카즈하 무기는?'이 되어 무기 종류 조회로 간다)
    topic = BUILD_TOPIC_RE.match(rest)
    if topic and prev_span and not q_name and router.route(previous).route == "build":
        candidate = f"{prev_span} {topic.group(1)} 추천해줘"
        if router.route(candidate).route == "build":
            return Rewrite(candidate, "fill")
    thing = THING_POINTER_RE.search(question)
    if thing and prev_span and not q_name and prev_name in characters:
        noun = "특성 책" if thing.group(1) == "책" else thing.group(1)
        candidate = re.sub(r"\s+", " ", POINTER_RE.sub(" ", question.replace(thing.group(), f"{prev_span} {noun}", 1))).strip()
        if router.route(candidate).route != "unknown":
            return Rewrite(candidate, "fill")

    if q_name and prev_span and (q_name != prev_name or q_span != prev_span) and BARE_TAIL_RE.match(rest.replace(q_span, "", 1)):
        # 주어만 바뀐 질문: 앞 질문에서 주어만 바꾼다 ('그럼 카치나는?' -> '카치나 명의 자리 알려줘')
        candidate, method = previous.replace(prev_span, q_span, 1), "swap"
    elif q_name:
        # 주어도 묻는 말도 있는 질문: 버전만 빠졌으면 앞 질문의 버전을 채운다
        if prev_version and not VERSION_RE.search(rest):
            candidate, method = f"{prev_version.group()} {rest}", "fill"
        else:
            return Rewrite(question, "original") if router.route(question).route != "unknown" else concat
    elif prev_span:
        # 주어가 없는 질문: 앞 질문의 (버전 +) 주어를 앞에 붙인다 ('그 캐릭터 일반 공격은 어때?' -> '나히다 일반 공격은 어때?')
        head = f"{prev_version.group()} {prev_span}" if prev_version and not VERSION_RE.search(rest) else prev_span
        candidate, method = f"{head} {rest}", "fill"
    else:
        return concat

    if router.route(candidate).route == "unknown":
        # 데이터 밖 질문은 주어를 채운 질문 그대로 ('라이덴 좋아하는 음식은?' -> 데이터에 없다는 안내에 캐릭터가 들어감)
        return Rewrite(candidate, method) if OUT_OF_DATA_RE.search(question) else concat
    return Rewrite(candidate, method)
