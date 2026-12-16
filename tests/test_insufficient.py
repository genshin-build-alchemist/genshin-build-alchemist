"""근거 부족 처리 (심화 2-3): 이름 없는 설명 질문에서 근거가 약하면 답하지 않는다.

실행: python3 -m unittest tests.test_insufficient -v
"""
import unittest

from core.answer import LLMAnswerer
from core.doc_search import judge_evidence
from core.kb import load_kb
from core.pipeline import Chatbot

KB = load_kb()
BOT = Chatbot(KB)


class InsufficientTest(unittest.TestCase):
    def test_low_score_is_refused(self):
        calls = []
        bot = Chatbot(KB, LLMAnswerer(lambda prompt, **kw: calls.append(prompt) or "[]"))
        r = bot.ask("시간을 되돌리는 명의 자리 누구야?")        # 데이터에 없음 (BM25 1등은 파루잔 명의 자리)
        self.assertEqual((r["route"], r["found"], r["evidence"]), ("doc", False, []))
        self.assertIn("충분히 맞는 문서", r["message"])
        self.assertEqual(calls, [])                         # 근거가 없으면 모델을 부르지 않는다

    def test_missing_number_is_refused(self):
        r = BOT.ask("공격력이 300% 오르는 고유 특성 뭐야?")
        self.assertFalse(r["found"])
        self.assertIn("수치", r["message"])

    def test_number_moves_matching_doc_to_top(self):
        # 1등 데히야에는 60%가 없고 2등 라이오슬리(정답)에 있다 -> 라이오슬리를 1등으로
        r = BOT.ask("HP가 60% 미만일 때 다음 강공격이 강화되고 HP를 회복하는 특성은?")
        self.assertEqual(r["evidence"][0]["doc_id"], "talent:wriothesley:passive1")

    def test_answerable_description_kept(self):
        for q, gold in (("적에게 스칸다 씨앗을 새기는 스킬이 뭐야?", "talent:nahida:combat2"),
                        ("화염 슬라임을 던지는 츄츄족 뭐야?", "enemy:hilichurlgrenadier"),
                        ("「창의」 특성 책 나오는 비경 어디야?", "domain:domainofmasterywitticism")):
            r = BOT.ask(q)
            self.assertTrue(r["found"], q)
            self.assertIn(gold, [e["doc_id"] for e in r["evidence"]], q)

    def test_named_question_is_not_judged(self):
        # 캐릭터 이름으로 거른 질문은 답이 정해져 있어 판정하지 않는다 (점수가 낮아도 답함)
        r = BOT.ask("나히다 명의 자리 알려줘")
        self.assertEqual(r["evidence"][0]["doc_id"], "constellation:nahida")

    def test_judge_empty(self):
        self.assertEqual(judge_evidence("아무거나", []), (False, "점수", []))


if __name__ == "__main__":
    unittest.main()
