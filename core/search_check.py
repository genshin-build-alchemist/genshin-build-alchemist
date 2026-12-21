"""서비스 검색 점검 (심화 2단계): 검색 평가셋 질문을 챗봇 그대로(라우터 -> 근거 검색) 돌려 정답 문서를 근거로 찾았는지 본다.
모델은 부르지 않는다 (근거만 본다). 후속 문항은 previous를 같이 넣는다 (/ask와 같다).

  Hit@1 : 근거 1번이 정답 문서
  근거 포함 : 근거 목록 안에 정답 문서가 있음 (모델이 볼 수 있음)
  엉뚱한 근거 : 근거는 있는데 정답 문서가 없음 (근거 대조로 못 잡는다 -> 하이브리드 근거 판정이 맡을 몫)

실행
  python3 -m core.search_check data/eval/search_questions_dev.json          # 조정은 DEV로만
  python3 -m core.search_check data/eval/search_questions_dev.json --show   # 틀린 문항 보기
  GBA_FUSION=rrf python3 -m core.search_check data/eval/search_questions_dev.json   # 결합 방식 바꿔 보기
    GBA_FUSION: bm25(기본) / weighted / rrf / vector, GBA_KEYWORD_WEIGHT: 가중합 키워드 가중치 (기본 0.7)
평가용(search_questions_eval.json)은 마지막 비교 때 한 번만 (docs/search_eval.md).
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from core.doc_search import fusion_settings, load_vectors
from core.kb import load_kb
from core.pipeline import Chatbot


def check(questions, bot):
    rows = []
    for q in questions:
        r = bot.ask(q["question"], previous=q.get("previous"))
        ids = [e.get("doc_id") for e in r["evidence"]]
        gold = set(q["gold_docs"])
        status = "hit1" if ids[:1] and ids[0] in gold else ("in" if gold & set(ids) else ("wrong" if ids else "none"))
        rows.append({"id": q["id"], "kind": q["kind"], "qtype": q["qtype"], "route": r["route"], "status": status,
                     "question": q["question"], "search_question": r.get("search_question"), "top": ids[:3]})
    return rows


def summary(rows, key):
    out = defaultdict(Counter)
    for r in rows:
        out[r[key]][r["status"]] += 1
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)
    data = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    rows = check(data["questions"], Chatbot(load_kb()))

    def line(name, c):
        n = sum(c.values())
        return (f"{name:14} {n:4}  Hit@1 {c['hit1'] / n:6.1%}  근거 포함 {(c['hit1'] + c['in']) / n:6.1%}  "
                f"엉뚱한 근거 {c['wrong']:3}  근거 없음 {c['none']:3}")

    total = Counter(r["status"] for r in rows)
    print(f"{data.get('dataset_version', '')} {len(rows)}문항 (라우터 + 서비스 검색, 모델 없음)")
    method, weight = fusion_settings()
    vectors = method != "bm25" and load_vectors() is not None
    print(f"doc 경로 결합 방식: {method}" + (f" (키워드 {weight:g} / 벡터 {1 - weight:g})" if method == "weighted" else "")
          + (", 임베딩 안 씀" if method == "bm25" else f", 임베딩 {'불러옴' if vectors else '없음 -> BM25만'}"))
    print(line("전체", total))
    for key, title in (("kind", "정답 문서 종류별"), ("qtype", "유형별"), ("route", "경로별")):
        print(f"\n[{title}]")
        for name, c in sorted(summary(rows, key).items()):
            print(line(name, c))
    if args.show:
        print("\n[틀린 문항]")
        for r in rows:
            if r["status"] not in ("hit1",):
                print(f"{r['id']:10} {r['route']:7} {r['status']:5} {r['search_question']} -> {r['top']}")


if __name__ == "__main__":
    main()
