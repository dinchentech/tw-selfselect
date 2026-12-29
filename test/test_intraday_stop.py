#!/usr/bin/env python
"""回歸測試：盤中硬停損（2026-12-09，v1.1.62）

## 背景

使用者原話：

> 「當日之前都是以日為單位，但是當日之內可不可以改以每 10 分鐘或半小時為一單位，
>   因為一日內的起伏也很大？」

裁定：**日K訊號不動**（仍只在 13:25–13:30 判定，與回測同口徑），但硬停損改成盤中每 N 分鐘判定。
這支測試守住三件事：

1. **決策順序**：當沖防線（今天交易過就今天不再賣）必須排在價格比較之前；
   沒有報價／沒有成本基礎時絕不能停損（報價回 0 不能當成「跌到 0」）。
2. **閘門例外只有一個**：日K策略仍在收盤窗口才判定，唯一例外是「停損已觸發」。
3. **撤單重送的時窗**：盤中停損賣出時要用 09:00–13:30，而不是 13:25–13:30（否則取消＋重送整段失效）。
"""
import ast
import os
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.live_stop import decide_stop  # noqa: E402


class TestDecideStop(unittest.TestCase):
    def test_fires_when_price_at_threshold(self):
        out = decide_stop(px=60.0, held=1000, entry=100.0, stop_pct=40)
        self.assertTrue(out['fire'])
        self.assertEqual(out['reason'], 'fire')
        self.assertAlmostEqual(out['threshold'], 60.0)

    def test_not_fired_above_threshold(self):
        out = decide_stop(px=60.5, held=1000, entry=100.0, stop_pct=40)
        self.assertFalse(out['fire'])
        self.assertEqual(out['reason'], 'above_threshold')

    def test_disabled_when_pct_zero(self):
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=0)
        self.assertFalse(out['fire'])
        self.assertEqual(out['reason'], 'disabled')

    def test_disabled_when_pct_unparsable(self):
        self.assertEqual(decide_stop(px=1, held=1, entry=100, stop_pct='abc')['reason'], 'disabled')

    def test_mode_close_is_inert(self):
        """`STOP_CHECK_WINDOW=close`（預設）⇒ 這支函式不動手，舊的收盤前判定照舊。"""
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=40, mode='close')
        self.assertFalse(out['fire'])
        self.assertEqual(out['reason'], 'mode_close')

    def test_no_position(self):
        self.assertEqual(decide_stop(px=1, held=0, entry=100, stop_pct=40)['reason'], 'no_position')

    def test_same_day_trade_blocks_stop(self):
        """當沖防線：今天已經交易過這檔 ⇒ 今天不再賣（使用者不開現股當沖）。"""
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=40, traded_today=1)
        self.assertFalse(out['fire'])
        self.assertEqual(out['reason'], 'traded_today')

    def test_same_day_trade_beats_price(self):
        """順序驗證：就算價格早就破底，今天交易過仍不得出手。"""
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=1, traded_today=3)
        self.assertEqual(out['reason'], 'traded_today')
        self.assertFalse(out['fire'])

    def test_no_basis_never_stops(self):
        self.assertEqual(decide_stop(px=1, held=1000, entry=0, stop_pct=40)['reason'], 'no_basis')

    def test_missing_price_never_stops(self):
        """`get_current_price()` 失敗會回 0 ⇒ 不能被當成「跌到 0」而停損。"""
        for bad in (0, 0.0, None, -5, 'x'):
            self.assertEqual(decide_stop(px=bad, held=1000, entry=100, stop_pct=40)['reason'],
                             'no_price', f'px={bad!r}')

    def test_bucket_due_gate(self):
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=40, due=False)
        self.assertFalse(out['fire'])
        self.assertEqual(out['reason'], 'not_due')

    def test_threshold_reported_even_when_blocked(self):
        out = decide_stop(px=1.0, held=1000, entry=100.0, stop_pct=25.0)
        self.assertAlmostEqual(out['threshold'], 75.0, 'log／TG 要靠這個數字說明門檻')

    def test_result_always_has_three_keys(self):
        for kwargs in ({'px': 1, 'held': 1, 'entry': 1, 'stop_pct': 1},
                       {'px': 1, 'held': 1, 'entry': 1, 'stop_pct': 1, 'traded_today': 1},
                       {'px': 1, 'held': 1, 'entry': 1, 'stop_pct': 1, 'mode': 'close'}):
            out = decide_stop(**kwargs)
            self.assertEqual(set(out), {'fire', 'reason', 'threshold'})


class TestSourceGuards(unittest.TestCase):
    """AST／原始碼守門：主迴圈的接線不能悄悄走鐘。"""

    def setUp(self):
        self.src = (_ROOT / 'selfselect_trader.py').read_text(encoding='utf-8')
        self.tree = ast.parse(self.src)

    def _lines(self, needle):
        return [i + 1 for i, line in enumerate(self.src.splitlines()) if needle in line]

    def test_intraday_stop_runs_before_close_window_gate(self):
        stop_line = self._lines('_stop_dec = live_stop.decide_stop')
        gate_line = self._lines("if (sn != 'keep_wait') and (not _close_order_window)")
        self.assertTrue(stop_line, '找不到盤中停損決策（live_stop.decide_stop）')
        self.assertTrue(gate_line, '找不到收盤窗口閘門')
        self.assertLess(min(stop_line), min(gate_line),
                        '盤中停損必須在「日K策略閘門」之前判定，否則盤中永遠判不到')

    def test_stop_uses_bucket_gate(self):
        self.assertIn('_stop_bucket_seen', self.src)
        self.assertIn('bar_clock.bucket_due', self.src,
                      '停損要用 bucket 判定（每 N 分鐘一次），不能只看分鐘數相等')

    def test_stop_applied_after_strategy_section(self):
        """觸發後才把 signal 設成 -1：策略段照常算完再被停損覆蓋（與 v1.1.44 同結構）。"""
        stop_line = self._lines('if _stop_fired:')
        self.assertTrue(stop_line, '找不到把 _stop_fired 套成 signal=-1 的區塊')
        strat_line = self._lines("signal = strat_func(acd, **strat_params)['signal']")
        self.assertTrue(strat_line)
        self.assertLess(min(strat_line), min(stop_line),
                        '停損套用必須在策略訊號計算之後（否則會被策略訊號覆蓋）')

    def test_settle_window_uses_intraday_window_for_stop(self):
        idx = self._lines('_settle_window = (intraday_trade_window')
        self.assertTrue(idx, '賣單成交不足時的撤單重送，停損要走盤中時窗')
        block = '\n'.join(self.src.splitlines()[idx[0] - 1:idx[0] + 3])
        self.assertIn('close_order_window_open(now)', block, '其餘賣出仍要走收盤窗口')
        self.assertIn('if _stop_exit', block, '只有停損那條路才用盤中時窗')

    def test_no_legacy_stop_outside_close_mode(self):
        """舊的收盤前停損只能在 `_stop_mode == 'close'` 時生效（避免兩套判定同時跑）。"""
        self.assertIn("(_stop_mode == 'close')", self.src)

    def test_snapshot_writer_is_observation_only(self):
        """現價快照必須是純觀測（只寫檔案，不呼叫下單）；bucket 單位跟 BAR_INTERVAL_MIN。"""
        self.assertIn('logs/intraday_buckets.jsonl', self.src)
        self.assertIn('_snap_bucket_seen', self.src)
        self.assertIn('bar_clock.interval_minutes()', self.src,
                      '快照單位要跟 BAR_INTERVAL_MIN，不能跟停損的 STOP_CHECK_MIN')
        start = self.src.index('# ── 盤中每 N 分鐘的現價快照')
        end = self.src.index('# ── 日K策略只在「收盤前下單窗口」', start)
        blk = self.src[start:end]
        for banned in ('place_order', 'place_buy', 'signal =', 'holdings['):
            self.assertNotIn(banned, blk, f'快照區塊不可以有交易動作：{banned}')

    def test_snapshot_records_px_source(self):
        """v1.1.68：快照要標價格來源，成形價（中價）才不會被當成成交價。

        12/29 09:00 的 2207 `px=561` 是 MIS 最佳買賣價中價，拿它算「盤中最好價」會高估價差
        ⇒ 每列都要有 `px_source`，且分析端排除 `mis_bid_ask_mid`。
        """
        start = self.src.index('# ── 盤中每 N 分鐘的現價快照')
        end = self.src.index('# ── 日K策略只在「收盤前下單窗口」', start)
        blk = self.src[start:end]
        self.assertIn("'px_source': _px_src", blk, '快照每列都要有 px_source')
        self.assertIn('from data.esun_provider import quote_source', blk,
                      '來源要取自玉山 provider（成形價 vs 成交價）')
        self.assertIn("_px_src = 'minute_close'", blk,
                      '報價拿不到、改用今天的分鐘K收盤時也要標來源（那是真成交價）')
        from scripts.intraday_gap_analysis import NON_TRADE_SOURCES
        self.assertIn('mis_bid_ask_mid', NON_TRADE_SOURCES,
                      '分析端要排除成形價，兩邊字串必須一致')

    def test_env_example_documents_knobs(self):
        ex = (_ROOT / '.env.example.txt').read_text(encoding='utf-8')
        for key in ('STOP_CHECK_WINDOW', 'STOP_CHECK_MIN', 'BAR_INTERVAL_MIN', 'INTRADAY_SNAPSHOT'):
            self.assertIn(key, ex, f'.env.example.txt 必須說明 {key}')


if __name__ == '__main__':
    unittest.main()
