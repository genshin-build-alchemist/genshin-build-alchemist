"""rag_v6 (심화 2-3 근거 기반 응답 개선): 조회도 데이터 그대로 + 패치·아이템 문장 답 근거 대조.

실행: python3 -m unittest tests.test_grounding -v
"""
import unittest

from core.answer import LLMAnswerer, ground_check, grounded_sentences
from core.kb import load_kb
from core.pipeline import Chatbot
from core.retrieval import retrieve
from core.router import Router

KB = load_kb()
ROUTER = Router(KB)


def evidence(q):
    return retrieve(ROUTER.route(q), KB)


class GroundCheckTest(unittest.TestCase):
    def test_number_not_in_evidence_is_dropped(self):
        text = "\n".join(e["text"] for e in evidence("아모스의 활 효과 뭐야?"))
        self.assertEqual(ground_check("일반 공격과 강공격 피해가 12% 증가합니다.", text), (True, ""))
        self.assertEqual(ground_check("일반 공격과 강공격 피해가 50% 증가합니다.", text), (False, "숫자"))

    def test_made_up_name_dropped(self):
        # 12/17 준규님 talent-07: 근거에 없는 영어 이름을 지어냄
        text = "\n".join(e["text"] for e in evidence("감우 원소 폭발 알려줘"))
        self.assertEqual(ground_check("감우 원소 폭발은 「 crumbling skyfall」이다", text), (False, "이름"))
        self.assertEqual(ground_check("감우 원소 폭발은 「쏟아지는 천화」이다", text), (True, ""))

    def test_paraphrase_kept_and_made_up_dropped(self):
        ev = evidence("아모스의 활 효과 뭐야?")
        kept, dropped = grounded_sentences([
            "화살이 날아가는 동안 0.1초마다 피해가 8%씩 늘어납니다.",   # 말 바꿔 쓰기 -> 남긴다
            "최대 5회까지 중첩됩니다.",
            "감우나 요이미야에게 잘 어울리는 활입니다.",                  # 근거에 없는 말 -> 버린다
        ], ev)
        self.assertEqual(len(kept), 2)
        self.assertEqual([why for _, why in dropped], ["낱말"])

    def test_patch_paraphrase_kept(self):
        kept, dropped = grounded_sentences(["엠버의 일반 공격 이름이 '일반 공격·신궁'에서 '명사수'로 바뀌었습니다."],
                                           evidence("5.6에서 엠버 뭐 바뀌었어?"))
        self.assertEqual((len(kept), dropped), (1, []))


class RagV6AnswererTest(unittest.TestCase):
    def test_lookup_without_model(self):
        calls = []
        bot = Chatbot(KB, LLMAnswerer(lambda prompt, **kw: calls.append(prompt) or "[]", method="rag_v6"))
        self.assertEqual(bot.ask("별인형·남성은 어떤 무기를 써?")["answer"], ["한손검"])
        self.assertEqual(calls, [])

    def test_rag_v5_data_lookup_still_uses_model(self):
        calls = []
        bot = Chatbot(KB, LLMAnswerer(lambda prompt, **kw: calls.append(prompt) or "[]"))
        bot.ask("별인형·남성은 어떤 무기를 써?")
        self.assertEqual(len(calls), 1)                     # 기본 서비스(rag_v5_data) 재현은 그대로

    def test_made_up_sentences_fall_back_to_evidence(self):
        raw = '["아모스의 활은 공격력을 50% 올려 줍니다.", "감우에게 가장 잘 맞는 활입니다."]'
        llm = LLMAnswerer(lambda prompt, **kw: raw, method="rag_v6")
        answer = Chatbot(KB, llm).ask("아모스의 활 효과 뭐야?")["answer"]
        self.assertEqual(len(llm.last_dropped), 2)
        self.assertTrue(answer and answer[0].startswith("아모스의 활"))     # 근거 줄 대체 답

    def test_grounded_sentences_pass_through(self):
        raw = '["일반 공격과 강공격 피해가 12% 증가합니다."]'
        llm = LLMAnswerer(lambda prompt, **kw: raw, method="rag_v6")
        self.assertEqual(Chatbot(KB, llm).ask("아모스의 활 효과 뭐야?")["answer"], ["일반 공격과 강공격 피해가 12% 증가합니다."])
        self.assertEqual(llm.last_dropped, [])


if __name__ == "__main__":
    unittest.main()
