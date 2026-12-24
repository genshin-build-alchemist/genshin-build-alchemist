"""리랭커 재정렬 (심화 2-도전): 순서 바꾸기, 후보 수, 건너뛰기, 모델 오류.

모델을 받지 않고 돌도록 가짜 리랭커를 넣어 확인한다.
실행: python3 -m unittest tests.test_rerank -v
"""
import os
import unittest
from unittest import mock

from core import doc_search
from core.doc_search import rerank_settings, search_docs


class FakeReranker:
    """뒤에 있는 문서일수록 높은 점수를 준다 (BM25 순서가 거꾸로 뒤집힌다)."""

    def __init__(self):
        self.count = 0    # 채점한 문서 수

    def predict(self, pairs, **kw):
        self.count += len(pairs)
        return [float(n) for n in range(len(pairs))]


class RerankTest(unittest.TestCase):
    Q = "적에게 스칸다 씨앗을 새기는 스킬이 뭐야?"

    def run_search(self, env=None, load=None, **kw):
        """가짜 리랭커로 검색 -> (근거 문서, 채점한 문서 수)."""
        fake = FakeReranker()
        settings = {"GBA_RERANK": "on", "GBA_FUSION": "bm25", "GBA_RERANK_TOP_N": "10"}
        settings.update(env or {})
        with mock.patch.object(doc_search, "load_reranker", side_effect=load or (lambda name: fake)), \
                mock.patch.dict(os.environ, settings), mock.patch("builtins.print"):
            return search_docs(self.Q, **{"kinds": ("talent",), **kw}), fake.count

    def ids(self, docs):
        return [d["doc_id"] for d in docs]

    def test_default_is_off(self):
        with mock.patch.dict(os.environ):
            for name in ("GBA_RERANK", "GBA_RERANK_MODEL", "GBA_RERANK_TOP_N"):
                os.environ.pop(name, None)
            self.assertEqual(rerank_settings(), ("off", "dragonkue/bge-reranker-v2-m3-ko", 10))

    def test_order_changes_and_bm25_score_stays(self):
        before, _ = self.run_search({"GBA_RERANK": "off"}, k=10)
        after, _ = self.run_search(k=10)
        self.assertEqual(self.ids(after), self.ids(before)[::-1])
        self.assertEqual({d["doc_id"]: d["score"] for d in after}, {d["doc_id"]: d["score"] for d in before})
        self.assertEqual(after[0]["rerank_score"], 9.0)

    def test_scores_only_top_n(self):
        self.assertEqual(self.run_search()[1], 10)

    def test_rest_follows_after_top_n(self):
        before, _ = self.run_search({"GBA_RERANK": "off"}, k=5)
        after, count = self.run_search({"GBA_RERANK_TOP_N": "2"}, k=5)
        a = self.ids(before)
        self.assertEqual(count, 2)
        self.assertEqual(self.ids(after), [a[1], a[0]] + a[2:])
        self.assertIsNone(after[2]["rerank_score"])

    def test_character_question_is_skipped(self):
        docs, count = self.run_search(character="나히다")
        self.assertEqual(count, 0)
        self.assertTrue(docs)
        self.assertIsNone(docs[0]["rerank_score"])

    def test_use_rerank_false_is_skipped(self):
        before, _ = self.run_search({"GBA_RERANK": "off"})
        after, count = self.run_search(use_rerank=False)
        self.assertEqual(count, 0)
        self.assertEqual(after, before)

    def test_model_error_falls_back_to_bm25(self):
        before, _ = self.run_search({"GBA_RERANK": "off"})
        after, _ = self.run_search(load=OSError("모델을 받을 수 없음"))
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
