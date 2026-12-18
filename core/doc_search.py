"""문서 검색 경로(doc)의 검색 (심화 2단계).

이름이나 조건만으로 답이 정해지지 않아 문서 내용을 찾아야 하는 질문을 맡는다.
  - 스킬·명의 자리: '나히다 원소 폭발 알려줘', '라이덴 쇼군 명의 자리 알려줘'
  - 설명으로 묻는 질문: '적에게 스칸다 씨앗을 새기는 스킬이 뭐야?', '화염 슬라임을 던지는 츄츄족 뭐야?'
  - 패치 기록이 규칙으로 안 찾아질 때: '사이노 명의 자리에 달 감전 반응이 추가된 변경 알려줘'

지금 검색은 임시 낱말 검색(글자 2-gram BM25, 표준 라이브러리만)이다.
라우터가 넘긴 문서 종류·캐릭터·버전으로 먼저 거르고(메타데이터 필터) 그 안에서 점수를 매긴다.
하이브리드(2-1, BM25 + 벡터 + 결합)가 생기면 search_docs()의 안쪽만 바꾸면 된다. 반환 형식은 그대로:
  [{'kind', 'title', 'text', 'doc_id', 'data'(문서 메타데이터), 'score'}]
"""
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from core.kb import DATA_DIR

DOC_KINDS = ("talent", "constellation", "patch", "weapon", "artifact", "domain", "enemy", "material")
DOC_TOP_K = 3             # 근거로 넘길 문서 수 (명의 자리 문서가 길어서 작은 모델 프롬프트를 생각해 3개)

# ── 근거 부족 판정 (심화 2-3) ─────────────────────────────────────
# 이름 없이 설명으로 묻는 질문은 데이터에 답이 없어도 점수가 조금이라도 있는 문서를 가져온다
# ('시간을 되돌리는 명의 자리 누구야?' -> 파루잔 명의 자리). 그런 근거로는 답하지 않는다.
#  1. 1등 문서 점수 < DOC_MIN_SCORE
#  2. 질문의 수치(%, pt, 초 등)가 1등 문서에 하나도 없음 ('공격력이 300% 오르는 고유 특성')
# DOC_MIN_SCORE는 임시 BM25(글자 2-gram) 점수 기준이다. DEV 답 있는 설명 질문 최저 27.7,
# insufficient_v1(답 없는 질문 16개)은 대부분 23 아래 -> 25. 하이브리드가 붙으면 그 점수로 다시 정한다.
DOC_MIN_SCORE = 25.0
QUESTION_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|퍼센트|pt|초|배|회|번|개|명)")


def bigrams(text):
    """글자 2-gram (띄어쓰기 무시). '나히다의' -> ['나히', '히다', '다의']: 조사가 붙어도 겹치는 조각이 남는다."""
    t = re.sub(r"\s+", "", str(text).lower())
    return [t[i:i + 2] for i in range(len(t) - 1)]


class Bm25:
    """문서 제목 + 본문의 글자 2-gram BM25 (k1=1.2, b=0.75). idf는 전체 문서로, 점수는 후보 문서만."""

    def __init__(self, docs, k1=1.2, b=0.75):
        self.docs = docs
        self.ids = [d["doc_id"] for d in docs]
        self.tfs = [Counter(bigrams(d["title"] + " " + d["text"])) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        df = Counter(g for tf in self.tfs for g in tf)
        n = len(docs)
        self.idf = {g: math.log(1 + (n - c + 0.5) / (c + 0.5)) for g, c in df.items()}
        self.k1, self.b = k1, b

    def score(self, i, query_grams):
        tf = self.tfs[i]
        norm = self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg)
        s = 0.0
        for g, qc in query_grams.items():
            f = tf.get(g)
            if f:
                s += self.idf[g] * f * (self.k1 + 1) / (f + norm)
        return s

    def search(self, query, k=5, candidates=None):
        """-> [(문서 번호, 점수)] 점수 큰 순. candidates: 점수를 매길 문서 번호 (없으면 전체)."""
        q = Counter(bigrams(query))
        pool = range(len(self.docs)) if candidates is None else candidates
        scored = [(i, self.score(i, q)) for i in pool]
        scored = [x for x in scored if x[1] > 0]
        return sorted(scored, key=lambda x: -x[1])[:k]


@lru_cache(maxsize=4)
def load_index(path=None):
    """documents_ko.jsonl 중 문서 검색 대상(DOC_KINDS) -> Bm25. 파일이 없으면 None (근거 없음으로 처리)."""
    path = Path(path or DATA_DIR / "docs" / "documents_ko.jsonl")
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        docs = [d for d in (json.loads(line) for line in f if line.strip()) if d["kind"] in DOC_KINDS]
    return Bm25(docs)

@lru_cache(maxsize=1)
def load_vectors(path=None):
    import numpy as np
    path = Path(path or DATA_DIR / "embeddings" / "doc__Snowflake__all.npy")
    if not path.exists():
        return None
    vectors = np.load(path)
    with open(path.with_suffix(".jsonl"), encoding="utf-8") as f:
        ids = []
        for line in f:
            ids.append(json.loads(line)["doc_id"])
    from sentence_transformers import SentenceTransformer
    embedder = SentenceTransformer("dragonkue/snowflake-arctic-embed-l-v2.0-ko")
    return embedder, vectors, ids


def _evidence(doc, score):
    return {"kind": doc["kind"], "title": doc["title"], "text": doc["text"], "doc_id": doc["doc_id"],
            "data": doc["metadata"], "score": round(score, 4)}


def _has_numbers(doc, numbers):
    text = doc["title"] + doc["text"]
    return all(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d])", text) for n in numbers)


def judge_evidence(question, evidence, min_score=DOC_MIN_SCORE):
    """설명 질문의 근거가 충분한지 -> (충분한지, 이유, 근거). 이유: '' / '점수' / '수치'.
    질문에 수치가 있으면 그 수치가 모두 들어 있는 문서를 1등으로 올린다 (근거 안에 없으면 근거 부족).
    예) 'HP가 60% 미만일 때 ... 회복하는 특성은?': 1등 데히야에는 60%가 없고 2등 라이오슬리에 있다 -> 라이오슬리를 1등으로"""
    if not evidence or evidence[0].get("score", 0) < min_score:
        return False, "점수", []
    numbers = QUESTION_NUMBER_RE.findall(question)
    if numbers:
        hit = next((e for e in evidence if _has_numbers(e, numbers)), None)
        if hit is None:
            return False, "수치", []
        evidence = [hit] + [e for e in evidence if e is not hit]
    return True, "", evidence

def normalize(results):
    if len(results) == 0:
        return []

    scores = []
    for d_id, s in results:
        scores.append(s)
    max_score = max(scores)
    min_score = min(scores)

    if max_score == min_score:  # = 저장 / == 같은지 비교
        return [(d_id, 1.0) for d_id, s in results]
        # results(입력, 짝 리스트) ≠ result(아래서 만드는 상자)

    result = []
    for d_id, s in results:
        n = (s - min_score) / (max_score - min_score)
        result.append((d_id, n))  # append는 하나만 받음 → 짝은 괄호로 한 번 더 묶기
    return result


def weighted_sum(keyword_norm, vector_norm, keyword_weight=0.7, vector_weight=0.3):
    # 키워드 0.7 / 벡터 0.3: DEV에서 BM25가 강해서 키워드 쪽을 크게 둠 (최종값은 회의에서 결정)
    score_by_item = {}
    # 같은 아이템을 이름으로 찾아서 점수를 더하기 위해 빈 딕셔너리를 준비
    # 딕셔너리인 이유는 이름과 점수를 바로 찾을 수 있어서

    # 키워드와 벡터를 각각 나눠서 가중치를 계산(각각에 곱해지는 가중치가 다르기 때문에)
    for item, norm_score in keyword_norm:
        weighted_score = keyword_weight * norm_score
        if item not in score_by_item:
            score_by_item[item] = weighted_score
        else:
            score_by_item[item] = score_by_item[item] + weighted_score

    for item, norm_score in vector_norm:
        weighted_score = vector_weight * norm_score   # 수정: weighted_norm → weighted_score (아래에서 쓰는 이름과 맞춤)
        if item not in score_by_item:
            # 벡터에는 있고 키워드에는 없는 데이터가 있기 때문에 그 경우에만 if 작동
            score_by_item[item] = weighted_score
        else:
            # 나머지는 겹치는 데이터 이름들이라 else 작동
            score_by_item[item] = score_by_item[item] + weighted_score

    return sorted(score_by_item.items(), key=lambda pair: pair[1], reverse=True)

def rrf(rank_lists, k=60):  # k=60인 이유는 1등이 독식하는 것을 막기 위해
    # rank_lists: 순위표(doc_id만 순서대로) 여러 개를 담은 리스트
    # rank_score = 1/(k+rank) -> rrf를 구하는 공식
    score_by_item = {}  # doc_id → 합친 점수를 담을 딕셔너리
    for rank_list in rank_lists:
        rank = 0
        for keyword_result in rank_list:
            rank = rank + 1
            rank_score = 1 / (k + rank)
            if keyword_result not in score_by_item:
                score_by_item[keyword_result] = rank_score
            else:
                score_by_item[keyword_result] = score_by_item[keyword_result] + rank_score

    return sorted(score_by_item.items(), key=lambda pair: pair[1], reverse=True)


def search_docs(question, kinds=DOC_KINDS, character=None, version=None, slot=None, k=DOC_TOP_K, path=None):
    """질문 -> 근거 문서 목록.
    kinds·character·version: 라우터가 정한 메타데이터 필터 (캐릭터는 metadata.name, 버전은 patch 문서의 version).
    slot: 스킬 부분('원소 폭발', '고유 특성 2'). 맞는 문서를 맨 앞에 둔다 (이름+부분으로 묻는 질문은 답이 정해져 있다)."""
    index = load_index(path)
    if index is None:
        return []
    kinds = tuple(kinds or DOC_KINDS)
    candidates = [i for i, d in enumerate(index.docs)
                  if d["kind"] in kinds
                  and (character is None or d["metadata"].get("name") == character)
                  and (version is None or d["kind"] != "patch" or d["metadata"].get("version") == version)]
    if not candidates:
        return []
    first = []
    if slot:
        first = [i for i in candidates if index.docs[i]["metadata"].get("slot") == slot]
    ranked = index.search(question, k=len(candidates), candidates=candidates)
    bm25_raw = dict(ranked)   # 덮어쓰기 전에 원래 BM25 점수 저장 (BM25 번호 → 점수)
    b_res = []
    for i, s in ranked:
        b_res.append((index.ids[i], s))
    vec = load_vectors()
    if vec is not None:
        embedder, vectors, vec_ids = vec
        q = embedder.encode([question], convert_to_numpy=True, normalize_embeddings=True, prompt_name="query").astype("float32")[0]
        v_scores = vectors @ q
        vec_pos = {}
        for j, d in enumerate(vec_ids):
            vec_pos[d] = j
        v_res = []
        for i in candidates:
            d = index.ids[i]
            v_res.append((d, v_scores[vec_pos[d]]))
        b_norm = normalize(b_res)
        v_norm = normalize(v_res)
        merged = weighted_sum(b_norm, v_norm)   # 가중합 0.7/0.3 (기본값은 회의에서 결정)
        b_ids = []
        for d, s in b_res:
            b_ids.append(d)
        v_sorted = sorted(v_res, key=lambda pair: pair[1], reverse=True)
        v_ids2 = []
        for d, s in v_sorted:
            v_ids2.append(d)
        # merged = rrf([b_ids, v_ids2])   # RRF 비교용 (DEV doc 92.0/94.0/1, 근거없음 2)
        ranked = []
        for d, s in merged[:k + len(first)]:
            num = index.ids.index(d)
            ranked.append((num, bm25_raw.get(num, 0.0)))
    if not ranked and character:                    # '나히다 명의 자리 알려줘'처럼 낱말이 안 겹쳐도 캐릭터로 거른 문서는 있다
        ranked = [(i, 0.0) for i in candidates[:k]]
    scores = dict(ranked)
    order = first + [i for i, _ in ranked if i not in first]
    return [_evidence(index.docs[i], scores.get(i, 0.0)) for i in order[:k]]
