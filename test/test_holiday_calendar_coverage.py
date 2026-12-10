#!/usr/bin/env python
"""單元測試：交易日曆的**年份涵蓋**與 D1 前的把關（2026-12-10，v1.1.65）

## 事故（為什麼要這支）

`config/taiwan_holidays.json` 的 `_years_fetched` 寫著 `[2026, 2027]`，實際 `holidays` 只有
2026 的 18 筆、**2027 一個日期都沒有**。`TradingCalendar.is_trading_day()` 對沒有資料的年份
退化成「非週末即交易日」⇒：

```
2027-01-01（五，元旦休市）→ 被當成交易日 ⇒ 1 月的 D1（每月第 1 個交易日）判定成 1/1
⇒ 選股基準日的把關（最後一個已收盤交易日＝2026-12-31）判定「落後」⇒ 拒絕 --apply
⇒ 1/4 早上補跑同樣算成「預期 1/1」⇒ 再被拒 ⇒ 整個月的換股被跳過
```

根因在 `scripts/update_taiwan_holidays.py`：①TWSE 回 `data: []`（尚未公布）被當成「0 天休市」
的成功；②`_years_fetched` 寫的是「請求過的年份」而不是「真的有資料的年份」；③寫檔是整批覆寫
而不是合併（只跑 `--years 2027` 會把 2026 洗掉）。

本檔釘住：`coverage()`／`missing_years()`／`warn_if_uncovered()` 的語意、`calendar_gap_reason()`
的判定、以及 `run_if_due()` 在缺年份時**不跑選股**（避免把重試次數燒光）。
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.trading_calendar import TradingCalendar  # noqa: E402
from core import selfselect_scheduler as sched  # noqa: E402


def _cal(holidays, makeup=()):
    """用暫存檔造一個指定資料的日曆。"""
    fd, path = tempfile.mkstemp(suffix='.json')
    os.close(fd)
    Path(path).write_text(json.dumps({'holidays': list(holidays),
                                      'makeup_workdays': list(makeup)}), encoding='utf-8')
    try:
        return TradingCalendar(path)
    finally:
        pass


class TestCoverage(unittest.TestCase):
    def test_coverage_derived_from_dates_not_claims(self):
        """`_years_fetched` 說謊不算數：只看真的有日期的年份。"""
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        Path(path).write_text(json.dumps({'_years_fetched': [2026, 2027],
                                          'holidays': ['2026-01-01', '2026-02-16']}),
                              encoding='utf-8')
        c = TradingCalendar(path)
        self.assertEqual(c.coverage(), {2026})
        self.assertEqual(c.missing_years([2026, 2027]), [2027])

    def test_missing_years_sorted_and_tolerant(self):
        c = _cal(['2026-01-01'])
        self.assertEqual(c.missing_years([2027, 2026, 2028]), [2027, 2028])
        self.assertEqual(c.missing_years(None), [])
        self.assertEqual(c.missing_years(['x']), [])

    def test_warn_if_uncovered_emits_once_and_returns_missing(self):
        c = _cal(['2026-01-01'])
        seen = []
        self.assertEqual(c.warn_if_uncovered([2026], emit=seen.append), [])
        self.assertEqual(seen, [], '沒缺就不要吵')
        self.assertEqual(c.warn_if_uncovered([2026, 2027], emit=seen.append), [2027])
        self.assertEqual(len(seen), 1)
        self.assertIn('2027', seen[0])

    def test_missing_year_turns_holiday_into_trading_day(self):
        """缺資料的代價：元旦（週五）被當成交易日 ⇒ D1 判定錯位。"""
        c = _cal(['2026-01-01'])          # 沒有 2027 資料
        self.assertTrue(c.is_trading_day('2027-01-01'),
                        '缺資料時會退化成「非週末即交易日」（重現事故）')
        with_2027 = _cal(['2026-01-01', '2027-01-01'])
        self.assertFalse(with_2027.is_trading_day('2027-01-01'))
        self.assertEqual(with_2027.get_first_trading_day(2027, 1).isoformat(), '2027-01-04')


class TestSchedulerGapReason(unittest.TestCase):
    def test_covered_year_returns_none(self):
        c = _cal(['2026-01-01', '2027-01-01'])
        self.assertIsNone(sched.calendar_gap_reason(datetime(2027, 1, 4, 13, 40), calendar=c))
        self.assertIsNone(sched.calendar_gap_reason(datetime(2026, 12, 11, 9, 0), calendar=c))

    def test_missing_year_returns_actionable_reason(self):
        c = _cal(['2026-01-01'])
        msg = sched.calendar_gap_reason(datetime(2027, 1, 4, 13, 40), calendar=c)
        self.assertTrue(msg and '2027' in msg)
        self.assertIn('update_taiwan_holidays.py', msg, '訊息要直接給修法')

    def test_broken_calendar_does_not_block(self):
        class _Boom:
            def missing_years(self, years):
                raise RuntimeError('boom')
        self.assertIsNone(sched.calendar_gap_reason(datetime(2027, 1, 4), calendar=_Boom()),
                          '日曆本身壞掉時不擋（與既有保守預設一致）')


class TestRunIfDueBlocksOnGap(unittest.TestCase):
    def test_gap_blocks_run_and_notifies_once(self):
        c = _cal(['2026-01-01'])          # 缺 2027
        sent = []
        calls = {'n': 0}

        def _runner(*a, **k):
            calls['n'] += 1
            return {'ok': True, 'picks': ['2330'], 'summary': 'x'}

        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / 'state.json'
            now = datetime(2027, 1, 4, 13, 40)     # 1 月 D1 時窗
            res = sched.run_if_due(now=now, state_path=state, runner=_runner,
                                   notify=sent.append, calendar=c)
            self.assertFalse(res.get('ran'))
            self.assertEqual(res.get('blocked'), 'calendar_gap')
            self.assertEqual(calls['n'], 0, '缺年份時不可以真的跑選股（會被基準日把關拒掉）')
            self.assertEqual(len(sent), 1, '要通知一次')
            # 同一天再呼叫 ⇒ 不再重複通知
            res2 = sched.run_if_due(now=now, state_path=state, runner=_runner,
                                    notify=sent.append, calendar=c)
            self.assertFalse(res2.get('ran'))
            self.assertEqual(len(sent), 1, '同一天只通知一次')
            self.assertEqual(json.loads(state.read_text(encoding='utf-8'))
                             .get('last_calendar_gap_date'), '2027-01-04')


class TestUpdaterCoverageReport(unittest.TestCase):
    def test_coverage_report_counts_per_year(self):
        import importlib.util
        path = _ROOT / 'scripts' / 'update_taiwan_holidays.py'
        spec = importlib.util.spec_from_file_location('uth', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        per = mod.coverage_report({'holidays': ['2026-01-01', '2026-02-16', '2027-01-01']})
        self.assertEqual(per, {2026: 2, 2027: 1})
        self.assertEqual(mod.coverage_report({}), {})

    def test_repo_calendar_covers_this_and_next_year(self):
        """回購（regression）：專案內的日曆必須涵蓋今年與明年——否則 D1 會靜默錯位。"""
        c = TradingCalendar()
        this_year = datetime.now().year
        self.assertEqual(c.missing_years([this_year, this_year + 1]), [],
                         f'config/taiwan_holidays.json 缺 {this_year}/{this_year + 1} 的休市日')


if __name__ == '__main__':
    unittest.main()
