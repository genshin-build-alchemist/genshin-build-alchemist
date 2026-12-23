"""운영 현황 탭 집계 테스트 (dashboard/lib/live.py summarize). 가짜 행만 써서 DB 없이 돈다.

실행: python3 -m unittest tests.test_ops_metrics -v
"""
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

# 대시보드는 `from lib import ...` 로 불러오는 구조라, dashboard/ 폴더를 import 경로에 넣는다
DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard"
if str(DASHBOARD) not in sys.path:
    sys.path.insert(0, str(DASHBOARD))

try:
    from lib import live  # noqa: E402
except ModuleNotFoundError as e:
    if e.name != "streamlit":
        raise
    # 루트 requirements.txt에는 streamlit이 없다 (대시보드 전용). 없으면 이 파일만 건너뛴다
    raise unittest.SkipTest("streamlit이 없어 운영 현황 테스트를 건너뜀 (pip install streamlit)")


def row(day, route="lookup", found=True, seconds=1.0, answered_by="data", phrased_by="template", hour=12):
    """가짜 대화 기록 1줄 (DB 에서 가져오는 6칸과 같은 모양). day = 12월 며칠, 시각은 한국 시간."""
    return {"asked_at": datetime(2026, 12, day, hour, 0, tzinfo=live.KST), "route": route, "found": found,
            "seconds": seconds, "answered_by": answered_by, "phrased_by": phrased_by}


class RefusalTest(unittest.TestCase):
    def test_refusal_rate_counts_found_false(self):
        # 4개 중 found=false 1개 -> 답변 거절 비율 0.25
        rows = [row(20), row(20, found=False), row(21), row(21)]
        s = live.summarize(rows)
        self.assertEqual((s["n"], s["refused"]), (4, 1))
        self.assertAlmostEqual(s["refusal_rate"], 0.25)

    def test_found_none_is_not_refused(self):
        # found 가 비어 있으면(None) 거절로 세지 않는다 (False 일 때만 거절)
        s = live.summarize([row(20, found=None), row(20, found=False)])
        self.assertEqual(s["refused"], 1)

    def test_empty_rows(self):
        s = live.summarize([])
        self.assertEqual((s["n"], s["refused"], s["refusal_rate"], s["routes"], s["daily"]), (0, 0, None, [], []))
        self.assertIsNone(s["seconds"]["avg"])


class SourceTest(unittest.TestCase):
    def test_none_answered_by_is_left_out_of_denominator(self):
        # 칸 추가 이전 기록(None) 2개는 분모에서 빠진다 -> data 3 / model 1 = 기록된 4개 기준
        rows = [row(20)] * 3 + [row(20, answered_by="model")] + [row(20, answered_by=None, phrased_by=None)] * 2
        a = live.summarize(rows)["answered_by"]
        self.assertEqual((a["known"], a["missing"]), (4, 2))
        self.assertEqual(a["counts"], {"data": 3, "model": 1})
        self.assertAlmostEqual(a["rates"]["data"], 0.75)
        self.assertAlmostEqual(a["rates"]["model"], 0.25)

    def test_phrased_by_counted_separately(self):
        # answered_by 는 있고 phrased_by 만 비어 있는 행: 각 칸마다 따로 뺀다
        rows = [row(20, phrased_by="model"), row(20, phrased_by=None), row(20)]
        p = live.summarize(rows)["phrased_by"]
        self.assertEqual((p["known"], p["missing"]), (2, 1))
        self.assertAlmostEqual(p["rates"]["template"], 0.5)
        self.assertEqual(live.summarize(rows)["answered_by"]["known"], 3)

    def test_all_none_has_no_rates(self):
        a = live.summarize([row(20, answered_by=None)])["answered_by"]
        self.assertEqual((a["known"], a["missing"], a["rates"]), (0, 1, {}))


class RouteTest(unittest.TestCase):
    def test_route_counts_share_and_refusal(self):
        rows = ([row(20, "lookup")] * 5 + [row(20, "filter"), row(20, "filter", found=False)]
                + [row(20, "unknown", found=False, seconds=0.5)])
        routes = live.summarize(rows)["routes"]
        # 많은 순서: lookup 5 -> filter 2 -> unknown 1
        self.assertEqual([(r["route"], r["n"], r["refused"]) for r in routes],
                         [("lookup", 5, 0), ("filter", 2, 1), ("unknown", 1, 1)])
        self.assertAlmostEqual(routes[0]["share"], 5 / 8)
        self.assertAlmostEqual(routes[1]["refusal_rate"], 0.5)
        self.assertAlmostEqual(routes[2]["avg_seconds"], 0.5)
        self.assertEqual(sum(r["n"] for r in routes), 8)     # 경로별 합 = 전체 질문 수

    def test_route_label(self):
        self.assertEqual(live.route_label("lookup"), "캐릭터 조회 (lookup)")
        self.assertEqual(live.route_label("new_route"), "new_route")     # 모르는 경로는 코드 그대로


class TimeAndDailyTest(unittest.TestCase):
    def test_seconds_skip_missing(self):
        # 응답 시간이 없는 행(None)은 평균·중앙값·최대에서 뺀다
        rows = [row(20, seconds=1.0), row(20, seconds=3.0), row(21, seconds=2.0, route="patch"), row(21, seconds=None)]
        s = live.summarize(rows)
        self.assertEqual((s["seconds"]["avg"], s["seconds"]["median"], s["seconds"]["max"], s["seconds"]["n"]),
                         (2.0, 2.0, 3.0, 3))
        self.assertEqual(s["slowest"], {"date": date(2026, 12, 20), "route": "lookup"})

    def test_daily_fills_empty_days(self):
        # 12/19 ~ 12/21 중 12/20 에는 질문이 없다 -> 0개로 채운다, 하루 평균 = 3개 / 3일
        rows = [row(19, seconds=1.0), row(21, seconds=2.0), row(21, found=False, seconds=4.0)]
        s = live.summarize(rows, date(2026, 12, 19), date(2026, 12, 21))
        self.assertEqual([(d["date"].day, d["n"], d["refused"]) for d in s["daily"]], [(19, 1, 0), (20, 0, 0), (21, 2, 1)])
        self.assertIsNone(s["daily"][1]["avg_seconds"])
        self.assertAlmostEqual(s["daily"][2]["avg_seconds"], 3.0)
        self.assertAlmostEqual(s["per_day"], 1.0)

    def test_date_is_korea_time(self):
        # UTC 12/20 16:00 = 한국 12/21 01:00 -> 12/21 로 센다
        from datetime import timezone
        utc_row = {**row(20), "asked_at": datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)}
        self.assertEqual(live.summarize([utc_row])["daily"][0]["date"], date(2026, 12, 21))


class PeriodTest(unittest.TestCase):
    def test_since_is_start_of_day(self):
        # 7일 = 오늘 포함 7일 -> 6일 전 0시 (한국 시간). 같은 날에는 값이 같아서 10분 캐시가 다시 쓰인다
        since = live.since_of("7d", today=date(2026, 12, 21))
        self.assertEqual(since, datetime(2026, 12, 15, 0, 0, tzinfo=live.KST))
        self.assertEqual(live.since_of("today", today=date(2026, 12, 21)).date(), date(2026, 12, 21))
        self.assertEqual(live.since_of("all"), live.ALL_SINCE)
        self.assertEqual(live.since_of("???", today=date(2026, 12, 21)), since)     # 모르는 값은 기본 7일


if __name__ == "__main__":
    unittest.main()
