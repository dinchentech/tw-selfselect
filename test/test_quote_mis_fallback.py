"""回歸測試：玉山取不到價 ⇒ 改抓 TWSE MIS（v1.1.42，2026-11-16）。

## 背景

2408 每天 09:00 開盤首圈必定逾時（8+8 秒），`get_current_price` 回 `0.0` ⇒ 那一分鐘的合成當日 K
不更新（v1.1.41 只加了「缺價→恢復」的診斷，看得出來但救不回來）。

MIS（TWSE 官方即時行情）是這個 repo **現成的**第二來源（持倉報告／儀表板走
`core.inst_data.fetch_intraday_quotes`）。⇒ 玉山全部失敗時改抓 MIS 當日最後成交價。

## 不變式（改動時不可破壞）

1. **永不退昨收（`y`）**。拿昨收當今天價格，停泊／買進股數會用錯價，比回 `0` 更糟。
   可用順序＝**`z`（當日最後成交價）→ 成形價（最佳買賣價中價）→ 不給**。
   （成形價是 2026-11-17 補的：`z` 只在「剛好有撮合到」的 snapshot 才有——實測抽 12 檔只有 3 檔
   有值，2615／2609／2603 連測 8 次全沒有、2408 是 8/8 ⇒ 只認 `z` 的備援對那三檔等於不存在；
   五檔 `b`/`a` 同期 12/12 都有值。）
2. MIS 也拿不到時，**行為與 v1.1.41 完全相同**：回 `0.0`。
3. 備援只在**失敗路徑**才打網路；玉山正常時 MIS 一次都不該被呼叫（下單窗口逐檔串行的時間預算）。
4. 任何例外都不可外拋（報價路徑不能因為備援而炸）。
5. （v1.1.68）**備援價不算「恢復」**：`_quote_missing` 只在玉山真的回正 `lastPrice`（或
   `_mis_fallback_price` 之外的成功路徑）才清掉，且要印 `✅ <sym> 報價已恢復（價，缺價 N 秒）`。
   另外「玉山有回應但沒有 `lastPrice`」的 log 文字是 `玉山回應無成交價（該檔尚未成交…）`，
   **不可**寫成「玉山取價失敗」——12/29 2207 的三行 🩹 就是這個形狀（當日第一筆成交 09:02:45）。
"""
import contextlib
import io
import importlib
import os
import time
import unittest
from unittest.mock import patch

try:
    import data.esun_provider as P
    from data.esun_provider import EsunProvider
except ModuleNotFoundError:               # CI 沒裝玉山 SDK
    P, EsunProvider = None, None


class _QuoteStub:
    """玉山行情樁：依序回傳／拋出 side_effects（dict＝回應、Exception＝拋）。"""

    def __init__(self, side_effects):
        self.side_effects = list(side_effects)
        self.calls = 0

    def __call__(self, symbol):
        self.calls += 1
        eff = self.side_effects.pop(0) if self.side_effects else {'lastPrice': 99.0}
        if isinstance(eff, Exception):
            raise eff
        return eff


class _CandleStub:
    """玉山 1 分K 樁：回 `{'data': bars}`；`bars` 給 Exception 就拋。"""

    def __init__(self, bars):
        self.bars = bars
        self.calls = 0

    def __call__(self, symbol=None, timeframe=None, **kw):
        self.calls += 1
        if isinstance(self.bars, Exception):
            raise self.bars
        return {'data': self.bars}


def _today_bar(hhmm):
    """今天的 bar 時間字串（台北）——玉山 1 分K 的 `date` 形狀。"""
    from datetime import datetime, timedelta, timezone
    d = datetime.now(timezone(timedelta(hours=8)))
    return f"{d.strftime('%Y-%m-%d')}T{hhmm}:00.000+08:00"


def _yesterday_bar(hhmm):
    from datetime import datetime, timedelta, timezone
    d = datetime.now(timezone(timedelta(hours=8))) - timedelta(days=1)
    return f"{d.strftime('%Y-%m-%d')}T{hhmm}:00.000+08:00"


def _make_provider(side_effects, cls=None, candles=None):
    """candles：1 分K 樁的內容（list＝今天的 bar、Exception＝拋）；None＝沒有這個端點。"""
    cls = cls or EsunProvider
    if cls is None:
        raise unittest.SkipTest("需要玉山 SDK（esun_marketdata / esun_trade）")
    import types
    p = cls.__new__(cls)                        # 繞過 __init__（需 keyring/config）
    p._login_failed = False
    p._session_date = cls._today()
    p.login = lambda: True
    stub = _QuoteStub(side_effects)
    intraday = {'quote': stub}
    if candles is not None:
        intraday['candles'] = _CandleStub(candles)
    p._marketdata = types.SimpleNamespace(
        rest_client=types.SimpleNamespace(
            stock=types.SimpleNamespace(intraday=types.SimpleNamespace(**intraday))))
    return p, stub


class MisFallbackTest(unittest.TestCase):
    """玉山失敗 → MIS 當日成交價備援。"""

    def setUp(self):
        if P is None:
            raise unittest.SkipTest("需要玉山 SDK（esun_marketdata / esun_trade）")
        P._quote_missing.clear()
        P._quote_src.clear()

    def tearDown(self):
        P._quote_missing.clear()
        P._quote_src.clear()

    def _mis(self, mapping):
        """把 MIS 換成樁；回傳 mock 以便斷言有沒有被呼叫。"""
        m = patch('core.inst_data.fetch_intraday_quotes', return_value=mapping)
        started = m.start()
        self.addCleanup(m.stop)
        return started

    def test_timeout_twice_falls_back_to_mis_price(self):
        import requests
        mis = self._mis({'2408': {'price': 377.0, 'date': '2026-11-16', 'time': '09:00:05'}})
        p, stub = _make_provider([requests.exceptions.ReadTimeout('t1'),
                                  requests.exceptions.ReadTimeout('t2')])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            px = p.get_current_price('2408')
        self.assertEqual(px, 377.0, '玉山兩次逾時 ⇒ 應該拿到 MIS 的當日成交價')
        self.assertEqual(stub.calls, 2, '玉山仍只重試一次，不可因備援多打')
        self.assertIn('🩹 2408 玉山取價失敗（逾時／斷線）⇒ 改用 TWSE MIS 備援價 377.00', buf.getvalue())
        self.assertIn('2408', P._quote_missing,
                      'v1.1.68：備援價不是玉山的成交價 ⇒ 仍算缺價，等玉山真的回價才印 ✅')
        mis.assert_called_once()
        self.assertFalse(mis.call_args.kwargs.get('allow_prev_close', True),
                         '備援必須禁止退回昨收')

    def test_mis_unavailable_keeps_old_behaviour(self):
        import requests
        self._mis({})                                  # MIS 也拿不到
        p, _ = _make_provider([requests.exceptions.ReadTimeout('t1'),
                               requests.exceptions.ReadTimeout('t2')])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            px = p.get_current_price('2408')
        self.assertEqual(px, 0.0, 'MIS 也沒有 ⇒ 與 v1.1.41 相同：回 0')
        self.assertNotIn('🩹', buf.getvalue())
        self.assertIn('2408', P._quote_missing, '仍算缺價，等下一圈（或恢復時印 ✅）')

    def test_mis_exception_is_swallowed(self):
        p, _ = _make_provider([ValueError('A00002 response parse Error')])
        with patch('core.inst_data.fetch_intraday_quotes', side_effect=RuntimeError('boom')):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(p.get_current_price('2408'), 0.0, '備援炸掉不可外拋')

    def test_mis_not_called_when_esun_works(self):
        mis = self._mis({'2408': {'price': 377.0}})
        p, stub = _make_provider([{'lastPrice': 376.5}])
        self.assertEqual(p.get_current_price('2408'), 376.5)
        mis.assert_not_called()
        self.assertEqual(stub.calls, 1)

    def test_missing_last_price_also_triggers_fallback(self):
        """玉山「有回應但沒有 lastPrice」＝靜默回 0 的老路徑，也要救。

        v1.1.68：這條是**玉山有回應、該檔尚未成交**（12/29 2207 的形狀：當日第一筆成交在 09:02:45）
        ⇒ 文字不可寫成「玉山取價失敗」（會被讀成玉山／網路壞了）。
        """
        mis = self._mis({'2615': {'price': 109.25, 'source': 'bid_ask_mid'}})
        p, stub = _make_provider([{'lastPrice': 0}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            px = p.get_current_price('2615')
        self.assertEqual(px, 109.25)
        out = buf.getvalue()
        self.assertIn('🩹 2615 玉山回應無成交價（該檔尚未成交，回應沒有 lastPrice）', out)
        self.assertNotIn('取價失敗', out, '玉山有回應就不叫失敗（失敗留給 ⚠️／❌ 的兩條路）')
        mis.assert_called_once()

    def test_recovery_line_is_printed_after_fallback_rounds(self):
        """v1.1.68：備援撐過幾圈之後，玉山真的回成交價要留下 `✅ 報價已恢復`。

        12/29 的形狀：09:00:00／09:01:01／09:02:03 三圈 `lastPrice=0`（成形價備援），09:02:45 才第一筆
        成交。舊版在備援成功時 pop 掉 `_quote_missing` ⇒ 之後**一行 ✅ 都沒有**，只能靠
        「沒有第二個 🩹」反推；這支守住「三圈 🩹 之後接一行 ✅」。
        """
        mis = self._mis({'2207': {'price': 561.0, 'source': 'bid_ask_mid'}})
        p, stub = _make_provider([{'lastPrice': 0}, {'lastPrice': 0}, {'lastPrice': 567.0},
                                  {'lastPrice': 568.0}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(p.get_current_price('2207'), 561.0)
            self.assertEqual(p.get_current_price('2207'), 561.0)
            self.assertEqual(p.get_current_price('2207'), 567.0, '玉山回真成交價了')
            self.assertEqual(p.get_current_price('2207'), 568.0)
        out = buf.getvalue()
        self.assertEqual(out.count('🩹'), 2, '前兩圈走備援')
        self.assertEqual(out.count('報價已恢復'), 1, '只印一次')
        self.assertIn('✅ 2207 報價已恢復（567.00，缺價', out)
        self.assertEqual(P._quote_missing, {}, '玉山回真價後才清掉，不可留在缺價名單')
        self.assertEqual(mis.call_count, 2, '玉山正常後不可再打 MIS')

    def test_quote_missing_is_cleared_across_days(self):
        """缺價名單是日界狀態：備援不再 pop 之後，跨日不清就會印出「缺價 86400 秒」。"""
        p, _ = _make_provider([])
        P._quote_missing['2207'] = time.time() - 86400
        p._session_date = '2020-01-01'          # 假裝這份登入狀態是昨天的
        self.assertTrue(p._ensure_available())
        self.assertEqual(P._quote_missing, {}, '跨日要清掉缺價名單')

    def test_minute_close_is_the_second_tier(self):
        """v1.1.69：`lastPrice` 為 0 時**先**用玉山自己的 1 分K 收盤（真成交價），不打 MIS。

        12/30 實測：2207 的 1 分K 第一根 = 09:23（＝第一筆成交那分鐘），最後一根收盤 570
        就是真成交價；同一天 09:00 的 MIS 成形價是 563.50（與真開盤價 569 差 0.97%）。
        """
        mis = self._mis({'2207': {'price': 561.0, 'source': 'bid_ask_mid'}})
        p, _ = _make_provider([{'lastPrice': 0}], candles=[{'date': _today_bar('09:23'),
                                                            'open': 569, 'high': 570,
                                                            'low': 569, 'close': 570,
                                                            'volume': 3}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            px = p.get_current_price('2207')
        self.assertEqual(px, 570.0, '第二階＝玉山分鐘K收盤（真成交價）')
        out = buf.getvalue()
        self.assertIn('🩹 2207 玉山報價沒有 lastPrice ⇒ 改用玉山分鐘K收盤 570.00（09:23 那根，真成交價）', out)
        self.assertNotIn('成形價', out, '拿到真成交價就不該再提中價')
        self.assertEqual(P.quote_source('2207'), P.QUOTE_SRC_MINUTE_CLOSE)
        self.assertNotIn(P.QUOTE_SRC_MINUTE_CLOSE, P.NON_TRADE_QUOTE_SOURCES,
                         '分鐘K收盤是真成交價，分析端不可排除')
        mis.assert_not_called()
        self.assertIn('2207', P._quote_missing, '仍是備援 ⇒ 仍算缺價（等玉山 quote 回價才印 ✅）')

    def test_minute_close_ignores_yesterdays_bar(self):
        """**永不退昨收**：開盤前 `candles` 可能回前一天的 bar ⇒ 一律不用，往下走 MIS。"""
        mis = self._mis({'2207': {'price': 561.0, 'source': 'bid_ask_mid'}})
        p, _ = _make_provider([{'lastPrice': 0}],
                              candles=[{'date': _yesterday_bar('13:30'), 'close': 571.0}])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            px = p.get_current_price('2207')
        self.assertEqual(px, 561.0, '昨天的收盤不可當今天的價 ⇒ 用 MIS')
        self.assertNotIn('分鐘K收盤 571', buf.getvalue())
        self.assertEqual(P.quote_source('2207'), P.QUOTE_SRC_MIS_MID)
        mis.assert_called_once()

    def test_minute_close_exception_is_swallowed(self):
        """1 分K 這一階炸掉不可影響報價（照樣落到 MIS）。"""
        mis = self._mis({'2207': {'price': 570.0, 'source': 'last'}})
        p, _ = _make_provider([{'lastPrice': 0}], candles=RuntimeError('boom'))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(p.get_current_price('2207'), 570.0)
        mis.assert_called_once()

    def test_minute_close_tier_can_be_disabled(self):
        """`.env` 的 `ESUN_MINUTE_CLOSE_FALLBACK=0` 可關掉第二階（回到 v1.1.68 的鏈）。"""
        self._mis({'2207': {'price': 561.0, 'source': 'bid_ask_mid'}})
        try:
            with patch.dict(os.environ, {'ESUN_MINUTE_CLOSE_FALLBACK': '0'}):
                mod = importlib.reload(P)
                self.assertFalse(mod.MINUTE_CLOSE_FALLBACK)
                p, _ = _make_provider([{'lastPrice': 0}], cls=mod.EsunProvider,
                                      candles=[{'date': _today_bar('09:23'), 'close': 570.0}])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(p.get_current_price('2207'), 561.0, '關掉後不可用分鐘K')
        finally:
            importlib.reload(P)
        self.assertTrue(P.MINUTE_CLOSE_FALLBACK, '還原後預設應為開啟')

    def test_quote_source_tells_mid_from_trade_price(self):
        """v1.1.68：`get_current_price` 只回一個 float，但**成形價不是成交價**。

        下游的現價快照（`logs/intraday_buckets.jsonl`）據此標 `px_source`，分析端排除中價
        （12/29 09:00 的 2207 `px=561` 就是中價；玉山當天第一筆成交在 09:02:45）。
        """
        self._mis({'2207': {'price': 561.0, 'source': 'bid_ask_mid'}})
        p, _ = _make_provider([{'lastPrice': 0}, {'lastPrice': 567.0}])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(p.get_current_price('2207'), 561.0)
            self.assertEqual(P.quote_source('2207'), P.QUOTE_SRC_MIS_MID, '成形價要標中價')
            self.assertEqual(p.get_current_price('2207'), 567.0)
            self.assertEqual(P.quote_source('2207'), P.QUOTE_SRC_ESUN, '玉山回價要標回成交價')
        self.assertIn(P.QUOTE_SRC_MIS_MID, P.NON_TRADE_QUOTE_SOURCES,
                      '中價必須列在「不可當成交價」清單')
        self.assertNotIn(P.QUOTE_SRC_ESUN, P.NON_TRADE_QUOTE_SOURCES)
        self.assertEqual(P.quote_source('9999'), P.QUOTE_SRC_ESUN, '沒紀錄 ⇒ 當成正常成交價')
        self.assertEqual(P.quote_source('9999', default='x'), 'x', 'default 可覆寫')

    def test_zero_mis_price_is_ignored(self):
        self._mis({'2408': {'price': 0}})
        p, _ = _make_provider([ValueError('x')])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(p.get_current_price('2408'), 0.0)

    def test_bid_ask_mid_fallback_is_labelled(self):
        """成形價（`z` 沒有、只有買賣價）要回得出價，且 log 講清楚不是成交價。"""
        self._mis({'2615': {'price': 109.25, 'date': '2026-11-17', 'time': '11:36:11',
                            'prev_close': False, 'source': 'bid_ask_mid'}})
        p, _ = _make_provider([ValueError('A00002 response parse Error')])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(p.get_current_price('2615'), 109.25)
        out = buf.getvalue()
        self.assertIn('🩹 2615 玉山取價失敗（其他錯誤）⇒ 改用 TWSE MIS 成形價 109.25', out)
        self.assertIn('最佳買賣價中價', out)
        self.assertNotIn('備援價 109.25', out, '成形價不可印成「成交價」')
        self.assertIn('2615', P._quote_missing,
                      'v1.1.68：成形價不是玉山的成交價 ⇒ 仍算缺價（恢復時要印 ✅）')


class MisFallbackKnobTest(unittest.TestCase):
    """`.env` 的 `ESUN_MIS_QUOTE_FALLBACK=0` 可以整支關掉。"""

    def test_knob_disables_fallback(self):
        if P is None:
            raise unittest.SkipTest("需要玉山 SDK（esun_marketdata / esun_trade）")
        try:
            with patch.dict(os.environ, {'ESUN_MIS_QUOTE_FALLBACK': '0'}):
                mod = importlib.reload(P)
                self.assertFalse(mod.MIS_QUOTE_FALLBACK)
                with patch('core.inst_data.fetch_intraday_quotes',
                           return_value={'2408': {'price': 377.0}}):
                    p, _ = _make_provider([ValueError('x')], cls=mod.EsunProvider)
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(p.get_current_price('2408'), 0.0, '關掉後不可用 MIS')
        finally:
            importlib.reload(P)      # ⚠️ 必須在 patch 之外還原，否則模組會帶著 =0 留給其他測試
        self.assertTrue(P.MIS_QUOTE_FALLBACK, '還原後預設應為開啟')

    def test_env_example_documents_knob(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / '.env.example.txt').read_text(encoding='utf-8')
        self.assertIn('ESUN_MIS_QUOTE_FALLBACK', src, '.env.example.txt 必須說明這個旋鈕')
        self.assertIn('ESUN_MINUTE_CLOSE_FALLBACK', src,
                      'v1.1.69 的分鐘K第二階旋鈕也要寫進 .env.example.txt')


class MisParserTest(unittest.TestCase):
    """`core.inst_data._parse_mis_quotes`：`z`（當日成交）／成形價／`y`（昨收）三者不可混用。"""

    def _payload(self):
        return {'msgArray': [
            {'c': '2408', 'z': '377.0000', 'y': '372.0000', 'd': '20261116', 't': '09:00:05',
             'b': '376.0000_375.5000_', 'a': '377.5000_378.0000_'},
            {'c': '2615', 'z': '-', 'y': '107.5000', 'd': '20261116', 't': '09:00:02',
             'b': '109.0000_108.5000_', 'a': '109.5000_110.0000_'},
            {'c': '9999', 'z': '-', 'y': '-', 'd': '20261116', 't': '09:00:02'},
        ]}

    def test_prev_close_allowed_by_default(self):
        from core.inst_data import _parse_mis_quotes
        out = _parse_mis_quotes(self._payload(), ['2408', '2615', '9999'])
        self.assertEqual(out['2408']['price'], 377.0)
        self.assertFalse(out['2408']['prev_close'])
        self.assertEqual(out['2408']['source'], 'last')
        self.assertEqual(out['2615']['price'], 107.5, '預設行為：無成交退回昨收（報告端不變）')
        self.assertTrue(out['2615']['prev_close'])
        self.assertEqual(out['2615']['source'], 'prev_close')
        self.assertNotIn('9999', out)

    def test_prev_close_forbidden_uses_bid_ask_mid_then_drops(self):
        from core.inst_data import _parse_mis_quotes
        out = _parse_mis_quotes(self._payload(), ['2408', '2615', '9999'], allow_prev_close=False)
        self.assertEqual(sorted(out), ['2408', '2615'], '沒有成交價但有買賣價 ⇒ 用成形價')
        self.assertEqual(out['2408']['price'], 377.0, '有 z 就用 z，不看買賣價')
        self.assertEqual(out['2615']['price'], 109.25, '成形價＝(109.0+109.5)/2')
        self.assertFalse(out['2615']['prev_close'])
        self.assertEqual(out['2615']['source'], 'bid_ask_mid')
        self.assertNotIn('9999', out, '連買賣價都沒有 ⇒ 不給（絕不退昨收）')

    def test_single_sided_book_uses_the_side_that_exists(self):
        """漲跌停鎖死時只有單邊掛價——那仍是今天的價，可用。"""
        from core.inst_data import _parse_mis_quotes
        payload = {'msgArray': [{'c': '2603', 'z': '-', 'y': '257.0000', 'd': '20261117',
                                 'b': '261.0000_260.5000_', 'a': '-'}]}
        out = _parse_mis_quotes(payload, ['2603'], allow_prev_close=False)
        self.assertEqual(out['2603']['price'], 261.0)
        self.assertEqual(out['2603']['source'], 'bid_ask_mid')

    def test_real_2615_record_from_2026_11_17(self):
        """VM 當天真實 payload 形狀（`z='-'`、`v=9505`、五檔有值）⇒ 備援必須拿得到價。"""
        from core.inst_data import _parse_mis_quotes
        payload = {'msgArray': [{
            'c': '2615', 'n': '萬海', 'd': '20261117', 't': '11:36:11', 'v': '9505',
            'z': '-', 'y': '109.5000', 'o': '108.5000', 'h': '111.0000', 'l': '106.5000',
            'b': '109.0000_108.5000_108.0000_107.5000_107.0000_',
            'a': '109.5000_110.0000_110.5000_111.0000_111.5000_',
        }]}
        out = _parse_mis_quotes(payload, ['2615'], allow_prev_close=False)
        self.assertEqual(out['2615']['price'], 109.25)
        self.assertEqual(out['2615']['date'], '2026-11-17')

    def test_empty_payload_is_safe(self):
        from core.inst_data import _parse_mis_quotes
        self.assertEqual(_parse_mis_quotes({}, ['2408'], allow_prev_close=False), {})
        self.assertEqual(_parse_mis_quotes(None, [], allow_prev_close=False), {})


if __name__ == '__main__':
    unittest.main()
