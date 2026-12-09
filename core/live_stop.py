"""core/live_stop.py — 實盤硬停損的**純決策**（2026-12-09，v1.1.62）

## 為什麼要抽出來

停損的判斷從 v1.1.44 起是「現價 ≤ 均價 ×(1−pct%)」一行比較，但 v1.1.62 之後多了一堆前置條件
（判定時窗、每 N 分鐘一個 bucket、今天已交易過的檔不能在今天再賣＝當沖防線、沒有成本基礎、
沒有報價）。這些條件**必須可以被單獨測試**——它們的錯誤代價是「真錢該停損沒停」或
「同一天來回被券商打回（甚至違約）」。
放在 `selfselect_trader.py` 的主迴圈裡就只能用 AST 掃原始碼來守門，守不住語意。

## 決策順序（先擋不可交易的情況，最後才比較價格）

| 順序 | 條件 | `reason` |
|---|---|---|
| 1 | `mode != 'intraday'` | `mode_close`（呼叫端根本不會走到這裡；保險用） |
| 2 | `stop_pct <= 0` | `disabled`（`STOP_LOSS_PCT=0`＝停用） |
| 3 | 這個 bucket 已經判過 | `not_due` |
| 4 | 沒有持股 | `no_position` |
| 5 | 今天已經交易過這檔 | `traded_today`（**當沖防線**：不開現股當沖⇒同日不可來回） |
| 6 | 沒有成本基礎（分帳本 0 股） | `no_basis` |
| 7 | 沒有可用報價 | `no_price`（不拿壞價停損） |
| 8 | `px <= entry × (1−pct%)` | **`fire`** |
| 9 | 其他 | `above_threshold` |

⚠️ 順序很重要：`traded_today` 必須排在 `stop_hit` 之前——否則「今天買進、收盤前就跌破」會變成
同日買賣（＝當沖）。第 7 條同理：報價失敗（`get_current_price()` 回 0）時絕不能當成「跌到 0」。
"""
from core.backtest_rules import stop_hit

#: 觸發時回傳的 reason（呼叫端據此決定要不要印 log／發 TG）
FIRE = "fire"


def decide_stop(px, held, entry, stop_pct, mode="intraday", traded_today=0, due=True) -> dict:
    """是否該在盤中執行硬停損。

    參數都是「已經整理好」的純量，不做 I/O、不讀 env：
    - `px`：本圈現價（`>0`；拿不到就傳 0，會回 `no_price`）
    - `held`：目前持有股數
    - `entry`：目前部位的加權均價（`avg_entry_cost()`；沒有成本基礎傳 0）
    - `stop_pct`：停損百分比（`STOP_LOSS_PCT`；0＝停用）
    - `mode`：`intraday`（盤中每 N 分鐘）或 `close`（舊行為，呼叫端不該用這支）
    - `traded_today`：今天這檔已經成交幾次（`daily_symbol_trades`）
    - `due`：這個 bucket 是否還沒判過（`core.bar_clock.bucket_due()` 的結果）

    回傳 `{"fire": bool, "reason": str, "threshold": float}`；
    `threshold` ＝ 觸發價（`entry × (1−pct%)`；算不出來時 0.0）。
    """
    out = {"fire": False, "reason": "", "threshold": 0.0}
    try:
        pct = float(stop_pct)
    except (TypeError, ValueError):
        pct = 0.0
    try:
        entry = float(entry)
    except (TypeError, ValueError):
        entry = 0.0
    if entry > 0 and pct > 0:
        out["threshold"] = entry * (1 - pct / 100.0)
    if str(mode) != "intraday":
        out["reason"] = "mode_close"
        return out
    if pct <= 0:
        out["reason"] = "disabled"
        return out
    if not due:
        out["reason"] = "not_due"
        return out
    try:
        held_i = int(held or 0)
    except (TypeError, ValueError):
        held_i = 0
    if held_i <= 0:
        out["reason"] = "no_position"
        return out
    try:
        if int(traded_today or 0) > 0:
            out["reason"] = "traded_today"
            return out
    except (TypeError, ValueError):
        out["reason"] = "traded_today"     # 看不出今天交易幾次 ⇒ 保守當成交易過（寧可不賣）
        return out
    if entry <= 0:
        out["reason"] = "no_basis"
        return out
    try:
        if float(px or 0) <= 0:
            out["reason"] = "no_price"
            return out
    except (TypeError, ValueError):
        out["reason"] = "no_price"
        return out
    if stop_hit(px, entry, pct):
        out["fire"] = True
        out["reason"] = FIRE
        return out
    out["reason"] = "above_threshold"
    return out
