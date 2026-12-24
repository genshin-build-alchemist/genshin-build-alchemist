"""라우터 평가셋(route_v1) 채점: 질문이 맞는 경로와 대상으로 가는지만 본다. 모델·임베딩 없이 몇 초면 끝난다.

입력: 작성 시트에서 내려받은 CSV, 또는 그 CSV를 바꾼 JSON
  시트 칸: 번호, 유형, 앞 질문, 질문, 정답 경로, 대상, 확인
  정답 경로 : lookup filter build doc info item patch unknown. 둘 다 맞으면 쉼표로 ('doc, info')
              '여러 대상·항목' 유형은 답해야 하는 경로를 모두 ('build, info')
  대상      : 이름은 별명도 된다 ('카즈하'). 여러 명은 쉼표로. filter는 조건을 그대로 ('몬드 4성')
              빈칸 = 대상을 채점하지 않음, '없음' = 대상이 잡히면 틀림 (앞 질문의 캐릭터가 잘못 붙는지 볼 때)

점수
  경로      : 라우터가 고른 경로가 정답 경로 중 하나
  대상      : 라우터가 잡은 이름(조건)이 정답 대상 중 하나 (대상을 적은 문항만)
  경로+대상 : 둘 다 맞음 <- 라우터를 고치기 전후로 비교하는 주 지표
  모두 처리 : '여러 대상·항목'에서 정답 경로와 대상을 전부 처리함 (core/multi.py가 나눠서 답한 것)

실행
  python3 -m core.route_eval 시트.csv --to-json data/eval/route_questions_dev.json   # 시트 -> JSON (형식 검사 포함)
  python3 -m core.route_eval data/eval/route_questions_dev.json --show               # 채점, 틀린 문항 보기
  python3 -m core.route_eval data/eval/route_questions_dev.json --save results/route_before.json
  python3 -m core.route_eval data/eval/route_questions_dev.json --compare results/route_before.json  # 고친 뒤 비교
라우터 조정은 개발용(dev)으로만 한다. 평가용(eval)은 다 고친 뒤 한 번만 돌린다.
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from core.followup import find_subject, rewrite_followup
from core.kb import DATA_DIR, load_kb
from core.multi import split_question
from core.route_decide import decide
from core.router import ROUTES, Router

MULTI_TYPE = "여러 대상·항목"
TYPES = ("이름이 섞인 설명", "돌려 말하기", "앞 대화", MULTI_TYPE, "데이터에 없음")
NO_TARGET = "없음"
COLUMNS = {"번호": "id", "유형": "type", "앞 질문": "previous", "질문": "question", "정답 경로": "routes", "대상": "targets"}
USED_FILES = ("search_questions_dev.json", "search_questions_eval.json", "search_questions_v2_dev.json")


def split_list(value):
    """'doc, info' -> ['doc', 'info']. 이미 목록이면 그대로."""
    parts = value if isinstance(value, (list, tuple)) else re.split(r"[,，\n]", str(value or ""))
    return [str(p).strip() for p in parts if str(p).strip()]


def read_questions(path):
    """CSV(시트) 또는 JSON -> 문항 목록. 질문이 빈 줄은 아직 안 쓴 칸이라 건너뛴다."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        rows = json.loads(path.read_text(encoding="utf-8"))["questions"]
    else:
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"CSV에 없는 칸: {', '.join(missing)}")
            rows = [{key: r.get(col) for col, key in COLUMNS.items()} for r in reader]
    out = []
    for r in rows:
        if not str(r.get("question") or "").strip():
            continue
        q = {k: str(r.get(k) or "").strip() for k in ("id", "type", "previous", "question")}
        q["routes"], q["targets"] = split_list(r.get("routes")), split_list(r.get("targets"))
        out.append(q)
    return out


def used_questions(eval_dir=None):
    """기존 검색 평가셋의 질문 (새 평가셋과 겹치면 안 된다)."""
    out = set()
    for name in USED_FILES:
        path = Path(eval_dir or DATA_DIR / "eval") / name
        if path.exists():
            out |= {_key(q) for q in json.loads(path.read_text(encoding="utf-8"))["questions"]}
    return out


def _key(q):
    return tuple(re.sub(r"\s", "", str(q.get(k) or "")) for k in ("previous", "question"))


def validate(questions, router, used=()):
    """형식 오류 목록. 비어 있으면 채점할 수 있다."""
    errors, ids, seen = [], Counter(q["id"] for q in questions), Counter(_key(q) for q in questions)
    for q in questions:
        where = f"{q['id'] or '(번호 없음)'} '{q['question']}'"
        if not q["id"] or ids[q["id"]] > 1:
            errors.append(f"{where}: 번호가 없거나 겹침")
        if q["type"] not in TYPES:
            errors.append(f"{where}: 모르는 유형 '{q['type']}'")
        if not q["routes"]:
            errors.append(f"{where}: 정답 경로가 비어 있음")
        for r in q["routes"]:
            if r not in ROUTES:
                errors.append(f"{where}: 모르는 경로 '{r}'")
        if q["type"] == "앞 대화" and not q["previous"]:
            errors.append(f"{where}: '앞 대화' 유형인데 앞 질문이 비어 있음")
        for t in q["targets"]:
            if t != NO_TARGET and not target_key(router, t):
                errors.append(f"{where}: 대상 '{t}'을(를) 데이터에서 찾지 못함")
        if seen[_key(q)] > 1:
            errors.append(f"{where}: 같은 질문이 두 번 있음")
        if _key(q) in used:
            errors.append(f"{where}: 기존 검색 평가셋에 있는 질문")
    return errors


def target_key(router, text):
    """정답 대상 -> 비교용 값. 이름은 정식 이름, 조건은 (항목, 값) 묶음. 못 찾으면 None."""
    name, _ = find_subject(router, text)
    if name:
        return name
    conds = router.find_conditions(text)
    return frozenset(conds.items()) if conds else None


def routed_target(rr):
    """라우터가 잡은 대상 (없으면 None)."""
    if rr.route == "filter":
        return frozenset(rr.conditions.items())
    return rr.character or rr.item or rr.info_name


def score_question(router, q):
    """문항 1개 -> 결과 dict. 앞 질문이 있으면 서비스와 같이 다시 쓴 질문으로 라우터에 넣는다."""
    text = rewrite_followup(router, q["previous"], q["question"]).question if q["previous"] else q["question"]
    parts = split_question(router, text)[0] or [text]
    routed = [decide(router, router.route(p)) for p in parts]        # 서비스(core/pipeline.py)와 같은 순서
    want = [None if t == NO_TARGET else target_key(router, t) for t in q["targets"]]
    # 나눠서 답하는 질문은 나눈 조각이 모두 정답이어야 맞음 (엉뚱한 조각이 끼면 틀림)
    rr = next((r for r in routed if r.route not in q["routes"] or (want and routed_target(r) not in want)), routed[0])
    got = routed_target(rr)
    route_ok = rr.route in q["routes"]
    target_ok = (got in want) if q["targets"] else None
    covers_all = set(q["routes"]) <= {r.route for r in routed} and set(want) <= {routed_target(r) for r in routed}
    return {"id": q["id"], "type": q["type"], "question": q["question"], "search_question": text,
            "want_routes": q["routes"], "want_targets": q["targets"], "route": rr.route,
            "target": ", ".join(v for _, v in sorted(got)) if isinstance(got, frozenset) else got,
            "route_ok": route_ok, "target_ok": target_ok, "ok": route_ok and target_ok is not False,
            "parts": len(parts), "all_ok": route_ok and target_ok is not False and (covers_all or not want)}


def summarize(rows):
    """결과 목록 -> 개수 요약 (전체와 유형별)."""
    def count(items):
        targeted = [r for r in items if r["target_ok"] is not None]
        return {"n": len(items), "route": sum(r["route_ok"] for r in items),
                "target": sum(r["target_ok"] for r in targeted), "target_n": len(targeted),
                "ok": sum(r["ok"] for r in items)}
    by_type = defaultdict(list)
    for r in rows:
        by_type[r["type"]].append(r)
    multi = by_type.get(MULTI_TYPE, [])
    return {"total": count(rows), "by_type": {t: count(by_type[t]) for t in TYPES if t in by_type},
            "multi_all": sum(r["all_ok"] for r in multi), "multi_n": len(multi)}


def compare(before, after):
    """전후 결과 -> (좋아진 문항, 나빠진 문항). 두 파일에 다 있는 번호만 본다."""
    old = {r["id"]: r for r in before}
    both = [(old[r["id"]], r) for r in after if r["id"] in old]
    return [a for b, a in both if a["ok"] and not b["ok"]], [a for b, a in both if b["ok"] and not a["ok"]]


def print_report(rows, show=False):
    s = summarize(rows)

    def line(name, c):
        target = f"{c['target']:3}/{c['target_n']:<3}" if c["target_n"] else "   -   "
        return f"{name:<12} {c['n']:4}  경로 {c['route']:3}/{c['n']:<3}  대상 {target}  경로+대상 {c['ok']:3}/{c['n']:<3} ({c['ok'] / c['n']:.1%})"

    print(line("전체", s["total"]))
    for name, c in s["by_type"].items():
        print(line(name, c))
    if s["multi_n"]:
        print(f"모두 처리 ('{MULTI_TYPE}'): {s['multi_all']}/{s['multi_n']}")
    pairs = Counter((" 또는 ".join(r["want_routes"]), r["route"]) for r in rows if not r["route_ok"])
    if pairs:
        print("\n[틀린 경로] 정답 -> 라우터")
        for (want, got), n in pairs.most_common():
            print(f"  {want} -> {got}: {n}")
    if show:
        print("\n[틀린 문항]")
        for r in rows:
            if not r["ok"]:
                asked = r["question"] if r["question"] == r["search_question"] else f"{r['question']} => {r['search_question']}"
                print(f"  {r['id']} [{r['type']}] {asked}\n      정답 {', '.join(r['want_routes'])} / {', '.join(r['want_targets']) or '-'}"
                      f"   라우터 {r['route']} / {r['target'] or '-'}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions", help="시트 CSV 또는 JSON")
    ap.add_argument("--show", action="store_true", help="틀린 문항 보기")
    ap.add_argument("--to-json", metavar="파일", help="형식 검사 후 JSON으로 저장")
    ap.add_argument("--save", metavar="파일", help="채점 결과 저장 (고친 뒤 --compare로 비교)")
    ap.add_argument("--compare", metavar="파일", help="저장해 둔 결과와 비교")
    args = ap.parse_args(argv)

    router = Router(load_kb())
    questions = read_questions(args.questions)
    if not questions:
        print("질문이 하나도 없습니다.")
        return 1
    errors = validate(questions, router, used_questions())
    if errors:
        print(f"형식 오류 {len(errors)}개 (고친 뒤 다시 실행):")
        for e in errors:
            print(f"  - {e}")
        return 1
    if args.to_json:
        out = Path(args.to_json)
        data = {"dataset_version": f"route_v1-{'eval' if 'eval' in out.stem else 'dev'}",
                "note": "라우터 평가셋. 형식과 점수 뜻: core/route_eval.py",
                "counts": dict(Counter(q["type"] for q in questions)), "questions": questions}
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"저장: {out} ({len(questions)}문항)\n")

    rows = [score_question(router, q) for q in questions]
    print_report(rows, args.show)
    if args.compare:
        better, worse = compare(json.loads(Path(args.compare).read_text(encoding="utf-8")), rows)
        print(f"\n[이전 결과와 비교] 좋아짐 {len(better)}, 나빠짐 {len(worse)}")
        for mark, items in (("+", better), ("-", worse)):
            for r in items:
                print(f"  {mark} {r['id']} {r['question']} -> {r['route']} / {r['target'] or '-'}")
    if args.save:
        Path(args.save).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n결과 저장: {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
