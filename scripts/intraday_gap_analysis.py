#!/usr/bin/env python3
"""盤中「每 10 分鐘看一次」到底能換到多少價差？（2026-12-10，v1.1.65）

## 這支在回答什麼

使用者問：「在下個月初第一個交易日前，是不是每日隨時（每 10 分鐘）觀察有沒有好的股票可以進場比較好？」

進場與否是日K訊號在 **13:25–13:30** 決定的，盤中比較勤地看只可能換到**成交價**。所以問題變成：
> 同一天裡，「最好的 10 分鐘」相對「13:25 那個下單時點」能便宜多少 bp？值不值得為它付注意力
> （以及更細執行已被量到的代價：隔日限價買成交率 63%、少 5.5pp 報酬，見 `cairn/bar-timeframe.md`）。

資料來源：主程式每 N 分鐘寫的 `logs/intraday_buckets.jsonl`（`INTRADAY_SNAPSHOT=1`，純觀測）。
每行：`{ts, date, symbol, bucket, interval_min, px, px_source, strategy}`。

## ⚠️ 非成交價那幾格要排除（2026-12-29，v1.1.68）

`px` 偶爾是**成形價**（玉山沒成交價 ⇒ TWSE MIS 最佳買賣價中價），不是成交價
（12/29 09:00 的 2207 `px=561` 就是中價）。把中價當成交價會**高估**「盤中最好價」的價差。
所以主程式多寫一個 `px_source`：`esun_last`（玉山成交價）／`mis_last`（MIS 當日成交價，仍是真成交價）／
`minute_close`（玉山的分鐘K收盤，真成交價）／**`mis_bid_ask_mid`（成形價＝排除）**。
沒有 `px_source` 的舊資料（v1.1.68 之前）一律當成交價用。

## 口徑

- 「下單時點參考價」＝當天含 13:25 的那一格（`bucket` 最大、且 `ts` 時間 ≤ 13:25 的最後一列；
  若沒有就退回當天最後一列）。
- 「當日最好買價」＝13:25 之前所有格的最低價；「最好賣價」＝13:25 之前的最高價。
- 買：`gap_buy = (ref − best_low) / ref`（正的＝盤中有更便宜的價）；賣：`gap_sell = (best_high − ref) / ref`。
- 全部換成 bp（×10000），並與**來回成本**比較：手續費 0.1425%×2 ＋ 證交稅 0.3% ≈ **0.59%（59 bp）**
  （若你的費率是 6 折，約 `0.0855%×2＋0.3% ≈ 47 bp`）。

## 用法（VM 的 repo 目錄；檔案在容器內 `/app/logs`＝主機 `~/tw-selfselect/logs`）

```bash
python3 scripts/intraday_gap_analysis.py                      # 讀 logs/intraday_buckets.jsonl
python3 scripts/intraday_gap_analysis.py --file /path/to.jsonl --min-days 5
```
"""
import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

DEFAULT_FILE = Path("logs/intraday_buckets.jsonl")
REF_HHMM = (13, 25)          # 日K策略的下單窗口起點
ROUND_TRIP_BP = 59.0         # 0.1425%×2 + 0.3% ≈ 0.585%（四捨五入）
# 不能當成交價用的 `px_source`（成形價）；與 `data.esun_provider.NON_TRADE_QUOTE_SOURCES` 同義
# （不直接 import：這支要能在沒裝玉山 SDK 的機器上跑）。
NON_TRADE_SOURCES = ("mis_bid_ask_mid",)


def _hhmm(ts):
    try:
        return int(str(ts)[11:13]), int(str(ts)[14:16])
    except (TypeError, ValueError, IndexError):
        return None


def load_rows(path=DEFAULT_FILE, symbol=""):
    """讀 JSONL；壞行跳過。回傳 `{date: {symbol: [ (hhmm, px), ... ] }}`（依時間排序）。"""
    p = Path(path)
    if not p.exists():
        return {}, 0
    out, bad = defaultdict(lambda: defaultdict(list)), 0
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(rec, dict):
            bad += 1
            continue
        sym = str(rec.get("symbol") or "")
        if symbol and sym != symbol:
            continue
        d = str(rec.get("date") or str(rec.get("ts") or "")[:10])
        hm = _hhmm(rec.get("ts"))
        try:
            px = float(rec.get("px") or 0)
        except (TypeError, ValueError):
            px = 0.0
        if not d or hm is None or px <= 0:
            bad += 1
            continue
        # 成形價（中價）不是成交價 ⇒ 不可拿來算「盤中最好價」，與壞行一樣計入 bad
        # （舊資料沒有 px_source ⇒ 視為成交價，不影響既有 12/10 那批樣本）
        if str(rec.get("px_source") or "") in NON_TRADE_SOURCES:
            bad += 1
            continue
        out[d][sym].append((hm, px))
    for d in out:
        for s in out[d]:
            out[d][s].sort()
    return {d: dict(v) for d, v in out.items()}, bad


def gaps_for_series(points):
    """單一檔單日：回傳 `{'ref', 'best_low', 'best_high', 'gap_buy_bp', 'gap_sell_bp', 'n'}`。"""
    pts = [p for p in points if p and p[1] > 0]
    if not pts:
        return None
    before = [p for p in pts if p[0] <= REF_HHMM]
    ref_pts = before or pts               # 沒有 13:25 之前的資料 ⇒ 用最後一筆
    ref = ref_pts[-1][1]
    lows = [px for hm, px in ref_pts]
    highs = [px for hm, px in ref_pts]
    if ref <= 0:
        return None
    return {
        "ref": ref,
        "best_low": min(lows),
        "best_high": max(highs),
        "gap_buy_bp": (ref - min(lows)) / ref * 10000.0,
        "gap_sell_bp": (max(highs) - ref) / ref * 10000.0,
        "n": len(ref_pts),
    }


def summarize(values):
    if not values:
        return {}
    v = sorted(values)
    n = len(v)
    pct = lambda q: v[min(n - 1, max(0, int(round(q * (n - 1)))))]
    return {"n": n, "median": statistics.median(v), "p10": pct(0.10),
            "p25": pct(0.25), "p75": pct(0.75), "p90": pct(0.90),
            "mean": statistics.fmean(v), "max": v[-1]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="盤中 10 分鐘最佳價差 vs 13:25 下單價（純分析，不下單）")
    ap.add_argument("--file", default=str(DEFAULT_FILE))
    ap.add_argument("--symbol", default="", help="只分析某一檔")
    ap.add_argument("--min-days", type=int, default=1, help="少於這麼多天就警告（預設 1）")
    args = ap.parse_args(argv)

    data, bad = load_rows(args.file, args.symbol)
    if not data:
        print(f"❌ 讀不到資料：{args.file}")
        print("   ⇒ 檔案是主程式每 N 分鐘寫的（`INTRADAY_SNAPSHOT=1`）。VM 上在 `~/tw-selfselect/logs/`。")
        return 2
    days = sorted(data)
    buy_bp, sell_bp, rows = [], [], []
    for d in days:
        for sym, pts in sorted(data[d].items()):
            g = gaps_for_series(pts)
            if not g:
                continue
            buy_bp.append(g["gap_buy_bp"])
            sell_bp.append(g["gap_sell_bp"])
            rows.append((d, sym, g))

    print(f"資料：{args.file}（{len(days)} 天、{len(rows)} 個 日期×檔 樣本"
          + (f"、略過 {bad} 行（壞行／成形價等非成交價）" if bad else "") + "）")
    print(f"日期範圍：{days[0]} ~ {days[-1]}")
    if len(days) < args.min_days:
        print(f"⚠️ 只有 {len(days)} 天：**還不足以當結論**（本工具是累積式，建議 ≥ 10 個交易日）")

    print("\n── 盤中最佳價 vs 13:25 下單價（bp；1 bp = 0.01%）──")
    for label, vals in (("買（當日最低 vs 13:25）", buy_bp), ("賣（當日最高 vs 13:25）", sell_bp)):
        s = summarize(vals)
        if not s:
            continue
        print(f"{label}: 中位 {s['median']:.1f}｜平均 {s['mean']:.1f}｜p10 {s['p10']:.1f}"
              f"｜p90 {s['p90']:.1f}｜最大 {s['max']:.1f}（n={s['n']}）")
    print(f"\n來回成本基準：約 {ROUND_TRIP_BP:.0f} bp（手續費 0.1425%×2 ＋ 證交稅 0.3%）")
    bs, ss = summarize(buy_bp), summarize(sell_bp)
    if bs and ss:
        best = min(bs["median"], ss["median"])
        ratio = best / ROUND_TRIP_BP if ROUND_TRIP_BP else 0.0
        print(f"判定：最佳價差中位數 {best:.1f} bp／成本 {ROUND_TRIP_BP:.0f} bp ＝ **{ratio:.2f} 倍**"
              f"（門檻 2 倍；且這是「每次都剛好抓到最好那一格」的樂觀上界）")
        print("  ⇒ " + ("理論上界已過門檻，但仍要 shadow 印證成交率 ≥70% 才值得做"
                        if ratio >= 2 else
                        "理論上界都不到成本的 2 倍 ⇒ 為此更勤盯盤不划算（結論與 cairn/bar-timeframe.md 一致）"))

    print("\n── 逐日明細（前 20 筆）──")
    for d, sym, g in rows[:20]:
        print(f"  {d} {sym}: 13:25 參考 {g['ref']:.2f}｜最低 {g['best_low']:.2f}"
              f"｜最高 {g['best_high']:.2f}｜買 {g['gap_buy_bp']:+.1f}bp｜賣 {g['gap_sell_bp']:+.1f}bp"
              f"（{g['n']} 格）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
