#!/usr/bin/env python
"""單元測試：盤中價差分析工具（2026-12-10，v1.1.65）

`scripts/intraday_gap_analysis.py` 是本專案回答「值得每 10 分鐘盯盤嗎」的唯一量測工具：
它讀主程式寫的 `logs/intraday_buckets.jsonl`，算「當日最好的 10 分鐘價」相對「13:25 下單價」
能便宜多少 bp，再跟來回成本（≈59 bp）比。

口徑錯誤的代價：結論會被算反（讓人以為盯盤有利）。所以這支鎖住三件事：
1. **只取 13:25 之前的格**當參考（13:25 後的價格不該被當成「下單前就能看到」）。
2. **同日、逐檔**分組，跨日不混算；缺時間戳／壞價要跳過而不是當成 0。
3. 摘要統計（中位／p10／p90）用最近幾筆格數算對。
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _load():
    spec = importlib.util.spec_from_file_location(
        "intraday_gap_analysis", _ROOT / "scripts" / "intraday_gap_analysis.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(rows):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    os.close(fd)
    Path(path).write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


class TestLoadRows(unittest.TestCase):
    def setUp(self):
        self.m = _load()

    def test_groups_by_date_and_symbol(self):
        p = _write([
            {"ts": "2026-12-10T09:00:00", "date": "2026-12-10", "symbol": "2330", "px": 100},
            {"ts": "2026-12-10T09:10:00", "date": "2026-12-10", "symbol": "2330", "px": 101},
            {"ts": "2026-12-10T09:00:00", "date": "2026-12-10", "symbol": "2317", "px": 50},
        ])
        data, bad = self.m.load_rows(p)
        self.assertEqual(bad, 0)
        self.assertEqual(sorted(data), ["2026-12-10"])
        self.assertEqual(sorted(data["2026-12-10"]), ["2317", "2330"])
        self.assertEqual(len(data["2026-12-10"]["2330"]), 2)

    def test_bad_lines_are_skipped_not_zeroed(self):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        Path(path).write_text('not json\n{"ts":"x","symbol":"2330","px":0}\n'
                              '{"ts":"2026-12-10T09:00:00","symbol":"2330","px":100}\n',
                              encoding="utf-8")
        data, bad = self.m.load_rows(path)
        self.assertGreaterEqual(bad, 2, '壞行與 px<=0 都要計入 bad，不能被當成 0 價')
        self.assertEqual(len(data["2026-12-10"]["2330"]), 1)

    def test_missing_file_returns_empty(self):
        data, bad = self.m.load_rows("/nonexistent/x.jsonl")
        self.assertEqual(data, {})
        self.assertEqual(bad, 0)

    def test_symbol_filter(self):
        p = _write([
            {"ts": "2026-12-10T09:00:00", "date": "2026-12-10", "symbol": "2330", "px": 100},
            {"ts": "2026-12-10T09:00:00", "date": "2026-12-10", "symbol": "2317", "px": 50},
        ])
        data, _ = self.m.load_rows(p, symbol="2317")
        self.assertEqual(list(data["2026-12-10"]), ["2317"])

    def test_bid_ask_mid_rows_are_excluded(self):
        """v1.1.68：成形價（最佳買賣價中價）不是成交價 ⇒ 不可進「盤中最好價」的統計。

        12/29 09:00 的 2207 `px=561` 就是中價（玉山當天第一筆成交在 09:02:45）：
        拿它當成交價會讓 `best_low` 憑空多一個低點，把價差算得比實際好。
        """
        p = _write([
            {"ts": "2026-12-29T09:00:00", "date": "2026-12-29", "symbol": "2207",
             "px": 561, "px_source": "mis_bid_ask_mid"},
            {"ts": "2026-12-29T09:10:00", "date": "2026-12-29", "symbol": "2207",
             "px": 564, "px_source": "esun_last"},
            {"ts": "2026-12-29T13:25:00", "date": "2026-12-29", "symbol": "2207",
             "px": 570, "px_source": "esun_last"},
        ])
        data, bad = self.m.load_rows(p)
        self.assertEqual(bad, 1, '成形價那一格要計入略過')
        pts = data["2026-12-29"]["2207"]
        self.assertEqual([px for _, px in pts], [564.0, 570.0], '561 那一格要被排除')
        g = self.m.gaps_for_series(pts)
        self.assertEqual(g["best_low"], 564.0, 'best_low 不可用 561（中價）')

    def test_mis_last_and_legacy_rows_stay_usable(self):
        """`mis_last`（MIS 當日成交價）與沒有 `px_source` 的舊資料都仍是真成交價。"""
        p = _write([
            {"ts": "2026-12-29T09:10:00", "date": "2026-12-29", "symbol": "2207",
             "px": 564, "px_source": "mis_last"},
            {"ts": "2026-12-29T13:25:00", "date": "2026-12-29", "symbol": "2207", "px": 570},
        ])
        data, bad = self.m.load_rows(p)
        self.assertEqual(bad, 0)
        self.assertEqual([px for _, px in data["2026-12-29"]["2207"]], [564.0, 570.0])


class TestGaps(unittest.TestCase):
    def setUp(self):
        self.m = _load()

    def test_reference_is_last_bucket_before_1325(self):
        pts = [((9, 0), 100.0), ((10, 0), 98.0), ((13, 20), 101.0),
               ((13, 25), 102.0), ((13, 29), 120.0)]
        g = self.m.gaps_for_series(pts)
        self.assertEqual(g["ref"], 102.0, '參考價＝13:25 那一格，不是 13:29')
        self.assertEqual(g["best_low"], 98.0)
        self.assertAlmostEqual(g["gap_buy_bp"], (102.0 - 98.0) / 102.0 * 10000.0, places=4)

    def test_after_1325_points_are_excluded(self):
        """13:25 之後的價格不能算進「下單前可看到」的最優價。"""
        pts = [((13, 20), 100.0), ((13, 25), 100.0), ((13, 29), 90.0)]
        g = self.m.gaps_for_series(pts)
        self.assertEqual(g["best_low"], 100.0, '13:29 的 90 元不可用')
        self.assertAlmostEqual(g["gap_buy_bp"], 0.0)

    def test_fallback_to_last_point_when_no_morning_data(self):
        pts = [((13, 26), 100.0), ((13, 28), 101.0)]
        g = self.m.gaps_for_series(pts)
        self.assertEqual(g["ref"], 101.0)

    def test_empty_and_bad_series(self):
        self.assertIsNone(self.m.gaps_for_series([]))
        self.assertIsNone(self.m.gaps_for_series([((9, 0), 0.0)]))

    def test_sell_gap_uses_high(self):
        pts = [((9, 0), 100.0), ((11, 0), 103.0), ((13, 25), 101.0)]
        g = self.m.gaps_for_series(pts)
        self.assertAlmostEqual(g["gap_sell_bp"], (103.0 - 101.0) / 101.0 * 10000.0, places=4)


class TestSummarize(unittest.TestCase):
    def setUp(self):
        self.m = _load()

    def test_quartiles(self):
        s = self.m.summarize([10, 20, 30, 40, 50])
        self.assertEqual(s["n"], 5)
        self.assertAlmostEqual(s["median"], 30.0)
        self.assertAlmostEqual(s["p10"], 10.0)
        self.assertAlmostEqual(s["p90"], 50.0)

    def test_empty(self):
        self.assertEqual(self.m.summarize([]), {})
        self.assertEqual(self.m.summarize(None), {})


class TestThresholdWording(unittest.TestCase):
    def test_round_trip_cost_is_the_documented_number(self):
        m = _load()
        self.assertAlmostEqual(m.ROUND_TRIP_BP, 59.0, places=1)
        self.assertEqual(m.REF_HHMM, (13, 25), '參考時點必須是日K下單窗口起點')


if __name__ == "__main__":
    unittest.main()
