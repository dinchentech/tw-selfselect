"""
core/trading_calendar.py — 台灣股市交易日曆
判斷是否為交易日（週末 + 休市日 + 補班日）
"""
import json
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path


class TradingCalendar:
    def __init__(self, holidays_file=None):
        if holidays_file is None:
            holidays_file = Path(__file__).parent.parent / 'config' / 'taiwan_holidays.json'
        self._holidays_file = Path(holidays_file)
        self._load_data()

    @lru_cache(maxsize=1)
    def _load_data(self):
        if self._holidays_file.exists():
            data = json.loads(self._holidays_file.read_text(encoding='utf-8'))
            self._holidays = set(data.get('holidays', []))
            self._makeup_days = set(data.get('makeup_workdays', []))
        else:
            self._holidays = set()
            self._makeup_days = set()

    # ── 資料涵蓋範圍（2026-12-10，v1.1.65）────────────────────────────────
    # 為什麼需要：`is_trading_day()` 對「沒有資料的年份」會退化成「非週末即交易日」。
    # 實測 2026-12-10：`config/taiwan_holidays.json` 的 `_years_fetched` 寫 `[2026, 2027]`，
    # 但 2027 **一個日期都沒有** ⇒ 2027-01-01（五，元旦休市）被當成交易日 ⇒
    # 1 月的 D1 判定錯位（以為 1/1 是第 1 個交易日）⇒ 選股的「基準日落後」把關會拒絕
    # `--apply` ⇒ **整個月的換股被跳過**（而且只留一行警告）。
    def coverage(self):
        """有休市日資料的年份集合（由 `holidays` 的實際日期推導，不看 `_years_fetched`）。"""
        years = set()
        for d in getattr(self, "_holidays", set()) or set():
            y = str(d)[:4]
            if y.isdigit():
                years.add(int(y))
        return years

    def missing_years(self, years):
        """`years` 之中**沒有資料**的年份（排序後的 list）。"""
        try:
            want = {int(y) for y in (years or [])}
        except (TypeError, ValueError):
            return []
        return sorted(want - self.coverage())

    def warn_if_uncovered(self, years, emit=print):
        """缺年份就印一行（回傳缺少的年份 list；`[]` ＝ 沒問題）。"""
        missing = self.missing_years(years)
        if missing:
            emit(f"⚠️ 交易日曆缺少 {missing} 的休市日 ⇒ 那些年份的假日會被當成交易日"
                 f"（D1 判定會錯位；請跑 scripts/update_taiwan_holidays.py --years "
                 f"{' '.join(str(y) for y in missing)}）")
        return missing

    def is_trading_day(self, d):
        ds = d.isoformat() if isinstance(d, date) else d
        if ds in self._makeup_days:
            return True
        if isinstance(d, str):
            d = date.fromisoformat(d)
        if d.weekday() >= 5:
            return False
        if ds in self._holidays:
            return False
        return True

    def get_nth_trading_day(self, year, month, n):
        """回傳該月第 n 個交易日；n=-1 時回傳該月最後交易日（月尾）。"""
        d = date(year, month, 1)
        if month == 12:
            end = date(year + 1, 1, 1)
        else:
            end = date(year, month + 1, 1)
        if n == -1:
            last = None
            while d < end:
                if self.is_trading_day(d):
                    last = d
                d += timedelta(days=1)
            return last
        count = 0
        while d < end:
            if self.is_trading_day(d):
                count += 1
                if count == n:
                    return d
            d += timedelta(days=1)
        return None

    def get_first_trading_day(self, year, month):
        return self.get_nth_trading_day(year, month, 1)

    def is_last_trading_day_of_week(self, d):
        """d 是否為該週（週一～週日，與 pandas `to_period('W')` 同一口徑）最後一個交易日。

        d 可為 date／datetime／ISO 字串／pandas.Timestamp（本模組不 import pandas）。
        週 KD 策略（`user_strategies.weekly_kd_golden_cross`）用它判斷「這根週 K 收完了沒」：
        未收完的週不發訊號，避免實盤在週三用半成品週 K 觸發黃金交叉。
        """
        if isinstance(d, str):
            d = date.fromisoformat(d[:10])
        elif isinstance(d, datetime):          # Timestamp 是 datetime 子類
            d = d.date()
        elif not isinstance(d, date):
            d = d.date() if hasattr(d, 'date') else date.fromisoformat(str(d)[:10])
        if not self.is_trading_day(d):
            return False                       # 非交易日不可能是「最後交易日」
        nxt = d + timedelta(days=1)
        while nxt.isocalendar()[:2] == d.isocalendar()[:2]:
            if self.is_trading_day(nxt):
                return False
            nxt += timedelta(days=1)
        return True
