"""대화체 다시 쓰기 점검 (12/16, core/phrasing.py C). 조회·짧은 조건 답을 모델이 다시 쓴 문장이
확인을 몇 번 통과하는지, 응답 시간이 얼마나 늘었는지 잰다. 답 값(answer)은 그대로라 정답률은 바뀌지 않는다.

질문은 기본 평가셋 info_v2의 DEV 60문항(evidence_info_v2.json의 dev_ids)이다. 평가 121문항은 쓰지 않는다.

코랩 (GPU, 시연 서버와 같은 모델)
  import os; os.environ.update(GBA_ANSWERER="llm", GBA_METHOD="rag_v6")
  !python3 -m core.phrase_check --out /content/drive/MyDrive/.../results/phrase_check-<코드버전>.json
모델 없이 흐름만 확인 (가짜 모델: 문구 틀을 그대로 돌려줌)
  python3 -m core.phrase_check --fake
"""
import argparse
import json
import time
from collections import Counter
from pathlib import Path

from core.kb import DATA_DIR, load_kb
from core.phrasing import PHRASE_FILTER_MAX, PHRASE_ROUTES
from core.pipeline import Chatbot

QUESTIONS_PATH = DATA_DIR / "eval" / "questions_info_v2.json"
DEV_IDS_PATH = DATA_DIR / "eval" / "evidence_info_v2.json"


def dev_questions():
    dev = set(json.loads(DEV_IDS_PATH.read_text(encoding="utf-8"))["dev_ids"])
    return [q for q in json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))["questions"] if q["id"] in dev]


def fake_answerer():
    """모델 없이 흐름만: 값 질문은 근거 그대로, 다시 쓰기는 [기본 문장]을 그대로 돌려준다."""
    from core.answer import LLMAnswerer

    def generate(prompt, **kw):
        if "[기본 문장]" in prompt:
            return prompt.rsplit("[기본 문장]", 1)[1].split("[다시 쓴 문장]")[0].strip()
        return "[]"
    return LLMAnswerer(generate, name="fake", method="rag_v6", phrase=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fake", action="store_true", help="모델 없이 흐름만 확인")
    ap.add_argument("--out", help="결과 JSON 저장 경로")
    ap.add_argument("--show", type=int, default=8, help="통과·실패 예시를 몇 개씩 보여 줄지")
    args = ap.parse_args(argv)

    if args.fake:
        llm = fake_answerer()
    else:
        from core.llm import answerer_from_env
        llm = answerer_from_env()
        if not hasattr(llm, "phrase"):
            raise SystemExit("GBA_ANSWERER=llm 으로 실제 모델을 써야 합니다 (모의 답변기는 다시 쓰기를 하지 않음)")
    kb = load_kb()
    rows = []
    for q in dev_questions():
        llm.phrase_enabled = False
        t0 = time.perf_counter()
        base = Chatbot(kb, llm).ask(q["question"])
        t_base = time.perf_counter() - t0
        eligible = (base["found"] and base["answer"] and base["route"] in PHRASE_ROUTES
                    and len(base["answer"]) <= PHRASE_FILTER_MAX)
        row = {"id": q["id"], "question": q["question"], "route": base["route"], "template": base["message"],
               "eligible": bool(eligible), "seconds_template": round(t_base, 3)}
        if eligible:
            llm.phrase_enabled = True
            t0 = time.perf_counter()
            r = Chatbot(kb, llm).ask(q["question"])
            row.update(seconds_phrase=round(time.perf_counter() - t0, 3), phrased_by=r["phrased_by"],
                       message=r["message"], raw=llm.last_phrase_raw, check=llm.last_phrase_check or "통과",
                       answer_same=r["answer"] == base["answer"])
        rows.append(row)

    tried = [r for r in rows if r["eligible"]]
    passed = [r for r in tried if r["phrased_by"] == "model"]
    reasons = Counter(r["check"] for r in tried if r["phrased_by"] != "model")
    added = [r["seconds_phrase"] - r["seconds_template"] for r in tried]
    summary = {
        "questions": len(rows), "tried": len(tried), "passed": len(passed),
        "pass_rate": round(len(passed) / len(tried), 3) if tried else None,
        "fail_reasons": dict(reasons),
        "avg_added_seconds": round(sum(added) / len(added), 3) if added else None,
        "answer_unchanged": all(r["answer_same"] for r in tried),
        "model": getattr(llm, "name", "?"), "method": getattr(llm, "method", "?"),
    }
    print(f"info_v2 DEV {len(rows)}문항 중 다시 쓰기 대상 {len(tried)}개 (조회·조건 {PHRASE_FILTER_MAX}명 이하)")
    print(f"확인 통과 {len(passed)}/{len(tried)}  실패 이유 {dict(reasons)}")
    print(f"늘어난 응답 시간 평균 {summary['avg_added_seconds']}초  답 값 그대로: {summary['answer_unchanged']}")
    for title, group in (("통과", passed), ("실패 (문구 틀 사용)", [r for r in tried if r["phrased_by"] != "model"])):
        print(f"\n[{title}]")
        for r in group[:args.show]:
            shown = r["message"] if r["phrased_by"] == "model" else r["raw"]
            print(f"  {r['question']}\n    틀: {r['template']!r}\n    모델: {shown!r}  ({r['check']})")
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
