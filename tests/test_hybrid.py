"""하이브리드 검색 (심화 2-1): 결합 방식 설정, 벡터 점수 근거 판정, 임베딩에 없는 문서.

임베딩 파일과 모델 없이 돌도록 가짜 벡터를 넣어 확인한다.
실행: python3 -m unittest tests.test_hybrid -v
"""
import os
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:          # numpy는 requirements-llm.txt에만 있다 (core는 표준 라이브러리만)
    np = None

from core import doc_search
from core.doc_search import fuse, fusion_settings, judge_evidence, search_docs


class FakeEmbedder:  # numpy가 있을 때만 쓴다
    """질문이 무엇이든 [1, 0] 방향 벡터를 돌려준다."""

    def encode(self, texts, **kw):
        return np.array([[1.0, 0.0]], dtype="float32")


def fake_vectors(scores):
    """{doc_id: 코사인} -> load_vectors()와 같은 모양 (임베더, 벡터, id 목록)."""
    ids = list(scores)
    vecs = np.array([[s, (1 - s * s) ** 0.5] for s in scores.values()], dtype="float32")
    return FakeEmbedder(), vecs, ids


class FusionSettingsTest(unittest.TestCase):
    def test_default_is_weighted_07(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GBA_FUSION", None)
            os.environ.pop("GBA_KEYWORD_WEIGHT", None)
            self.assertEqual(fusion_settings(), ("weighted", 0.7))

    def test_env_changes_method(self):
        with mock.patch.dict(os.environ, {"GBA_FUSION": "RRF", "GBA_KEYWORD_WEIGHT": "0.9"}):
            self.assertEqual(fusion_settings(), ("rrf", 0.9))

    def test_unknown_method_raises(self):
        with mock.patch.dict(os.environ, {"GBA_FUSION": "bm26"}):
            with self.assertRaises(ValueError):
                fusion_settings()


class FuseTest(unittest.TestCase):
    B = [("a", 10.0), ("b", 5.0), ("c", 1.0)]
    V = {"a": 0.1, "b": 0.2, "c": 0.9}

    def test_vector_only(self):
        self.assertEqual(fuse(self.B, self.V, "vector", 0.7), ["c", "b", "a"])

    def test_weighted_keyword_heavy(self):
        self.assertEqual(fuse(self.B, self.V, "weighted", 0.9)[0], "a")

    def test_weighted_vector_heavy(self):
        self.assertEqual(fuse(self.B, self.V, "weighted", 0.1)[0], "c")

    def test_rrf_keeps_all(self):
        self.assertEqual(set(fuse(self.B, self.V, "rrf", 0.7)), {"a", "b", "c"})


@unittest.skipIf(np is None, "numpy 없음")
class SearchWithVectorsTest(unittest.TestCase):
    Q = "적에게 스칸다 씨앗을 새기는 스킬이 뭐야?"
    GOLD = "talent:nahida:combat2"

    def run_search(self, scores, method):
        with mock.patch.object(doc_search, "load_vectors", return_value=fake_vectors(scores)), \
                mock.patch.dict(os.environ, {"GBA_FUSION": method}):
            return search_docs(self.Q, kinds=("talent",))

    def test_bm25_ignores_vectors(self):
        with mock.patch.object(doc_search, "load_vectors") as lv, mock.patch.dict(os.environ, {"GBA_FUSION": "bm25"}):
            docs = search_docs(self.Q, kinds=("talent",))
        lv.assert_not_called()
        self.assertEqual(docs[0]["doc_id"], self.GOLD)
        self.assertIsNone(docs[0]["vector_score"])

    def test_vector_only_follows_vectors(self):
        docs = self.run_search({"talent:zhongli:combat3": 0.95, self.GOLD: 0.2}, "vector")
        self.assertEqual(docs[0]["doc_id"], "talent:zhongli:combat3")
        self.assertLess(docs[0]["score"], 25)                    # score는 합친 점수가 아니라 BM25 점수 그대로
        self.assertAlmostEqual(docs[0]["vector_score"], 0.95, places=3)

    def test_missing_doc_in_embeddings_is_not_error(self):
        # 임베딩 파일에 문서가 하나뿐이어도 오류 없이 검색 (나머지는 BM25 점수로만)
        docs = self.run_search({"talent:zhongli:combat3": 0.5}, "weighted")
        self.assertTrue(docs)
        self.assertEqual(docs[0]["doc_id"], self.GOLD)

    def test_no_embedding_file_falls_back_to_bm25(self):
        with mock.patch.object(doc_search, "load_vectors", return_value=None):
            docs = search_docs(self.Q, kinds=("talent",))
        self.assertEqual(docs[0]["doc_id"], self.GOLD)
        self.assertIsNone(docs[0]["vector_score"])


class JudgeWithVectorTest(unittest.TestCase):
    DOC = {"doc_id": "x", "title": "", "text": "", "score": 3.0, "vector_score": 0.8}

    def test_vector_rescues_low_bm25(self):
        self.assertTrue(judge_evidence("", [self.DOC], min_vector=0.7)[0])

    def test_low_vector_still_refused(self):
        self.assertFalse(judge_evidence("", [self.DOC], min_vector=0.9)[0])

    def test_no_vector_threshold_means_bm25_only(self):
        with mock.patch.object(doc_search, "DOC_MIN_VECTOR", None):
            self.assertFalse(judge_evidence("", [self.DOC])[0])

    def test_missing_vector_score(self):
        doc = dict(self.DOC, vector_score=None)
        self.assertFalse(judge_evidence("", [doc], min_vector=0.1)[0])


if __name__ == "__main__":
    unittest.main()
