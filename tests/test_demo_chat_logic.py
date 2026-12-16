"""웹 화면의 화면과 상관없는 로직 테스트 (demo/chat_logic.py, demo/fake.py)."""
import unittest
from datetime import datetime, timezone

from demo import chat_logic as cl
from demo import fake

NOW = datetime(2026, 11, 16, 15, 5, tzinfo=cl.KST)       # 월요일 오후 3:05


class TimeTest(unittest.TestCase):
    def test_afternoon(self):
        self.assertEqual(cl.fmt_time(NOW), "오후 3:05")

    def test_midnight_and_noon(self):
        self.assertEqual(cl.fmt_time(datetime(2026, 11, 16, 0, 7, tzinfo=cl.KST)), "오전 12:07")
        self.assertEqual(cl.fmt_time(datetime(2026, 11, 16, 12, 30, tzinfo=cl.KST)), "오후 12:30")
        self.assertEqual(cl.fmt_time(datetime(2026, 11, 16, 9, 0, tzinfo=cl.KST)), "오전 9:00")

    def test_date_label(self):
        self.assertEqual(cl.fmt_date(NOW), "2026년 11월 16일 (월)")
        self.assertEqual(cl.fmt_date(datetime(2026, 11, 22, tzinfo=cl.KST)), "2026년 11월 22일 (일)")

    def test_utc_is_converted_to_kst(self):
        utc = datetime(2026, 11, 16, 16, 30, tzinfo=timezone.utc)   # 한국 시간 다음 날 오전 1:30
        self.assertEqual(cl.fmt_time(utc), "오전 1:30")
        self.assertEqual(cl.fmt_date(utc), "2026년 11월 17일 (화)")

    def test_now_is_kst(self):
        self.assertEqual(cl.now_kst().utcoffset().total_seconds(), 9 * 3600)


class UidTest(unittest.TestCase):
    def test_valid(self):
        for uid in ("812345678", "8123456789", " 812345678 "):
            self.assertTrue(cl.is_uid(uid), uid)

    def test_invalid(self):
        for uid in ("", None, "81234567", "81234567890", "81234567a", "812 345 678", "UID 812345678"):
            self.assertFalse(cl.is_uid(uid), uid)


class MessageTest(unittest.TestCase):
    def test_next_id(self):
        self.assertEqual(cl.next_id([]), 1)
        self.assertEqual(cl.next_id([{"id": 3}, {"id": 7}]), 8)

    def test_user_message(self):
        m = cl.user_message(1, "  알베도 원소가 뭐야? ", NOW)
        self.assertEqual(m, {"id": 1, "role": "user", "kind": "qa", "text": "알베도 원소가 뭐야?",
                             "time": "오후 3:05", "date": "2026년 11월 16일 (월)"})

    def test_build_user_message(self):
        m = cl.build_user_message(2, "812345678", NOW)
        self.assertEqual((m["role"], m["kind"], m["uid"]), ("user", "build", "812345678"))

    def test_pending_then_replace(self):
        msgs = [cl.user_message(1, "q", NOW), cl.pending_message(2, "q")]
        self.assertEqual(msgs[1]["status"], "pending")
        msgs = cl.replace_message(msgs, cl.assistant_message(2, "q", message="답"))
        self.assertEqual([m["status"] for m in msgs if m["role"] == "assistant"], ["ok"])
        self.assertEqual(len(msgs), 2)

    def test_server_answer_is_not_rich(self):
        self.assertFalse(cl.assistant_message(1, "q", message="<b>x</b>")["rich"])

    def test_error_message(self):
        m = cl.error_message(5, "q")
        self.assertEqual(m["status"], "error")
        self.assertEqual(m["notes"], [{"level": "err", "text": cl.SERVER_DOWN}])

    def test_guide_message(self):
        m = cl.guide_message(3, "help", NOW)
        self.assertEqual((m["role"], m["kind"], m["date"]), ("guide", "help", "2026년 11월 16일 (월)"))

    def test_saveable_skips_guide_and_pending(self):
        msgs = [cl.guide_message(1, "help", NOW), cl.user_message(2, "q", NOW), cl.pending_message(3, "q"),
                cl.user_message(4, "q2", NOW), cl.assistant_message(5, "q2", message="답")]
        self.assertEqual([m["id"] for m in cl.saveable(msgs)], [2, 4, 5])

    def test_view_data(self):
        d = cl.view_data([cl.user_message(1, "q", NOW)], busy=True)
        self.assertEqual(set(d), {"messages", "busy", "examples"})
        self.assertTrue(d["busy"])
        self.assertEqual(sum(1 for e in d["examples"] if e.get("build")), 1)


OK_DATA = {
    "question": "카에데하라 카즈하 원소 뭐야?", "route": "lookup", "answer": ["바람"],
    "message": "카에데하라 카즈하의 원소는 바람이에요.",
    "evidence": [{"kind": "character", "title": "카에데하라 카즈하",
                  "doc_id": "character:kaedeharakazuha", "text": "원소: 바람"}],
    "found": True, "needs_recheck": False, "model": "mock-rule", "method": "rag",
    "data_version": "8e5badd 2026-11-04 7.2 actual",
}


def ok(data, seconds=1.234):
    return {"ok": True, "data": data, "error": None, "seconds": seconds}


def fail(error):
    return {"ok": False, "data": None, "error": error, "seconds": 0.5}


class AnswerFromResultTest(unittest.TestCase):
    def test_ok(self):
        m = cl.answer_from_result(2, "q", ok(OK_DATA))
        self.assertEqual((m["status"], m["message"], m["seconds"], m["notes"]),
                         ("ok", OK_DATA["message"], 1.234, []))
        self.assertFalse(m["rich"])
        self.assertEqual(m["sources"], [{"k": "캐릭터", "t": "카에데하라 카즈하",
                                         "id": "character:kaedeharakazuha", "x": "원소: 바람"}])

    def test_server_off_and_timeout_show_server_down(self):
        for err in (cl.client.MSG_SERVER_OFF, cl.client.MSG_TIMEOUT):
            m = cl.answer_from_result(2, "q", fail(err))
            self.assertEqual(m["status"], "error")
            self.assertEqual(m["notes"], [{"level": "err", "text": cl.SERVER_DOWN}])

    def test_other_error_keeps_client_text(self):
        m = cl.answer_from_result(2, "q", fail("서버에서 오류가 났어요 (오류 코드 500)."))
        self.assertEqual(m["notes"][0]["level"], "err")
        self.assertIn("500", m["notes"][0]["text"])

    def test_not_found(self):
        data = {**OK_DATA, "found": False, "answer": [], "evidence": [], "message": "찾지 못했어요."}
        m = cl.answer_from_result(2, "q", ok(data))
        self.assertEqual(m["notes"], [{"level": "warn", "text": cl.NOT_FOUND}])
        self.assertEqual(m["sources"], [])

    def test_needs_recheck(self):
        data = {**OK_DATA, "route": "build", "needs_recheck": True,
                "evidence": [{"kind": "build_card", "title": "빌드 카드", "doc_id": None, "text": "t"},
                             {"kind": "new_kind", "title": "새 종류", "text": "t"}]}
        m = cl.answer_from_result(2, "q", ok(data))
        self.assertEqual(m["notes"], [{"level": "info", "text": cl.RECHECK}])
        self.assertEqual([(s["k"], s["id"]) for s in m["sources"]],
                         [("빌드", cl.client.NO_DOC_ID), ("new_kind", cl.client.NO_DOC_ID)])

    def test_ok_carries_route_items_search_question(self):
        # 서버 칸 route · answer(-> items) · search_question 을 답 카드에 그대로 싣는다
        data = {**OK_DATA, "search_question": "카에데하라 카즈하 원소 알려줘"}
        m = cl.answer_from_result(2, "q", ok(data))
        self.assertEqual((m["route"], m["items"], m["search_question"]),
                         ("lookup", ["바람"], "카에데하라 카즈하 원소 알려줘"))

    def test_missing_fields_are_safe(self):
        # 예전 서버처럼 search_question 이 없고 answer 가 null 이어도 오류 없이 None / 빈 목록
        data = {k: v for k, v in OK_DATA.items() if k != "route"}
        m = cl.answer_from_result(2, "q", ok({**data, "answer": None}))
        self.assertEqual((m["route"], m["items"], m["search_question"]), (None, [], None))

    def test_html_in_answer_stays_plain(self):
        m = cl.answer_from_result(2, "q", ok({**OK_DATA, "message": "<img src=x onerror=alert(1)>"}))
        self.assertFalse(m["rich"])      # 화면(chat.js)에서 escape해서 글자로 보여 준다


def qa_card(mid, question, search_question=None, status="ok", kind="qa"):
    """previous_question 테스트용 답 카드 (서버 답처럼 search_question 칸이 있음)."""
    return cl.assistant_message(mid, question, status=status, kind=kind, search_question=search_question)


def user(mid, text):
    return cl.user_message(mid, text, NOW)


class PreviousQuestionTest(unittest.TestCase):
    """다음 질문과 함께 보낼 previous 고르기 (core/conversation_check.py 의 chain 방식과 같게)."""

    def test_no_messages(self):
        self.assertIsNone(cl.previous_question([]))

    def test_first_turn_uses_search_question(self):
        msgs = [user(1, "카즈하 원소 뭐야?"), qa_card(2, "카즈하 원소 뭐야?", "카즈하 원소 뭐야?")]
        self.assertEqual(cl.previous_question(msgs), "카즈하 원소 뭐야?")

    def test_falls_back_to_question(self):
        # search_question 이 없는 카드(가짜 모드, 예전 서버)는 원래 질문을 쓴다
        msgs = [user(1, "카즈하 원소 뭐야?"), qa_card(2, "카즈하 원소 뭐야?")]
        self.assertEqual(cl.previous_question(msgs), "카즈하 원소 뭐야?")

    def test_second_turn_uses_rewritten(self):
        # 2턴 "그럼 무기는?" 의 답 카드에는 서버가 다시 쓴 질문이 있다 -> 원문이 아니라 그것을 보낸다
        msgs = [user(1, "카즈하 원소 뭐야?"), qa_card(2, "카즈하 원소 뭐야?", "카즈하 원소 뭐야?"),
                user(3, "그럼 무기는?"), qa_card(4, "그럼 무기는?", "카즈하 무기 알려줘")]
        self.assertEqual(cl.previous_question(msgs), "카즈하 무기 알려줘")

    def test_three_turn_chain_keeps_subject(self):
        # 1턴 -> 2턴 -> 3턴을 이어서 돌린다. 턴마다 previous 를 고르고, 서버가 그걸로 다시 쓴다고 가정
        rewrites = {("그럼 무기는?", "카즈하 원소 뭐야?"): "카즈하 무기 알려줘",
                    ("명의 자리는?", "카즈하 무기 알려줘"): "카즈하 명의 자리 알려줘"}
        msgs, sent = [], []
        for q in ("카즈하 원소 뭐야?", "그럼 무기는?", "명의 자리는?"):
            prev = cl.previous_question(msgs)
            sent.append(prev)
            sq = rewrites.get((q, prev), q)               # 가짜 서버: 다시 쓸 수 있으면 다시 쓴 질문
            mid = cl.next_id(msgs)
            msgs += [user(mid, q), qa_card(mid + 1, q, sq)]
        # 3턴째에도 주어(카즈하)가 들어 있는 질문을 보낸다 (원문 "그럼 무기는?"이 아님)
        self.assertEqual(sent, [None, "카즈하 원소 뭐야?", "카즈하 무기 알려줘"])
        self.assertEqual(cl.previous_question(msgs), "카즈하 명의 자리 알려줘")

    def test_skips_error_and_pending_cards(self):
        # 오류 카드·대기 카드는 건너뛰고, 그 앞의 마지막 성공 카드를 쓴다
        msgs = [user(1, "카즈하 원소 뭐야?"), qa_card(2, "카즈하 원소 뭐야?", "카즈하 원소 뭐야?"),
                user(3, "그럼 무기는?"), cl.error_message(4, "그럼 무기는?"),
                user(5, "명의 자리는?"), cl.pending_message(6, "명의 자리는?")]
        self.assertEqual(cl.previous_question(msgs), "카즈하 원소 뭐야?")

    def test_only_error_cards(self):
        msgs = [user(1, "q"), cl.error_message(2, "q")]
        self.assertIsNone(cl.previous_question(msgs))

    def test_build_and_guide_cards_only(self):
        # 빌드 카드(kind="build")와 안내 카드(role="guide")는 질문·답이 아니라서 쓰지 않는다
        msgs = [cl.guide_message(1, "help", NOW), cl.build_user_message(2, "123456789", NOW),
                qa_card(3, "UID 123456789 빌드 추천", kind="build"),
                cl.guide_message(4, "build_ready", NOW, uid="123456789")]
        self.assertIsNone(cl.previous_question(msgs))

    def test_build_card_after_qa_is_skipped(self):
        msgs = [user(1, "카즈하 원소 뭐야?"), qa_card(2, "카즈하 원소 뭐야?", "카즈하 원소 뭐야?"),
                qa_card(3, "UID 123456789 빌드 추천", kind="build")]
        self.assertEqual(cl.previous_question(msgs), "카즈하 원소 뭐야?")

    def test_longer_than_max_keeps_first_300(self):
        # concat 폴백으로 길어진 질문: 앞에서부터 300자만 남긴다 (서버 previous max_length 300)
        long_q = "가" * 250 + "나" * 100                  # 350자
        msgs = [user(1, "q"), qa_card(2, "q", long_q)]
        prev = cl.previous_question(msgs)
        self.assertEqual(cl.PREVIOUS_MAX, 300)
        self.assertEqual(len(prev), 300)
        self.assertEqual(prev, long_q[:300])


class FakeTest(unittest.TestCase):
    def test_known_question(self):
        m, delay = fake.answer(2, "카즈하의 원소와 무기 종류는 뭐야?")
        self.assertEqual((m["status"], m["rich"], m["seconds"]), ("ok", True, 1.12))
        self.assertEqual(len(m["sources"]), 1)
        self.assertGreater(delay, 0)

    def test_not_found_has_warning_and_no_source(self):
        m, _ = fake.answer(2, "7.2 패치에서 새로 추가된 캐릭터는 누구야?")
        self.assertEqual(m["notes"], [{"level": "warn", "text": cl.NOT_FOUND}])
        self.assertEqual(m["sources"], [])

    def test_server_word_means_server_down(self):
        m, _ = fake.answer(2, "서버 괜찮아?")
        self.assertEqual(m["status"], "error")
        self.assertEqual(m["notes"][0]["text"], cl.SERVER_DOWN)

    def test_other_question_gets_default(self):
        m, _ = fake.answer(2, "아무 질문")
        self.assertEqual(m["message"], fake.DEFAULT["a"])

    def test_build_party(self):
        m, delay = fake.build_answer(3, "812345678")
        self.assertEqual((m["kind"], m["uid"], m["status"], m["seconds"]), ("build", "812345678", "ok", 3.82))
        self.assertEqual(len(m["party"]), 4)
        self.assertEqual(len(m["sources"]), 3)
        self.assertEqual(m["notes"][0]["level"], "info")
        self.assertGreater(delay, 0)

    def test_build_uid_ending_000_is_unchecked(self):
        m, _ = fake.build_answer(3, "812345000")
        self.assertEqual(m["notes"], [{"level": "orange", "text": fake.UID_CHECK}])
        self.assertNotIn("party", m)
        self.assertEqual(m["uid"], "812345000")      # 다시 시도 버튼에 쓰임

    def test_build_pending_has_steps(self):
        m = cl.pending_message(3, "UID 812345678 빌드 추천", kind="build", steps=fake.BUILD_STEPS)
        self.assertEqual((m["status"], m["kind"], len(m["steps"])), ("pending", "build", 3))

    def test_examples_have_fake_answers(self):
        for e in cl.EXAMPLES:
            if not e.get("build"):
                self.assertIn(e["q"], fake.QA)


if __name__ == "__main__":
    unittest.main()
