"""문서 전처리 테스트 (P1 기본 단계 1-1). 실행: python3 -m unittest tests.test_documents -v

- 작은 원본 묶음(fixtures/genshin_db_mini)으로 정제 규칙을 검사하고
- 저장소에 들어 있는 결과(data/docs/documents_ko.jsonl)가 캐릭터 데이터와 맞는지 검사한다.
"""
import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from core.documents import (build_documents, clean, domain_docs, enemy_doc, growth_doc, is_growth_material,
                            make_report, material_doc, value_or_none, write_outputs)

HERE = Path(__file__).resolve().parent
MINI = HERE / "fixtures" / "genshin_db_mini"
MINI_PATCHES = HERE / "fixtures" / "patch_changes_mini.json"
ROOT = HERE.parent
DOCS = ROOT / "data" / "docs" / "documents_ko.jsonl"
TAG = re.compile(r"<[^>]+>")


class CleanTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean("<color=#FFD780FF>태양꽃</color>  을\n\n 만든다 "), "태양꽃 을\n만든다")
        self.assertEqual(clean(None), "")
        self.assertEqual(value_or_none("없음"), None)
        self.assertEqual(value_or_none(" 몬드 "), "몬드")


class BuildFromFixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs, cls.stats, cls.raw = build_documents(MINI, MINI_PATCHES)
        cls.by_id = {d["doc_id"]: d for d in cls.docs}

    def test_kinds_and_ids(self):
        kinds = Counter(d["kind"] for d in self.docs)
        self.assertEqual(kinds, Counter({"character": 2, "talent": 3, "constellation": 1,
                                         "weapon": 1, "artifact": 1, "patch": 1}))
        self.assertEqual(len(self.by_id), len(self.docs), "doc_id 중복")

    def test_no_tags_or_placeholders(self):
        for d in self.docs:
            self.assertIsNone(TAG.search(d["text"]), d["doc_id"])
            self.assertNotRegex(d["text"], r"\{\d\}", d["doc_id"])
        self.assertEqual(self.stats.tags_removed["talent"], 6)          # 여는 태그 + 닫는 태그

    def test_excluded_fields_not_in_text(self):
        text = "\n".join(d["text"] for d in self.docs)
        for word in ("테스트성우", "모라", "아주 긴 이야기", "ELEMENT_GEO"):
            self.assertNotIn(word, text)

    def test_empty_values(self):
        aether = self.by_id["character:aether"]
        self.assertIn("원소: 정보 없음", aether["text"])
        self.assertIn("지역: 정보 없음", aether["text"])
        self.assertTrue(aether["text"].startswith("아이테르\n"))          # 칭호가 없으면 괄호도 없음
        self.assertIsNone(aether["metadata"]["element"])
        self.assertIsNone(aether["metadata"]["region"])

    def test_character_metadata(self):
        meta = self.by_id["character:albedo"]["metadata"]
        self.assertEqual({k: meta[k] for k in ("name", "element", "weapon", "rarity", "region")},
                         {"name": "알베도", "element": "바위", "weapon": "한손검", "rarity": "5성", "region": "몬드"})

    def test_weapon_uses_filled_r1(self):
        text = self.by_id["weapon:absolution"]["text"]
        self.assertIn("치명타 피해가 20% 증가한다", text)
        self.assertIn("주옵션: 치명타 피해 9.6%", text)

    def test_duplicate_removed(self):
        self.assertEqual(self.stats.duplicates, [("weapon:absolution_dup", "weapon:absolution")])

    def test_talent_and_patch_docs(self):
        self.assertEqual(self.by_id["talent:albedo:combat2"]["metadata"]["slot"], "원소 스킬")
        self.assertIn("알베도 고유 특성 1", self.by_id["talent:albedo:passive1"]["text"])
        self.assertIn("신규 추가됨", self.by_id["patch:7.0:characters:alyosha"]["text"])

    def test_report_and_outputs(self):
        report = make_report(self.docs, self.stats, self.raw)
        for section in ("## 1. 전체 요약", "## 2. 정제 항목", "## 3. 제외한 필드", "## 4. 예시", "## 5. 개인정보"):
            self.assertIn(section, report)
        self.assertNotIn("테스트성우", report)                          # 비교표에도 성우 이름을 쓰지 않음
        with tempfile.TemporaryDirectory() as d:
            out = write_outputs(self.docs, report, d)
            lines = (out / "documents_ko.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(self.docs))


class NewKindsTest(unittest.TestCase):
    """심화 1-1에서 추가한 문서 종류: 비경·적·육성 재료·캐릭터 육성 재료."""

    def test_domain_tiers_grouped(self):
        tier = lambda n, lv, rewards: {"name": f"축성 비경: 테스트 성곽 {n}", "regionName": "수메르", "entranceName": "입구",
                                       "domainText": "성유물", "recommendedLevel": lv, "recommendedElements": ["풀 원소"],
                                       "rewardPreview": [{"name": "모라"}] + [{"name": r} for r in rewards],
                                       "disorder": ["원소 마스터리가 150pt 증가한다"], "monsterList": [{"name": "츄츄족"}],
                                       "description": "<color=#FFF>설명</color>"}
        docs = domain_docs({"testramparti": tier("I", 59, ["님프의 꿈"]), "testrampartii": tier("II", 69, ["님프의 꿈", "학사"])})
        self.assertEqual(len(docs), 1)
        d = docs[0]
        self.assertEqual(d["doc_id"], "domain:testrampart")
        self.assertIn("보상: 님프의 꿈, 학사", d["text"])            # 단계별 보상을 합치고 중복은 하나만
        self.assertNotIn("모라", d["text"])                          # 흔한 보상은 뺀다
        self.assertEqual(d["metadata"]["levels"], [59, 69])

    def test_enemy_and_material(self):
        e = enemy_doc("boss", {"name": "보스", "specialNames": ["보스", "다른 이름"], "enemyType": "BOSS",
                               "categoryText": "자동 장치", "rewardPreview": [{"name": "모험 경력"}, {"name": "마노"}],
                               "description": "설명"})
        self.assertTrue(e["text"].startswith("보스 (우두머리, 자동 장치)"))
        self.assertIn("다른 이름: 다른 이름", e["text"])
        self.assertIn("드랍: 마노", e["text"])
        m = {"name": "은혜", "rarity": 3, "typeText": "무기 돌파 소재", "dropDomainName": "연무 비경", "daysOfWeek": ["화요일"],
             "sources": ["슬롯-합성 가능 수량: {0}", "합성"], "description": "용도 한 줄.\n긴 설정 글"}
        self.assertTrue(is_growth_material(m))
        self.assertTrue(is_growth_material({"typeText": "몬드 지역 특산물"}))
        self.assertFalse(is_growth_material({"typeText": "식자재"}))
        text = material_doc("gift", m)["text"]
        self.assertIn("획득 비경: 연무 비경 (화요일)", text)
        self.assertIn("획득처: 합성", text)                           # 자리표시자 {0}가 있는 줄은 뺀다
        self.assertNotIn("긴 설정 글", text)

    def test_growth_sums_without_mora(self):
        char = {"name": "테스트", "costs": {"ascend1": [{"name": "모라", "count": 20000}, {"name": "가루", "count": 1}],
                                            "ascend2": [{"name": "가루", "count": 3}]}}
        talent = {"costs": {"lvl2": [{"name": "가르침", "count": 3}], "lvl3": [{"name": "가르침", "count": 2}]}}
        d = growth_doc("test", char, talent)
        self.assertIn("돌파 재료 (1~6단계 합계): 가루 4개", d["text"])
        self.assertIn("특성 재료 (특성 1개 Lv.2~10 합계): 가르침 5개", d["text"])
        self.assertNotIn("모라", d["text"])
        self.assertIsNone(growth_doc("none", {"name": "없음"}, None))


@unittest.skipUnless(DOCS.exists(), "data/docs/documents_ko.jsonl 이 없음 (python3 -m core.documents)")
class CommittedDocumentsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = [json.loads(line) for line in DOCS.read_text(encoding="utf-8").splitlines()]

    def test_counts_and_clean(self):
        kinds = Counter(d["kind"] for d in self.docs)
        self.assertEqual(kinds["character"], 126)
        self.assertEqual(kinds["artifact"], 63)
        self.assertEqual(len({d["doc_id"] for d in self.docs}), len(self.docs))
        self.assertFalse([d["doc_id"] for d in self.docs if TAG.search(d["text"])])
        for kind in ("domain", "enemy", "material", "growth"):            # 심화 1-1 추가 종류
            self.assertGreater(kinds[kind], 0, kind)

    def test_common_metadata(self):
        # 심화 1-1: 모든 문서에 제목·카테고리·데이터 버전·작성일 (data/docs/metadata_schema.md)
        for d in self.docs:
            meta = d["metadata"]
            for key in ("title", "category", "data_version", "added_version", "added_when", "added_date"):
                self.assertTrue(meta.get(key), f"{d['doc_id']} {key}")
            self.assertRegex(meta["added_date"], r"^\d{4}-\d{2}-\d{2}$", d["doc_id"])

    def test_same_data_commit(self):
        # 검색 문서와 캐릭터·아이템 데이터는 같은 genshin-db 커밋에서 만든다 (core/documents.py DATA_COMMIT, core/kb_data.py)
        from core.documents import DATA_COMMIT
        for name in ("characters_ko.json", "items_ko.json"):
            data = json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))
            self.assertTrue(data["commit"].startswith(DATA_COMMIT), name)

    def test_character_docs_match_characters_ko(self):
        # 문서 메타데이터가 평가셋의 정답 출처(characters_ko.json)와 같아야 검색·평가가 어긋나지 않는다
        chars = {c["name"]: c for c in json.loads((ROOT / "data" / "characters_ko.json").read_text(encoding="utf-8"))["characters"]}
        docs = {d["metadata"]["name"]: d["metadata"] for d in self.docs if d["kind"] == "character"}
        self.assertEqual(set(docs), set(chars))
        for name, c in chars.items():
            for f in ("element", "weapon", "rarity", "region"):
                self.assertEqual(docs[name][f], c[f], f"{name} {f}")


if __name__ == "__main__":
    unittest.main()
