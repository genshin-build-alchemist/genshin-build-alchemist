"""answered_by (12/16 수현님): 답이 근거 그대로('data')인지 모델이 쓴 문장('model')인지. 화면의 📋 데이터 / 💬 모델 배지.

실행: python3 -m unittest tests.test_answered_by -v
"""
import unittest

from core.answer import LLMAnswerer
from core.kb import load_kb
from core.pipeline import Chatbot

KB = load_kb()


def ask(q, raw="[]", method="rag_v5_data", previous=None):
    return Chatbot(KB, LLMAnswerer(lambda prompt, **kw: raw, method=method)).ask(q, previous=previous)


class AnsweredByTest(unittest.TestCase):
    def test_same_patch_route_can_be_either(self):
        # 수현님 예시: 같은 patch 경로라도 신규 목록은 데이터, 변경 요약은 모델
        self.assertEqual(ask("7.2에서 새로 추가된 캐릭터는?")["answered_by"], "data")
        r = ask("5.6에서 엠버 뭐 바뀌었어?", raw='["엠버 일반 공격 이름이 명사수로 바뀌었다"]')
        self.assertEqual((r["route"], r["answered_by"]), ("patch", "model"))

    def test_phrased_by_follows_model_sentences(self):
        # 모델이 쓴 패치 요약은 문장도 모델 (조회는 값만 모델이 골라도 문장은 문구 틀)
        r = ask("5.6에서 엠버 뭐 바뀌었어?", raw='["엠버 일반 공격 이름이 명사수로 바뀌었다"]')
        self.assertEqual((r["answered_by"], r["phrased_by"]), ("model", "model"))
        r = ask("5.6에서 엠버 뭐 바뀌었어?", raw="[]")
        self.assertEqual((r["answered_by"], r["phrased_by"]), ("data", "template"))
        r = ask("나히다 원소 뭐야?", raw='["풀"]')
        self.assertEqual((r["answered_by"], r["phrased_by"]), ("model", "template"))

    def test_model_empty_falls_back_to_data(self):
        r = ask("5.6에서 엠버 뭐 바뀌었어?", raw="[]")          # 모델이 [] -> 근거 줄 대체 답
        self.assertTrue(r["answer"])
        self.assertEqual(r["answered_by"], "data")

    def test_grounding_drop_falls_back_to_data(self):
        r = ask("아모스의 활 효과 뭐야?", raw='["공격력이 50% 오른다"]', method="rag_v6")   # 근거에 없는 숫자 -> 버림
        self.assertEqual(r["answered_by"], "data")

    def test_data_routes(self):
        self.assertEqual(ask("불 원소 5성 캐릭터 누구 있어?")["answered_by"], "data")      # 조건: 데이터 그대로
        self.assertEqual(ask("카즈하 돌파 재료 뭐야?")["answered_by"], "data")               # info
        self.assertEqual(ask("나히다 원소 뭐야?", method="rag_v6")["answered_by"], "data")   # rag_v6 조회

    def test_model_lookup(self):
        self.assertEqual(ask("나히다 원소 뭐야?", raw='["풀"]')["answered_by"], "model")    # rag_v5_data 조회는 모델이 값을 고름

    def test_not_found_and_mock(self):
        self.assertEqual(ask("오늘 날씨 어때?")["answered_by"], "data")
        self.assertEqual(Chatbot(KB).ask("5.6에서 엠버 뭐 바뀌었어?")["answered_by"], "data")     # 모의 답변기


if __name__ == "__main__":
    unittest.main()
