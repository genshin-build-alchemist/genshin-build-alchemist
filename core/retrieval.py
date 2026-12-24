"""경로별 근거 검색 (RAG의 R). 지금은 규칙·키워드 기반이다.

반환 형식: 근거 목록 [{'kind', 'title', 'text', 'data'}]
  - kind : character / patch / build_card / weapon / artifact / recheck
  - text : 모델에게 보여 줄 한 줄 (대괄호 없는 문장형이 작은 모델에게 읽기 쉬웠다: 1차 실험)
  - data : 원본 값 (모의 답변기와 API 응답에서 사용)

검색 방식을 임베딩(Chroma 또는 PostgreSQL pgvector)으로 바꿔도 이 반환 형식만 지키면 된다.
"""
# 벡터 검색: 아이템(무기·성유물) 질문에만 쓴다 -> core/vector.py (재료는 load_item_index로 넣는다)
#  캐릭터 조회·조건 검색·패치는 키워드 검색 그대로 (기본 단계 결정, 하이브리드는 다음 프로젝트)
import json
import re
from functools import lru_cache
from pathlib import Path

from core.doc_search import judge_evidence, search_docs
from core.kb import slot_label
from core.validate import recheck_reasons

KIND_KO = {"characters": "캐릭터", "talents": "스킬", "constellations": "명의 자리", "weapons": "무기"}
FILTER_TOP_K = 30         # any 모드에서만 쓰는 상한 (조건 하나만 맞는 캐릭터까지 들어와서 상위 30명으로 자른다)
# filter 경로에서 근거로 넘길 캐릭터 (rag_v5)
#   all : 조건을 모두 만족하는 캐릭터만 (챗봇 기본). DB의 WHERE a AND b 와 같다. 근거 = 정답 목록이라 상한이 없다
#   any : 조건을 하나라도 만족하면 (rag ~ rag_v4 방식. 평가 노트북에서 예전 결과를 재현할 때만)
#         모델이 30명 안에서 조건을 직접 거르게 했더니 안 맞는 이름까지 따라 써서
#         조건 검색 정밀도가 낮았다 (info14_rag_v4-V2: 조건 검색 F1 0.262, 남은 환각 5건 중 4건)
FILTER_MODES = ("all", "any")
FILTER_MODE = "all"
PATCH_MAX_LINES = 60
PATCH_DETAIL_MAX = 5      # 기록이 이 개수 이하이면 근거에 바뀌기 전 → 후 본문을 넣는다


def character_line(c):
    """캐릭터 한 명 -> 근거 문장 한 줄. 예: '알베도: 원소 바위 / 무기 한손검 / 5성 / 지역 몬드' (빈 값은 '정보 없음')"""
    def v(f):
        """빈 값이면 '정보 없음'."""
        return c[f] or "정보 없음"
    return f"{c['name']}: 원소 {v('element')} / 무기 {v('weapon')} / {v('rarity')} / 지역 {v('region')}"


def patch_line(r):
    """패치 기록 하나 -> 한 줄 요약. 예: '카즈하: 캐릭터 수정, 바뀐 부분 = 원소 폭발'"""
    name, kind = r["entity_name"], KIND_KO.get(r["folder"], r["folder"])
    if r["change_type"] == "added":
        if r["folder"] in ("characters", "weapons"):
            return f"{name}: 신규 {kind} 추가"
        return f"{name}: {kind} 정보 새로 추가"
    if r["change_type"] == "removed":
        return f"{name}: {kind} 정보 삭제"
    parts = sorted({slot_label(c["field"]) for c in r["changes"]} - {None})
    return f"{name}: {kind} 수정, 바뀐 부분 = {', '.join(parts) if parts else '기타'}"


def patch_versions(rr, kb):
    """찾을 버전 목록. 버전을 말하면 그 버전, 캐릭터만 말하면 수집된 모든 버전(최신 먼저), 둘 다 없으면 최신 버전."""
    if rr.version:
        return [rr.version] if rr.version in kb.versions else []
    if rr.character:
        return list(reversed(kb.versions))
    return [kb.latest_version] if kb.latest_version else []


def patch_records(rr, kb):
    """patch 질문 -> 변경 기록 목록. 버전·캐릭터·종류(무기/캐릭터/스킬/별자리)·신규 여부로 거른다."""
    out = []
    for version in patch_versions(rr, kb):
        for r in kb.patches:
            if r["version"] != version:
                continue
            if rr.character is not None and r["entity_name"] != rr.character:
                continue
            if rr.patch_folder and r["folder"] != rr.patch_folder:
                continue
            if rr.patch_added and r["change_type"] != "added":
                continue
            out.append(r)
    return out


# 근거 본문에서 뺄 줄: 수치 표의 자리표시자({param7:F1P} 등, 사람이 읽을 수 없음),
# 무기 재련 2~5단계(1단계와 숫자만 다름), 재련 수치 목록(values #)
PATCH_SKIP_LINE = re.compile(r"\{param|^- r[2-5] |^- r\d values")


def patch_text(r):
    """변경 기록 1건의 본문 (바뀌기 전 → 후). patch 문서(documents_ko.jsonl)에서 읽을 수 없는 줄만 뺀 글."""
    from collector.patchnotes.documents import make_document_text
    lines = [line for line in make_document_text(r).split("\n") if not PATCH_SKIP_LINE.search(line)]
    return "\n".join(line.replace("- r1 ", "- 재련 1단계 ", 1) for line in lines)


def doc_id_for(kind, data):
    """근거 -> 검색용 문서 id (data/docs/documents_ko.jsonl, DB documents 표와 같은 규칙).
    문서가 아닌 근거(빌드 카드, 재확인 표시)는 None."""
    if kind in ("character", "weapon", "artifact"):
        return f"{kind}:{data['key']}"
    if kind == "patch":
        return f"patch:{data['version']}:{data['folder']}:{data['entity_id']}"
    return None


ITEM_TOP_K = 5
DOCS_PATH = Path(__file__).resolve().parent.parent / "data" / "docs" / "documents_ko.jsonl"


@lru_cache(maxsize=1)
def _item_docs():
    """무기·성유물 문서 doc_id -> 본문 (documents_ko.jsonl, 벡터 검색과 같은 글). 파일이 없으면 빈 dict."""
    try:
        with open(DOCS_PATH, encoding="utf-8") as f:
            docs = (json.loads(line) for line in f if line.strip())
            return {d["doc_id"]: d["text"] for d in docs if d["kind"] in ("weapon", "artifact")}
    except OSError:
        return {}


def item_evidence(kind, info):
    """무기·성유물 1개 -> 근거. 본문은 문서 파일에서, 없으면 데이터로 한 줄."""
    doc_id = doc_id_for(kind, info)
    text = _item_docs().get(doc_id)
    if not text:
        text = (f"{info['name']}: {info['rarity']} {info['weapon']}, 주옵션 {info['main_stat']}" if kind == "weapon"
                else f"{info['name']}: 2세트 {info.get('effect_2pc') or '-'} / 4세트 {info.get('effect_4pc') or '-'}")
    return _ev(kind, info["name"], text, info)


def _ev(kind, title, text, data):
    """근거 하나를 dict로 만든다 (kind·title·text·data·doc_id). 화면의 출처와 검색 평가가 이 형식을 쓴다."""
    return {"kind": kind, "title": title, "text": text, "data": data, "doc_id": doc_id_for(kind, data)}


def filter_characters(conditions, pool, mode=FILTER_MODE):
    """조건 -> 캐릭터 목록. all: 조건을 모두 만족 (이름 순), any: 맞는 조건 수가 많은 순으로 상위 FILTER_TOP_K명."""
    if mode not in FILTER_MODES:
        raise ValueError(f"filter_mode는 {FILTER_MODES} 중 하나: {mode!r}")
    if not conditions:
        return []
    need = len(conditions) if mode == "all" else 1      # 맞아야 하는 조건 수
    scored = []
    for c in pool:
        score = sum(1 for f, v in conditions.items() if c[f] == v)
        if score >= need:
            scored.append((-score, c["name"], c))
    picked = [c for _, _, c in sorted(scored)]
    return picked if mode == "all" else picked[:FILTER_TOP_K]


# 아이템 벡터 검색에 넘길 조건 (질문에서 뽑음). core/vector.py item_vector_search의 kind·weapon_type·main_stat·rarity
#   '치명타 올려주는 활' -> 무기, 활, 주옵션 치명타 확률/피해 -> 그 안에서만 벡터 점수 순 (기본 4~5성, 모자라면 3성)
ITEM_WEAPON_TYPES = {"한손검": "한손검", "양손검": "양손검", "장병기": "장병기", "법구": "법구", "활": "활",
                     "창": "장병기", "대검": "양손검", "카탈리스트": "법구", "카탈": "법구"}
ITEM_MAIN_STATS = (     # (질문 낱말, 무기 주옵션 값들). 앞에서부터 처음 맞는 것 하나
    (r"치명타 ?확률|치확", ("치명타 확률",)),
    (r"치명타 ?피해|치피", ("치명타 피해",)),
    (r"치명", ("치명타 확률", "치명타 피해")),
    (r"원소 ?마스터리|마스터리|원마", ("원소 마스터리",)),
    (r"원소 ?충전|충전 ?효율|원충", ("원소 충전 효율",)),
    (r"물리|물피", ("물리 피해 보너스",)),
    (r"공격력|공퍼", ("공격력",)),
    (r"방어력|방퍼", ("방어력",)),
    (r"HP|체력|체퍼", ("HP",)),
)
# 주옵션을 직접 말할 때만 주옵션 필터를 건다. '치명타 올려주는 활'은 걸고,
# '치명타가 발생하면 원소 구슬을 생성하는 한손검'처럼 효과를 설명하는 낱말은 걸지 않는다 (효과 질문에서 정답이 빠지던 문제)
ITEM_MAIN_STAT_CUE = r"주 ?옵션|올려 ?주|높여 ?주|늘려 ?주"
# 무기인지 성유물인지 알려 주는 말. 둘 다 없으면 종류를 정하지 않고 무기·성유물을 함께 찾는다
#   '…증가하는 검은?' -> 무기 / '4세트 효과로 …', '…세트는?' -> 성유물 ('검투사'의 '검', 세트 이름 속 글자는 안 잡음)
_PARTICLE = r"(?=$|[^가-힣]|은|는|이|가|을|를|으로|로|도|만|중|에)"
ITEM_ARTIFACT_CUE = r"성유물|[24] ?세트|세트 ?효과|(?<![가-힣])세트" + _PARTICLE
ITEM_WEAPON_CUE = r"무기|재련|기초 ?공격력|기초공|기본공|(?<![가-힣])검" + _PARTICLE


def item_filters(question):
    """아이템 질문 -> item_vector_search 조건 dict. 못 뽑은 조건은 넣지 않는다."""
    q = str(question)
    out = {}
    for word, value in sorted(ITEM_WEAPON_TYPES.items(), key=lambda x: -len(x[0])):
        if re.search(r"(?<![가-힣])" + re.escape(word) + r"(?=$|[^가-힣]|을|를|이|은|는|도|으로|로|에|중|만|쓰|들|류)", q):
            out["weapon_type"] = value
            break
    artifact_cue = re.search(ITEM_ARTIFACT_CUE, q)
    weapon_cue = re.search(ITEM_WEAPON_CUE, q)
    if artifact_cue and not weapon_cue:
        # 성유물 질문의 무기 종류는 '착용 캐릭터'를 말한다: '법구 또는 활을 사용하는 캐릭터의 … 성유물 세트는?'
        out.pop("weapon_type", None)
        out["kind"] = "artifact"
    elif "weapon_type" in out or (weapon_cue and not artifact_cue):
        out["kind"] = "weapon"
    if out.get("kind") == "weapon" and re.search(ITEM_MAIN_STAT_CUE, q):   # 성유물은 주옵션이 부위마다 달라 문서에 없다 -> 무기만
        for pattern, values in ITEM_MAIN_STATS:
            if re.search(pattern, q):
                out["main_stat"] = list(values)
                break
    m = re.search(r"([345])\s*성", q)
    if m:
        out["rarity"] = f"{m.group(1)}성"
    return out


def retrieve(rr, kb, pool=None, filter_mode=None):
    """rr: router.RouteResult. pool: 검색 대상 캐릭터 목록 (평가 때 학습/평가 분리용, 기본은 전체).
    filter_mode: 'all'(기본, rag_v5) / 'any'(rag ~ rag_v4 재현용). 위 FILTER_MODE 설명 참고."""
    pool = kb.characters if pool is None else pool
    if rr.route == "lookup":
        return [_ev("character", c["name"], character_line(c), c) for c in pool if c["name"] == rr.character]

    if rr.route == "filter":
        chars = filter_characters(rr.conditions, pool, filter_mode or FILTER_MODE)
        return [_ev("character", c["name"], character_line(c), c) for c in chars]

    if rr.route == "doc":                                # 문서 검색 경로 (심화 2단계, core/doc_search.py)
        if rr.docs:                                      # 경로를 확정하면서 이미 찾은 문서 (core/route_decide.py)
            return rr.docs
        docs = search_docs(rr.question, kinds=rr.doc_kinds, character=rr.character, slot=rr.slot)
        if not rr.character:                             # 이름 없는 설명 질문만 근거 부족을 본다 (심화 2-3)
            ok, why, docs = judge_evidence(rr.question, docs)
            if not ok:
                rr.insufficient = why                    # pipeline 안내 문구용 ('점수' / '수치')
        return docs

    if rr.route == "patch":
        records = patch_records(rr, kb)
        if not records and rr.character:
            # '사이노 명의 자리에 달 감전 반응이 추가된 변경 알려줘': 버전이 없고 '추가'가 신규 목록으로 읽혀 규칙 검색이 비었다
            # -> 그 캐릭터의 패치 문서를 문서 검색으로 찾고, 경로를 doc으로 바꿔 문장 답으로 처리한다
            docs = search_docs(rr.question, kinds=("patch",), character=rr.character, version=rr.version)
            if docs:
                rr.route, rr.doc_kinds = "doc", ("patch",)
            return docs
        # 기록이 적으면(한 캐릭터·한 무기) 바뀌기 전 → 후 본문을 근거로, 많으면 한 줄 요약으로
        # 신규·삭제 기록은 본문이 '신규 추가됨' 한 줄뿐이라 늘 한 줄 요약으로 쓴다
        detail = len(records) <= PATCH_DETAIL_MAX
        return [_ev("patch", r["entity_name"],
                    patch_text(r) if detail and r["change_type"] == "modified" else f"{r['version']} {patch_line(r)}", r)
                for r in records[:PATCH_MAX_LINES]]

    if rr.route == "build":
        card = kb.card_by_character.get(rr.character)
        if not card:
            return []
        evidence = [_ev("build_card", card["character"], build_card_line(card), card)]
        for w in card.get("weapons", []):
            info = kb.weapon_by_name.get(w)
            if info:
                evidence.append(_ev("weapon", w, f"{w}: {info['rarity']} {info['weapon']}, 주옵션 {info['main_stat']}", info))
        for a in card.get("artifact_sets", []):
            info = kb.artifact_by_name.get(a)
            if info:
                evidence.append(_ev("artifact", a, f"{a}: 2세트 {info['effect_2pc'] or '-'}", info))
        for r in recheck_reasons(card, kb):
            evidence.append(_ev("recheck", r["target"],
                                f"재확인 필요: {r['version']}에서 {r['target']} 변경 ({', '.join(r['parts'])})", r))
        return evidence

    if rr.route == "item":
        if rr.item:     # 이름이 있으면 그 문서 1개 (키워드 검색)
            info = (kb.weapon_by_name if rr.item_kind == "weapon" else kb.artifact_by_name).get(rr.item)
            return [item_evidence(rr.item_kind, info)] if info else []
        try:                                            # 이름이 없으면 벡터 검색 (core/vector.py)
            from core.vector import item_vector_search
            filters = item_filters(rr.question)
            doc_ids = item_vector_search(rr.question, k=ITEM_TOP_K, **filters)
            if not doc_ids and filters:                 # 조건이 너무 좁으면 조건 없이 다시 (근거 0개보다 낫다)
                doc_ids = item_vector_search(rr.question, k=ITEM_TOP_K)
        except Exception:   # 벡터 검색이 실패해도 API는 멈추지 않는다 -> 근거 없음
            doc_ids = []
        by_doc = {doc_id_for("weapon", w): ("weapon", w) for w in kb.weapons}
        by_doc.update({doc_id_for("artifact", a): ("artifact", a) for a in kb.artifacts})
        return [item_evidence(*by_doc[d]) for d in doc_ids if d in by_doc][:ITEM_TOP_K]

    if rr.route == "info":
        return info_evidence(rr, kb)

    return []   # unknown


INFO_MAX = 5      # 비경 보상·드랍하는 적처럼 여러 문서가 나올 때 최대 개수


def _info_ev(doc):
    return {"kind": doc["kind"], "title": doc["title"], "text": doc["text"], "data": doc["metadata"],
            "doc_id": doc["doc_id"]}


def _line(doc, label):
    """문서 본문에서 'label: ...' 줄의 값. 없으면 ''."""
    return next((line.split(": ", 1)[1] for line in doc["text"].split("\n") if line.startswith(label + ": ")), "")


def info_evidence(rr, kb):
    """info 경로 (심화 1-1): 이름으로 찾는 데이터 경로. 모델·벡터 검색 없이 문서를 그대로 근거로 쓴다.
    growth: 캐릭터 육성 재료 / domain·enemy·material: 그 문서 / domain_reward: 그 성유물이 보상인 비경
    material + '어디서·드랍': 재료 문서 + 그 재료를 드랍하는 적."""
    docs = getattr(kb, "info_by_name", {})
    if rr.info_kind == "domain_reward":
        found = [d for d in docs.get("domain", {}).values()
                 if rr.info_name in [x.strip() for x in _line(d, "보상").split(",")]]
        return [_info_ev(d) for d in found[:INFO_MAX]]
    if rr.info_kind == "material_users":            # 그 재료가 돌파·특성 재료에 들어가는 캐릭터
        users = [d for d in docs.get("growth", {}).values()
                 if any(x.strip().rsplit(" ", 1)[0] == rr.info_name
                        for label in ("돌파 재료 (1~6단계 합계)", "특성 재료 (특성 1개 Lv.2~10 합계)")
                        for x in _line(d, label).split(","))]
        return [_info_ev(d) for d in users[:INFO_MAX]]
    if rr.info_kind == "growth_domain":             # 캐릭터 -> 특성 책(특성 재료 첫 칸) -> 그 책이 나오는 비경
        growth = docs.get("growth", {}).get(rr.info_name)
        books = (growth or {}).get("metadata", {}).get("talent_materials") or []
        book = docs.get("material", {}).get(books[0]) if books else None
        domain = docs.get("domain", {}).get((book or {}).get("metadata", {}).get("domain") or "")
        return [_info_ev(domain), _info_ev(book)] if domain else []
    doc = docs.get(rr.info_kind, {}).get(rr.info_name)
    if not doc:
        return []
    evidence = [_info_ev(doc)]
    if rr.info_kind == "material" and rr.farm:
        domain = docs.get("domain", {}).get(doc["metadata"].get("domain") or "")
        if domain:                                  # 나오는 비경 ('획득 비경' 줄의 비경 문서). 비경을 물었으면 비경이 먼저
            evidence.insert(0 if "비경" in rr.question else 1, _info_ev(domain))
        droppers = [d for d in docs.get("enemy", {}).values()
                    if rr.info_name in [x.strip() for x in _line(d, "드랍").split(",")]]
        evidence += [_info_ev(d) for d in droppers[:INFO_MAX - len(evidence)]]
    return evidence


def build_card_line(card):
    """빌드 카드 -> 근거 문장 한 줄 (추천 무기·성유물·주옵션, 출처와 확인 버전)."""
    ms = card.get("main_stats") or {}
    main = " / ".join(f"{k} {v}" for k, v in (("시간의 모래", ms.get("sands")), ("공간의 성배", ms.get("goblet")),
                                               ("이성의 왕관", ms.get("circlet"))) if v)
    return (f"{card['character']} 빌드: 추천 무기 {', '.join(card.get('weapons', [])) or '-'} / "
            f"추천 성유물 {', '.join(card.get('artifact_sets', [])) or '-'}"
            + (f" / 주옵션 {main}" if main else "")
            + f" (출처 {card.get('source_name') or card.get('source_url') or '-'}, {card.get('checked_version')} 확인)")
