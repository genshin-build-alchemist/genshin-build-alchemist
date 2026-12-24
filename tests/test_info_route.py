"""info 경로 (심화 1-1): 비경·적·육성 재료·캐릭터 육성 재료를 이름으로 찾아 데이터 그대로 답한다.

실행: python3 -m unittest tests.test_info_route -v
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


class InfoRouteTest(unittest.TestCase):
    def test_growth(self):
        for q in ("카즈하 돌파 재료 뭐야?", "알베도 육성 재료 알려줘", "카즈하 특성 재료"):
            rr = ROUTER.route(q)
            self.assertEqual((rr.route, rr.info_kind), ("info", "growth"), q)
        ev = retrieve(ROUTER.route("카즈하 돌파 재료 뭐야?"), KB)
        self.assertEqual([e["doc_id"] for e in ev], ["growth:kaedeharakazuha"])

    def test_build_and_lookup_unchanged(self):
        self.assertEqual(ROUTER.route("카즈하 성유물 추천해줘").route, "build")
        self.assertEqual(ROUTER.route("카즈하 원소 뭐야?").route, "lookup")
        self.assertEqual(ROUTER.route("카즈하 좋아하는 음식 뭐야?").route, "unknown")
        self.assertEqual(ROUTER.route("타르탈리아 원소 뭐야?").route, "lookup")     # 적 이름과 같아도 캐릭터가 먼저

    def test_artifact_farm_goes_to_domain(self):
        rr = ROUTER.route("청록색 그림자 어디서 파밍해?")
        self.assertEqual((rr.route, rr.info_kind, rr.info_name), ("info", "domain_reward", "청록색 그림자"))
        ev = retrieve(rr, KB)
        self.assertTrue(ev and all(e["kind"] == "domain" for e in ev))
        self.assertTrue(all("청록색 그림자" in e["text"] for e in ev))
        self.assertEqual(ROUTER.route("청록색 그림자 효과 알려줘").route, "item")    # 효과 질문은 그대로

    def test_domain_enemy_material_by_name(self):
        cases = {"모래 제단 비경 요일 알려줘": ("domain", "연무 비경: 모래 제단"),
                 "무상의 바람 드랍 뭐야?": ("enemy", "무상의 바람"),
                 "바다 불로초 어디서 구해?": ("material", "바다 불로초")}
        for q, (kind, name) in cases.items():
            rr = ROUTER.route(q)
            self.assertEqual((rr.route, rr.info_kind, rr.info_name), ("info", kind, name), q)

    def test_material_farm_and_users(self):
        rr = ROUTER.route("안개구름 속의 금단 나오는 비경 어디야?")
        ids = [e["doc_id"] for e in retrieve(rr, KB)]
        self.assertEqual(ids[:2], ["domain:domainofforgerythunderingruins", "material:mistveiledgoldelixir"])  # 비경을 물으면 비경 먼저
        rr = ROUTER.route("부서진 증식체 어디서 얻어?")
        self.assertTrue(any(e["kind"] == "enemy" for e in retrieve(rr, KB)))      # 드랍하는 적
        rr = ROUTER.route("애도의 꽃이 돌파 재료로 필요한 캐릭터 누구야?")
        self.assertEqual((rr.info_kind, [e["doc_id"] for e in retrieve(rr, KB)]), ("material_users", ["growth:kaveh"]))
        self.assertEqual(BOT.ask("형광 버섯 쓰는 캐릭터")["answer"], ["토마"])

    def test_talent_book_goes_to_growth(self):
        # '나히다 특성 책 뭐야?'가 기본 정보로 답했다. 비경을 물으면 그대로 비경
        rr = ROUTER.route("나히다 특성 책 뭐야?")
        self.assertEqual((rr.route, rr.info_kind), ("info", "growth"))
        self.assertIn("「창의」의 철학", BOT.ask("나히다 특성 책 뭐야?")["message"])
        self.assertEqual(ROUTER.route("나히다 특성 책 나오는 비경 어디야?").info_kind, "growth_domain")

    def test_short_domain_name_needs_word(self):
        self.assertEqual(ROUTER.route("장인 비경").info_name, "연무 비경: 장인")
        self.assertNotEqual(ROUTER.route("장인 정신이 뭐야?").route, "info")     # 두 글자 짧은 이름만으로는 잡지 않는다

    def test_answer_is_data_without_model(self):
        calls = []
        bot = Chatbot(KB, LLMAnswerer(lambda prompt, **kw: calls.append(prompt) or "[]"))
        r = bot.ask("카즈하 돌파 재료 뭐야?")
        self.assertEqual(calls, [])                                     # 모델을 부르지 않는다
        self.assertTrue(any(a.startswith("돌파 재료") for a in r["answer"]))
        self.assertTrue(r["found"])

    def test_not_found_message(self):
        rr = ROUTER.route("청록색 그림자 어디서 파밍해?")
        rr.info_name = "없는 성유물"
        self.assertEqual(retrieve(rr, KB), [])
        r = BOT.ask("무상의 바람 드랍 뭐야?")
        self.assertIn("드랍", r["message"])


if __name__ == "__main__":
    unittest.main()
