"""문서 검색(doc) 경로 (심화 2단계): 스킬·명의 자리 질문과 이름 없는 설명 질문을 문서 검색으로 보낸다.

12/14 준규님 DEV 비교에서 '나히다 원소 폭발 알려줘'가 lookup으로 가서 원소 '풀'로 답했다 -> 이 테스트로 막는다.
실행: python3 -m unittest tests.test_doc_route -v
"""
import unittest

from core.answer import LLMAnswerer
from core.kb import load_kb
from core.pipeline import Chatbot
from core.retrieval import retrieve
from core.router import Router

KB = load_kb()
ROUTER = Router(KB)
BOT = Chatbot(KB)


def top(q):
    return [e["doc_id"] for e in retrieve(ROUTER.route(q), KB)]


class DocRouteTest(unittest.TestCase):
    def test_talent_with_character(self):
        rr = ROUTER.route("나히다 원소 폭발 알려줘")
        self.assertEqual((rr.route, rr.doc_kinds, rr.character, rr.slot), ("doc", ("talent",), "나히다", "원소 폭발"))
        self.assertEqual(top("나히다 원소 폭발 알려줘")[0], "talent:nahida:combat3")
        self.assertEqual(top("푸리나 고유 특성 2는?")[0], "talent:furina:passive2")
        self.assertEqual(top("코코미 원소 스킬 알려줘")[0], "talent:sangonomiyakokomi:combat2")     # 별명
        self.assertEqual(top("라이덴 스킬은?")[0], "talent:raidenshogun:combat2")       # 그냥 '스킬' = 원소 스킬 (12/16)

    def test_constellation_with_character(self):
        rr = ROUTER.route("라이덴 쇼군 명의 자리 알려줘")
        self.assertEqual((rr.route, rr.doc_kinds), ("doc", ("constellation",)))
        self.assertEqual(top("라이덴 쇼군 명의 자리 알려줘"), ["constellation:raidenshogun"])

    def test_data_routes_unchanged(self):
        self.assertEqual(ROUTER.route("나히다 원소 뭐야?").route, "lookup")
        self.assertEqual(ROUTER.route("카즈하 특성 재료").info_kind, "growth")
        self.assertEqual(ROUTER.route("카즈하 성유물 추천해줘").route, "build")
        self.assertEqual(ROUTER.route("몬드 5성 캐릭터 누구 있어?").route, "filter")
        self.assertEqual(ROUTER.route("활 쓰는 4성 누구 있어?").route, "filter")
        self.assertEqual(ROUTER.route("치명타 올려주는 활 뭐야?").route, "item")
        self.assertEqual(ROUTER.route("츄츄 궁수 드랍 뭐야?").route, "info")
        self.assertEqual(ROUTER.route("안개구름 속의 금단 나오는 비경 어디야?").route, "info")     # 재료 + 나오는 비경

    def test_description_without_name(self):
        cases = {
            "적에게 스칸다 씨앗을 새기는 스킬이 뭐야?": "talent",
            "야수 요정 폭도가 떨어뜨리는 4성 소재 뭐야?": "material",      # '4성'이 있어도 캐릭터 조건 검색이 아님
            "「창의」 특성 책 나오는 비경 어디야?": "domain",
            "번개 원소가 깃든 해머를 쓰는 우인단 병사는?": "enemy",          # '쓰는'이 있어도 캐릭터를 묻지 않음
        }
        for q, kind in cases.items():
            rr = ROUTER.route(q)
            self.assertEqual((rr.route, rr.doc_kinds), ("doc", (kind,)), q)

    def test_name_inside_description(self):
        rr = ROUTER.route("화염 슬라임을 던지는 츄츄족 뭐야?")        # 화염 슬라임이 아니라 츄츄족을 묻는다
        self.assertEqual((rr.route, rr.doc_kinds), ("doc", ("enemy",)))
        self.assertEqual(top("화염 슬라임을 던지는 츄츄족 뭐야?")[0], "enemy:hilichurlgrenadier")

    def test_weapon_description_stays_item(self):
        for q in ("원소전투 스킬을 쓸 때마다 카구라의 춤 스택이 쌓이는 법구는?",
                  "적을 쓰러뜨릴 때 공격력이 일정 시간 강화되고 이 효과가 여러 번 중첩되는 4성 한손검은?"):
            self.assertEqual(ROUTER.route(q).route, "item", q)

    def test_patch_falls_back_to_doc_search(self):
        r = BOT.ask("사이노 명의 자리에 달 감전 반응이 추가된 변경 알려줘")
        self.assertEqual(r["route"], "doc")
        self.assertEqual(r["evidence"][0]["doc_id"], "patch:5.8:constellations:cyno")

    def test_answer_and_message(self):
        r = BOT.ask("나히다 원소 폭발 알려줘")
        self.assertTrue(r["found"] and r["answer"])
        self.assertTrue(r["message"].startswith("나히다 원소 폭발"))
        self.assertEqual(BOT.ask("카즈하 원소 폭발 알려줘")["evidence"][0]["doc_id"], "talent:kaedeharakazuha:combat3")

    def test_build_hint_routes_to_build(self):
        # 12/16 승우님 화면 테스트: '카즈하 뭐 좋아'가 조회로 가서 '답이 없어요'
        for q in ("카즈하 뭐 좋아", "카즈하 무기 뭐가 좋아?", "카즈하 어떤 성유물이 좋아?"):
            self.assertEqual(ROUTER.route(q).route, "build", q)
        self.assertEqual(ROUTER.route("카즈하 좋아하는 거").route, "unknown")      # 데이터 밖은 그대로
        self.assertEqual(ROUTER.route("카즈하 무기 뭐야?").route, "lookup")         # 무기 종류 조회는 그대로

    def test_doc_answer_gets_title(self):
        # 12/16 준규님: 모델 답에 무엇인지 이름이 빠진 경우 (enemy-12, mat-11) -> 1등 문서 이름을 맨 앞에
        llm = LLMAnswerer(lambda prompt, **kw: '["화염 슬라임을 던지는 츄츄족이다"]', method="rag_v6")
        r = Chatbot(KB, llm).ask("화염 슬라임을 던지는 츄츄족 뭐야?")
        self.assertEqual(r["answer"][0], r["evidence"][0]["title"])

    def test_model_sees_only_top_doc(self):
        # 12/16 준규님 BDE 비교: 문서 3개를 주면 섞어서 답함 -> 모델에는 1등 문서만, 화면 출처에는 전부
        prompts = []
        r = Chatbot(KB, LLMAnswerer(lambda prompt, **kw: prompts.append(prompt) or "[]")).ask("적에게 스칸다 씨앗을 새기는 스킬이 뭐야?")
        self.assertGreater(len(r["evidence"]), 1)
        question_part = prompts[0].rsplit("[근거]", 1)[-1] if "[근거]" in prompts[0] else prompts[0][-1500:]
        self.assertIn(r["evidence"][0]["title"], question_part)
        self.assertNotIn(r["evidence"][1]["title"], question_part)

    def test_model_empty_answer_falls_back(self):
        llm = LLMAnswerer(lambda prompt, **kw: "[]")
        r = Chatbot(KB, llm).ask("나히다 원소 폭발 알려줘")
        self.assertTrue(r["answer"])                     # 모델이 []여도 1등 문서 앞줄로 답한다

    def test_followup_goes_to_doc(self):
        r = BOT.ask("그 캐릭터 명의 자리는?", previous="나히다 원소 스킬 알려줘")
        self.assertEqual((r["route"], r["evidence"][0]["doc_id"]), ("doc", "constellation:nahida"))


class DevFeedbackTest(unittest.TestCase):
    """12/14 준규님 코랩 DEV 비교에서 나온 문제."""

    def test_talent_book_domain(self):                   # domain-05
        r = BOT.ask("그 책 나오는 비경은 어디야?", previous="푸리나 특성 재료 알려줘")
        self.assertEqual(r["search_question"], "푸리나 특성 책 나오는 비경은 어디야?")
        self.assertEqual(r["evidence"][0]["doc_id"], "domain:domainofmasteryadmonishingengraving")
        self.assertIn("「정의」의 가르침", r["message"])
        self.assertEqual(ROUTER.route("카즈하 특성 재료 뭐야?").info_kind, "growth")     # 비경을 안 물으면 그대로

    def test_patch_part_fallback(self):                  # patch-05: 근거는 맞는데 모델이 []
        llm = LLMAnswerer(lambda prompt, **kw: "[]", method="rag_v6")
        r = Chatbot(KB, llm).ask("그때 카치나 명의 자리도 추가됐어?", previous="5.0에 추가된 캐릭터 알려줘")
        self.assertTrue(r["answer"] and "명의 자리" in r["answer"][0])

    def test_doc_prompt_examples(self):                  # 모델이 [] 29개: doc 경로는 스킬·명의 자리 예시로
        prompts = []
        gen = lambda prompt, **kw: prompts.append(prompt) or "[]"
        Chatbot(KB, LLMAnswerer(gen)).ask("나히다 원소 폭발 알려줘")
        Chatbot(KB, LLMAnswerer(gen)).ask("5.6에서 엠버 뭐 바뀌었어?")
        self.assertIn("피슬 원소 폭발 알려줘", prompts[0])
        self.assertIn("가장 잘 맞는 문서 하나를 골라", prompts[0])      # doc 전용 규칙 (12/15)
        self.assertNotIn("'→' 앞(전)", prompts[0])                       # 패치용 규칙은 빠진다
        self.assertNotIn("피슬 원소 폭발 알려줘", prompts[1])          # 패치·아이템은 기본 서비스 규칙·예시 그대로
        self.assertIn("'→' 앞(전)", prompts[1])


if __name__ == "__main__":
    unittest.main()
