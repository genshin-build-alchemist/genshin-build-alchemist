"""후속 질문 다시 쓰기 (심화 2-2, 규칙 버전).

실행: python3 -m unittest tests.test_followup -v
"""
import unittest

from core.followup import rewrite_followup
from core.kb import load_kb
from core.pipeline import Chatbot
from core.router import Router

KB = load_kb()
ROUTER = Router(KB)


def rw(previous, question):
    r = rewrite_followup(ROUTER, previous, question)
    return r.question, r.method


class FollowupTest(unittest.TestCase):
    def test_no_previous(self):
        self.assertEqual(rw("", "카즈하 원소 뭐야?"), ("카즈하 원소 뭐야?", "original"))

    def test_swap_subject(self):
        self.assertEqual(rw("푸리나 명의 자리 알려줘", "그럼 카치나는?"), ("카치나 명의 자리 알려줘", "swap"))
        self.assertEqual(rw("늑대의 말로 효과 알려줘", "그럼 천공의 긍지는?"), ("천공의 긍지 효과 알려줘", "swap"))
        self.assertEqual(rw("푸리나 육성 재료 알려줘", "나히다는?"), ("나히다 육성 재료 알려줘", "swap"))

    def test_fill_subject(self):
        self.assertEqual(rw("나히다 원소 스킬 알려줘", "그 캐릭터 명의 자리는?"), ("나히다 명의 자리는?", "fill"))
        self.assertEqual(rw("영겁의 드레이크 알려줘", "그거 잡으면 뭐 나와?"), ("영겁의 드레이크 잡으면 뭐 나와?", "fill"))
        self.assertEqual(rw("절연 4세트 설명해줘", "그 세트 2세트 효과만 다시 알려줘"),
                         ("절연 2세트 효과만 다시 알려줘", "fill"))

    def test_fill_version(self):
        self.assertEqual(rw("6.0 콜레이 명의 자리 변경점 알려줘", "그때 고유 특성도 바뀌었어?"),
                         ("6.0 콜레이 고유 특성도 바뀌었어?", "fill"))
        self.assertEqual(rw("5.0에 추가된 캐릭터 알려줘", "그때 카치나 명의 자리도 추가됐어?"),
                         ("5.0 카치나 명의 자리도 추가됐어?", "fill"))

    def test_standalone_question_kept(self):
        self.assertEqual(rw("카즈하 원소 뭐야?", "푸리나 무기 뭐 써?"), ("푸리나 무기 뭐 써?", "original"))

    def test_out_of_data_is_not_concatenated(self):
        # 12/16 수현님: 데이터 밖 질문을 앞 질문에 이어 붙이면 앞 질문의 낱말로 엉뚱한 문서를 찾았다
        self.assertEqual(rw("라이덴 스킬은?", "좋아하는 음식은?"), ("라이덴 좋아하는 음식은?", "fill"))
        self.assertEqual(ROUTER.route("라이덴 좋아하는 음식은?").route, "unknown")
        self.assertEqual(rw("오늘 날씨 어때?", "좋아하는 음식은?"), ("좋아하는 음식은?", "original"))

    def test_standalone_question_is_not_filled(self):
        # 12/16 수현님: 주어 없는 새 질문에 앞 질문 주어가 붙었다
        self.assertEqual(rw("7.0에서 사유 뭐 바뀌었어?", "나타 출신 4성 캐릭터"), ("나타 출신 4성 캐릭터", "original"))
        self.assertEqual(rw("나히다 원소 뭐야?", "적에게 스칸다 씨앗을 새기는 스킬이 뭐야?")[1], "original")
        self.assertEqual(rw("라이덴 원소 뭐야?", "치명타 확률을 올려 주는 5성 활 뭐야?")[1], "original")
        # 혼자 경로가 잡혀도 후속인 질문은 그대로 채운다
        self.assertEqual(rw("나히다 원소 뭐야?", "무기는?"), ("나히다 무기는?", "fill"))
        self.assertEqual(rw("카치나 명의 자리 알려줘", "고유 특성 1은?"), ("카치나 고유 특성 1은?", "fill"))
        self.assertEqual(rw("불 원소 캐릭터 누구 있어?", "5성만")[1], "concat")

    def test_version_is_carried_only_for_change_questions(self):
        # 12/21 수현님: 7.2가 2턴부터 끝까지 따라다녔다
        self.assertEqual(rw("천공의 검의 기초 공격력과 부옵션은 뭐야?", "7.2 패치에서 새로 추가된 캐릭터는 누구야?"),
                         ("7.2 패치에서 새로 추가된 캐릭터는 누구야?", "original"))
        self.assertEqual(rw("7.2 패치에서 새로 추가된 캐릭터는 누구야?", "청록색 그림자 4세트 효과는 뭐야?"),
                         ("청록색 그림자 4세트 효과는 뭐야?", "original"))
        self.assertEqual(rw("청록색 그림자 4세트 효과는 뭐야?", "그럼 좋아하는 음식은?"), ("그럼 좋아하는 음식은?", "original"))
        self.assertEqual(rw("7.2 카즈하 변경점 알려줘", "카즈하 원소"), ("카즈하 원소", "original"))
        # 변경을 묻는 질문은 그대로 버전을 이어 받는다
        self.assertEqual(rw("7.2 패치에서 새로 추가된 캐릭터는 누구야?", "보댜니차 명의 자리도 바뀌었어?"),
                         ("7.2 보댜니차 명의 자리도 바뀌었어?", "fill"))

    def test_condition_is_replaced(self):
        # '몬드 출신 5성' 뒤의 '4성만'이 5성 그대로 답했다
        self.assertEqual(rw("몬드 출신 5성", "4성만"), ("몬드 출신 4성", "swap"))
        self.assertEqual(rw("몬드 출신 5성 캐릭터 알려줘", "그럼 리월은?"), ("리월 출신 5성 캐릭터 알려줘", "swap"))
        q, _ = rw("몬드 출신 5성", "4성 활만")
        self.assertEqual(ROUTER.route(q).conditions, {"region": "몬드", "rarity": "4성", "weapon": "활"})
        r = Chatbot(KB).ask("4성만", previous="몬드 출신 5성")
        by_name = {c["name"]: c for c in KB.characters}
        self.assertTrue(r["answer"])
        self.assertEqual({(by_name[n]["region"], by_name[n]["rarity"]) for n in r["answer"]}, {("몬드", "4성")})

    def test_bare_change_question_keeps_character(self):
        # '나히다 원소 폭발' -> '그럼 무기는?' -> '7.0 바뀐 거는?'의 마지막이 나히다를 잃었다
        self.assertEqual(rw("나히다 무기는?", "7.0 바뀐 거는?"), ("나히다 7.0 바뀐 거는?", "fill"))
        self.assertEqual(rw("나히다 무기는?", "6.0에서는 뭐 바뀌었어?")[1], "fill")
        # 패치 전체를 묻는 말이 있으면 새 질문, 앞 질문에 캐릭터가 없어도 새 질문
        self.assertEqual(rw("나히다 무기는?", "7.0 패치에서 바뀐 거 알려줘")[1], "original")
        self.assertEqual(rw("나히다 무기는?", "7.0 바뀐 캐릭터는?")[1], "original")
        self.assertEqual(rw("청록색 그림자 4세트 효과는?", "7.0 바뀐 거는?")[1], "original")

    def test_four_turn_chain_recovers(self):
        # 다시 쓴 질문이 다음 턴의 앞 질문이 되어도 잘못 붙은 말이 이어지지 않는다
        bot = Chatbot(KB)
        previous = "천공의 검의 기초 공격력과 부옵션은 뭐야?"
        got = []
        for q in ("7.2 패치에서 새로 추가된 캐릭터는 누구야?", "청록색 그림자 4세트 효과는 뭐야?",
                  "그럼 좋아하는 음식은?", "카즈하 원소"):
            r = bot.ask(q, previous=previous)
            got.append((r["search_question"], r["route"]))
            previous = r["search_question"][:300]
        self.assertEqual([g[0] for g in got], ["7.2 패치에서 새로 추가된 캐릭터는 누구야?", "청록색 그림자 4세트 효과는 뭐야?",
                                              "그럼 좋아하는 음식은?", "카즈하 원소"])
        self.assertEqual(got[1][1], "item")
        self.assertEqual(got[2][1], "unknown")
        self.assertEqual(got[3][1], "lookup")

    def test_relation_question_is_followup(self):
        # 12/16 준규님: '같은 입구에서…'는 앞 질문과의 관계를 묻는 후속 질문
        self.assertNotEqual(rw("연무 비경: 교묘 알려줘", "같은 입구에서 수요일에 열리는 비경은?")[1], "original")

    def test_subject_from_search(self):
        # 앞 질문에 이름이 없으면 그 질문으로 찾은 스킬 문서의 캐릭터를 주어로
        self.assertEqual(rw("적에게 스칸다 씨앗을 새기는 스킬이 뭐야?", "원소 폭발은?"), ("나히다 원소 폭발은?", "fill"))

    def test_fallback_concat(self):
        q, method = rw("오늘 날씨 어때?", "내일은?")
        self.assertEqual((q, method), ("오늘 날씨 어때? 내일은?", "concat"))


class ChatbotPreviousTest(unittest.TestCase):
    def test_ask_with_previous(self):
        r = Chatbot(KB).ask("나히다는?", previous="푸리나 육성 재료 알려줘")
        self.assertEqual((r["question"], r["search_question"]), ("나히다는?", "나히다 육성 재료 알려줘"))
        self.assertEqual(r["evidence"][0]["doc_id"], "growth:nahida")

    def test_other_characters_are_noticed(self):
        # 나눠서 답하지 못한 캐릭터는 따로 물어봐 달라고 알린다 (나눠서 답하는 질문: tests/test_multi.py)
        r = Chatbot(KB).ask("벤티 말고 카즈하 원소 뭐야?")
        self.assertIn("벤티는 따로 물어봐 주세요", r["message"])
        for q in ("카에데하라 카즈하 원소 뭐야?", "카즈하 무기 추천해줘", "라이덴 쇼군 명의 자리 알려줘"):
            self.assertNotIn("따로 물어봐", Chatbot(KB).ask(q)["message"], q)

    def test_ask_without_previous_unchanged(self):
        r = Chatbot(KB).ask("나히다 원소 뭐야?")
        self.assertEqual(r["search_question"], "나히다 원소 뭐야?")


if __name__ == "__main__":
    unittest.main()
