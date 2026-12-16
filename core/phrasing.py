"""데이터 답을 대화체 문장으로 (12/16 멘토링 피드백 "챗봇다운 답", 수현님 "답변 출력 포맷 개선").

답 값(answer)은 데이터 그대로 두고, 화면 문장(message)만 바꾼다. 채점은 answer로 하므로 기본 점수는 그대로다.

  A. 문구 틀 (template_message): 모델 없이 규칙으로 만든 문장. 항상 쓸 수 있다.
       '나히다의 원소: 풀' -> '나히다는 풀 원소 캐릭터예요.'
  C. 모델 문장 + 확인 (phrase_prompt, check_phrase): 모델이 A 문장을 더 자연스럽게 다시 쓰고,
     아래를 모두 통과할 때만 그 문장을 쓴다. 하나라도 어기면 A 문장.
       1. 답 값이 하나도 빠짐없이 그대로 들어 있다 (조건 검색이면 이름 전부)
       2. A 문장·질문에 없는 숫자가 없다
       3. A 문장·질문·허용 낱말에 없는 낱말이 거의 없다 (근거 밖 설명·추천을 막는다)
     모델을 한 번 더 부르므로 응답이 느려진다 -> core/phrase_check.py로 통과율과 늘어난 시간을 잰다.

대상 경로는 조회(lookup)와 짧은 조건 검색(filter)이다. 패치·아이템·문서 검색은 이미 모델 문장 답이고,
비경·적·육성 재료(info)는 목록이 길어 모델이 빼먹기 쉬워 문구 틀만 쓴다.
"""
import re

from core.answer import ground_check

PHRASE_ROUTES = ("lookup", "filter")
PHRASE_FILTER_MAX = 8          # 이보다 긴 조건 목록은 모델이 빼먹기 쉬워 문구 틀만
PHRASE_MAX_NEW_TOKENS = 120
PHRASE_MIN_RATIO = 0.8         # 모델 문장 낱말 중 A 문장·질문·허용 낱말에 있는 비율 (근거 대조보다 엄격하게)
# 말투에만 쓰이는 낱말 (근거가 아니어도 된다)
PHRASE_ALLOWED = ("캐릭터 원소 무기 사용 출신 지역 나라 성급 등급 모두 전부 다음 그리고 또한 바로 정답 "
                  "알려 드릴게요 드려요 있어요 이에요 예요 에요 써요 쓰는 다루는 다뤄요 쓰고 이고 해당 "
                  "명이에요 명입니다 입니다 습니다 네요 군요 이랍니다 랍니다 조건 맞는 맞춰 찾았어요 찾았습니다 총 "
                  # 출신 지역을 말할 때 흔한 표현 (12/16 준규님 측정: '몬드에서 왔어요'가 낱말 확인에서 떨어짐)
                  "에서 왔어요 왔습니다 고향 태어났어요 출신으로")

FIELD_TEMPLATES = {
    "element": "{c} {v} 원소 캐릭터예요.",
    "weapon": "{c} {v_eul} 써요.",
    "rarity": "{c} {v} 캐릭터예요.",
    "region": "{c} {v} 출신이에요.",
}


def has_batchim(word):
    """마지막 글자에 받침이 있는지 (한글이 아니면 받침 없음으로)."""
    ch = str(word).strip()[-1:] or "가"
    return "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0


def josa(word, with_batchim, without):
    return f"{word}{with_batchim if has_batchim(word) else without}"


def _character_data(evidence):
    return next((e["data"] for e in evidence if e.get("kind") == "character" and e.get("data")), None)


def template_message(rr, answer, evidence):
    """A. 조회·조건 검색 답을 대화체 문장으로 (모델 없음). 틀이 없으면 None (기존 문구를 쓴다)."""
    if not answer:
        return None
    if rr.route == "lookup" and rr.character:
        name = josa(rr.character, "은", "는")
        if rr.asked_field in FIELD_TEMPLATES and len(answer) == 1:
            v = answer[0]
            return FIELD_TEMPLATES[rr.asked_field].format(c=name, v=v, v_eul=josa(v, "을", "를"))
        c = _character_data(evidence)
        if not rr.asked_field and c:
            values = [c.get(k) for k in ("region", "rarity", "element", "weapon")]
            if set(answer) <= {v for v in values if v}:          # 답이 데이터 값과 같을 때만 (모델이 고른 다른 값은 틀로 못 만든다)
                region, rarity, element, weapon = values
                head = f"{region} 출신 " if region else ""
                return f"{name} {head}{rarity} {element} 원소 캐릭터이고, {josa(weapon, '을', '를')} 써요."
        return None
    if rr.route == "filter":
        cond = rr.conditions or {}
        parts = []
        if cond.get("region"):
            parts.append(f"{cond['region']} 출신")
        if cond.get("rarity"):
            parts.append(cond["rarity"])
        if cond.get("element"):
            parts.append(f"{cond['element']} 원소")
        if cond.get("weapon"):
            parts.append(f"{josa(cond['weapon'], '을', '를')} 쓰는")
        head = " ".join(parts) + " 캐릭터는" if parts else "조건에 맞는 캐릭터는"
        return f"{head} {len(answer)}명이에요.\n{', '.join(answer)}"
    return None


def out_of_data_message(rr):
    """데이터 밖 질문(좋아하는 음식·생일 등) 안내. 캐릭터가 있을 때만."""
    if rr.route == "unknown" and rr.character:
        return (f"{rr.character}의 그런 정보는 아직 데이터에 없어요. "
                "원소, 무기, 스킬, 명의 자리, 육성 재료 같은 걸 물어봐 주세요.")
    return None


PHRASE_RULES = ("아래 [기본 문장]을 친근한 대화체 한두 문장으로 다시 써 주세요.\n"
                "- [기본 문장]의 이름과 값은 하나도 빼거나 바꾸지 말고 그대로 쓰세요.\n"
                "- [기본 문장]에 없는 정보(추천, 설명, 다른 이름, 숫자)는 절대 쓰지 마세요.\n"
                "- 문장만 쓰고, 따옴표나 목록 기호는 쓰지 마세요.")
PHRASE_EXAMPLES = (
    ("피슬 원소 뭐야?", "피슬은 번개 원소 캐릭터예요.", "피슬은 번개 원소를 다루는 캐릭터예요!"),
    ("수메르 4성 활 캐릭터 누구 있어?", "수메르 출신 4성 활을 쓰는 캐릭터는 2명이에요.\n콜레이, 파루잔",
     "수메르 출신으로 활을 쓰는 4성 캐릭터는 콜레이, 파루잔 이렇게 2명이에요."),
)


def phrase_prompt(question, template):
    blocks = [PHRASE_RULES]
    for q, base, out in PHRASE_EXAMPLES:
        blocks.append(f"[질문] {q}\n[기본 문장] {base}\n[다시 쓴 문장] {out}")
    blocks.append(f"[질문] {question}\n[기본 문장] {template}\n[다시 쓴 문장]")
    return "\n\n".join(blocks)


def clean_phrase(raw):
    """모델 글 -> 한 덩어리 문장 (첫 빈 줄이나 다음 [표시] 앞까지)."""
    text = str(raw or "").strip()
    text = re.split(r"\n\s*\n|\[", text, maxsplit=1)[0]
    return text.strip().strip("\"'“”‘’").strip()


# 반말 어미 (12/16 준규님 측정: 통과한 답에 "5성 캐릭터야!", "쓰고 있어"가 섞여 말투가 답마다 달랐다 -> 존댓말로 고정)
CASUAL_END_RE = re.compile(r"(?:야|어|거야|이야|지|네|(?<!니)다|군)\s*[!.~]*\s*$|(?:야|어|지)[!.~]+\s")   # '~니다'는 존댓말
PARTICLES = (("은", "는"), ("이", "가"), ("을", "를"))


def _nospace(text):
    return re.sub(r"\s+", "", str(text))


def josa_errors(text, names):
    """이름 뒤 조사가 받침과 안 맞는 곳. 예) '아이테르은' (받침 없음 -> '는'이 맞음)."""
    bad = []
    for name in names:
        for with_b, without in PARTICLES:
            wrong = without if has_batchim(name) else with_b
            if re.search(rf"{re.escape(name)}{wrong}(?![가-힣])", text):
                bad.append(f"{name}{wrong}")
    return bad


def check_phrase(text, answer, template, question, min_ratio=PHRASE_MIN_RATIO):
    """C의 확인. -> (통과, 이유). 이유: '' / '빈 답' / '값 빠짐' / '숫자' / '낱말' / '길이' / '반말' / '조사'."""
    if not text:
        return False, "빈 답"
    if len(text) > len(template) * 2 + 60:
        return False, "길이"
    if any(_nospace(v) not in _nospace(text) for v in answer):     # '한손 검'처럼 띄어 써도 같은 값 (12/16 값 빠짐 5개)
        return False, "값 빠짐"
    if CASUAL_END_RE.search(text):
        return False, "반말"
    subject = re.match(r"^(.+?)(?:은|는|이|가)\s", template)       # 문구 틀 첫머리의 주어 ('아이테르는 ...')
    names = [str(v) for v in answer] + ([subject.group(1)] if subject else [])
    if josa_errors(text, names):
        return False, "조사"
    allowed = f"{template}\n{question}\n{PHRASE_ALLOWED}"
    ok, why = ground_check(text, allowed, min_ratio)
    return (True, "") if ok else (False, why)
