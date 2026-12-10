#!/usr/bin/env python3
"""修帳：用 `logs/park_trades.jsonl` 重放，重算停泊帳（`logs/park_position.json`）的股數與成本。

## 為什麼需要這支（2026-12-10 實例，v1.1.63）

停泊 0050 有 2,780 股時要釋出，依玉山整股規則（`core.lots.sell_lot_qty`：餘數 ≥500 進位、
但不得超過持有）**只送得出去 2,000 股**，剩 780 股零股留待下一輪。舊版
`selfselect_trader.park_release_all()` 只在「全部賣完」時把成本歸零，**部分釋出時整包留著**：

```
帳本實際：780 股／成本 268,323.11 元（那是 2,780 股的成本）
顯示結果：均價 344.00、損益 −197,265（−73.52%）   ← 真的均價 96.52、損益約 −4,200
副作用　：core.park_asset.cash_available() 把 26.8 萬當成「已停泊成本」在扣
          ⇒ 可用現金低估約 19.3 萬
```

v1.1.63 起新單會按比例扣（`core.park_asset.cost_after_exit()`），但**已經寫進狀態檔的那筆**
不會自己好——這支就是修它。

## 做法

1. 讀 `logs/park_trades.jsonl`，逐筆重放：`BUY`／`REPAIR` 加股數與成本、`SELL` 按當時均價扣成本。
2. 與現在的 `logs/park_position.json` 比對，印出差異（**預設 dry-run，什麼都不寫**）。
3. `--apply` ⇒ 先備份 `park_position.json`（`.bak_parkrepair_<時間>`），再寫入重算結果，
   並在 `park_trades.jsonl` 追加一筆 `REPAIR`（保留歷史軌跡，不靜默覆蓋）。
4. `pending_verifies`（待對帳佇列）等**其他欄位一律原樣保留**——那不是重放能算的。

⚠️ 不要用券商快照當依據：`get_inventories()` 只回**當日未交割**部位，停泊 0050 通常不在裡面
（見 `cairn/total-assets-reconciliation.md`）。這支刻意只信自家稽核軌跡。

## 用法（VM 的 repo 目錄下）

```bash
python3 scripts/repair_park_ledger.py                  # dry-run：只印差異
python3 scripts/repair_park_ledger.py --apply          # 真的修（會先備份）
```

建議在**開盤前（09:00 前）或收盤後（13:35 後）**跑，避免與主程式同一時間寫同一個檔。
"""
import json
import shutil
import sys
import time
from pathlib import Path

STATE = Path("logs/park_position.json")
TRADES = Path("logs/park_trades.jsonl")


def load_records(path=TRADES):
    """讀 JSONL 稽核軌跡；壞行跳過（回傳 (records, bad_lines)）。"""
    p = Path(path)
    if not p.exists():
        return [], 0
    out, bad = [], 0
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if isinstance(rec, dict):
            out.append(rec)
        else:
            bad += 1
    return out, bad


def replay(records, symbol="", start_shares=0, start_cost=0.0):
    """重放停泊交易，回傳 `{'shares', 'cost', 'buys', 'sells', 'repairs', 'skipped', 'notes'}`。

    口徑（與主程式記帳一致）：
    - `BUY`／`REPAIR`：`shares += qty`、`cost += qty × price`
    - `SELL`：按**當時的均價**扣 `qty × (cost/shares)`（＝`core.park_asset.cost_after_exit()` 的比例法）
    - 其他 action、股數或價格不合理 ⇒ 計入 `skipped`（不猜語意）
    """
    sym = str(symbol or "")
    try:
        shares = int(start_shares or 0)
        cost = float(start_cost or 0.0)
    except (TypeError, ValueError):
        shares, cost = 0, 0.0
    st = {"shares": max(0, shares), "cost": round(max(0.0, cost), 2),
          "buys": 0, "sells": 0, "repairs": 0, "skipped": 0, "notes": []}
    for rec in records or []:
        if not isinstance(rec, dict):
            st["skipped"] += 1
            continue
        rec_sym = str(rec.get("symbol") or "")
        if sym and rec_sym and rec_sym != sym:
            continue                      # 別的標的（換過停泊標的時的歷史）
        act = str(rec.get("action") or "").upper()
        try:
            qty = int(float(rec.get("shares") or 0))
            px = float(rec.get("price") or 0.0)
        except (TypeError, ValueError):
            qty, px = 0, 0.0
        if act in ("BUY", "REPAIR"):
            if qty <= 0 or px <= 0:
                st["skipped"] += 1
                continue
            st["shares"] += qty
            st["cost"] = round(st["cost"] + qty * px, 2)
            st["buys" if act == "BUY" else "repairs"] += 1
        elif act == "SELL":
            if qty <= 0:
                st["skipped"] += 1
                continue
            if st["shares"] <= 0:
                st["notes"].append(f"⚠️ 有賣出紀錄但帳上已無股數（{rec.get('ts')}，{qty} 股）⇒ 跳過")
                st["skipped"] += 1
                continue
            avg = st["cost"] / st["shares"] if st["shares"] > 0 else 0.0
            sold = min(qty, st["shares"])
            if sold < qty:
                st["notes"].append(f"⚠️ 賣出 {qty} 股超過帳上 {st['shares']} 股（{rec.get('ts')}）⇒ 只扣 {sold} 股")
            st["cost"] = round(max(0.0, st["cost"] - sold * avg), 2)
            st["shares"] -= sold
            if st["shares"] <= 0:
                st["shares"], st["cost"] = 0, 0.0
            st["sells"] += 1
        else:
            st["skipped"] += 1
    return st


def _fmt_state(tag, sh, cost):
    avg = (cost / sh) if sh > 0 else 0.0
    return f"{tag}：{sh:,} 股／成本 {cost:,.2f}" + (f"（均價 {avg:.2f}）" if sh > 0 else "")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    apply = "--apply" in argv
    state_path = STATE
    trades_path = TRADES
    for i, a in enumerate(argv):
        if a == "--state" and i + 1 < len(argv):
            state_path = Path(argv[i + 1])
        if a == "--trades" and i + 1 < len(argv):
            trades_path = Path(argv[i + 1])

    if not state_path.exists():
        print(f"找不到 {state_path}（沒有停泊帳，沒什麼好修）")
        return 0
    cur = json.loads(state_path.read_text(encoding="utf-8"))
    sym = str(cur.get("symbol") or "")
    cur_sh = int(cur.get("shares") or 0)
    cur_cost = float(cur.get("cost") or 0.0)
    records, bad = load_records(trades_path)
    rep = replay(records, symbol=sym)
    print(f"稽核軌跡 {trades_path}：{len(records)} 筆" + (f"（{bad} 行無法解析）" if bad else ""))
    print("  " + "｜".join([f"BUY {rep['buys']}", f"SELL {rep['sells']}",
                            f"REPAIR {rep['repairs']}", f"略過 {rep['skipped']}"]))
    for n in rep["notes"]:
        print("  " + n)
    print(_fmt_state("目前帳本", cur_sh, cur_cost))
    print(_fmt_state("重放結果", rep["shares"], rep["cost"]))
    if cur_sh == rep["shares"] and abs(cur_cost - rep["cost"]) < 1.0:
        print("✅ 已經一致，不需要修")
        return 0
    print(f"❗ 差異：股數 {cur_sh - rep['shares']:+d} 股、成本 {cur_cost - rep['cost']:+,.2f} 元")
    if not apply:
        print("\n（dry-run）要真的修請加 --apply；修正後會是 "
              f"{rep['shares']:,} 股／成本 {rep['cost']:,.2f}")
        return 0

    ts = time.strftime("%Y%m%d_%H%M%S")
    bak = state_path.with_suffix(f".json.bak_parkrepair_{ts}")
    shutil.copy2(state_path, bak)
    cur["shares"] = int(rep["shares"])
    cur["cost"] = float(rep["cost"])
    cur["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if cur["shares"] <= 0:
        cur["opened"] = None
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(state_path)
    try:
        with open(trades_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "action": "REPAIR",
                                "symbol": sym, "shares": int(rep["shares"]),
                                "price": round(rep["cost"] / rep["shares"], 4) if rep["shares"] else 0.0,
                                "shares_after": int(rep["shares"]), "cost_after": float(rep["cost"]),
                                "reason": ("停泊部分釋出的成本基數修正（v1.1.63）："
                                           f"{cur_sh} 股／{cur_cost:,.2f} → "
                                           f"{rep['shares']} 股／{rep['cost']:,.2f}")},
                               ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"⚠️ 稽核軌跡追加失敗（帳本已修好）：{e}")
    print(f"\n✅ 已修正（備份：{bak.name}）")
    print(_fmt_state("修正後", cur["shares"], cur["cost"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
