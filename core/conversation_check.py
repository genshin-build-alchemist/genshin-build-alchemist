"""연속 질문 시나리오 점검 (심화 2-2). data/eval/conversation_scenarios.json의 대화를 챗봇 그대로 돌린다 (모델 없음).

화면이 다음 턴에 previous로 무엇을 넘기는지 두 방식을 비교한다.
  raw   : 직전 사용자 질문 원문
  chain : 직전 턴의 search_question (12/15 수현님 방식. 앞에서부터 300자로 자름 = /ask previous 최대 길이)
턴 통과 = 경로(route)가 맞고, 물은 항목(field)·근거 문서(gold)·다시 쓴 질문의 낱말(contains)이 있으면 모두 맞음.

실행
  python3 -m core.conversation_check                 # 요약
  python3 -m core.conversation_check --show          # 턴별 결과
"""
import argparse
import json
from pathlib import Path

from core.kb import DATA_DIR, load_kb
from core.pipeline import Chatbot

SCENARIOS_PATH = DATA_DIR / "eval" / "conversation_scenarios.json"
PREVIOUS_MAX = 300          # api/main.py AskRequest.previous max_length


def check_turn(turn, r, rr_field):
    """턴 기대값과 응답 비교 -> 틀린 이유 목록 (비었으면 통과)."""
    why = []
    if r["route"] != turn["route"]:
        why.append(f"경로 {r['route']}")
    if turn.get("field") and rr_field != turn["field"]:
        why.append(f"항목 {rr_field}")
    ids = [e.get("doc_id") for e in r["evidence"]]
    if turn.get("no_evidence") and ids:                 # 데이터 밖 질문: 근거가 없어야 한다
        why.append("근거가 나옴")
    if turn.get("gold") and not set(turn["gold"]) & set(ids):
        why.append("근거 없음" if not ids else "근거 다름")
    extra = [w for w in turn.get("not_contains", []) if w in r["search_question"]]
    if extra:                                          # 앞 질문 낱말이 새어 들어오면 안 되는 턴
        why.append("앞 질문 낱말 " + ",".join(extra))
    missing = [w for w in turn.get("contains", []) if w not in r["search_question"]]
    if missing:
        why.append("낱말 빠짐 " + ",".join(missing))
    return why


def run(bot, scenarios, mode):
    """mode: 'raw' | 'chain' -> [(시나리오, [(턴, 응답, 틀린 이유)])]"""
    out = []
    for s in scenarios:
        previous, rows = None, []
        for turn in s["turns"]:
            r = bot.ask(turn["q"], previous=previous)
            rr = bot.router.route(r["search_question"])
            rows.append((turn, r, check_turn(turn, r, rr.asked_field)))
            previous = turn["q"] if mode == "raw" else r["search_question"][:PREVIOUS_MAX]
        out.append((s, rows))
    return out


def summary(results):
    turns = [w for _, rows in results for _, _, w in rows[1:]]            # 첫 턴은 후속 질문이 아니라 뺀다
    scen = sum(all(not w for _, _, w in rows) for _, rows in results)
    return sum(not w for w in turns), len(turns), scen, len(results)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", default=str(SCENARIOS_PATH))
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)
    data = json.loads(Path(args.scenarios).read_text(encoding="utf-8"))
    bot = Chatbot(load_kb())
    print(f"{data['dataset_version']} 시나리오 {len(data['scenarios'])}개 (라우터 + 근거 검색, 모델 없음)")
    print(f"{'previous':8} {'후속 턴 통과':>12} {'시나리오 전체 통과':>16}")
    for mode in ("raw", "chain"):
        results = run(bot, data["scenarios"], mode)
        ok, n, sok, sn = summary(results)
        print(f"{mode:8} {ok:5}/{n:<3} ({ok / n:5.1%})   {sok:3}/{sn}")
        if args.show:
            for s, rows in results:
                print(f"  [{s['id']}] {s['title']}")
                for i, (turn, r, why) in enumerate(rows):
                    mark = "O" if not why else "X " + " / ".join(why)
                    print(f"    {i + 1}. {turn['q']} -> {r['search_question']} ({r['route']}) {mark}")


if __name__ == "__main__":
    main()
