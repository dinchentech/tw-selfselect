#!/usr/bin/env python
"""單元測試：`core/bar_clock.py` 的盤中 bucket 數學（v1.1.62）

背景：使用者 2026-12-09 裁定「日K訊號不動，但停損與進出時機改以盤中 10/30 分鐘為單位」。
這支時鐘是那個決定的唯一時間來源 ⇒ 邊界（開盤／收盤／跨 bucket）必須逐位正確，
否則停損會在錯誤的時刻判定、或同一個 10 分鐘內重複下單。
"""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import bar_clock as bc  # noqa: E402

D = datetime


class TestIntervalKnobs(unittest.TestCase):
    def test_default_is_ten_minutes(self):
        self.assertEqual(bc.interval_minutes(""), 10)
        self.assertEqual(bc.interval_minutes(None), 10)

    def test_valid_values_pass_through(self):
        for v in (1, 5, 10, 15, 30, 60):
            self.assertEqual(bc.interval_minutes(str(v)), v, f'{v} 應該被接受')

    def test_bad_value_falls_back_to_ten(self):
        self.assertEqual(bc.interval_minutes("7"), 10, '不支援的值回退 10，不可拋例外')
        self.assertEqual(bc.interval_minutes("abc"), 10)

    def test_stop_minutes_follows_bar_interval_when_unset(self):
        old = os.environ.pop("STOP_CHECK_MIN", None)
        old_bar = os.environ.get("BAR_INTERVAL_MIN")
        try:
            os.environ["BAR_INTERVAL_MIN"] = "30"
            self.assertEqual(bc.stop_minutes(), 30, '未設 STOP_CHECK_MIN ⇒ 跟隨 BAR_INTERVAL_MIN')
            os.environ["STOP_CHECK_MIN"] = "5"
            self.assertEqual(bc.stop_minutes(), 5, '明示值優先')
            os.environ["STOP_CHECK_MIN"] = "0"
            self.assertEqual(bc.stop_minutes(), 1, '0＝每圈（等價於 1 分鐘 bucket）')
            os.environ["STOP_CHECK_MIN"] = "-3"
            self.assertEqual(bc.stop_minutes(), 30, '負值回退 BAR_INTERVAL_MIN')
        finally:
            if old is None:
                os.environ.pop("STOP_CHECK_MIN", None)
            else:
                os.environ["STOP_CHECK_MIN"] = old
            if old_bar is None:
                os.environ.pop("BAR_INTERVAL_MIN", None)
            else:
                os.environ["BAR_INTERVAL_MIN"] = old_bar

    def test_stop_window_mode_default_is_close(self):
        self.assertEqual(bc.stop_window_mode(None), "close")
        self.assertEqual(bc.stop_window_mode("intraday"), "intraday")
        self.assertEqual(bc.stop_window_mode("盤中"), "intraday")
        self.assertEqual(bc.stop_window_mode("whatever"), "close", '不認識的值要安全回退 close')

    def test_snapshots_default_on(self):
        self.assertTrue(bc.snapshots_enabled("1"))
        self.assertTrue(bc.snapshots_enabled(None))
        self.assertFalse(bc.snapshots_enabled("0"))
        self.assertFalse(bc.snapshots_enabled("false"))


class TestSession(unittest.TestCase):
    def test_session_bounds(self):
        self.assertFalse(bc.in_session(D(2026, 12, 8, 8, 59)))
        self.assertTrue(bc.in_session(D(2026, 12, 8, 9, 0)))
        self.assertTrue(bc.in_session(D(2026, 12, 8, 13, 30)))
        self.assertFalse(bc.in_session(D(2026, 12, 8, 13, 31)))

    def test_bucket_index_anchors_at_open(self):
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 9, 0), 10), 0)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 9, 9), 10), 0)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 9, 10), 10), 1)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 9, 30), 30), 1)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 13, 20), 10), 26)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 13, 29), 10), 26)
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 13, 30), 10), 27)

    def test_bucket_index_outside_session_is_none(self):
        self.assertIsNone(bc.bucket_index(D(2026, 12, 8, 8, 45), 10))
        self.assertIsNone(bc.bucket_index(D(2026, 12, 8, 13, 31), 10))
        self.assertEqual(bc.bucket_index(D(2026, 12, 8, 9, 0), 0), 0, '0 分鐘視為 1（每分鐘一格）')

    def test_bucket_key_differs_across_days(self):
        k1 = bc.bucket_key(D(2026, 12, 8, 10, 3), 10)
        k2 = bc.bucket_key(D(2026, 12, 9, 10, 3), 10)
        self.assertNotEqual(k1, k2, '跨日必須視為不同 bucket（不然隔天不會判定）')

    def test_bucket_end_caps_at_close(self):
        self.assertEqual(bc.bucket_end(D(2026, 12, 8, 9, 3), 10), D(2026, 12, 8, 9, 10))
        self.assertEqual(bc.bucket_end(D(2026, 12, 8, 9, 3), 30), D(2026, 12, 8, 9, 30))
        self.assertEqual(bc.bucket_end(D(2026, 12, 8, 13, 25), 30), D(2026, 12, 8, 13, 30))
        self.assertEqual(bc.bucket_end(D(2026, 12, 8, 13, 30), 10), D(2026, 12, 8, 13, 30))
        self.assertIsNone(bc.bucket_end(D(2026, 12, 8, 8, 0), 10))


class TestBucketDue(unittest.TestCase):
    def test_first_check_of_day_is_due(self):
        self.assertTrue(bc.bucket_due(None, D(2026, 12, 8, 10, 0), 10))

    def test_same_bucket_is_not_due(self):
        prev = bc.bucket_key(D(2026, 12, 8, 9, 1), 10)
        self.assertFalse(bc.bucket_due(prev, D(2026, 12, 8, 9, 9), 10))
        self.assertTrue(bc.bucket_due(prev, D(2026, 12, 8, 9, 10), 10))

    def test_outside_session_never_due(self):
        prev = bc.bucket_key(D(2026, 12, 8, 13, 0), 10)
        self.assertFalse(bc.bucket_due(prev, D(2026, 12, 8, 13, 31), 10))
        self.assertFalse(bc.bucket_due(prev, D(2026, 12, 8, 8, 0), 10))

    def test_late_loop_still_fires_once(self):
        """主迴圈 60 秒一圈＋API 延遲：跨了 3 個 bucket 也只補判一次，不會連發。"""
        prev = bc.bucket_key(D(2026, 12, 8, 9, 1), 10)
        now = D(2026, 12, 8, 9, 31)          # 落後 3 個 bucket
        self.assertTrue(bc.bucket_due(prev, now, 10))
        self.assertFalse(bc.bucket_due(bc.bucket_key(now, 10), now, 10), '同一圈只能判一次')

    def test_thirty_minute_buckets(self):
        prev = bc.bucket_key(D(2026, 12, 8, 9, 0), 30)
        self.assertFalse(bc.bucket_due(prev, D(2026, 12, 8, 9, 29), 30), '09:00–09:29 同一個 bucket')
        self.assertTrue(bc.bucket_due(prev, D(2026, 12, 8, 9, 30), 30), '09:30 進下一格')


if __name__ == '__main__':
    unittest.main()
