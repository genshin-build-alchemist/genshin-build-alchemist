"""여러 대상·항목을 한 번에 물은 질문을 나눈다 (중간발표 피드백: 키워드가 여러 개면 분기 하나로만 빠짐).

  대상이 여럿 : '카즈하랑 벤티 원소 뭐야?'            -> '카즈하 원소 뭐야?' + '벤티 원소 뭐야?'
  항목이 여럿 : '푸리나 무기 추천이랑 돌파 재료 알려줘' -> '푸리나 무기 추천' + '푸리나 돌파 재료 알려줘'
나눈 질문은 각각 라우터 -> 검색 -> 답을 거치고, core/pipeline.py가 답을 이어 붙인다.
잘못 나누면 멀쩡하던 답이 망가지므로, 나눈 질문이 모두 경로를 찾을 때만 나눈다. 아니면 None (예전처럼 질문 하나로).
"""
import re

MAX_PARTS = 3            # 모델을 부르는 경로는 나눈 만큼 오래 걸린다
# 이름과 이름 사이에 이것만 있으면 나란히 부른 이름 ('카즈하랑 벤티', '카즈하, 벤티')
JOINER_RE = re.compile(r"^\s*(?:이랑|랑|하고|와|과|및|그리고|,|·|/)?\s*(?:그리고\s*)?$")
# 항목과 항목 사이 ('무기 추천이랑 돌파 재료'). '랑·와·과'는 낱말 안에도 있어서 뒤에 띄어쓰기가 있을 때만
ITEM_SPLIT_RE = re.compile(r"(?:이랑|랑|하고|와|과)\s+|\s+(?:및|그리고)\s+|,\s*")


def character_group(router, text):
    """나란히 부른 캐릭터 -> ([(정식 이름, 쓰인 글자)], 시작, 끝). 두 명이 안 되면 None."""
    spans, masked = [], text
    for name, pattern in router.name_patterns:             # 긴 이름부터. 찾은 자리는 지워서 별명으로 또 잡히지 않게
        for m in list(pattern.finditer(masked)):
            word = m.group().lstrip(" \"'“‘(")
            start = m.end() - len(word)
            spans.append((start, m.end(), name, word))
            masked = masked[:start] + "_" * len(word) + masked[m.end():]
    spans.sort()
    group = spans[:1]
    for span in spans[1:]:
        if JOINER_RE.match(text[group[-1][1]:span[0]]):
            group.append(span)
        elif len(group) < 2:
            group = [span]
        else:
            break
    if len({s[2] for s in group}) < 2:
        return None
    return [(s[2], s[3]) for s in group], group[0][0], group[-1][1]


def _signature(rr, text):
    """같은 것을 두 번 묻는지 볼 때 쓰는 값. 빌드는 경로에 항목이 없어서 무엇을 추천받는지도 본다."""
    topic = tuple(w for w in ("무기", "성유물", "옵") if w in text) if rr.route == "build" else ()
    return (topic, rr.route, rr.character, rr.asked_field, rr.info_kind, rr.info_name, rr.item, rr.doc_kinds, rr.slot,
            rr.patch_folder, rr.version)


def _split_items(router, text):
    """항목이 여럿인 질문을 나눈다. 이름이 없는 조각에는 바로 앞에 나온 이름을 붙인다.
    '나히다 원소랑 무기' -> '나히다 원소' + '나히다 무기', '카즈하 원소랑 벤티 무기' -> 그대로 두 조각."""
    parts = [p.strip() for p in ITEM_SPLIT_RE.split(text) if p and p.strip()]
    if len(parts) < 2:
        return None
    word, out = None, []
    for part in parts:
        found = next((m.group().strip(" \"'“‘(") for _, p in router.name_patterns for m in [p.search(part)] if m), None)
        if not found and not word:
            return None                                    # 이름 없이 시작하면 무엇을 나눌지 모른다
        out.append(part if found else f"{word} {part}")
        word = found or word
    routed = [router.route(p) for p in out]
    # 항목이 안 보이는 조각('카즈하' + '잘 맞는 캐릭터')이 있으면 나눈 것이 아니다
    if any(rr.route == "lookup" and rr.asked_field is None for rr in routed):
        return None
    if router.route(text).route == "build":
        # '무기랑 성유물 추천해줘'의 '추천'은 둘 다에 걸린다: '무기'만 남은 조각에도 붙인다
        out = [f"{p} 추천해줘" if rr.route == "lookup" and rr.asked_field == "weapon" else p for p, rr in zip(out, routed)]
    return out


def split_question(router, text):
    """질문 -> (나눈 질문 목록, 한도 때문에 답하지 못한 이름 목록). 나눌 것이 없으면 (None, [])."""
    group, left = character_group(router, text), []
    if group:
        names, start, end = group
        words = list(dict(names).values())                 # 같은 캐릭터를 두 번 불러도 한 번만
        left = list(dict(names))[MAX_PARTS:]
        parts = [f"{text[:start]}{w}{text[end:]}" for w in words[:MAX_PARTS]]
    else:
        parts = _split_items(router, text)
        if not parts or len(parts) > MAX_PARTS:
            return None, []
    routed = [router.route(p) for p in parts]
    if any(rr.route == "unknown" for rr in routed) or len({_signature(rr, p) for rr, p in zip(routed, parts)}) < len(parts):
        return None, []
    return parts, left
