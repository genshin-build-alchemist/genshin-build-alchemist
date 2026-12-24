"""문서 검색 경로(doc)의 검색 (심화 2단계).

이름이나 조건만으로 답이 정해지지 않아 문서 내용을 찾아야 하는 질문을 맡는다.
  - 스킬·명의 자리: '나히다 원소 폭발 알려줘', '라이덴 쇼군 명의 자리 알려줘'
  - 설명으로 묻는 질문: '적에게 스칸다 씨앗을 새기는 스킬이 뭐야?', '화염 슬라임을 던지는 츄츄족 뭐야?'
  - 패치 기록이 규칙으로 안 찾아질 때: '사이노 명의 자리에 달 감전 반응이 추가된 변경 알려줘'

검색은 하이브리드(2-1): 글자 2-gram BM25 + snowflake 벡터를 합칠 수 있다 (결합 방식은 GBA_FUSION, 기본은 BM25만).
임베딩 파일(data/embeddings/doc__Snowflake__all.npy, .jsonl)이 없으면 BM25만 쓴다.
라우터가 넘긴 문서 종류·캐릭터·버전으로 먼저 거르고(메타데이터 필터) 그 안에서 점수를 매긴다. 반환 형식:
  [{'kind', 'title', 'text', 'doc_id', 'data'(문서 메타데이터), 'score'(BM25), 'vector_score'(코사인 또는 None)}]
"""
import json
import math
import os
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
# 하이브리드(2-1): BM25 점수가 기준 아래여도 1등 문서의 벡터 점수(코사인)가 이 값 이상이면 충분한 근거로 본다
# (벡터로만 찾은 문서는 BM25 점수가 0이라 BM25 기준만 보면 항상 거절된다).
# None = 벡터 기준을 쓰지 않음. 임베딩이 있는 환경에서 insufficient_check --vector로 재서 정한다.
DOC_MIN_VECTOR = None
FUSION_METHODS = ("weighted", "rrf", "bm25", "vector")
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


def judge_evidence(question, evidence, min_score=DOC_MIN_SCORE, min_vector=None):
    """설명 질문의 근거가 충분한지 -> (충분한지, 이유, 근거). 이유: '' / '점수' / '수치'.
    점수: 1등 문서의 BM25 점수가 min_score 이상이거나, 벡터 점수가 min_vector 이상이면 통과
    (min_vector를 안 주면 DOC_MIN_VECTOR, 그것도 None이면 BM25 점수만 본다).
    질문에 수치가 있으면 그 수치가 모두 들어 있는 문서를 1등으로 올린다 (근거 안에 없으면 근거 부족).
    예) 'HP가 60% 미만일 때 ... 회복하는 특성은?': 1등 데히야에는 60%가 없고 2등 라이오슬리에 있다 -> 라이오슬리를 1등으로"""
    if min_vector is None:
        min_vector = DOC_MIN_VECTOR
    if not evidence or not _enough(evidence[0], min_score, min_vector):
        return False, "점수", []
    numbers = QUESTION_NUMBER_RE.findall(question)
    if numbers:
        hit = next((e for e in evidence if _has_numbers(e, numbers)), None)
        if hit is None:
            return False, "수치", []
        evidence = [hit] + [e for e in evidence if e is not hit]
    return True, "", evidence


def _enough(doc, min_score, min_vector):
    if doc.get("score", 0) >= min_score:
        return True
    v = doc.get("vector_score")
    return min_vector is not None and v is not None and v >= min_vector


def normalize(results):
    if len(results) == 0:
        return []

    scores = []
    for d_id, s in results:
        scores.append(s)
    max_score = max(scores)
    min_score = min(scores)

    if max_score == min_score:
        return [(d_id, 1.0) for d_id, s in results]

    result = []
    for d_id, s in results:
        n = (s - min_score) / (max_score - min_score)
        result.append((d_id, n))
    return result


def weighted_sum(keyword_norm, vector_norm, keyword_weight=0.7, vector_weight=0.3):
    # 키워드 0.7 / 벡터 0.3: DEV에서 BM25가 강해서 키워드 쪽을 크게 둠 (최종값은 회의에서 결정)
    score_by_item = {}
    # doc_id별로 점수를 더하기 위한 딕셔너리

    # 키워드와 벡터를 각각 나눠서 가중치를 계산(각각에 곱해지는 가중치가 다르기 때문에)
    for item, norm_score in keyword_norm:
        weighted_score = keyword_weight * norm_score
        if item not in score_by_item:
            score_by_item[item] = weighted_score
        else:
            score_by_item[item] = score_by_item[item] + weighted_score

    for item, norm_score in vector_norm:
        weighted_score = vector_weight * norm_score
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


def fusion_settings():
    """결합 방식 설정 -> (방식, 키워드 가중치). 환경 변수로 바꾼다 (코드 수정 없이 비교하려고).
    GBA_FUSION: bm25(BM25만, 기본) / weighted(가중합) / rrf / vector(벡터만)
    기본값 bm25: search_v1-dev 100문항에서 BM25 단독 Hit@1 84로 가장 높고 가장 빠르다 (12/21, docs/search_eval.md 14번).
    search_v2(돌려 말하는 질문)로 다시 재서 바꿀 수 있다.
    GBA_KEYWORD_WEIGHT: 가중합의 키워드 가중치 (기본 0.7, 벡터는 1 - 이 값)"""
    method = os.environ.get("GBA_FUSION", "bm25").strip().lower()
    if method not in FUSION_METHODS:
        raise ValueError(f"GBA_FUSION은 {', '.join(FUSION_METHODS)} 중 하나여야 합니다: {method}")
    weight = float(os.environ.get("GBA_KEYWORD_WEIGHT", "0.7"))
    return method, weight


def vector_scores(question, doc_ids):
    """문서별 벡터 점수(코사인) -> {doc_id: 점수}. 임베딩 파일이 없으면 None.
    임베딩 파일에 없는 문서(문서를 늘린 뒤 임베딩을 다시 안 만든 경우)는 빼고 돌려준다."""
    vec = load_vectors()
    if vec is None:
        return None
    embedder, vectors, vec_ids = vec
    q = embedder.encode([question], convert_to_numpy=True, normalize_embeddings=True, prompt_name="query").astype("float32")[0]
    all_scores = vectors @ q
    pos = _vector_positions(tuple(vec_ids))
    return {d: float(all_scores[pos[d]]) for d in doc_ids if d in pos}


@lru_cache(maxsize=2)
def _vector_positions(vec_ids):
    return {d: j for j, d in enumerate(vec_ids)}


def fuse(b_res, v_scores, method, keyword_weight):
    """BM25 결과 [(doc_id, 점수)]와 벡터 점수 {doc_id: 점수}를 합쳐 doc_id 순서를 돌려준다."""
    v_res = sorted(v_scores.items(), key=lambda pair: pair[1], reverse=True)
    if method == "vector":
        return [d for d, _ in v_res]
    if method == "rrf":
        merged = rrf([[d for d, _ in b_res], [d for d, _ in v_res]])
    else:
        merged = weighted_sum(normalize(b_res), normalize(v_res), keyword_weight, 1 - keyword_weight)
    return [d for d, _ in merged]

def rerank_settings():
    """리랭커 설정 -> (켤지 말지, 모델 이름, 후보 문서 수). 환경 변수로 바꾼다."""
    enabled = os.environ.get("GBA_RERANK", "off")
    model_name = os.environ.get("GBA_RERANK_MODEL", "dragonkue/bge-reranker-v2-m3-ko")
    top_n = int(os.environ.get("GBA_RERANK_TOP_N", "10"))
    return (enabled, model_name, top_n)


@lru_cache(maxsize=1)    # 불러온 모델은 기억해 두고 다시 씀
def load_reranker(model_name):
    """모델 이름 -> 리랭커 모델."""
    from sentence_transformers import CrossEncoder    # 리랭커를 켰을 때만 불러옴
    reranker = CrossEncoder(model_name)
    return reranker


def rerank(reranker, question, order, docs):
    """후보 문서를 질문과 같이 다시 채점 -> [(문서 번호, 리랭커 점수)] 점수 높은 순."""
    pairs = []
    for i in order:
        doc = docs[i]
        text = doc["title"] + " " + doc["text"]
        pairs.append((question, text))
    scores = reranker.predict(pairs)
    scored = zip(order, scores)
    return sorted(scored, key=lambda pair: pair[1], reverse=True)


def search_docs(question, kinds=DOC_KINDS, character=None, version=None, slot=None, k=DOC_TOP_K, path=None):
    """질문 -> 근거 문서 목록.
    kinds·character·version: 라우터가 정한 메타데이터 필터 (캐릭터는 metadata.name, 버전은 patch 문서의 version).
    slot: 스킬 부분('원소 폭발', '고유 특성 2'). 맞는 문서를 맨 앞에 둔다 (이름+부분으로 묻는 질문은 답이 정해져 있다).
    결합 방식은 fusion_settings() (GBA_FUSION). 임베딩 파일이 없으면 BM25만 쓴다.
    근거마다 score(BM25 점수)와 vector_score(코사인, 임베딩이 없으면 None)를 같이 넘긴다 (근거 판정에 둘 다 쓴다)."""
    index = load_index(path)
    if index is None:
        return []
    kinds = tuple(kinds or DOC_KINDS)
    candidates = [i for i, d in enumerate(index.docs)
                  if d["kind"] in kinds
                  and (character is None or d["metadata"].get("name") == character)
                  and (version is None or d["kind"] != "patch" or d["metadata"].get("version") == version)]
    first = []
    if slot:
        first = [i for i in candidates if index.docs[i]["metadata"].get("slot") == slot]
    ranked = index.search(question, k=len(candidates), candidates=candidates)
    bm25 = {i: s for i, s in ranked}
    order = [i for i, _ in ranked]
    method, keyword_weight = fusion_settings()
    v_scores = None
    if method != "bm25":
        v_scores = vector_scores(question, [index.ids[i] for i in candidates])
    if v_scores:
        num = {index.ids[i]: i for i in candidates}
        order = [num[d] for d in fuse([(index.ids[i], s) for i, s in ranked], v_scores, method, keyword_weight)]
    if not order and character:                     # '나히다 명의 자리 알려줘'처럼 낱말이 안 겹쳐도 캐릭터로 거른 문서는 있다
        order = candidates[:k]
    enabled, model_name, top_n = rerank_settings()
    rerank_scores = {}    # ★ 문서 번호 → 리랭커 점수 (리랭커를 안 돌리면 비어 있음)
def search_docs(question, kinds=DOC_KINDS, character=None, version=None, slot=None, k=DOC_TOP_K, path=None):
    """질문 -> 근거 문서 목록.
    kinds·character·version: 라우터가 정한 메타데이터 필터 (캐릭터는 metadata.name, 버전은 patch 문서의 version).
    slot: 스킬 부분('원소 폭발', '고유 특성 2'). 맞는 문서를 맨 앞에 둔다 (이름+부분으로 묻는 질문은 답이 정해져 있다).
    결합 방식은 fusion_settings() (GBA_FUSION). 임베딩 파일이 없으면 BM25만 쓴다.
    근거마다 score(BM25 점수)와 vector_score(코사인, 임베딩이 없으면 None)를 같이 넘긴다 (근거 판정에 둘 다 쓴다)."""
    index = load_index(path)
    if index is None:
        return []
    kinds = tuple(kinds or DOC_KINDS)
    candidates = [i for i, d in enumerate(index.docs)
                  if d["kind"] in kinds
                  and (character is None or d["metadata"].get("name") == character)
                  and (version is None or d["kind"] != "patch" or d["metadata"].get("version") == version)]
    first = []
    if slot:
        first = [i for i in candidates if index.docs[i]["metadata"].get("slot") == slot]
    ranked = index.search(question, k=len(candidates), candidates=candidates)
    bm25 = {i: s for i, s in ranked}
    order = [i for i, _ in ranked]
    method, keyword_weight = fusion_settings()
    v_scores = None
    if method != "bm25":
        v_scores = vector_scores(question, [index.ids[i] for i in candidates])
    if v_scores:
        num = {index.ids[i]: i for i in candidates}
        order = [num[d] for d in fuse([(index.ids[i], s) for i, s in ranked], v_scores, method, keyword_weight)]
    if not order and character:                     # '나히다 명의 자리 알려줘'처럼 낱말이 안 겹쳐도 캐릭터로 거른 문서는 있다
        order = candidates[:k]
    enabled, model_name, top_n = rerank_settings()
    rerank_scores = {}    # ★ 문서 번호 → 리랭커 점수 (리랭커를 안 돌리면 비어 있음)
    if enabled == "on" and character is None:       # 켜져 있고, 캐릭터 이름 질문이 아닐 때만 리랭커를 돌림
        reranker = load_reranker(model_name)        # 모델 불러오기
        reranked = rerank(reranker, question, order, index.docs)
        order = [i for i, _ in reranked]
        rerank_scores = dict(reranked)    # ★ 근거에 남기려고 점수 보관
    order = first + [i for i in order if i not in first]
    out = []
    for i in order[:k]:
        e = _evidence(index.docs[i], bm25.get(i, 0.0))
        e["vector_score"] = None if v_scores is None else round(v_scores.get(index.ids[i], 0.0), 4)
        e["rerank_score"] = round(float(rerank_scores[i]), 4) if i in rerank_scores else None    # ★ 리랭커 점수 (안 돌렸으면 None)
        out.append(e)
    return out
        order = [i for i, _ in reranked]
        rerank_scores = dict(reranked)    # ★ 근거에 남기려고 점수 보관
    order = first + [i for i in order if i not in first]
    out = []
    for i in order[:k]:
        e = _evidence(index.docs[i], bm25.get(i, 0.0))
        e["vector_score"] = None if v_scores is None else round(v_scores.get(index.ids[i], 0.0), 4)
        e["rerank_score"] = round(float(rerank_scores[i]), 4) if i in rerank_scores else None    # ★ 리랭커 점수 (안 돌렸으면 None)
        out.append(e)
    return out
