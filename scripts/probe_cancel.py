#!/usr/bin/env python3
"""scripts/probe_cancel.py — 市場時段探針：玉山的「取消未成交餘量」在實際環境可不可用

（2026-12-03，v1.1.57）

## 為什麼需要這支

v1.1.57 在賣單成交不足時會呼叫 `broker.cancel_remaining()`（＝SDK `cancel_order`）。
這是**外部 SDK 的行為**，本專案之前完全沒用過，有兩件事只能靠真實呼叫確認：

1. `place_order()` 的回報裡到底有沒有可辨識該委託的欄位（`order_no`／`ap_code`）——
   沒有就無法取消，程式會明確記錄「no_order_id」而不猜。
2. 模擬環境（`ESUN_ENVIRONMENT=simulation`）支不支援 `cancel_order`。

## 安全性（預設不會動任何東西）

- **預設 dry-run**：只印出「會做什麼」，不登入、不下單。
- `--apply` 才會動作，且**只在模擬環境**；對真錢環境要另外加 `--allow-real`（會多一層確認）。
- 動作本身是「掛 1 股盤中零股買單 → 立刻取消」：金額幾百元、且馬上撤單；
  若取消失敗，log 會寫「取消未確認」，請到券商 App 人工撤單。
- **不要在下單窗口（13:25–13:30）跑**：會與主程式的委託撞在一起。

## 用法

```bash
# 1) 先看它打算做什麼（安全）
docker exec tw_selfselect_bot python scripts/probe_cancel.py

# 2) 市場時段（09:00–13:30）真的驗一次（模擬帳）
docker exec tw_selfselect_bot python scripts/probe_cancel.py --apply
```
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

_f = globals().get("__file__", "")
_ROOT = (str(Path(_f).resolve().parent.parent) if _f and not str(_f).startswith("<")
         else str(Path.cwd()))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 這支會用 `docker exec` 在容器裡跑 ⇒ 一定要 `override=True` 讀檔，否則讀到的是
# 容器啟動當時載入的舊環境（見 test/test_tools_load_env_override.py 的規則）。
if (Path(".env")).exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(override=True)          # 與其他 docker exec 工具一致
    except Exception:
        pass


def _in_window(now=None) -> bool:
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    return (9, 0) <= (now.hour, now.minute) <= (13, 30)


def _fake_cancel(symbol: str) -> int:
    """用**編造的 `order_no`** 送一次取消，看券商回什麼（不建立任何委託）。

    判讀：
      · 回 玉山錯誤碼（例 `000xxx`／「查無此委託」）⇒ **端點活著**，取消功能存在，只差真的單號。
      · 回「不支援／parse Error／逾時」⇒ 這一端沒有實作撤單，v1.1.57 會自動退回舊行為。
    """
    import json as _json
    from data.esun_provider import EsunProvider

    print("\n① 登入（唯讀：不建立任何委託）")
    p = EsunProvider()
    try:
        p.login()
    except Exception as e:
        print(f"❌ 登入失敗：{type(e).__name__}: {e}", file=sys.stderr)
        return 1

    # 先看「委託查詢」域有沒有東西（模擬環境 12/02 的快照是空的 ⇒ 已知不可靠）
    try:
        orders = p._trade_sdk.get_order_results()
        print(f"   get_order_results()：{len(orders or [])} 筆"
              + (f"｜第一筆 keys={sorted(orders[0].keys())}" if orders else "（空）"))
    except Exception as e:
        print(f"   get_order_results() 失敗：{type(e).__name__}: {e}")

    fake = {"order_no": "TWTEST0000000", "stock_no": symbol, "ap_code": "5",
            "buy_sell": "B", "price": 100.0, "qty": 1, "trade": "0", "s_type": "H",
            "user_def": "tw-selfselect-probe"}
    print(f"\n② 送出「假 order_no」的取消請求（{symbol}，單號 TWTEST0000000）")
    print(f"   payload：{_json.dumps(fake, ensure_ascii=False)}")
    res = p.cancel_remaining(symbol, fake, 0)
    print(f"   結果：ok={res.get('ok')}"
          + (f"｜reason={res.get('reason')}" if not res.get("ok") else
             f"｜raw={_json.dumps(res.get('raw'), ensure_ascii=False, default=str)[:400]}"))

    print("\n" + "=" * 68)
    if res.get("ok"):
        print("⚠️ 伺服器接受了「編造的單號」的取消請求（罕見）⇒ 取消端點可用，但要注意它不驗單號。")
        return 0
    reason = str(res.get("reason") or "")
    if any(k in reason for k in ("查無", "找不到", "not found", "000", "無此")):
        print(f"✅ 取消端點可用：玉山回了一個「業務錯誤」({reason[:120]}) ⇒ 只差真的單號。")
        return 0
    print(f"❌ 看不出取消端點可用（{reason[:160] or '無回應'}）⇒ 視為不支援，v1.1.57 會退回舊行為。")
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="探針：取消未成交餘量在實際環境可不可用（預設 dry-run）")
    ap.add_argument("--symbol", default="0050", help="拿來試單的代號（預設 0050，價格低、1 股即可）")
    ap.add_argument("--shares", type=int, default=1, help="試單股數（預設 1）")
    ap.add_argument("--apply", action="store_true", help="真的登入／下單／取消（預設只印計畫）")
    ap.add_argument("--fake-cancel", action="store_true",
                    help="只測『券商收不收取消請求』：用**編造的 order_no**送取消，"
                         "不建立任何委託（盤後也能跑、不會動到真單）")
    ap.add_argument("--allow-real", action="store_true", help="允許在 ESUN_ENVIRONMENT=real 上跑")
    args = ap.parse_args(argv)

    env = (os.getenv("ESUN_ENVIRONMENT") or "simulation").strip().lower()
    print("=" * 68)
    print(f"取消餘量探針（{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）")
    print("=" * 68)
    print(f"環境：ESUN_ENVIRONMENT={env}｜代號 {args.symbol}｜{args.shares} 股")

    if args.fake_cancel:
        if env == "real" and not args.allow_real:
            print("❌ 這是 real（真錢）環境 ⇒ 需要明確加 --allow-real 才會動作。", file=sys.stderr)
            return 2
        return _fake_cancel(args.symbol)

    print(f"動作：掛 1 筆盤中零股**買單** → 立刻用 cancel_remaining() 取消 → 比對庫存")

    if not args.apply:
        print("\n（dry-run：沒有登入、沒有下單。要真的驗請加 --apply，且務必在 09:00–13:30 之間）")
        return 0
    if not _in_window():
        print("❌ 現在不是盤中（09:00–13:30）⇒ 盤中零股不會成交，探針沒有意義。請在市場時段重跑。", file=sys.stderr)
        return 2
    if env == "real" and not args.allow_real:
        print("❌ 這是 real（真錢）環境 ⇒ 需要明確加 --allow-real 才會動作。", file=sys.stderr)
        return 2

    from data.esun_provider import EsunProvider   # 延遲匯入：dry-run 不需要 SDK

    p = EsunProvider()
    try:
        p.login()
    except Exception as e:
        print(f"❌ 登入失敗：{type(e).__name__}: {e}", file=sys.stderr)
        return 1

    px = 0.0
    try:
        px = float(p.get_current_price(args.symbol) or 0.0)
    except Exception as e:
        print(f"⚠️ 取價失敗：{e}")
    print(f"\n① place_order（{args.symbol} {args.shares} 股，限價 {px:.2f}）")
    ret = p.place_order(args.symbol, "buy", args.shares)
    print(f"   回報 keys：{sorted(ret.keys()) if isinstance(ret, dict) else type(ret).__name__}")
    print(f"   回報內容：{json.dumps(ret, ensure_ascii=False, default=str)[:500]}")
    if isinstance(ret, dict) and ret.get("error"):
        print("❌ 下單失敗 ⇒ 探針結束（沒有東西需要取消）", file=sys.stderr)
        return 1

    print("\n② cancel_remaining（取消全部未成交餘量）")
    print("   （做法：查今日委託明細 → 用那一列撤單；`place_order` 的回報沒有 ap_code／stock_no，不能直接丟進去）")
    cres = p.cancel_remaining(args.symbol, ret, args.shares)
    print(f"   結果：{json.dumps(cres, ensure_ascii=False, default=str)[:600]}")

    print("\n③ 事後委託明細（模擬帳在券商 App 看不到 ⇒ 一律以這裡為準）")
    try:
        rows = [r for r in p.order_results()
                if str(r.get("ord_no") or "") == str(ret.get("ord_no") or "")]
        if rows:
            print("   " + json.dumps({k: rows[0].get(k) for k in (
                "ord_no", "celable", "org_qty_share", "mat_qty_share", "cel_qty_share")},
                ensure_ascii=False))
        else:
            print("   （明細裡找不到這筆）")
    except Exception as e:
        print(f"   ⚠️ 查委託明細失敗：{e}")

    print("\n" + "=" * 68)
    if cres.get("ok"):
        print("✅ 取消可用：`cancel_remaining()` 取得券商確認 ⇒「取消 → 確認 → 重送一次」可以運作。")
        return 0
    _reason = str(cres.get("reason") or "")
    if "找不到可取消" in _reason:
        print(f"⚠️ 這筆測試單在撤單前就成交或已不可取消（{_reason}）。\n"
              f"   這是模擬環境的撮合行為（不看價格），不是取消功能失效；"
              f"程式在這種情況會回 ok=False ⇒ 不重送（安全）。")
        return 0
    print(f"❌ 取消不可用或未確認（{_reason}）⇒ 程式會自動退回舊行為"
          f"（不重送、走待對帳）。模擬帳在券商 App 看不到，請用上面的「事後委託明細」核對。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
