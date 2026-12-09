#!/usr/bin/env python
"""單元測試：盤中成交模型的近似（2026-12-09，v1.1.62）

## 背景

使用者問「日內起伏很大，進出時機能不能改以 10/30 分鐘為一單位」。在不採購分K歷史的前提下，
回測只能用**日K OHLC** 近似盤中路徑（`core/backtest_rules.intraday_stop_fill`／`ladder_fill`）。
這支測試釘住三件事：

1. **方向要保守**：跳空開低時停損必須成交在**開盤價**（比門檻更差），不能偷偷用比較好的門檻價。
2. **不知道就不假裝知道**：缺欄／NaN／非正價 ⇒ 不成交（回 0），不猜。
3. **口徑要進檔名**：`close` 是基準值不加註；`next_open`／`ladder`／`stop_intraday` 必須加註，
   否則同一個窗口的兩次執行會覆蓋同一個 `results/*`（2026-11-05 的 `strat_mode` 事故同型）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.backtest_rules import (ENV_OVERRIDE_KEYS, caliber_tag, intraday_stop_fill,  # noqa: E402
                                 ladder_fill)


def _row(o, h, l, c):
    return {"open": o, "high": h, "low": l, "close": c}


class TestIntradayStopFill(unittest.TestCase):
    def test_gap_down_fills_at_open_worse_than_threshold(self):
        """開盤就跌破門檻 ⇒ 成交在開盤價（比門檻更差）＝保守方向。"""
        self.assertEqual(intraday_stop_fill(_row(90, 92, 88, 91), 95), 90.0)

    def test_intraday_touch_fills_at_threshold(self):
        self.assertEqual(intraday_stop_fill(_row(100, 101, 94, 99), 95), 95.0)

    def test_no_touch_returns_zero(self):
        self.assertEqual(intraday_stop_fill(_row(100, 101, 96, 99), 95), 0.0)

    def test_exactly_at_threshold(self):
        """`stop_hit` 的口徑是 ≤ ⇒ 剛好觸價就算觸發。"""
        self.assertEqual(intraday_stop_fill(_row(100, 101, 95, 96), 95), 95.0)

    def test_missing_or_nan_row_never_fills(self):
        for row in (None, {}, _row(float("nan"), 1, 1, 1), _row(0, 1, 1, 1), _row("x", 1, 1, 1)):
            self.assertEqual(intraday_stop_fill(row, 95), 0.0, f"row={row!r}")

    def test_bad_threshold_never_fills(self):
        for thr in (0, -1, None, "abc"):
            self.assertEqual(intraday_stop_fill(_row(100, 101, 90, 99), thr), 0.0, f"thr={thr!r}")

    def test_accepts_pandas_series(self):
        import pandas as pd
        s = pd.Series({"open": 100.0, "high": 101.0, "low": 90.0, "close": 92.0})
        self.assertEqual(intraday_stop_fill(s, 95), 95.0)


class TestLadderFill(unittest.TestCase):
    def test_buy_opens_below_limit_gets_open_price(self):
        """買單限價 99：開盤 98 已在限價內 ⇒ 成交 98（比限價更便宜）。"""
        self.assertEqual(ladder_fill(_row(98, 100, 97, 99), "buy", 99), 98.0)

    def test_buy_limit_touched_fills_at_limit(self):
        self.assertEqual(ladder_fill(_row(101, 102, 98.5, 100), "buy", 99), 99.0)

    def test_buy_not_touched(self):
        self.assertEqual(ladder_fill(_row(101, 102, 99.5, 100), "buy", 99), 0.0)

    def test_sell_opens_above_limit_gets_open_price(self):
        self.assertEqual(ladder_fill(_row(102, 103, 100, 101), "sell", 101), 102.0)

    def test_sell_limit_touched_fills_at_limit(self):
        self.assertEqual(ladder_fill(_row(100, 101.5, 99, 100), "sell", 101), 101.0)

    def test_sell_not_touched(self):
        self.assertEqual(ladder_fill(_row(100, 100.5, 99, 100), "sell", 101), 0.0)

    def test_gap_guard_blocks_far_gap(self):
        """跳空超過上限 ⇒ 不追（回 0）。開盤 110 對前收 100＝+10% > 3% 上限。"""
        self.assertEqual(ladder_fill(_row(110, 111, 108, 109), "buy", 120,
                                     prev_close=100, gap_max_pct=3), 0.0)

    def test_gap_guard_passes_small_gap(self):
        self.assertGreater(ladder_fill(_row(101, 102, 98, 100), "buy", 99,
                                       prev_close=100, gap_max_pct=3), 0)

    def test_gap_guard_without_prev_close_is_inactive(self):
        self.assertEqual(ladder_fill(_row(110, 111, 108, 109), "buy", 120), 110.0)

    def test_unknown_side_raises(self):
        with self.assertRaises(ValueError):
            ladder_fill(_row(100, 101, 99, 100), "hold", 100)

    def test_missing_row_or_limit(self):
        self.assertEqual(ladder_fill(None, "buy", 100), 0.0)
        self.assertEqual(ladder_fill(_row(100, 101, 99, 100), "buy", 0), 0.0)
        self.assertEqual(ladder_fill(_row(100, 101, 99, 100), "buy", "x"), 0.0)


class TestCaliberTag(unittest.TestCase):
    def test_close_is_baseline_without_suffix(self):
        base = caliber_tag("signal")
        self.assertEqual(base, caliber_tag("signal", exec_model="close", stop_mode="close"))

    def test_exec_model_in_filename(self):
        self.assertIn("_execladder", caliber_tag("signal", exec_model="ladder"))
        self.assertIn("_execnext_open", caliber_tag("signal", exec_model="next_open"))

    def test_stop_mode_in_filename(self):
        self.assertIn("_stopintraday", caliber_tag("signal", stop_mode="intraday"))

    def test_new_env_knobs_are_override_protected(self):
        """`.env` 會 load_dotenv(override=True) ⇒ 明示 env 必須在保護名單裡才不會被吃掉。"""
        for key in ("EXEC_MODEL", "EXEC_LADDER_PCT", "EXEC_GAP_MAX_PCT", "STOP_INTRADAY"):
            self.assertIn(key, ENV_OVERRIDE_KEYS, f"{key} 必須進 ENV_OVERRIDE_KEYS")


if __name__ == "__main__":
    unittest.main()
