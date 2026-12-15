"""연속 질문 시나리오 (심화 2-2): data/eval/conversation_scenarios.json을 화면 방식(직전 search_question을 previous로)으로 돌린다.

실행: python3 -m unittest tests.test_conversation -v
"""
import json
import unittest

from core.conversation_check import SCENARIOS_PATH, run, summary
from core.followup import rewrite_followup
from core.kb import load_kb
from core.pipeline import Chatbot
from core.router import Router

KB = load_kb()
BOT = Chatbot(KB)
SCENARIOS = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))["scenarios"]


class ConversationScenarioTest(unittest.TestCase):
    def test_chain_mode_passes_all_scenarios(self):
        for s, rows in run(BOT, SCENARIOS, "chain"):
            for i, (turn, r, why) in enumerate(rows):
                self.assertEqual(why, [], f"{s['id']} {i + 1}턴 {turn['q']} -> {r['search_question']}")

    def test_chain_beats_raw(self):
        # 12/15 수현님 방식: 원문 대신 직전 search_question을 넘기면 3턴째 주어가 사라지지 않는다
        self.assertGreater(summary(run(BOT, SCENARIOS, "chain"))[0], summary(run(BOT, SCENARIOS, "raw"))[0])

    def test_build_topic_followup(self):                 # 기획안 2-2 예시 '그럼 무기는?'
        router = Router(KB)
        r = rewrite_followup(router, "카즈하 성유물 추천해줘", "그럼 무기는?")
        self.assertEqual((r.question, router.route(r.question).route), ("카즈하 무기 추천해줘", "build"))
        self.assertEqual(rewrite_followup(router, "나히다 원소 뭐야?", "무기는?").question, "나히다 무기는?")   # 조회는 그대로


if __name__ == "__main__":
    unittest.main()
