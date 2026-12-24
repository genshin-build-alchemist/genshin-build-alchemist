"""라우터 평가셋 채점 테스트. 실행: python3 -m unittest tests.test_route_eval -v

여기 질문은 채점 코드를 확인하는 예시라 평가셋(route_v1)에는 넣지 않는다."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from core.kb import load_kb
from core.route_eval import compare, main, read_questions, score_question, summarize, validate
from core.router import Router

ROUTER = Router(load_kb())
HEADER = "번호,유형,앞 질문,질문,정답 경로,대상,확인\n"


def q(question, routes, targets=(), previous="", kind="돌려 말하기", id="t-1"):
    return {"id": id, "type": kind, "previous": previous, "question": question,
            "routes": list(routes), "targets": list(targets)}


class ScoreTest(unittest.TestCase):
    def test_route_and_target(self):
        r = score_question(ROUTER, q("카즈하 원소 뭐야?", ["lookup"], ["카즈하"]))
        self.assertEqual((r["route_ok"], r["target_ok"], r["ok"]), (True, True, True))
        r = score_question(ROUTER, q("카즈하 원소 뭐야?", ["lookup"], ["벤티"]))
        self.assertEqual((r["route_ok"], r["target_ok"], r["ok"]), (True, False, False))
        r = score_question(ROUTER, q("카즈하 원소 뭐야?", ["doc"]))
        self.assertEqual((r["route_ok"], r["target_ok"], r["ok"]), (False, None, False))

    def test_either_route_is_accepted(self):
        self.assertTrue(score_question(ROUTER, q("나히다 원소 폭발 알려줘", ["info", "doc"], ["나히다"]))["ok"])

    def test_filter_target_is_conditions(self):
        r = score_question(ROUTER, q("4성만", ["filter"], ["몬드 4성"], previous="몬드 출신 5성", kind="앞 대화"))
        self.assertTrue(r["ok"], r)
        self.assertFalse(score_question(ROUTER, q("몬드 출신 5성", ["filter"], ["몬드 4성"]))["ok"])

    def test_previous_is_rewritten(self):
        r = score_question(ROUTER, q("그럼 카치나는?", ["doc"], ["카치나"], previous="푸리나 명의 자리 알려줘", kind="앞 대화"))
        self.assertEqual((r["ok"], r["search_question"]), (True, "카치나 명의 자리 알려줘"))

    def test_no_target_catches_carried_name(self):
        # 앞 질문의 캐릭터가 붙으면 틀림: '없음'이라고 적은 문항만
        self.assertTrue(score_question(ROUTER, q("4성 활 캐릭터 누구 있어?", ["filter"], ["4성 활"]))["ok"])
        self.assertFalse(score_question(ROUTER, q("카즈하 원소 뭐야?", ["lookup"], ["없음"]))["target_ok"])

    def test_multi_counts_only_when_all_handled(self):
        kind = "여러 대상·항목"
        rows = [score_question(ROUTER, q("카즈하랑 벤티 원소 뭐야?", ["lookup"], ["카즈하", "벤티"], kind=kind)),
                score_question(ROUTER, q("푸리나 무기 추천이랑 돌파 재료 알려줘", ["build", "info"], ["푸리나"], kind=kind)),
                score_question(ROUTER, q("벤티 말고 카즈하 원소 뭐야?", ["lookup"], ["카즈하", "벤티"], kind=kind))]
        s = summarize(rows)
        self.assertEqual([r["ok"] for r in rows], [True, True, True])
        self.assertEqual([r["all_ok"] for r in rows], [True, True, False])     # 마지막은 하나만 답했다
        self.assertEqual((s["multi_all"], s["multi_n"]), (2, 3))

    def test_compare(self):
        a = [{"id": "1", "ok": True}, {"id": "2", "ok": False}, {"id": "3", "ok": True}]
        b = [{"id": "1", "ok": False}, {"id": "2", "ok": True}, {"id": "4", "ok": True}]
        better, worse = compare(a, b)
        self.assertEqual(([r["id"] for r in better], [r["id"] for r in worse]), (["2"], ["1"]))


class FileTest(unittest.TestCase):
    def write(self, folder, body, header=HEADER):
        path = Path(folder) / "sheet.csv"
        path.write_text("\ufeff" + header + body, encoding="utf-8")
        return path

    def test_sheet_csv_to_json(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.write(d, 'dev-01,여러 대상·항목,,카즈하랑 벤티 원소 뭐야?,lookup,"카즈하, 벤티",TRUE\n'
                                 'dev-02,돌려 말하기,,,,,FALSE\n')      # 아직 안 쓴 줄
            rows = read_questions(path)
            self.assertEqual([(r["id"], r["routes"], r["targets"]) for r in rows], [("dev-01", ["lookup"], ["카즈하", "벤티"])])
            out, saved = Path(d) / "route_questions_dev.json", Path(d) / "sub" / "before.json"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(path), "--to-json", str(out), "--save", str(saved)]), 0)
                self.assertEqual(main([str(out), "--show", "--compare", str(saved)]), 0)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["dataset_version"], "route_v1-dev")
            self.assertEqual(read_questions(out), rows)

    def test_missing_column(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                read_questions(self.write(d, "a,b\n", header="번호,질문\n"))

    def test_validate(self):
        good = q("카즈하 원소 뭐야?", ["lookup"], ["카즈하"])
        self.assertEqual(validate([good], ROUTER), [])
        bad = [q("카즈하 원소 뭐야?", ["lookupp"], ["카즈핳"], id="b-1"), q("무기는?", [], kind="앞 대화", id="b-2"),
               q("카즈하 원소 뭐야?", ["lookup"], kind="기타", id="b-1")]
        text = "\n".join(validate(bad, ROUTER, used={("", "무기는?")}))
        for word in ("모르는 경로", "찾지 못함", "정답 경로가 비어", "앞 질문이 비어", "모르는 유형", "번호가 없거나", "두 번", "기존 검색 평가셋"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
