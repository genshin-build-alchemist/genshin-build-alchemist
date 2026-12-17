"""답 만들기. 답변기는 두 가지이고, 둘 다 '목록'을 돌려준다 (F1 채점과 같은 형식).

- MockAnswerer : 근거에서 규칙으로 답을 뽑는다. GPU 없이 FastAPI·대시보드를 개발할 때,
                 그리고 'RAG로 낼 수 있는 점수 상한'을 잴 때 쓴다.
- LLMAnswerer  : 오픈소스 LLM(예: 코랩의 Qwen2.5-3B)에 프롬프트를 보내 답을 받는다.
                 generate_fn(prompt) -> 문자열 하나만 넘겨 주면 된다.

답 모양은 경로마다 다르다
- 이름·값 목록 (lookup, filter, build): rag_v5 = rag_v4 프롬프트 + '조건 모두 만족' 근거. 예: ["바람"], ["알베도", "진"]
- 짧은 문장 목록 (patch, item)         : 문장 답 프롬프트(build_text_prompt). 예: ["고유 특성 2: ..."]
"""
import difflib
import json
import re
from pathlib import Path

from core.kb import slot_label

# TODO(C) 프롬프트 개선. 비교는 노트북 셀 10-1(DEV 60문항)로만 한다. 끝나면 [ ] -> [x]
#  기준점: dev_rag_v3 macro F1 0.486 (lookup 0.550, filter 0.199, 빈 답 24개)
#  1. [o] DEV 오답 보기: 셀 11에서 show_failures("dev_rag_v3", "lookup"), show_failures("dev_rag_v3", "filter")
#  2. [o] 빈 답 줄이기: 근거가 있는데 [] 로 답한 문항 (빈 답 24개 중 unknown 4개를 빼면 약 20개)
#         -> rag_v4: DEV 빈 답 24 -> 5 (4개는 unknown 정답), lookup 0.550 -> 1.000
#  3. [-] filter 정밀도 올리기: 조건에 안 맞는 이름까지 답함 (micro P 0.24)
#         -> rag_v4에서도 미해결 (DEV filter 0.199 -> 0.302, 평가 0.309 -> 0.288). 근거 문서가 평균 29개
#         -> 프롬프트가 아니라 검색 문제 -> rag_v5에서 조건을 모두 만족하는 캐릭터만 근거로 (core/retrieval.py FILTER_MODE)
#  4. [o] 새 프롬프트(rag_v4 ...)는 노트북 셀 7의 METHODS와 make_prompt()에 추가 -> 셀 10-1의 DEV_METHODS에 넣어 비교
#         -> rag_v4: DEV macro F1 0.486 -> 0.814
#  5. [o] DEV에서 가장 좋은 1개만 셀 10에서 평가 115문항으로 한 번 돌리기 (평가 결과를 보고 다시 고치지 않는다)
#         -> rag_v4: 평가 115문항(info_v1) macro F1 0.563 -> 0.845 (results/info14_rag_v4.json)
#  6. [o] 고른 프롬프트를 아래 build_prompt()에 옮기기 (챗봇 API도 같은 프롬프트를 쓰게)
#         -> method="rag_v4", LLMAnswerer 기본값도 rag_v4
#  7. [-] LoRA: 하지 않기로 함 (팀 결정)
#  ── 다음 할 일 ──
#  8. [o] 일본어 섞임 후처리: 모델 답의 이름을 근거에 있는 이름 중 가장 비슷한 것으로 맞추기 ("라이デン 쇼군" -> "라이덴 쇼군")
#         노트북 파싱 단계에 넣어 DEV로 먼저 확인 -> 효과 있으면 아래 parse_list_answer() 다음 단계로 챗봇에도 적용
#  9. [o] 모델 비교 (02_model_compare): rag_v4 프롬프트 고정, 모델만 바꿔 DEV로 macro F1·평균 응답 시간 비교
#         예: Qwen2.5-1.5B(빠름) / Qwen2.5-7B 4bit(정확) / 한국어 모델 1개. 결과는 드라이브 results/ JSON
#         -> 보고서에 '왜 Qwen2.5-3B를 골랐는지' 근거로 쓴다
#  10. [ ] rag_v5(rag_v4 프롬프트 + '조건 모두 만족' 검색)를 DEV로 확인 -> 좋으면 평가 문항 한 번
#         노트북 01_eval_info_V2 셀 10-1의 DEV_METHODS. 프롬프트·예시는 rag_v4와 글자까지 같다
#         -> 11/16 DEV: 정답률 0.717 -> 0.900, 조건 검색 F1 0.297 -> 0.898 (근거 정밀도 1.0). 남은 건 모델이 근거 이름을 빠뜨림
#  11. [x] rag_v5 조건 검색 누락 (DEV 5문항 8명, '나타 출신 4성'은 근거 3명인데 []) -> 프롬프트 대신 rag_v5_data:
#         조건 검색은 근거 이름을 그대로 답한다 (패치·빌드처럼 목록은 데이터 그대로). 노트북도 근거 없으면 모델 없이 []
#  12. [x] 빌드 이유 빈말 차단: 카드 설명의 핵심 낱말이 하나도 없으면 설명 원문 (clean_build_explain, rag_v5)
#  규칙: 평가 문항, 사람 질문, style_questions_v1.csv 결과는 프롬프트 고를 때 보지 않는다

RULES = ("규칙:\n"
         "- 질문에서 묻는 값(또는 이름)만 JSON 배열로 출력하세요. 예: [\"A\", \"B\"]\n"
         "- 설명이나 다른 말은 쓰지 마세요.\n"
         "- 해당하는 항목을 빠짐없이 모두 적으세요.\n"
         "- 근거에 없는 내용이면 빈 배열 []을 출력하세요.")
RAG_NOTE = "(위 근거에 있는 내용만 사용하세요.)"

# rag_v4: 평가 노트북(01_eval_info.ipynb 셀 7)에서 고른 프롬프트. 글자 하나까지 같아야 점수가 그대로 옮겨진다.
RULES_V4 = ("규칙:\n"
            "- 질문에서 묻는 값(또는 캐릭터 이름)만 JSON 배열로 출력하세요. 예: [\"A\", \"B\"]\n"
            "- 설명이나 다른 말은 쓰지 마세요.\n"
            "- 해당하는 항목을 빠짐없이 모두 적으세요.\n"
            "- 모르는 캐릭터이거나 해당하는 항목이 없으면 빈 배열 []을 출력하세요.\n"
            "- 근거의 '5성', '4성'이 성급이고, '지역'이 출신 지역입니다.\n"
            "- 조건이 여러 개인 질문은 조건을 모두 만족하는 캐릭터만 고르세요.")
RAG_NOTE_V4 = "(위 근거에 있는 내용만 사용하세요. 근거에 없는 캐릭터면 []을 출력하세요.)"
EXAMPLES_V4_PATH = Path(__file__).with_name("rag_v4_examples.json")


def load_examples_v4():
    """rag_v4 예시 5개 (질문, 정답, 근거 문장). 노트북의 few_shot_v4()와 같은 내용."""
    with open(EXAMPLES_V4_PATH, encoding="utf-8") as f:
        return json.load(f)["examples"]


def context_text(lines):
    """근거 문장 목록 -> 프롬프트에 넣을 '- 근거' 줄들. 근거가 없으면 '(관련 근거 없음)'."""
    return "\n".join(f"- {line}" for line in lines) or "(관련 근거 없음)"


def examples_block_v4():
    """rag_v4 예시 5개(근거·질문·답)를 프롬프트 글로 만든다."""
    blocks = []
    for ex in load_examples_v4():
        answer = json.dumps(ex["answer"], ensure_ascii=False)
        blocks.append(f"[예시 근거]\n{context_text(ex['evidence'])}\n예시 질문: {ex['question']}\n예시 답: {answer}")
    return "\n\n".join(blocks)


LIST_METHODS = ("baseline", "rag", "rag_v4", "rag_v5", "rag_v5_data", "rag_v6")
# 조건 검색(filter) 답을 모델 없이 근거 이름 그대로 내는 방법 (11/16 팀 결정, DEV 결과로 확인)
DATA_FILTER_METHODS = ("rag_v5_data", "rag_v6")
# rag_v6 (심화 2-3 근거 기반 응답 개선): rag_v5_data에 두 가지를 더한다. 기본 서비스 재현은 rag_v5_data 그대로
#  1. 조회(lookup)도 모델 없이 근거의 값을 그대로 (기본 평가의 남은 오답 1건: 근거는 맞았는데 모델이 []로 답함)
#  2. 패치·아이템 문장 답의 근거 대조: 근거에 없는 숫자가 있거나 근거와 겹치는 낱말이 적은 문장은 버린다
DATA_LOOKUP_METHODS = ("rag_v6",)
GROUNDED_TEXT_METHODS = ("rag_v6",)


def build_prompt(question, evidence, method="rag_v5_data"):
    """method: baseline(질문만) / rag(규칙 + 근거) / rag_v4·rag_v5·rag_v5_data(규칙 + 근거가 붙은 예시 5개 + 근거).
    rag_v5는 프롬프트가 rag_v4와 같고 근거(조건 검색)만 다르다 -> 근거는 core/retrieval.py가 만든다.
    rag_v5_data도 프롬프트는 같다 (조건 검색은 모델을 안 부를 뿐)."""
    if method == "baseline":
        return f"{question}\nJSON 배열로만 답하세요."
    context = context_text([e["text"] for e in evidence])
    if method in ("rag_v4", "rag_v5", "rag_v5_data", "rag_v6"):
        return "\n\n".join([RULES_V4, examples_block_v4(),
                            f"[근거]\n{context}\n{RAG_NOTE_V4}",
                            f"[질문]\n{question}\n답:"])
    return f"{RULES}\n\n[근거]\n{context}\n{RAG_NOTE}\n\n[질문]\n{question}\n답:"


def parse_list_answer(text):
    """모델 글에서 목록을 뽑는다. JSON 배열이면 그대로, 아니면 쉼표/줄바꿈으로 나눈다."""
    m = re.search(r"\[.*?\]", text, re.S)
    if m:
        try:
            return [str(x).strip() for x in json.loads(m.group(0)) if str(x).strip()]
        except json.JSONDecodeError:
            pass
    parts = re.split(r"[,\n、]", text)
    return [re.sub(r"^[\-\*\d\.\s]+", "", p).strip() for p in parts if p.strip()]


# ── 문장 답 모드 (patch, item) ─────────────────────────────────
# rag_v4는 이름·값만 뽑는 프롬프트라 "뭐 바뀌었어?", "효과 뭐야?" 같은 질문에 빈 답을 낸다.
# 이 경로들은 근거를 요약한 짧은 문장 목록으로 답한다. 목록 형식은 그대로라 API·화면은 바뀌지 않는다.
TEXT_ROUTES = ("patch", "item", "doc")      # doc: 스킬·명의 자리·설명 질문 문서 검색 (심화 2단계)
TEXT_MAX_NEW_TOKENS = 320          # 문장 5개까지 (이름 목록용 160으로는 잘린다)
TEXT_TOTAL_CHARS = 3600            # 근거 전체 글자 수 상한. 근거가 적으면 1개당 더 길게 넣는다
TEXT_LINE_CHARS = 300              # 근거 한 줄 상한 (스킬 설명 한 줄이 600자를 넘기도 한다)
TEXT_RULES = ("규칙:\n"
              "- 아래 근거만 보고 질문에 답하세요. 근거에 없는 내용은 쓰지 마세요.\n"
              "- 답은 JSON 배열로 출력하고, 각 항목은 짧은 한국어 문장 하나로 쓰세요. 예: [\"A: B로 바뀌었다\"]\n"
              "- 항목은 최대 5개입니다. 근거가 많으면 질문과 가장 관련 있는 것부터 쓰세요.\n"
              "- 이름, 숫자, 퍼센트는 근거에 적힌 그대로 쓰세요.\n"
              "- 바뀐 내용은 '→' 앞(전)과 뒤(후)를 비교해서 무엇이 달라졌는지만 쓰세요. 근거 문장을 그대로 베끼지 마세요.\n"
              "- 각 항목 앞에 바뀐 부분 이름을 붙이세요. 예: 원소 폭발, 명의 자리 1, 재련 1단계\n"
              "- 근거가 한 줄 요약 목록이면 신규 캐릭터, 신규 무기, 수정된 것처럼 종류별로 묶어 쓰세요.\n"
              "- 근거에 질문의 답이 없으면 빈 배열 []을 출력하세요.\n"
              "- 문장 안에 큰따옴표(\")는 쓰지 마세요.")
# 문서 검색(doc) 경로 규칙 (12/15 준규님 DEV: TEXT_RULES는 패치용 규칙('→' 비교, 바뀐 부분 이름, 종류별 묶기)이라
# 스킬·명의 자리·설명 질문에서 3B 모델이 []로 빠지는 경우가 많았다 -> doc 경로만 규칙을 따로 쓴다. 패치·아이템은 그대로)
DOC_TEXT_RULES = ("규칙:\n"
                  "- 아래 근거만 보고 질문에 답하세요. 근거에 없는 내용은 쓰지 마세요.\n"
                  "- 답은 JSON 배열로 출력하고, 각 항목은 짧은 한국어 문장 하나로 쓰세요. 항목은 최대 5개입니다.\n"
                  "- 근거는 검색으로 찾은 문서 여러 개입니다. 질문의 설명에 가장 잘 맞는 문서 하나를 골라 그 문서로만 답하세요.\n"
                  "- 첫 항목에는 고른 문서의 이름(캐릭터와 스킬 이름, 명의 자리 단계, 적·재료·비경 이름)을 쓰세요.\n"
                  "- 이름, 숫자, 퍼센트는 근거에 적힌 그대로 쓰세요.\n"
                  "- 질문의 설명과 낱말이 조금 달라도 뜻이 맞는 문서가 있으면 그 문서로 답하세요. "
                  "근거가 질문과 전혀 관계없을 때만 빈 배열 []을 출력하세요.\n"
                  "- 문장 안에 큰따옴표(\")는 쓰지 마세요.")
# doc 경로에서 모델에 넘길 근거 문서 수 (12/16 준규님 BDE 비교: 문서 3개를 주면 3B 모델이 '하나만 골라라' 규칙을 잘 안 지키고
# 여러 문서를 섞거나(talent-13, mat-10, domain-02) 정답이 없어도 억지로 답했다(const-11).
# 문서 검색 1등이 정답인 경우가 대부분이라(DEV 설명 질문 Hit@1 26/28) 1등만 넘긴다. 화면 출처에는 근거 전부를 보여 준다.
# 비교 실험: core.answer.DOC_PROMPT_K = 3 이면 12/16 E 조건과 같다)
DOC_PROMPT_K = 1
TEXT_EXAMPLES_PATH = Path(__file__).with_name("text_examples.json")
QUOTED_ITEM = re.compile(r'"((?:[^"\\]|\\.)*)"|"([^"]+)$')   # "문장" 또는 끝에서 잘린 "문장…
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)](?!\d))\s*")       # "- ", "1. ", "2) " (7.1은 건드리지 않음)


def load_text_examples():
    """문장 답(패치·아이템) 프롬프트 예시를 core/text_examples.json에서 읽는다."""
    with open(TEXT_EXAMPLES_PATH, encoding="utf-8") as f:
        return json.load(f)["examples"]


def _cut(text, limit):
    """글이 limit보다 길면 자르고 ' …'을 붙인다."""
    return text if len(text) <= limit else text[:limit] + " …"   # '(생략)'이라고 쓰면 모델이 '생략된 내용이 있다'를 답에 따라 썼다


def _clip(text, limit):
    """근거 1개 줄이기: 긴 줄은 줄마다 자르고(뒤쪽 줄이 통째로 잘려 나가지 않게), 전체도 limit까지."""
    lines = [_cut(line, TEXT_LINE_CHARS) for line in str(text).split("\n")]
    return _cut("\n".join(lines), limit)


PATCH_GROUP_KIND = {"characters": "캐릭터", "weapons": "무기", "talents": "스킬", "constellations": "명의 자리"}
PATCH_GROUP_CHANGE = {"added": "신규", "modified": "수정", "removed": "삭제"}


def group_patch_lines(evidence):
    """패치 기록이 많을 때(버전 전체 질문) 한 줄 요약 수십 개 대신 종류별로 묶은 몇 줄로 바꾼다.
    3B 모델이 42줄을 직접 묶게 했더니 수정된 무기를 신규 무기에 넣는 등 섞었다 (11/10 코랩 확인)."""
    groups = {}
    for e in evidence:
        r = e["data"]
        name = r["entity_name"]
        if r["change_type"] == "added" and r["folder"] in ("talents", "constellations"):
            continue    # 신규 캐릭터의 스킬·명의 자리 추가는 '신규 캐릭터' 한 줄로 충분하다
        if r["change_type"] == "modified":
            parts = sorted({lbl for lbl in (slot_label(c["field"]) for c in r["changes"]) if lbl})
            if parts and all(p.startswith("재련") for p in parts):
                parts = ["재련 효과"]
            name = f"{name}({', '.join(parts) if parts else '기타'})"
        key = (r["version"], r["change_type"], r["folder"])
        if name not in groups.setdefault(key, []):
            groups[key].append(name)
    order = {"added": 0, "modified": 1, "removed": 2}
    folders = list(PATCH_GROUP_KIND)
    lines = []
    for (version, change, folder), names in sorted(groups.items(), key=lambda kv: (
            kv[0][0], order.get(kv[0][1], 9), folders.index(kv[0][2]) if kv[0][2] in folders else 9)):
        kind = PATCH_GROUP_KIND.get(folder, folder)
        label = f"신규 {kind}" if change == "added" else f"{kind} {PATCH_GROUP_CHANGE.get(change, change)}"
        lines.append(f"{version} {label}: {', '.join(names)}")
    return lines


# 질문이 특정 부분을 콕 집어 물으면(예: '원소 폭발 바뀌었어?') 모델의 빈 답 []이 '그 부분은 안 바뀜'일 수 있어 대신 채우지 않는다
PATCH_PART_WORDS = ("일반 공격", "원소 스킬", "원소 폭발", "고유 특성", "명의 자리", "운명의 자리", "별자리", "명좌", "재련")


def patch_added_answer(rr, evidence):
    """'7.2 신규 캐릭터 누구야?'처럼 신규 목록만 묻는 질문은 모델 없이 근거를 묶어 답한다.
    목록은 근거에 이름이 다 있어서 지어낼 것이 없고, 3B가 근거가 1~3줄일 때 []로 답하는 일이 있었다 (11/10 코랩, 7.2·5.0 신규 질문)."""
    if rr.route != "patch" or not rr.patch_added or not evidence:
        return None
    if not all(e.get("kind") == "patch" and e.get("data") and e["data"]["change_type"] == "added" for e in evidence):
        return None
    return group_patch_lines(evidence) or None


def patch_fallback_answer(question, evidence, limit=5):
    """모델이 패치 근거를 받고도 []로 답했을 때 근거에서 바로 뽑은 줄 (질문이 특정 부분을 물었으면 None).
    예) '5.6에서 엠버 뭐 바뀌었어?' -> '일반 공격 이름: 일반 공격·신궁 → 명사수'"""
    patches = [e for e in evidence if e.get("kind") == "patch" and e.get("data")]
    parts = [w for w in PATCH_PART_WORDS if w in question]
    if parts:
        # 특정 부분을 물었으면 그 부분의 패치 기록만 (없으면 None: 다른 부분으로 답하지 않는다)
        # 예) '5.0 카치나 명의 자리도 추가됐어?' -> '카치나 - 명의 자리: 신규 추가됨' (12/14 준규님 DEV patch-05)
        patches = [e for e in patches if any(w in str(e["text"]).split("\n")[0] for w in parts)]
        if not patches:
            return None
        lines = []
        for e in patches:
            rows = [r.strip() for r in str(e["text"]).split("\n") if r.strip()]
            head = re.sub(r"^\[[^\]]*\]\s*", "", rows[0])
            body = [r[2:].strip() for r in rows[1:] if r.startswith("- ")] or rows[1:]
            lines += [f"{head}: {b}" for b in body] or [head]
        return [_cut(l, TEXT_LINE_CHARS) for l in lines[:limit]]
    if not patches:
        return None
    if len(patches) > 5:
        return group_patch_lines(patches)[:limit]
    lines = []
    for e in patches:
        body = [l[2:].strip() for l in str(e["text"]).split("\n") if l.startswith("- ")]
        lines += body or [str(e["text"]).split("\n")[0]]
    return [_cut(l, TEXT_LINE_CHARS) for l in lines[:limit]] or None



def item_fallback_answer(question, evidence, limit=5):
    """모델이 아이템 근거를 받고도 []로 답했을 때 근거에서 바로 뽑은 줄 (11/12 시연 서버, '치명타 올려주는 활 뭐야?').
    무기는 '이름 (성급 종류): 주옵션 ...', 성유물은 '이름 (성유물 세트): 2세트 효과 ...'.
    질문 낱말(예: 치명타)이 주옵션에 들어간 무기가 있으면 그 무기만 남긴다."""
    lines, matched = [], []
    for e in evidence:
        if e.get("kind") not in ("weapon", "artifact"):
            continue
        rows = [r.strip() for r in str(e.get("text", "")).split("\n") if r.strip()]
        if not rows:
            continue
        head = rows[0].split(":")[0] if ":" in rows[0] and "(" not in rows[0] else rows[0]
        if e["kind"] == "weapon":
            stat = next((r.split("주옵션:")[-1].strip() for r in rows if "주옵션:" in r), "")
            if not stat and ", 주옵션 " in rows[0]:          # 이름으로 찾은 근거: '탄궁: 3성 활, 주옵션 치명타 확률'
                stat = rows[0].split(", 주옵션 ")[-1].strip()
            line = f"{head}: 주옵션 {stat}" if stat else head
            if stat and any(w in question for w in stat.replace("%", " ").split() if len(w) >= 2 and not w[0].isdigit()):
                matched.append(line)
        else:
            effect = next((r for r in rows if r.startswith("2세트 효과")), "")
            line = f"{head}: {effect}" if effect else head
        lines.append(_cut(line, TEXT_LINE_CHARS))
    return (matched or lines)[:limit] or None

# ── 빌드 답 (build) ─────────────────────────────────────────
# rag_v4(이름 목록) 프롬프트로는 3B가 빌드 카드 근거에 []를 냈다 (11/10 코랩, '카즈하 빌드 추천해줘').
# 추천 목록은 사람이 확인한 카드 그대로 보여 주고(모델이 바꾸거나 지어낼 틈이 없게), 모델은 카드 설명(notes)으로 '이유' 한 문장만 쓴다.
BUILD_SECTION_WORDS = (
    ("weapons", ("무기",)),
    ("artifacts", ("성유물", "세트", "주옵", "부옵", "주스탯", "부스탯")),
)
BUILD_EXPLAIN_MAX_TOKENS = 120
MAIN_STAT_LABELS = (("sands", "시간의 모래"), ("goblet", "공간의 성배"), ("circlet", "이성의 왕관"))
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def build_card_lines(question, card, rechecks=()):
    """빌드 카드 -> 답 줄. 질문이 무기만 물으면 무기만, 성유물·옵션을 물으면 성유물·주옵션·부옵션만, 아니면 전부."""
    ms = card.get("main_stats") or {}
    main = " / ".join(f"{label} {ms[k]}" for k, label in MAIN_STAT_LABELS if ms.get(k))
    sections = {
        "weapons": [f"추천 무기: {', '.join(card['weapons'])}"] if card.get("weapons") else [],
        "artifacts": ([f"추천 성유물: {', '.join(card['artifact_sets'])}"] if card.get("artifact_sets") else [])
                     + ([f"주옵션: {main}"] if main else [])
                     + ([f"부옵션 우선순위: {' > '.join(card['substats'])}"] if card.get("substats") else []),
    }
    asked = [k for k, words in BUILD_SECTION_WORDS if any(w in question for w in words)]
    lines = [line for k in (asked or list(sections)) for line in sections[k]]
    lines += [f"재확인 필요: {r['version']}에서 {r['target']} 변경 ({', '.join(r['parts'])})" for r in rechecks]
    return lines


def build_explain_prompt(card):
    """빌드 카드 메모 -> '이 빌드를 맞추는 이유' 한 문장을 쓰게 하는 프롬프트."""
    return ("아래는 원신 캐릭터 빌드 설명입니다.\n\n"
            f"[설명]\n{card['notes']}\n\n"
            f"규칙: 위 설명만 보고 {card['character']}의 빌드를 이렇게 맞추는 이유를 쉬운 한국어 한 문장으로 쓰세요. "
            "설명에 없는 무기, 성유물, 숫자는 쓰지 마세요. 문장만 출력하세요.")


# 빈말 판별 (rag_v5): 모델 문장이 카드 설명의 '그 캐릭터만의 낱말'을 BUILD_EXPLAIN_MIN_KEYWORDS개 이상 써야 이유로 인정한다.
# 11/11 코랩에서 3B가 '능력을 최대한 활용할 수 있는 균형 잡힌 빌드' 같은 어느 캐릭터에나 맞는 문장을 썼다.
# GENERIC_NOTE_WORDS: 빌드 카드 21장 설명 중 6장 이상에 나오는 낱말(원소, 피해, 서포터 ...)과 흔한 빈말 -> 핵심 낱말로 세지 않는다
BUILD_EXPLAIN_MIN_KEYWORDS = 1
GENERIC_NOTE_WORDS = {
    "원소", "원소폭발", "스킬", "원소전투", "피해", "육성한다", "공격", "일반", "순으", "파티", "치명타", "딜러", "공격력",
    "서포터", "캐릭터", "반응", "우선", "마스터리", "충전", "효율", "메인", "중심", "능력치", "확보", "서브", "필드", "세트",
    "통해", "것이", "특성", "비례해", "확보한다", "함께", "효과", "빌드", "능력", "활용", "활용해", "활용할", "최대한",
    "극대화", "최적", "최적화", "균형", "성능", "높이", "높이는", "높여", "위해", "있도록", "효과적", "매번", "만큼",
    "가장", "좋은", "강력한", "다양한", "중요한", "중요하다", "이유", "때문", "덕분", "조합", "구성",
    "전투", "높이고", "높인다", "높은", "있게", "있는", "있다", "있어", "위한", "하는", "한다", "된다", "대한", "따라",
    "이후", "경우", "사용", "사용할", "사용하는", "가능", "필요", "모든", "기반", "위주", "안정적", "활약", "특징", "장점",
    "무기", "성유물", "추천",
}
_JOSA = ("으로", "에서", "에게", "까지", "하고", "이며", "이고", "와", "과", "을", "를", "이", "가", "은", "는", "의", "에",
         "도", "로", "만")


def note_keywords(text, exclude=()):
    """문장 -> 핵심 낱말 집합 (조사 떼고 두 글자 이상, 흔한 낱말·캐릭터 이름 제외)."""
    out = set()
    for w in re.findall(r"[가-힣A-Za-z]+", str(text)):
        for j in _JOSA:
            if w.endswith(j) and len(w) > len(j):
                w = w[:-len(j)]
                break
        if len(w) >= 2 and w not in GENERIC_NOTE_WORDS and w not in exclude:
            out.add(w)
    return out


def clean_build_explain(text, notes, character=""):
    """모델이 쓴 이유 한 문장. 비었거나, 너무 길거나, 설명에 없는 숫자가 나오거나,
    설명의 핵심 낱말을 거의 안 쓴 빈말이면 카드 설명 원문을 쓴다."""
    t = str(text).strip().split("\n")[0].strip().strip("\"'[]「」").strip()
    if not 10 <= len(t) <= 200:
        return notes
    if set(NUMBER.findall(t)) - set(NUMBER.findall(notes)):     # 근거에 없는 수치 = 지어낸 것
        return notes
    name_words = set(character.split())
    if len(note_keywords(t, name_words) & note_keywords(notes, name_words)) < BUILD_EXPLAIN_MIN_KEYWORDS:
        return notes                                            # 카드 내용과 상관없는 빈말
    return t


def load_doc_examples():
    """문서 검색(doc) 경로 문장 답 예시를 core/doc_examples.json에서 읽는다."""
    with open(Path(__file__).with_name("doc_examples.json"), encoding="utf-8") as f:
        return json.load(f)["examples"]


def build_text_prompt(question, evidence, route=None):
    """문장 답 프롬프트: 규칙 + 예시 + 근거 + 질문.
    route='doc'이면 doc 전용 규칙(DOC_TEXT_RULES)과 예시(doc_examples.json)를 쓴다 (12/14·12/15 준규님 DEV: doc 경로에서 모델이 []를 자주 냄).
    패치·아이템은 기본 서비스와 같은 규칙·예시 (TEXT_RULES, text_examples.json)."""
    blocks = [DOC_TEXT_RULES if route == "doc" else TEXT_RULES]
    for ex in (load_doc_examples() if route == "doc" else load_text_examples()):
        answer = json.dumps(ex["answer"], ensure_ascii=False)
        blocks.append(f"[예시 근거]\n{context_text(ex['evidence'])}\n예시 질문: {ex['question']}\n예시 답: {answer}")
    many_patches = len(evidence) > 5 and all(e.get("kind") == "patch" and e.get("data") for e in evidence)
    if many_patches:
        context = context_text(group_patch_lines(evidence))
    else:
        per = max(500, min(1800, TEXT_TOTAL_CHARS // max(len(evidence), 1)))   # 근거 1개당 글자 수
        context = context_text([_clip(e["text"], per) for e in evidence])
    blocks.append(f"[근거]\n{context}\n(위 근거에 있는 내용만 사용하세요.)")
    blocks.append(f"[질문]\n{question}\n답:")
    return "\n\n".join(blocks)


def parse_text_answer(text):
    """모델 글 -> 문장 목록. 문장 안의 쉼표에서 자르지 않는다 (parse_list_answer와 다른 점)."""
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            items = json.loads(text[start:end + 1])
            if isinstance(items, list):
                flat = []
                for x in items:   # [["문장1"], ["문장2"]]처럼 겹친 배열은 펼친다
                    flat.extend(x if isinstance(x, list) else [x])
                return [str(x).strip() for x in flat if str(x).strip()][:5]
        except json.JSONDecodeError:
            pass
    if start != -1:     # 대괄호 안쪽만 (닫는 ]가 없으면 끝까지: 답이 길이 제한에서 잘린 경우)
        text = text[start + 1:end] if end > start else text[start + 1:]
        # 따옴표로 감싼 문장을 하나씩 꺼낸다. 한 줄에 여러 개가 붙어 있거나 마지막 문장이 잘려도 나뉜다
        quoted = [a or b for a, b in QUOTED_ITEM.findall(text)]
        if quoted:
            return [q.strip() for q in quoted if q.strip()][:5]
    # 따옴표도 없으면 줄 단위로 나눈다. 글머리표("-", "1.")만 지우고 "7.1" 같은 버전 숫자는 남긴다
    lines = [BULLET.sub("", line).strip().strip("\"',").strip() for line in text.splitlines()]
    return [line for line in lines if line][:5]


INFO_LINE_LABELS = ("돌파 재료", "특성 재료", "지역", "추천 원소", "보상", "지맥 이상", "등장 적", "드랍",
                    "다른 이름", "획득 비경", "획득처")


def doc_fallback_answer(evidence, limit=4):
    """문서 검색(doc) 답을 모델 없이: 1등 문서의 제목 + 본문 앞줄 몇 개 (모의 답변기, 모델이 []로 답했을 때)."""
    if not evidence:
        return []
    rows = [r.strip() for r in str(evidence[0]["text"]).split("\n") if r.strip()]
    return [_cut(r, TEXT_LINE_CHARS) for r in rows[:limit]]


def info_answer(rr, evidence):
    """info 경로 답 (심화 1-1): 모델 없이 문서의 정해진 줄을 그대로. 정답이 데이터에 있는 질문이라 지어낼 여지를 없앤다.
    - 문서 1개: 첫 줄(이름·종류) + 'label: 값' 줄들
    - 비경 보상(domain_reward)·드랍하는 적: 문서마다 한 줄 (이름 + 지역·요일 또는 종류)"""
    if not evidence:
        return []
    if rr.info_kind == "domain_reward":
        return [f"{e['title']} ({e['text'].split(chr(10))[1]})" for e in evidence]
    if rr.info_kind == "material_users":
        return [e["data"].get("name") or e["title"] for e in evidence]
    if rr.info_kind == "growth_domain":             # [비경 (지역·요일), 특성 책]
        domain, book = evidence[0], evidence[1] if len(evidence) > 1 else None
        return [f"{domain['title']} ({domain['text'].split(chr(10))[1]})"] + ([f"특성 책: {book['title']}"] if book else [])
    main, rest = evidence[0], evidence[1:]
    lines = main["text"].split("\n")
    out = [lines[0]] + [line for line in lines[1:] if line.split(": ", 1)[0].split(" (")[0] in INFO_LINE_LABELS
                        or line.startswith("지역: ")]
    domains = [e["title"] for e in rest if e["kind"] == "domain"]
    enemies = [e["title"] for e in rest if e["kind"] == "enemy"]
    if domains and not any(line.startswith("획득 비경") for line in out):   # 재료가 나오는 비경 (본문에 없을 때만)
        out.append("나오는 비경: " + ", ".join(domains))
    if enemies:                                        # 재료를 드랍하는 적
        out.append("드랍하는 적: " + ", ".join(enemies))
    return out


# ── 문장 답 근거 대조 (심화 2-3, rag_v6) ─────────────────────────
# 패치·아이템 답은 모델 문장을 그대로 보여 주는데, 기본 때는 근거와 맞는지 보지 않았다 (환각·프롬프트 인젝션이 남는 곳).
# 문장마다 (1) 근거에 없는 숫자가 있으면 버리고 (2) 낱말 중 근거에 나오는 비율이 GROUND_MIN_RATIO 미만이면 버린다.
# 다 버려지면 근거 줄을 그대로 보여 주는 대체 답(patch_fallback_answer, item_fallback_answer)을 쓴다.
GROUND_MIN_RATIO = 0.4          # 모델이 말을 바꿔 쓰는 만큼(증가한다 -> 늘어난다) 여유를 둔 값. 코랩 결과로 다시 정한다
GROUND_STOPWORDS = {"버전", "변경", "바뀐", "부분", "효과", "이번", "패치", "에서", "있습니다", "됩니다", "합니다", "입니다",
                    "동안", "그리고", "또한", "때문", "경우"}
_GROUND_JOSA = ("마다", "부터", "보다", "처럼", "씩") + _JOSA


def _ground_words(text):
    """문장 -> 낱말 (조사 떼고 두 글자 이상, 흔한 말 제외)."""
    out = []
    for w in re.findall(r"[가-힣A-Za-z]+", str(text)):
        for j in _GROUND_JOSA:
            if w.endswith(j) and len(w) > len(j):
                w = w[:-len(j)]
                break
        if len(w) >= 2 and w not in GROUND_STOPWORDS:
            out.append(w)
    return out


def _squash(text):
    return re.sub(r"\s+", "", str(text)).lower()


def ground_check(sentence, evidence_text, min_ratio=GROUND_MIN_RATIO):
    """(근거에 맞는지, 이유). 이유: '' / '숫자' / '이름' / '낱말'."""
    if set(NUMBER.findall(sentence)) - set(NUMBER.findall(evidence_text)):
        return False, "숫자"
    # 이름은 하나만 틀려도 틀린 답이라 따로 엄격하게 본다 (12/17 준규님 talent-07: '감우 원소 폭발은 「 crumbling skyfall」이다'가
    # 낱말 비율로는 통과). 「」 안의 이름과 영어 낱말(3글자 이상)은 근거에 그대로 있어야 한다
    names = re.findall(r"「([^」]+)」", sentence) + re.findall(r"[A-Za-z]{3,}", sentence)
    if any(_squash(n) not in _squash(evidence_text) for n in names):
        return False, "이름"
    words = _ground_words(sentence)
    if not words:
        return True, ""
    # 세 글자 이상이면 앞 두 글자(어간)만 맞아도 인정: 중첩됩니다 -> 중첩, 늘어났다 -> 늘어 (모델이 말을 바꿔 쓰는 만큼)
    hit = sum(1 for w in words if w in evidence_text or (len(w) >= 3 and w[:2] in evidence_text))
    return (hit / len(words) >= min_ratio), ("" if hit / len(words) >= min_ratio else "낱말")


def grounded_sentences(sentences, evidence):
    """근거에 맞는 문장만 남긴다. -> (남긴 문장, [(버린 문장, 이유)])"""
    text = "\n".join(str(e.get("text", "")) for e in evidence)
    kept, dropped = [], []
    for s in sentences:
        ok, why = ground_check(s, text)
        (kept.append(s) if ok else dropped.append((s, why)))
    return kept, dropped


def lookup_from_data(rr, evidence):
    """조회 답을 근거의 값 그대로 (rag_v6). 물은 항목이 없으면 원소·무기·성급·지역 전부."""
    chars = [e["data"] for e in evidence if e.get("kind") == "character"]
    if not chars:
        return []
    c = chars[0]
    if rr.asked_field:
        return [c[rr.asked_field]] if c.get(rr.asked_field) else []
    return [v for v in (c.get("element"), c.get("weapon"), c.get("rarity"), c.get("region")) if v]


class MockAnswerer:
    name = "mock-rule"
    sentence_routes = ("info", "doc")
    last_answered_by = "data"       # 모의 답변기는 항상 근거에서 바로 만든다

    def answer(self, question, rr, evidence):
        """모델 없이 근거에서 바로 답을 만든다 (테스트·데모용). 조회는 값, 조건은 이름, 패치·빌드는 근거 문장."""
        if rr.route == "doc":
            return doc_fallback_answer(evidence)
        if rr.route == "info":
            return info_answer(rr, evidence)
        data = [e["data"] for e in evidence]
        if rr.route == "lookup":
            c = data[0]
            if rr.asked_field:
                return [c[rr.asked_field]] if c[rr.asked_field] else []
            return [v for v in (c["element"], c["weapon"], c["rarity"], c["region"]) if v]

        if rr.route == "filter":
            return [c["name"] for c in data if all(c[f] == v for f, v in rr.conditions.items())]

        if rr.route == "patch":
            records = [e["data"] for e in evidence if e["kind"] == "patch"]
            if rr.character:   # 한 캐릭터의 바뀐 부분. 버전을 안 말했으면(전체 버전 검색) 버전을 앞에 붙인다
                many = rr.version is None
                parts = []
                for r in records:
                    if r["change_type"] == "added" and r["folder"] == "characters":
                        labels = ["신규 캐릭터"]
                    elif r["change_type"] == "modified":
                        labels = sorted({lbl for lbl in (slot_label(c["field"]) for c in r["changes"]) if lbl})
                    else:
                        labels = []
                    for lbl in labels:
                        item = f"{r['version']} {lbl}" if many else lbl
                        if item not in parts:
                            parts.append(item)
                return parts if many else sorted(parts)
            if rr.patch_added:   # 신규: 물은 종류가 없으면 캐릭터·무기
                folders = (rr.patch_folder,) if rr.patch_folder else ("characters", "weapons")
                return list(dict.fromkeys(r["entity_name"] for r in records
                                          if r["change_type"] == "added" and r["folder"] in folders))
            folders = (rr.patch_folder,) if rr.patch_folder else ("talents", "constellations")
            return sorted({r["entity_name"] for r in records
                           if r["change_type"] == "modified" and r["folder"] in folders})

        if rr.route == "item":   # 모의 답변기: 근거 문서의 첫 줄(이름·성급·종류)만
            return [e["text"].split("\n")[0] for e in evidence]

        if rr.route == "build":
            card = next(e["data"] for e in evidence if e["kind"] == "build_card")
            if "무기" in question and "성유물" not in question:
                return list(card.get("weapons", []))
            if any(w in question for w in ("주옵", "주스탯")):
                return [v for v in (card.get("main_stats") or {}).values() if v]
            if "성유물" in question:
                return list(card.get("artifact_sets", []))
            return list(card.get("weapons", [])) + list(card.get("artifact_sets", []))
        return []


# 후처리: 모델이 쓴 이름·값을 근거에 있는 정확한 글자로 맞춘다 (평가 노트북 셀 10-2도 이 함수를 쓴다)
#  - '라이デン 쇼군' -> '라이덴 쇼군', '쿠피시노부' -> '쿠키 시노부' (비슷한 정도가 cutoff 이상이면 바꿈)
#  - 근거에 없는 이름('베티')은 버린다. 잘못 바꾼 경우 0건 (DEV 4건, 평가 9건)
#  - DEV macro F1 0.814 -> 0.816, 평가 0.8453 -> 0.8455 (cutoff 0.6, DEV로 정함)
#  - info_v2: DEV 0.796, 평가 121문항 0.817
#  - 캐릭터 근거(lookup, filter)에만 쓴다. 패치·빌드 근거는 문장 모양이 달라 그대로 둔다
POST_CUTOFF = 0.6
POST_ROUTES = ("lookup", "filter")
# 조건 검색 근거가 이보다 많으면 모델 없이 근거의 이름을 그대로 답한다 (rag_v5).
# 근거가 '조건 모두 만족' 목록이라 그대로가 정답이고, 3B는 이름 10개쯤에서 max_new_tokens(160)에 걸려 잘린다.
# 평가셋 조건 질문은 정답이 10명 이하라(MAX_FILTER_GOLD) 평가 점수에는 영향이 없다
FILTER_MODEL_MAX = 10
EVIDENCE_LABELS = ("원소 ", "무기 ", "지역 ")


def canonical(text):
    """표기 차이만 맞춘다: '불 원소'->'불', '5'/'5성급'/'★5'->'5성', '몬드 출신'->'몬드'. (노트북 셀 3과 같다)"""
    t = str(text).strip().strip("\"'「」").strip()
    t = re.sub(r"\s*(원소|출신|지역)$", "", t)
    m = re.fullmatch(r"[★☆]?\s*(\d)\s*(성급|성|star)?", t, re.I)
    if m:
        return f"{m.group(1)}성"
    return t.lower()


def evidence_words(texts):
    """근거 문장 'A: 원소 X / 무기 Y / 5성 / 지역 Z'에서 답이 될 수 있는 낱말(A, X, Y, 5성, Z)을 뽑는다."""
    words = []
    for text in texts:
        name, _, rest = text.partition(": ")
        words.append(name)
        for part in rest.split(" / "):
            for label in EVIDENCE_LABELS:
                if part.startswith(label):
                    part = part[len(label):]
            words.append(part)
    return [w for w in words if w and w != "정보 없음"]


def clean_answer(pred, texts, cutoff=POST_CUTOFF):
    """후처리: 모델 답 중 근거에 있는 낱말만 남긴다 (표기가 조금 다르면 가장 비슷한 근거 낱말로 맞춘다)."""
    allowed = {canonical(w): w for w in evidence_words(texts)}
    cleaned = []
    for item in pred:
        key = canonical(item)
        if key not in allowed:
            close = difflib.get_close_matches(key, list(allowed), n=1, cutoff=cutoff)
            key = close[0] if close else None
        if key is not None and allowed[key] not in cleaned:
            cleaned.append(allowed[key])
    return cleaned


class LLMAnswerer:
    sentence_routes = TEXT_ROUTES + ("build", "info")   # 이 경로의 답은 문장 목록 (pipeline이 한 줄에 하나씩 보여 준다)

    def __init__(self, generate_fn, name="llm", method="rag_v5_data", postprocess=True, explain_build=True,
                 phrase=False):
        """generate_fn: 프롬프트 -> 모델 글 함수 (core/llm.py). method: 프롬프트·답 방식 (기본 rag_v5_data)."""
        self.generate_fn = generate_fn
        self.name = name
        self.method = method
        self.postprocess = postprocess
        self.explain_build = explain_build      # False면 빌드 '이유'에 카드 설명 원문을 그대로 쓴다 (모델 호출 없음)
        self.last_raw = ""          # 마지막 모델 원문 (오답 분석용)
        self.last_dropped = []      # 마지막 문장 답에서 근거 대조로 버린 문장 [(문장, 이유)] (rag_v6, 개선 전후 비교용)
        # 마지막 답을 누가 썼는지: 'data'(근거를 그대로 보여 줌) / 'model'(모델이 쓴 문장·고른 값이 답에 들어감)
        # 12/16 수현님: 화면에 📋 데이터 / 💬 모델 배지. 경로만으로는 못 정한다 (같은 patch도 신규 목록은 데이터, 변경 요약은 모델)
        self.last_answered_by = "data"
        # 조회·짧은 조건 답을 대화체로 다시 쓰기 (12/16, core/phrasing.py C). 모델을 한 번 더 부르므로 기본은 끔
        self.phrase_enabled = phrase
        self.last_phrase_raw = ""
        self.last_phrase_check = ""     # 마지막 다시 쓰기 확인 결과 ('' 통과 / '값 빠짐' / '숫자' / '낱말' / ...)

    def _generate(self, prompt, **options):
        """generate_fn이 받을 수 있는 옵션(max_new_tokens, stop_strings)만 넘긴다 (노트북의 옛 generate(prompt)와도 호환)."""
        tries = [options, {k: v for k, v in options.items() if k != "stop_strings"}, {}]
        for i, kwargs in enumerate(tries):
            try:
                return self.generate_fn(prompt, **kwargs)
            except TypeError:
                if not kwargs or i == len(tries) - 1:
                    raise

    def phrase(self, question, template, answer):
        """문구 틀 문장(template)을 모델이 대화체로 다시 쓴다. 확인을 통과하면 그 문장, 아니면 None (문구 틀을 쓴다)."""
        from core.phrasing import PHRASE_MAX_NEW_TOKENS, check_phrase, clean_phrase, phrase_prompt
        self.last_phrase_raw = self._generate(phrase_prompt(question, template),
                                              max_new_tokens=PHRASE_MAX_NEW_TOKENS, stop_strings=None)
        text = clean_phrase(self.last_phrase_raw)
        ok, self.last_phrase_check = check_phrase(text, answer, template, question)
        return text if ok else None

    def _build_answer(self, question, evidence):
        """빌드: 목록은 카드 그대로, '이유'만 모델 (실패하면 카드 설명 원문)."""
        self.last_raw = ""
        self.last_answered_by = "data"
        card = next((e["data"] for e in evidence if e["kind"] == "build_card"), None)
        if not card:
            return []
        lines = build_card_lines(question, card, [e["data"] for e in evidence if e["kind"] == "recheck"])
        notes = (card.get("notes") or "").strip()
        if notes:
            if self.explain_build:
                self.last_raw = self._generate(build_explain_prompt(card),
                                               max_new_tokens=BUILD_EXPLAIN_MAX_TOKENS, stop_strings=None)
                explained = clean_build_explain(self.last_raw, notes, card.get("character", ""))
                if explained != notes:          # 모델이 다시 쓴 '이유'가 들어감 (실패하면 카드 설명 원문 = 데이터)
                    self.last_answered_by = "model"
                notes = explained
            lines.append(f"이유: {notes}")
        return lines

    def answer(self, question, rr, evidence):
        """경로별로 답을 만든다. 빌드: 카드 목록 + 모델 이유 / 패치·아이템: 모델 요약 문장
        / 조건: rag_v5_data는 모델 없이 근거 이름 그대로 / 조회: 모델이 근거에서 값을 JSON 배열로.
        누가 답을 썼는지는 self.last_answered_by ('data' / 'model')에 남긴다."""
        self.last_answered_by = "data"
        if rr.route == "build":
            return self._build_answer(question, evidence)
        if rr.route == "info":          # 비경·적·육성 재료: 데이터 그대로 (모델 없음)
            self.last_raw = ""
            return info_answer(rr, evidence)
        if rr.route in TEXT_ROUTES:     # 패치·아이템: 문장 답
            # ']'에서 멈추지 않는다: 모델이 [["문장1"], ["문장2"]]처럼 배열을 겹쳐 쓰면 첫 문장에서 잘렸다 (11/10 코랩 확인)
            fixed = patch_added_answer(rr, evidence)
            if fixed:                   # 신규 목록은 모델 없이 (빠르고 항상 근거 그대로)
                self.last_raw = ""
                return fixed
            # doc 경로는 1등 문서만 모델에 넘긴다 (화면 출처에는 근거 전부). 근거 대조도 같은 문서로
            prompt_evidence = evidence[:DOC_PROMPT_K] if rr.route == "doc" else evidence
            self.last_raw = self._generate(build_text_prompt(question, prompt_evidence, rr.route),
                                           max_new_tokens=TEXT_MAX_NEW_TOKENS, stop_strings=None)
            answer = parse_text_answer(self.last_raw)
            self.last_dropped = []
            if answer and self.method in GROUNDED_TEXT_METHODS:      # 근거 대조 (rag_v6)
                answer, self.last_dropped = grounded_sentences(answer, prompt_evidence)
            if answer and rr.route == "doc" and prompt_evidence:
                # 답에 문서 이름이 없으면 맨 앞에 붙인다 (12/16 준규님: enemy-12, mat-11에서 무엇인지 이름이 빠짐. 이름은 데이터)
                title = prompt_evidence[0]["title"]
                if not any(re.sub(r"\s", "", title) in re.sub(r"\s", "", a) for a in answer):
                    answer = [title] + answer
            if answer:                  # 모델 문장이 남았으면 모델 답, 아래 대체 답(근거 줄)이면 데이터 답
                self.last_answered_by = "model"
            if not answer and rr.route == "patch":     # 근거가 있는데 []: 근거 줄을 그대로 보여 준다
                answer = patch_fallback_answer(question, evidence) or []
            if not answer and rr.route == "item":
                answer = item_fallback_answer(question, evidence) or []
            if not answer and rr.route == "doc":       # 근거가 있는데 []: 1등 문서 앞줄을 그대로
                answer = doc_fallback_answer(evidence)
            return answer
        if rr.route == "lookup" and self.method in DATA_LOOKUP_METHODS:   # 조회도 데이터 그대로 (rag_v6)
            self.last_raw = ""
            return lookup_from_data(rr, evidence)
        names = [e["title"] for e in evidence if e["kind"] == "character"]
        # 조건 검색: rag_v5_data는 항상, 그 밖에는 긴 목록(FILTER_MODEL_MAX 초과)만 데이터 그대로 (모델 없이)
        if rr.route == "filter" and (self.method in DATA_FILTER_METHODS or len(names) > FILTER_MODEL_MAX):
            self.last_raw = ""
            return names
        self.last_raw = self._generate(build_prompt(question, evidence, self.method))
        pred = parse_list_answer(self.last_raw)
        self.last_answered_by = "model"     # 조회·짧은 조건 목록: 근거에서 값을 고른 것이 모델
        if self.postprocess and rr.route in POST_ROUTES:
            pred = clean_answer(pred, [e["text"] for e in evidence if e["kind"] == "character"])
        return pred

