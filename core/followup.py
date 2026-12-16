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

from core.router import OUT_OF_DATA_RE
from dataclasses import dataclass

# 앞 질문을 가리키는 말. 지우고 그 자리에 앞 질문의 주어를 넣는다
POINTER_RE = re.compile(r"(?:^|\s)(그럼|그러면|그리고|그때|그거|그것|그건|걔|얘|"
                        r"그 ?(?:캐릭터|캐릭|세트|무기|성유물|비경|적|몹|보스|재료|책|소재))(?=\s|$|[은는이가도을를의])")
BUILD_TOPIC_RE = re.compile(r"^(무기|성유물|주옵션|파티|조합)\s*(?:은|는|도|는요|은요)?\s*[?？]*$")
THING_POINTER_RE = re.compile(r"그 ?(책|재료|소재)")
VERSION_RE = re.compile(r"(?<![\d.])\d+\.\d+(?![\d.])")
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
    return best


def _strip_pointers(text):
    return re.sub(r"\s+", " ", POINTER_RE.sub(" ", text)).strip()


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
    prev_name, prev_span = find_subject(router, previous)
    q_name, q_span = find_subject(router, question)
    prev_version = VERSION_RE.search(previous)
    rest = _strip_pointers(question)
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
    if thing and prev_span and not q_name and prev_name in {full for full, _ in router.name_patterns}:
        noun = "특성 책" if thing.group(1) == "책" else thing.group(1)
        candidate = re.sub(r"\s+", " ", POINTER_RE.sub(" ", question.replace(thing.group(), f"{prev_span} {noun}", 1))).strip()
        if router.route(candidate).route != "unknown":
            return Rewrite(candidate, "fill")

    if q_name and prev_span and q_name != prev_name and BARE_TAIL_RE.match(rest.replace(q_span, "", 1)):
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
