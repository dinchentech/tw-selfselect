"""core/bar_clock.py — 盤中「每 N 分鐘一單位」的時鐘（v1.1.62 新增）

## 為什麼要有

使用者 2026-12-09 的需求：

> 「當日之前都是以日為單位，但是當日之內可不可以改以每 10 分鐘或半小時為一單位，
>   因為一日內的起伏也很大？」

結論（同一次裁定）：**日K訊號不動**（`cairn/bar-timeframe.md`），盤中只做兩件事——
① 硬停損每 N 分鐘判定一次；② 進出執行以 N 分鐘為單位。這支模組只提供**純時間數學**：
bucket 怎麼切、什麼時候算「該判定了」、邊界在哪。不讀行情、不下單、不碰檔案
⇒ 可以完全離線測試（`test/test_bar_clock.py`）。

## 口徑

- 交易日盤中＝**09:00–13:30**（含頭尾），與 `core.live_utils.intraday_trade_window` 同一個時段。
- bucket 以**開盤 09:00 為錨**切：`idx = (當日分鐘數 − 540) // N`。
  N=10 ⇒ 09:00–09:09 是 idx 0、…、13:20–13:29 是 idx 26、13:30 是 idx 27。
  N=30 ⇒ 09:00–09:29=0、…、13:00–13:29=8、13:30=9。
- N=60 不被 270 整除 ⇒ 最後一個 bucket 只有 30 分鐘，但**idx 仍然唯一、判定不會重複**，
  所以不做特例（要更貼齊就改 30／15／10）。
- N=1 ⇒ 每分鐘一個 bucket＝「每圈都判」（主迴圈本來就 60 秒一圈）。
- `bucket_due(prev, now, N)`：**只看「有沒有換 bucket」**，不看秒數。好處是主迴圈延遲
  （60 秒 sleep ＋ 報價 API 延遲）或行程重啟都不會漏判——最壞只是晚一圈補判一次。
- `bucket_key` 不在盤中時段回 `None`（09:00 前、13:30 後、週末假日都由呼叫端先擋；

## 旋鈕（全部預設＝與 v1.1.61 相同的行為）

| 環境變數 | 預設 | 意義 |
|---|---|---|
| `BAR_INTERVAL_MIN` | `10` | 盤中一單位幾分鐘（1/5/10/15/30/60） |
| `STOP_CHECK_WINDOW` | `close` | `close`＝停損只在 13:25–13:30 判定（舊行為）；`intraday`＝09:00–13:30 |
| `STOP_CHECK_MIN` | 跟隨 `BAR_INTERVAL_MIN` | 停損判定單位；`0`／`1`＝每圈 |
| `INTRADAY_SNAPSHOT` | `1` | 每個 bucket 把現價記一行到 `logs/intraday_buckets.jsonl`（純觀測、不下單） |

⚠️ 這些值**每次呼叫都重讀** `.env`／環境變數 ⇒ 熱重載（1 分鐘內）就生效，不必重啟容器。
"""
import os
from datetime import datetime

#: 台股盤中時段（含頭尾）
SESSION_OPEN = (9, 0)
SESSION_CLOSE = (13, 30)

#: 支援的 bucket 長度（分鐘）
VALID_INTERVALS = (1, 5, 10, 15, 30, 60)

#: 預設 bucket 長度
DEFAULT_INTERVAL_MIN = 10


def _parse_int(raw, default):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return int(default)


def _warn(msg):
    try:
        print(msg)
    except Exception:
        pass


def interval_minutes(raw=None) -> int:
    """`BAR_INTERVAL_MIN`：盤中一單位幾分鐘（預設 10；不支援的值回退 10 並印一行）。

    刻意**不拋例外**——設定檔打錯不該讓主迴圈停擺（同 `close_order_window_open` 的處理）。
    """
    val = _parse_int(raw if raw is not None else os.getenv("BAR_INTERVAL_MIN", DEFAULT_INTERVAL_MIN),
                     DEFAULT_INTERVAL_MIN)
    if val not in VALID_INTERVALS:
        _warn(f"⚠️ BAR_INTERVAL_MIN={val} 不支援（可用 {VALID_INTERVALS}）⇒ 回退 {DEFAULT_INTERVAL_MIN} 分鐘")
        return DEFAULT_INTERVAL_MIN
    return val


def stop_minutes(raw=None) -> int:
    """停損判定單位：`STOP_CHECK_MIN`；未設就跟 `BAR_INTERVAL_MIN`。

    `0` 與 `1` 都代表「每圈都判」（等價於 1 分鐘 bucket）；負值回退到 `interval_minutes()`。
    """
    if raw is None:
        raw = os.getenv("STOP_CHECK_MIN", "")
    if str(raw).strip() == "":
        return interval_minutes()
    val = _parse_int(raw, 1)
    if val < 0:
        _warn(f"⚠️ STOP_CHECK_MIN={val} 不合理 ⇒ 回退 {interval_minutes()} 分鐘")
        return interval_minutes()
    return max(1, val)


def stop_window_mode(raw=None) -> str:
    """`STOP_CHECK_WINDOW`：`close`（舊行為，只在 13:25–13:30）或 `intraday`（09:00–13:30）。"""
    val = str(raw if raw is not None else os.getenv("STOP_CHECK_WINDOW", "close")).strip().lower()
    if val in ("intraday", "intra", "盤中"):
        return "intraday"
    if val not in ("close", "收盤", ""):
        _warn(f"⚠️ STOP_CHECK_WINDOW={val!r} 不認識 ⇒ 沿用 close（只在收盤前窗口判定停損）")
    return "close"


def snapshots_enabled(raw=None) -> bool:
    """`INTRADAY_SNAPSHOT`（預設開）：每個 bucket 記一行現價，供事後對照實盤執行。"""
    val = str(raw if raw is not None else os.getenv("INTRADAY_SNAPSHOT", "1")).strip().lower()
    return val not in ("0", "false", "no", "off", "")


def _minutes_of_day(hh, mm) -> int:
    return int(hh) * 60 + int(mm)


def in_session(now, open_=SESSION_OPEN, close_=SESSION_CLOSE) -> bool:
    """`now` 是否在盤中時段（含頭尾）；壞時間物件回 False。"""
    try:
        t = (int(now.hour), int(now.minute))
    except (AttributeError, TypeError, ValueError):
        return False
    return tuple(open_) <= t <= tuple(close_)


def bucket_index(now, minutes, open_=SESSION_OPEN, close_=SESSION_CLOSE):
    """`now` 屬於當日第幾個 bucket（0 起算）；不在盤中時段／參數壞掉 ⇒ `None`。"""
    try:
        minutes = max(1, int(minutes))
    except (TypeError, ValueError):
        return None
    if not in_session(now, open_, close_):
        return None
    open_min = _minutes_of_day(*open_)
    try:
        cur = _minutes_of_day(now.hour, now.minute)
    except (AttributeError, TypeError, ValueError):
        return None
    if cur < open_min:
        return None
    return (cur - open_min) // minutes


def bucket_key(now, minutes, open_=SESSION_OPEN, close_=SESSION_CLOSE):
    """`(日期, bucket index)`；不在盤中時段 ⇒ `None`。用來判斷「這個 bucket 判過沒」。"""
    idx = bucket_index(now, minutes, open_, close_)
    if idx is None:
        return None
    try:
        day = now.strftime("%Y-%m-%d")
    except (AttributeError, TypeError, ValueError):
        return None
    return (day, idx)


def bucket_due(prev_key, now, minutes, open_=SESSION_OPEN, close_=SESSION_CLOSE) -> bool:
    """這個 bucket 是否還沒判定過（`prev_key` 是該檔上一圈記下的 key）。

    - `prev_key is None` ⇒ True（新的一天／新標的／剛重啟 ⇒ 先判一次，停損屬保護性判斷）
    - 不在盤中時段 ⇒ False
    - 同一 bucket ⇒ False（同一個 10 分鐘內只判一次）
    """
    key = bucket_key(now, minutes, open_, close_)
    if key is None:
        return False
    return key != prev_key


def bucket_end(now, minutes, open_=SESSION_OPEN, close_=SESSION_CLOSE):
    """這個 bucket 的結束時刻（不超過收盤 13:30）；不在盤中時段 ⇒ `None`。"""
    idx = bucket_index(now, minutes, open_, close_)
    if idx is None:
        return None
    open_min = _minutes_of_day(*open_)
    close_min = _minutes_of_day(*close_)
    end_min = min(open_min + (idx + 1) * max(1, int(minutes)), close_min)
    # 13:30 收盤時刻要能被表示出來（270 分鐘 → 13:30）
    return datetime(now.year, now.month, now.day, end_min // 60, end_min % 60)
