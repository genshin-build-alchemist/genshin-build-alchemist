"""근거 부족 처리 점검 (심화 2-3). 이름 없이 설명으로 묻는 문서 검색(doc) 질문에서
  - 답이 있는 질문(검색 평가셋 DEV의 설명 질문)은 그대로 답하는지
  - 답이 없는 질문(data/eval/insufficient_questions.json)은 거절하는지
를 판정 전·후, 기준 점수별로 비교한다 (모델 없음, 근거만 본다).

  답 있는 질문 : 근거 포함 = 정답 문서가 근거에 있음, Hit@1 = 1등이 정답 문서, 잘못 거절 = 근거 부족으로 답하지 않음
  답 없는 질문 : 거절 = 근거 부족으로 답하지 않음 (높을수록 좋다)

실행
  python3 -m core.insufficient_check                                       # 전후 비교 + 기준 점수별
  python3 -m core.insufficient_check --show                                # 문항별
  GBA_FUSION=weighted python3 -m core.insufficient_check --vector          # 하이브리드: 벡터 기준별 (임베딩 파일 필요)
하이브리드에서는 BM25 점수가 기준 아래여도 벡터 점수(코사인)가 기준 이상이면 답한다 (doc_search.DOC_MIN_VECTOR).
--vector 결과에서 '잘못 거절'과 '답 없는 질문 거절'을 보고 DOC_MIN_VECTOR를 정한다.
조정은 DEV로만. 평가용(search_questions_eval.json)은 마지막 비교 때 한 번만 (docs/search_eval.md).
"""
import argparse
import json
from pathlib import Path

from core.doc_search import DOC_MIN_SCORE, DOC_MIN_VECTOR, fusion_settings, judge_evidence, search_docs
from core.kb import DATA_DIR, load_kb
from core.router import Router

DEV_PATH = DATA_DIR / "eval" / "search_questions_dev.json"
NEG_PATH = DATA_DIR / "eval" / "insufficient_questions.json"
SWEEP = (0, 15, 20, 25, 30, 35)
VECTOR_SWEEP = (None, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6)


def candidates(router, questions):
    """설명 질문(doc 경로, 캐릭터 없음)만 -> [(문항, RouteResult, 검색 근거)]. 후속 문항은 뺀다 (앞 질문 영향 없이 보려고)."""
    out = []
    for q in questions:
        if q.get("previous"):
            continue
        rr = router.route(q["question"])
        if rr.route == "doc" and not rr.character:
            out.append((q, rr, search_docs(rr.question, kinds=rr.doc_kinds, slot=rr.slot)))
    return out


def judged(rr, docs, min_score, use_numbers=True, min_vector=None):
    """판정 후 근거 (거절이면 []). min_score=None이면 판정 없음 (판정 전)."""
    if min_score is None:
        return docs
    ok, why, kept = judge_evidence(rr.question if use_numbers else "", docs, min_score, min_vector)
    return kept if ok else []


def score(pos, neg, min_score, use_numbers=True, min_vector=None):
    hit1 = inside = refused_pos = 0
    for q, rr, docs in pos:
        ev = judged(rr, docs, min_score, use_numbers, min_vector)
        ids = [e["doc_id"] for e in ev]
        gold = set(q["gold_docs"])
        hit1 += bool(ids) and ids[0] in gold
        inside += bool(gold & set(ids))
        refused_pos += not ev
    refused_neg = sum(not judged(rr, docs, min_score, use_numbers, min_vector) for _, rr, docs in neg)
    return hit1, inside, refused_pos, refused_neg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--vector", action="store_true", help="벡터 기준별 비교 (임베딩 파일이 있을 때)")
    args = ap.parse_args(argv)
    method, weight = fusion_settings()
    router = Router(load_kb())
    pos = candidates(router, json.loads(DEV_PATH.read_text(encoding="utf-8"))["questions"])
    neg_all = json.loads(NEG_PATH.read_text(encoding="utf-8"))["questions"]
    neg = candidates(router, neg_all)
    print(f"답 있는 설명 질문 {len(pos)}개 (search_v1-dev), 답 없는 질문 {len(neg)}/{len(neg_all)}개 (insufficient_v1, doc 경로로 간 것)")
    has_vector = any(d.get("vector_score") is not None for _, _, docs in pos for d in docs)
    print(f"결합 방식 {method} (키워드 {weight:g}), 벡터 점수 {'있음' if has_vector else '없음 (BM25만)'}, "
          f"벡터 기준 DOC_MIN_VECTOR={DOC_MIN_VECTOR}")
    print(f"{'':22} {'Hit@1':>6} {'근거 포함':>8} {'잘못 거절':>8} {'답 없는 질문 거절':>14}")

    def row(name, r):
        print(f"{name:22} {r[0]:4}/{len(pos)} {r[1]:6}/{len(pos)} {r[2]:6}/{len(pos)} {r[3]:12}/{len(neg)}")

    row("판정 전", score(pos, neg, None))
    row(f"점수만 (기준 {DOC_MIN_SCORE:g})", score(pos, neg, DOC_MIN_SCORE, use_numbers=False))
    row(f"점수 + 수치 (기준 {DOC_MIN_SCORE:g})", score(pos, neg, DOC_MIN_SCORE))
    print("\n[기준 점수별, 점수 + 수치]")
    for t in SWEEP:
        row(f"기준 {t}", score(pos, neg, t))
    if args.vector:
        if not has_vector:
            print("\n[벡터 기준별] 벡터 점수가 없습니다. data/embeddings/에 임베딩 파일을 두고 GBA_FUSION을 bm25가 아닌 값으로 돌리세요.")
        else:
            print(f"\n[벡터 기준별, BM25 기준 {DOC_MIN_SCORE:g} + 수치 고정. 없음 = BM25만]")
            for v in VECTOR_SWEEP:
                row(f"벡터 {'없음' if v is None else v}", score(pos, neg, DOC_MIN_SCORE, min_vector=v))
    if args.show:
        print("\n[문항별: 1등 BM25 점수, 벡터 점수, 판정]")
        for title, rows in (("답 있는 질문", pos), ("답 없는 질문", neg)):
            print(f"  {title}")
            for q, rr, docs in rows:
                ok, why, kept = judge_evidence(rr.question, docs)
                vs = docs[0].get("vector_score") if docs else None
                top = (f"{docs[0]['doc_id']} {docs[0]['score']:.1f}" + ("" if vs is None else f" v{vs:.3f}")) if docs else "-"
                print(f"    {'답함' if ok else '거절(' + why + ')':8} {top:50} {q['question']}")


if __name__ == "__main__":
    main()
