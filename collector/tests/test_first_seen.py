"""처음 수록된 버전 찾기 (심화 1-1 '작성일'). 실행: cd collector && python3 -m unittest tests.test_first_seen -v"""
import unittest

from patchnotes.first_seen import added_text, is_next_version


class FirstSeenTest(unittest.TestCase):
    def test_is_next_version(self):
        self.assertTrue(is_next_version("6.6", "6.7"))
        self.assertTrue(is_next_version("4.8", "5.0"))      # 다음 큰 버전의 .0
        self.assertFalse(is_next_version("1.5", "2.5"))     # 중간 버전 커밋이 빠진 구간
        self.assertFalse(is_next_version("6.6", "6.8"))

    def test_added_text(self):
        self.assertEqual(added_text({"version": "7.2", "after": "7.1", "exact": True}), "7.2")
        self.assertEqual(added_text({"version": "2.5", "after": "1.5", "exact": False}), "1.5 이후 ~ 2.5")
        self.assertEqual(added_text({"version": "1.5", "after": None, "exact": False}), "1.5 또는 그 이전")


if __name__ == "__main__":
    unittest.main()
