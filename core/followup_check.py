"""후속 질문 다시 쓰기 점검 (심화 2-2). 검색 평가셋의 후속 문항으로 '앞+지금 그대로'와 '다시 쓴 질문'을 비교한다.

검색은 임시 낱말 검색(글자 2-gram BM25, 표준 라이브러리만)으로 한다. 서비스 검색(하이브리드)이 아니라
'검색 입력을 바꾸면 정답 문서가 더 위로 오는지'만 보는 대리 지표다. 하이브리드가 붙으면 그 검색으로 다시 잰다.

실행
  python3 -m core.followup_check data/eval/search_questions_dev.json        # 조정은 DEV로만
  python3 -m core.followup_check data/eval/search_questions_dev.json --show # 문항별 다시 쓴 질문 보기
평가용(search_questions_eval.json)은 마지막 비교 때 한 번만 돌린다 (docs/search_eval.md).
"""
import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

from core.followup import rewrite_followup
from core.kb import load_kb
from core.router import Router


def bigrams(text):
    t = re.sub(r"\s+", "", str(text).lower())
    return [t[i:i + 2] for i in range(len(t) - 1)]


class Bm25:
    """문서 제목 + 본문의 글자 2-gram BM25 (k1=1.2, b=0.75)."""

    def __init__(self, docs, k1=1.2, b=0.75):
        self.ids = [d["doc_id"] for d in docs]
        self.tfs = [Counter(bigrams(d["title"] + " " + d["text"])) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = sum(self.lens) / len(self.lens)
        df = Counter(g for tf in self.tfs for g in tf)
        n = len(docs)
        self.idf = {g: math.log(1 + (n - c + 0.5) / (c + 0.5)) for g, c in df.items()}
        self.k1, self.b = k1, b

    def search(self, query, k=5):
        q = Counter(bigrams(query))
        scores = []
        for i, tf in enumerate(self.tfs):
            s = 0.0
            norm = self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg)
            for g, qc in q.items():
                f = tf.get(g)
                if f:
                    s += self.idf[g] * f * (self.k1 + 1) / (f + norm)
            scores.append(s)
        top = sorted(range(len(scores)), key=lambda i: -scores[i])[:k]
        return [self.ids[i] for i in top]


def score(ranked, gold):
    rank = next((i + 1 for i, d in enumerate(ranked) if d in gold), None)
    return (rank == 1), (rank is not None), (1 / rank if rank else 0.0)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions")
    ap.add_argument("--data", default="data")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)

    data = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    items = [q for q in data["questions"] if q.get("previous")]
    kb = load_kb(Path(args.data))
    router = Router(kb)
    docs = [json.loads(l) for l in (Path(args.data) / "docs" / "documents_ko.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    bm = Bm25(docs)

    totals = {"앞+지금": [0, 0, 0.0], "다시 쓰기": [0, 0, 0.0]}
    methods = Counter()
    for q in items:
        rw = rewrite_followup(router, q["previous"], q["question"])
        methods[rw.method] += 1
        row = []
        for name, query in (("앞+지금", f"{q['previous']} {q['question']}"), ("다시 쓰기", rw.question)):
            h1, h5, rr = score(bm.search(query), set(q["gold_docs"]))
            totals[name][0] += h1
            totals[name][1] += h5
            totals[name][2] += rr
            row.append("O" if h1 else ("5" if h5 else "X"))
        if args.show:
            print(f"{q['id']:10} {rw.method:7} {'/'.join(row)}  {q['previous']} + {q['question']} -> {rw.question}")

    n = len(items)
    print(f"\n{data.get('dataset_version', '')} 후속 {n}문항 (임시 글자 BM25, 대리 지표)")
    print(f"다시 쓰기 방식: {dict(methods)}")
    print(f"{'검색 입력':10} {'Hit@1':>7} {'Hit@5':>7} {'MRR':>7}")
    for name, (h1, h5, rr) in totals.items():
        print(f"{name:10} {h1 / n:7.3f} {h5 / n:7.3f} {rr / n:7.3f}")


if __name__ == "__main__":
    main()
