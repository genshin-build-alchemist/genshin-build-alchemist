"""여러 대상·항목 질문 나누기 테스트. 실행: python3 -m unittest tests.test_multi -v"""
import csv
import json
import unittest
from pathlib import Path

from core.followup import rewrite_followup
from core.kb import load_kb
from core.multi import split_question
from core.pipeline import Chatbot
from core.router import Router

KB = load_kb()
ROUTER = Router(KB)
BOT = Chatbot(KB)
EVAL = Path(__file__).resolve().parent.parent / "data" / "eval"


def split(text):
    return split_question(ROUTER, text)[0]


class SplitTest(unittest.TestCase):
    def test_characters(self):
        self.assertEqual(split("카즈하랑 벤티 원소 뭐야?"), ["카즈하 원소 뭐야?", "벤티 원소 뭐야?"])
        self.assertEqual(split("야에 미코와 라이덴 쇼군 명의 자리"), ["야에 미코 명의 자리", "라이덴 쇼군 명의 자리"])
        self.assertEqual(split("7.0 카즈하, 사유 바뀐 거"), ["7.0 카즈하 바뀐 거", "7.0 사유 바뀐 거"])

    def test_items(self):
        self.assertEqual(split("푸리나 무기 추천이랑 돌파 재료 알려줘"), ["푸리나 무기 추천", "푸리나 돌파 재료 알려줘"])
        self.assertEqual(split("나히다 원소 폭발이랑 명의 자리 알려줘"), ["나히다 원소 폭발", "나히다 명의 자리 알려줘"])
        self.assertEqual(split("카즈하 원소랑 벤티 무기 알려줘"), ["카즈하 원소", "벤티 무기 알려줘"])

    def test_recommend_applies_to_both(self):
        self.assertEqual(split("나히다 무기랑 성유물 추천해줘"), ["나히다 무기 추천해줘", "나히다 성유물 추천해줘"])
        answer = BOT.ask("나히다 무기랑 성유물 추천해줘")["answer"]
        self.assertIn("떠오르는 천일 밤의 꿈", answer)
        self.assertIn("숲의 기억", answer)

    def test_not_split(self):
        for q in ("카즈하랑 잘 맞는 캐릭터 누구야?", "카즈하 돌파 재료랑 특성 재료", "나히다랑 나히다 원소",
                  "카즈하랑 벤티 생일", "활이랑 법구 돌파할 때 모라를 절반만 쓰게 해 주는 특성 뭐야?", "카즈하, 원소 뭐야?"):
            self.assertIsNone(split(q), q)

    def test_limit(self):
        parts, left = split_question(ROUTER, "푸리나, 나히다, 카즈하, 벤티 원소")
        self.assertEqual((len(parts), left), (3, ["벤티"]))

    def test_existing_questions_are_not_split(self):
        # 하나만 묻는 기존 평가 질문은 하나도 나누지 않는다
        with open(EVAL / "style_questions_dev.csv", encoding="utf-8-sig", newline="") as f:
            questions = [r["question"] for r in csv.DictReader(f)]
        for name in ("questions_info_v2.json", "search_questions_dev.json", "search_questions_v2_dev.json", "insufficient_questions.json"):
            questions += [q["question"] for q in json.loads((EVAL / name).read_text(encoding="utf-8"))["questions"]]
        self.assertEqual([q for q in questions if split(q)], [])


class AnswerTest(unittest.TestCase):
    def test_answers_are_merged(self):
        r = BOT.ask("카즈하랑 벤티 무기 뭐야?")
        self.assertEqual((r["question"], r["search_question"]), ("카즈하랑 벤티 무기 뭐야?",) * 2)
        self.assertEqual((r["route"], r["answer"]), ("lookup", ["한손검", "활"]))
        self.assertEqual([e["doc_id"] for e in r["evidence"]], ["character:kaedeharakazuha", "character:venti"])
        self.assertIn("벤티는 활을 써요.", r["message"])
        self.assertNotIn("따로 물어봐", r["message"])

    def test_part_without_evidence_is_told(self):
        # 한쪽만 답이 있으면 있는 쪽은 답하고 없는 쪽은 없다고 말한다
        r = BOT.ask("7.0 카즈하랑 나히다 바뀐 거")
        self.assertTrue(r["found"])
        self.assertIn("나히다의 변경 기록을 데이터에서 찾지 못했어요", r["message"])

    def test_answered_by_model_if_any_part_is(self):
        one, two = BOT.ask("나히다 원소"), {**BOT.ask("나히다 명의 자리"), "answered_by": "model"}
        self.assertEqual(BOT._merge("q", "q", [one, two], [])["answered_by"], "model")
        self.assertEqual(BOT._merge("q", "q", [one, one], [])["answered_by"], "data")

    def test_followup_keeps_both(self):
        def rw(previous, question):
            return rewrite_followup(ROUTER, previous, question).question
        self.assertEqual(rw("카즈하랑 벤티 원소 뭐야?", "무기는?"), "카즈하랑 벤티 무기는?")
        self.assertEqual(rw("카즈하랑 벤티 원소 뭐야?", "벤티는?"), "벤티 원소 뭐야?")
        self.assertEqual(rw("카즈하랑 벤티 원소 뭐야?", "카즈하는?"), "카즈하 원소 뭐야?")
        self.assertEqual(rw("나히다 원소 알려줘", "카즈하랑 벤티는?"), "카즈하랑 벤티 원소 알려줘")


if __name__ == "__main__":
    unittest.main()
