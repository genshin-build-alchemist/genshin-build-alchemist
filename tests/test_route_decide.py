"""경로 확정 테스트 (이름 경로가 불확실하면 설명으로도 찾기). 실행: python3 -m unittest tests.test_route_decide -v"""
import unittest

from core.kb import load_kb
from core.pipeline import Chatbot
from core.route_decide import CONFIDENT, confidence, decide, without_name
from core.router import Router

KB = load_kb()
ROUTER = Router(KB)
BOT = Chatbot(KB)


def final(text):
    return decide(ROUTER, ROUTER.route(text))


class DecideTest(unittest.TestCase):
    def test_description_beats_short_name(self):
        # '츄츄족' 이름에 걸려 일반 츄츄족으로 답했다
        r = BOT.ask("근육의 힘을 맹신하는 성질 나쁜 츄츄족 전사 뭐야?")
        self.assertEqual((r["route"], r["evidence"][0]["doc_id"]), ("doc", "enemy:hilichurlfighter"))

    def test_followup_with_same_name_inside(self):
        # 앞 질문의 이름이 붙어도 설명이 다른 문서를 가리키면 그 문서로
        r = BOT.ask("물 원소 쓰는 심연 사도는?", previous="심연 사도·서리 내림 알려줘")
        self.assertEqual(r["evidence"][0]["doc_id"], "enemy:abyssheraldwickedtorrents")

    def test_name_questions_stay(self):
        for q, name in (("영겁의 드레이크 잡으면 뭐 나와?", "영겁의 드레이크"), ("골렘 군단장 약점 뭐야?", "골렘 군단장"),
                        ("유리주머니 어느 지역 특산물이야?", "유리주머니"), ("영겁의 드레이크 어떻게 생겼어?", "영겁의 드레이크"),
                        ("북풍의 고리 몇 성이야?", "북풍의 고리"), ("어둠의 핵 어떤 적이 드랍해?", "어둠의 핵")):
            rr = final(q)
            self.assertEqual((rr.route, rr.info_name), ("info", name), q)
        rr = final("모래 제단 비경 무슨 요일에 열려?")
        self.assertEqual((rr.route, rr.info_name), ("info", "연무 비경: 모래 제단"))

    def test_confidence(self):
        self.assertGreaterEqual(confidence(ROUTER, "영겁의 드레이크 잡으면 뭐 나와?", "영겁의 드레이크"), CONFIDENT)
        self.assertLess(confidence(ROUTER, "근육의 힘을 맹신하는 성질 나쁜 츄츄족 전사 뭐야?", "츄츄족"), CONFIDENT)
        self.assertEqual(without_name(ROUTER, "골렘 군단장 약점 뭐야?", "골렘 군단장"), "약점 뭐야?")

    def test_other_routes_are_untouched(self):
        for q in ("카즈하 원소 뭐야?", "몬드 출신 5성", "나히다 원소 폭발 알려줘", "7.0 바뀐 캐릭터는?"):
            self.assertEqual(final(q), ROUTER.route(q), q)


class RouterCueTest(unittest.TestCase):
    def test_asked_word_wins(self):
        # 질문 끝에서 묻는 말이 앞쪽 낱말보다 우선한다
        for q in ("활이랑 법구 돌파할 때 모라를 절반만 쓰게 해 주는 특성 뭐야?", "물약 만들고 나서 재료를 조금 돌려받는 특성 뭐야?"):
            rr = ROUTER.route(q)
            self.assertEqual((rr.route, rr.doc_kinds), ("doc", ("talent",)), q)
        self.assertEqual(ROUTER.route("원소전투 스킬을 쓸 때마다 카구라의 춤 스택이 쌓이는 법구는?").route, "item")
        self.assertEqual(ROUTER.route("핏빛 증표 세트 나오는 비경은?").info_kind, "domain_reward")

    def test_change_phrases(self):
        for q in ("나히다 예전이랑 달라진 거 있어?", "나히다 이전에는 어땠어?", "나히다 수정된 거 알려줘"):
            rr = ROUTER.route(q)
            self.assertEqual((rr.route, rr.character), ("patch", "나히다"), q)
        for q in ("자수정 어디서 얻어?", "이전에 말한 나히다 원소 뭐야?", "스토리 달라진 점 알려줘"):
            self.assertNotEqual(ROUTER.route(q).route, "patch", q)

    def test_boss_with_character_name(self):
        rr = ROUTER.route("타르탈리아 잡으면 뭐 나와?")
        self.assertEqual((rr.info_kind, rr.info_name), ("enemy", "타르탈리아"))
        self.assertEqual(ROUTER.route("타르탈리아 원소 뭐야?").route, "lookup")

    def test_constellation_number_attached_to_name(self):
        rr = ROUTER.route("모나1돌 알려줘")
        self.assertEqual((rr.route, rr.character), ("doc", "모나"))

    def test_domain_first_when_asked(self):
        r = BOT.ask("안개구름 속의 금단 나오는 비경 어디야?")
        self.assertEqual([e["doc_id"].split(":")[0] for e in r["evidence"][:2]], ["domain", "material"])


if __name__ == "__main__":
    unittest.main()
