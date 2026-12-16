"""대화체 답 (12/16, core/phrasing.py): A 문구 틀 + C 모델 다시 쓰기(확인 통과할 때만).

실행: python3 -m unittest tests.test_phrasing -v
"""
import unittest

from core.answer import LLMAnswerer
from core.kb import load_kb
from core.phrasing import check_phrase, josa
from core.pipeline import Chatbot

KB = load_kb()
BOT = Chatbot(KB)


def llm(rewrite, value="[]", phrase=True):
    """다시 쓰기 프롬프트엔 rewrite, 값 프롬프트엔 value를 돌려주는 가짜 모델."""
    return LLMAnswerer(lambda p, **kw: rewrite if "[기본 문장]" in p else value, method="rag_v6", phrase=phrase)


class TemplateTest(unittest.TestCase):
    def test_lookup_templates(self):
        cases = {
            "나히다 원소 뭐야?": "나히다는 풀 원소 캐릭터예요.",
            "라이덴 무기 뭐야?": "라이덴 쇼군은 장병기를 써요.",
            "나히다 몇 성이야?": "나히다는 5성 캐릭터예요.",
            "나히다 알려줘": "나히다는 수메르 출신 5성 풀 원소 캐릭터이고, 법구를 써요.",
        }
        for q, msg in cases.items():
            r = BOT.ask(q)
            self.assertEqual((r["message"], r["phrased_by"]), (msg, "template"), q)

    def test_filter_template_lists_everyone(self):
        r = BOT.ask("몬드 5성 캐릭터 누구 있어?")
        self.assertTrue(r["message"].startswith("몬드 출신 5성 캐릭터는 10명이에요.\n"))
        for name in r["answer"]:
            self.assertIn(name, r["message"])

    def test_out_of_data_message(self):
        self.assertIn("나히다의 그런 정보는 아직 데이터에 없어요", BOT.ask("나히다 좋아하는 음식은?")["message"])

    def test_josa(self):
        self.assertEqual((josa("나히다", "은", "는"), josa("라이덴 쇼군", "은", "는"), josa("장병기", "을", "를")),
                         ("나히다는", "라이덴 쇼군은", "장병기를"))


class PhraseTest(unittest.TestCase):
    def test_good_rewrite_is_used(self):
        r = Chatbot(KB, llm("나히다는 풀 원소를 다루는 캐릭터예요!")).ask("나히다 원소 뭐야?")
        self.assertEqual((r["message"], r["phrased_by"], r["answer"]), ("나히다는 풀 원소를 다루는 캐릭터예요!", "model", ["풀"]))

    def test_made_up_or_missing_falls_back(self):
        for raw, why in (("나히다는 풀 원소 캐릭터예요. 수메르의 지혜의 신이랍니다.", "낱말"),   # 근거 밖 설명
                         ("나히다는 원소 캐릭터예요.", "값 빠짐"),                              # 값이 빠짐
                         ("나히다는 풀 원소 5성이고 레벨 90까지 올릴 수 있어요.", "숫자")):     # 없는 숫자
            m = llm(raw)
            r = Chatbot(KB, m).ask("나히다 원소 뭐야?")
            self.assertEqual((r["message"], r["phrased_by"], m.last_phrase_check),
                             ("나히다는 풀 원소 캐릭터예요.", "template", why), raw)

    def test_filter_must_keep_all_names(self):
        m = llm("불 원소 활을 쓰는 캐릭터는 리니, 엠버 등이 있어요.")
        r = Chatbot(KB, m).ask("불 원소 활 쓰는 캐릭터")
        self.assertEqual((r["phrased_by"], m.last_phrase_check), ("template", "값 빠짐"))

    def test_long_filter_is_not_rewritten(self):
        calls = []
        m = LLMAnswerer(lambda p, **kw: calls.append(p) or "x", method="rag_v6", phrase=True)
        Chatbot(KB, m).ask("몬드 5성 캐릭터 누구 있어?")             # 10명 > PHRASE_FILTER_MAX
        self.assertEqual(calls, [])

    def test_off_by_default(self):
        calls = []
        m = LLMAnswerer(lambda p, **kw: calls.append(p) or "[]", method="rag_v6")
        self.assertEqual(Chatbot(KB, m).ask("나히다 원소 뭐야?")["phrased_by"], "template")
        self.assertEqual(calls, [])

    def test_tone_josa_spacing(self):
        # 12/16 준규님 측정에서 나온 경우들
        t, q = "아이테르는 한손검을 써요.", "아이테르는 어떤 무기를 써?"
        self.assertEqual(check_phrase("아이테르는 한손 검을 써요!", ["한손검"], t, q), (True, ""))        # 띄어쓰기는 같은 값
        self.assertEqual(check_phrase("아이테르는 한손검을 쓰고 있어.", ["한손검"], t, q)[1], "반말")
        self.assertEqual(check_phrase("아이테르은 한손검을 써요.", ["한손검"], t, q)[1], "조사")
        self.assertEqual(check_phrase("아이테르는 5성 캐릭터야!", ["5성"], "아이테르는 5성 캐릭터예요.", "아이테르 몇 성?")[1], "반말")

    def test_check_phrase_unit(self):
        self.assertEqual(check_phrase("", ["풀"], "나히다는 풀 원소 캐릭터예요.", "나히다 원소?"), (False, "빈 답"))


if __name__ == "__main__":
    unittest.main()
