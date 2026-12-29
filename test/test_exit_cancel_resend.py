#!/usr/bin/env python
"""`settle_unfilled_sell` / `cancel_remaining` 的回歸測試（2026-12-03，v1.1.57）。

## 事故背景

2603 於 2026-12-02 送 **772 股盤中零股賣單**（限價 264.50 = 當時成交價），券商只成交 **1 股**，
其餘掛在當時市價上方**整天沒成交、留在市場上**。帳本當天已把沒賣掉的 771 股加回，
那張活單若之後成交，帳本與券商就再次分岔（而且只能靠事後補帳發現）。

## 這裡釘住的行為

1. 成交不足（查不到／部分成交）⇒ **取消未成交餘量**。
2. **券商確認取消成功**之後，才准用「現價 − 滑價」重送 **一次**（真錢上取消未確認就重送＝賣超違約）。
3. 取消成功但成交股數仍查不到 ⇒ **不重送**（不知道已成交多少，重送就可能賣超）。
4. 成交量是「當日累計」⇒ 兩次查詢取 `max()`，**不相加**（否則會把已成交的算兩次）。
5. 已足額成交 ⇒ 不動用取消。
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core import live_utils as lu            # noqa: E402
from data import esun_provider as ep         # noqa: E402
from data.esun_provider import EsunProvider  # noqa: E402

# 測試一律關掉「等券商回報」的 sleep（時間敏感的路徑另外用 mock 注入短延遲）
_ENV = {"SELL_CANCEL_UNFILLED": "1", "SELL_RESEND_SLIP_PCT": "0.3", "SELL_RESEND_MAX": "1",
        "SELL_FILL_RECHECK_TRIES": "0", "SELL_FILL_RECHECK_SEC": "0"}


class FakeBroker:
    """最小可用的 broker 替身：成交量回報可腳本化、取消可設定成功／失敗。"""

    def __init__(self, price=100.0, fills=None, cancel_ok=True, cancel_reason="取消被拒",
                 inventories=None, supports_price_kw=True, cancel_filled=None):
        self.price = price
        self._fills = list(fills or [])
        self.cancel_ok = cancel_ok
        self.cancel_reason = cancel_reason
        self.inventories = inventories
        self.cancel_filled = cancel_filled      # 撤單回報的 `filled_qty`（v1.1.67；None＝不知道）
        self.cancel_calls = []
        self.places = []
        if not supports_price_kw:
            self.place_order = self._place_no_price

    def _place_no_price(self, symbol, action, quantity):
        self.places.append({"symbol": symbol, "action": action, "qty": quantity, "price": None})
        return {"order_no": f"O{len(self.places)}", "ap_code": "5",
                "sent_price": self.price, "sent_qty": quantity}

    def place_order(self, symbol, action, quantity, price=None):
        self.places.append({"symbol": symbol, "action": action, "qty": quantity, "price": price})
        return {"order_no": f"O{len(self.places)}", "ap_code": "5",
                "sent_price": price or self.price, "sent_qty": quantity}

    def check_fill(self, symbol, action, order_ret, requested):
        return self._fills.pop(0) if self._fills else None

    def cancel_remaining(self, symbol, order_ret, expect_remaining=0):
        self.cancel_calls.append(expect_remaining)
        if self.cancel_ok:
            return {"ok": True, "raw": {"status": "cancelled"},
                    "cancelled": expect_remaining, "filled_qty": self.cancel_filled}
        return {"ok": False, "reason": self.cancel_reason}

    def query_inventories(self):
        return self.inventories() if callable(self.inventories) else self.inventories

    def get_current_price(self, symbol):
        return self.price


class Base(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, _ENV)
        self.env.start()
        # 委託明細延遲重查：預設關掉（避免每個測試都睡 1.5 秒），要測的個案自己開
        self.lookup = mock.patch.object(ep, "CANCEL_LOOKUP_RETRY_SEC", 0)
        self.lookup.start()

    def tearDown(self):
        self.lookup.stop()
        self.env.stop()


class TestSellLimitPrice(Base):
    def test_slip_floors_to_valid_tick(self):
        # 264.50 × (1−0.3%) = 263.71 ⇒ 100–500 元 tick 0.5 ⇒ 263.5（向下）
        self.assertEqual(lu.sell_limit_price(264.50, 0.3), 263.5)
        self.assertEqual(lu.sell_limit_price(9.98, 0.3), 9.95)      # tick 0.01
        self.assertEqual(lu.sell_limit_price(1500.0, 0.3), 1495.0)  # tick 5
        self.assertEqual(lu.sell_limit_price(0, 0.3), 0.0)

    def test_zero_slip_is_just_tick_aligned_price(self):
        self.assertEqual(lu.sell_limit_price(264.5, 0), 264.5)

    def test_tick_table(self):
        self.assertEqual(lu.tick_size(9.99), 0.01)
        self.assertEqual(lu.tick_size(10.0), 0.05)
        self.assertEqual(lu.tick_size(99.9), 0.1)
        self.assertEqual(lu.tick_size(100.0), 0.5)
        self.assertEqual(lu.tick_size(999.0), 1.0)
        self.assertEqual(lu.tick_size(1000.0), 5.0)


class TestSettleUnfilledSell(Base):
    def test_cancel_then_resend_fills_rest(self):
        b = FakeBroker(price=264.0, fills=[1, 772])   # 取消後查得 1 股；重送後累計 772
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertTrue(res["cancelled"])
        self.assertTrue(res["resent"])
        self.assertEqual(res["filled"], 772, "重送後的累計成交量取 max，不可相加")
        self.assertEqual(res["pending_shares"], 0)
        self.assertEqual(b.cancel_calls, [772], "取消餘量 = 送單股數 − 已確認成交量")
        self.assertEqual(len(b.places), 1)
        self.assertEqual(b.places[0]["qty"], 771)
        self.assertEqual(b.places[0]["price"], lu.sell_limit_price(264.0, 0.3))

    def test_cancel_ok_but_fill_unknown_never_resends(self):
        """取消成功、成交量完全查不到 ⇒ 不重送（不知道已成交多少，重送就賣超）。"""
        b = FakeBroker(price=264.0, fills=[], inventories=None)   # 兩種來源都查不到
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertTrue(res["cancelled"])
        self.assertFalse(res["resent"])
        self.assertEqual(b.places, [], "查不到成交量時不得重送")
        self.assertEqual(res["pending_shares"], 772)

    def test_order_detail_fill_qty_unlocks_resend(self):
        """2026-12-23 實戰（v1.1.67）：兩個查詢來源都回空，但**撤單回報的委託明細**說 0 成交。

        0050 賣 4,000 @87.05：成交回報與庫存 `qty_sm` 在 13:25–13:30 一律回空
        ⇒ 舊程式判「不知道成交多少」⇒ 不重送 ⇒ C 閘門連兩天只送出單、一股都沒賣掉。
        `mat_qty_share=0` 是**券商自己記的** 0 成交，可以安全接上「確認取消後重送一次」。
        """
        b = FakeBroker(price=87.0, fills=[], cancel_filled=0)
        res = lu.settle_unfilled_sell(b, "0050", 4000, None, {"ord_no": "Z0100"}, price=87.05)
        self.assertTrue(res["cancelled"])
        self.assertTrue(res["resent"], "券商回報 0 成交 ⇒ 必須走重送（否則 C 閘門永遠賣不掉）")
        self.assertEqual(b.places[0]["qty"], 4000, "0 成交 ⇒ 全數重送")
        self.assertEqual(b.places[0]["price"], lu.sell_limit_price(87.0, 0.3))
        self.assertTrue(any("委託明細" in n for n in res["notes"]), "要留下成交股數的來源")

    def test_order_detail_partial_fill_only_resends_the_rest(self):
        """券商記了部分成交 ⇒ 只重送沒成交的那一段（重送已成交的股數＝真錢賣超）。"""
        b = FakeBroker(price=264.0, fills=[], cancel_filled=1)
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"ord_no": "O1"}, price=264.5)
        self.assertTrue(res["resent"])
        self.assertEqual(b.places[0]["qty"], 771)
        self.assertEqual(res["filled"], 772, "已成交 1 + 重送 771，重送那段查不到 ⇒ 先依送單股數記帳")
        self.assertEqual(res["pending_shares"], 771, "重送那段仍要留待對帳")

    def test_cancel_failure_never_resends(self):
        b = FakeBroker(price=264.0, fills=[], cancel_ok=False, cancel_reason="000017 非該盤別")
        res = lu.settle_unfilled_sell(b, "2603", 772, 1, {"order_no": "O1"}, price=264.5)
        self.assertFalse(res["cancelled"])
        self.assertFalse(res["resent"])
        self.assertEqual(b.places, [])
        self.assertIn("000017", res["cancelled_reason"])
        self.assertTrue(any("不重送" in n for n in res["notes"]))

    def test_full_fill_does_not_touch_orders(self):
        b = FakeBroker(fills=[772])
        res = lu.settle_unfilled_sell(b, "2603", 772, 772, {"order_no": "O1"}, price=264.5)
        self.assertFalse(res["cancelled"])
        self.assertEqual(b.cancel_calls, [])
        self.assertEqual(b.places, [])
        self.assertEqual(res["filled"], 772)

    def test_outside_window_cancels_but_does_not_resend(self):
        b = FakeBroker(price=264.0, fills=[1])
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"},
                                      price=264.5, window_open=False)
        self.assertTrue(res["cancelled"])
        self.assertFalse(res["resent"])
        self.assertEqual(b.places, [])
        self.assertEqual(res["pending_shares"], 0, "已確認只剩 1 股成交、餘量已取消 ⇒ 不必待對帳")

    def test_inventory_is_second_source_for_filled_qty(self):
        """成交回報查不到時，用券商庫存的 `qty_sm`（12/02 的實際形狀）確認成交量。

        庫存是「當日累計」：取消後 1 股、重送成交後 772 股 ⇒ 兩次查詢取 max。
        """
        sold = {"qty": 1}
        b = FakeBroker(price=264.0, fills=[None, None],
                       inventories=lambda: [{"stk_no": "2603", "qty_s": "772",
                                             "qty_sm": str(sold["qty"])}])
        # 重送成交後庫存累計會變 772（用 wrap 模擬券商回報晚一拍的累加）
        orig_place = b.place_order

        def _place(symbol, action, quantity, price=None):
            ret = orig_place(symbol, action, quantity, price)
            sold["qty"] = 772
            return ret
        b.place_order = _place
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertTrue(res["cancelled"])
        self.assertTrue(res["resent"])
        self.assertEqual(b.places[0]["qty"], 771)
        self.assertEqual(res["filled"], 772)

    def test_disabled_knob_restores_old_behaviour(self):
        with mock.patch.dict(os.environ, {"SELL_CANCEL_UNFILLED": "0"}):
            b = FakeBroker(price=264.0, fills=[1])
            res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertFalse(res["cancelled"])
        self.assertFalse(res["resent"])
        self.assertEqual(b.cancel_calls, [])
        self.assertEqual(res["pending_shares"], 772)

    def test_no_cancel_capability_is_recorded_not_guessed(self):
        """provider 沒有 `cancel_remaining`（其他 broker／舊 provider）⇒ 明確記錄、不猜著取消。"""
        import types
        b = types.SimpleNamespace(
            get_current_price=lambda s: 264.0,
            place_order=lambda s, a, q, price=None: {"order_no": "O1"},
            check_fill=lambda s, a, r, n: 1,
            query_inventories=lambda: None)
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertFalse(res["cancelled"])
        self.assertFalse(res["resent"])
        self.assertIn("不支援取消", res["cancelled_reason"])

    def test_place_without_price_kwarg_still_works(self):
        """假 broker（測試／其他 provider）沒有 `price=` 參數時，退回原本的三參數呼叫。"""
        b = FakeBroker(price=264.0, fills=[1, 772], supports_price_kw=False)
        res = lu.settle_unfilled_sell(b, "2603", 772, None, {"order_no": "O1"}, price=264.5)
        self.assertTrue(res["resent"])
        self.assertEqual(b.places[0]["price"], None)


class TestFillRecheck(Base):
    """2026-12-04（v1.1.60）：券商成交回報有延遲 ⇒ 先短重查再決定要不要撤單。

    12/03 實戰：2603 送 771 股零股賣單，下單幾秒內查不到成交 ⇒ 企圖撤單、明細也還沒那筆
    ⇒ 記了一筆待對帳；下一圈才看到全額成交。多等幾秒就不必繞這一圈。
    """

    def test_recheck_sees_fill_and_skips_cancel(self):
        b = FakeBroker(price=270.0, fills=[771])     # 重查時已看得到 771 股成交
        with mock.patch.dict(os.environ, {"SELL_FILL_RECHECK_TRIES": "2",
                                          "SELL_FILL_RECHECK_SEC": "0"}):
            res = lu.settle_unfilled_sell(b, "2603", 771, None, {"ord_no": "Z0059"}, price=270.0)
        self.assertEqual(res["filled"], 771)
        self.assertFalse(res["cancelled"], "已足額成交就不必撤單")
        self.assertEqual(b.cancel_calls, [])
        self.assertEqual(res["pending_shares"], 0)
        self.assertTrue(any("成交回報延遲" in n for n in res["notes"]))

    def test_recheck_disabled_keeps_old_flow(self):
        b = FakeBroker(price=270.0, fills=[])
        res = lu.settle_unfilled_sell(b, "2603", 771, None, {"ord_no": "Z0059"}, price=270.0)
        self.assertIsNone(res["filled"])
        self.assertEqual(res["pending_shares"], 771)


class TestProviderCancelRemaining(Base):
    """2026-12-03 在模擬帳上實測到的真實形狀（照抄，不要自己發明欄位名）。

    `place_order` 回報：`{ord_date, ord_time, ord_type, ord_no, ret_code, ret_msg, work_date,
    sent_qty, sent_price}`（**沒有** ap_code／stock_no）。
    `get_order_results()` 的列：`{ord_no, work_date, stock_no, ap_code, org_qty(張),
    org_qty_share(股), mat_qty_share, cel_qty_share, celable, …}` ⇐ `cancel_order` 要的形狀。
    """
    _DEFAULT = object()

    ORDER_ROW = {"ord_no": "Z0040", "work_date": "20261203", "ord_date": "20261203",
                 "stock_no": "0050", "buy_sell": "B", "ap_code": "5", "trade": "0",
                 "od_price": 98.55, "org_qty": 0.001, "org_qty_share": 1,
                 "mat_qty_share": 0, "cel_qty_share": 0, "celable": "1"}

    def _provider(self, rows=None, cancel_raw=_DEFAULT, after_celable="2", sdk_exc=None,
                  lookup_exc=None):
        p = EsunProvider.__new__(EsunProvider)          # 不跑 __init__（會登入）
        calls = {"cancel": [], "lookup": 0}
        state = {"rows": [dict(self.ORDER_ROW)] if rows is None else [dict(r) for r in rows]}
        default_raw = {"ret_code": "000000", "ret_msg": ""}
        sentinel = self._DEFAULT

        class _Sdk:
            def get_order_results(self):
                calls["lookup"] += 1
                if lookup_exc:
                    raise lookup_exc
                return state["rows"]

            def cancel_order(self, row):
                calls["cancel"].append(dict(row))
                if sdk_exc:
                    raise sdk_exc
                for r in state["rows"]:              # 模擬撤單成功後的狀態變化
                    if r.get("ord_no") == row.get("ord_no"):
                        r["celable"] = after_celable
                        if after_celable != "1":
                            r["cel_qty_share"] = r.get("org_qty_share", 0)
                return default_raw if cancel_raw is sentinel else cancel_raw
        p._trade_sdk = _Sdk()
        return p, calls, state

    def test_looks_up_canonical_row_and_cancels_it(self):
        """要用『委託明細那一列』去撤單，而不是 place_order 的回報（後者缺 ap_code）。"""
        p, calls, _ = self._provider()
        ret = {"ord_no": "Z0040", "ret_code": "000000", "work_date": "20261203",
               "sent_qty": 1, "sent_price": 98.55}      # place_order 的真實形狀
        res = p.cancel_remaining("0050", ret, 1)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(calls["cancel"]), 1)
        sent = calls["cancel"][0]
        self.assertEqual(sent["ord_no"], "Z0040")
        self.assertEqual(sent["ap_code"], "5", "核心需要 ap_code，只有明細那一列才有")
        self.assertEqual(sent["stock_no"], "0050")
        self.assertEqual(sent["work_date"], "20261203")
        self.assertEqual(res.get("cancelled"), 1)

    def test_legacy_order_no_field_still_accepted(self):
        p, calls, _ = self._provider()
        res = p.cancel_remaining("0050", {"order_no": "Z0040"}, 1)
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["cancel"][0]["ord_no"], "Z0040")

    def test_no_cancelable_row_means_no_resend(self):
        p, calls, _ = self._provider(rows=[{**self.ORDER_ROW, "celable": "2"}])
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"])
        self.assertIn("已不可取消", res["reason"])   # 明細有這筆但 celable=2 ⇒ 多半已成交
        self.assertEqual(calls["cancel"], [])

    def test_ambiguous_symbol_without_ord_no_is_not_guessed(self):
        """沒有 ord_no 且同代號有兩張可取消 ⇒ 不猜（避免撤錯單）。"""
        rows = [{**self.ORDER_ROW, "ord_no": "Z1"}, {**self.ORDER_ROW, "ord_no": "Z2"}]
        p, calls, _ = self._provider(rows=rows)
        res = p.cancel_remaining("0050", {}, 1)
        self.assertFalse(res["ok"])
        self.assertEqual(calls["cancel"], [])

    def test_sdk_error_is_reported_as_not_cancelled(self):
        p, _calls, _ = self._provider(sdk_exc=RuntimeError("A00002: response parse Error"))
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 771)
        self.assertFalse(res["ok"])
        self.assertIn("A00002", res["reason"])

    def test_pyo3_panic_is_not_exception_and_must_not_look_like_success(self):
        """2026-12-02 探針實測：玉山核心出錯時丟 `PanicException`（**不是** Exception 子類）。

        只寫 `except Exception` 會讓執行緒死掉、raw 留空，呼叫端把「沒有錯誤」誤判成
        「取消成功」⇒ 接著重送 ⇒ 真錢賣超。這裡用會繼承 BaseException 的替身釘住。
        """
        class _Panic(BaseException):
            pass

        p, _calls, _ = self._provider(
            sdk_exc=_Panic("called `Result::unwrap()` on KeyError('work_date')"))
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"], "panic 絕不可以被當成取消成功")
        self.assertIn("Panic", res["reason"])

    def test_empty_response_is_not_success(self):
        p, _calls, _ = self._provider(cancel_raw=None)
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"])
        self.assertIn("回應為空", res["reason"])

    def test_business_error_code_is_failure(self):
        p, _calls, _ = self._provider(cancel_raw={"ret_code": "000123", "ret_msg": "查無此委託"})
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"])
        self.assertIn("000123", res["reason"])

    def test_still_cancelable_after_cancel_is_not_success(self):
        """撤單回應 000000 但事後仍 `celable=1` ⇒ 當成未確認（不重送）。"""
        p, _calls, _ = self._provider(after_celable="1")
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"])
        self.assertIn("仍為可取消", res["reason"])

    def test_order_list_lag_is_retried_once(self):
        """委託明細晚幾秒才出現 ⇒ 等一下子再查一次就找得到（12/03 的實際形狀）。"""
        p = EsunProvider.__new__(EsunProvider)
        state = {"rows": [], "lookups": 0}

        class _Sdk:
            def get_order_results(self):
                state["lookups"] += 1
                if not state["rows"] and state["lookups"] >= 2:   # 第一次查是空的，第二次才出現
                    state["rows"] = [dict(TestProviderCancelRemaining.ORDER_ROW)]
                return state["rows"]

            def cancel_order(self, row):
                for r in state["rows"]:
                    r["celable"] = "2"
                    r["cel_qty_share"] = r.get("org_qty_share", 0)
                return {"ret_code": "000000", "ret_msg": ""}
        p._trade_sdk = _Sdk()
        with mock.patch.object(ep, "CANCEL_LOOKUP_RETRY_SEC", 0.01):
            res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(state["lookups"], 2)

    def test_lookup_failure_degrades_to_not_cancelled(self):
        p, calls, _ = self._provider(lookup_exc=RuntimeError("api down"))
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertFalse(res["ok"])
        self.assertEqual(calls["cancel"], [])

    def test_cancel_reports_filled_qty_from_order_detail(self):
        """撤單成功時把券商記的成交股數（`mat_qty_share`）往上帶（v1.1.67）。

        2026-12-23 的真實形狀：`org_qty_share=4000`、`mat_qty_share=0`、`cel_qty_share=4000`、
        `celable='2'` ⇒ 0 成交、整張撤掉。這個數字是上層唯一能拿到的成交股數。
        """
        p, _calls, _ = self._provider(
            rows=[{**self.ORDER_ROW, "stock_no": "0050", "buy_sell": "S",
                   "org_qty_share": 4000, "mat_qty_share": 0}])
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 4000)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["filled_qty"], 0, "欄位有值就是券商的權威數字（含 0）")

    def test_missing_mat_field_is_unknown_not_zero(self):
        """欄位缺席（舊形狀／券商改版）⇒ `None`＝不知道，**不可以**當成 0 成交。

        0 成交是可以拿去重送的結論（真錢上猜錯就是賣超），所以寧可維持「不知道、不重送」。
        """
        row = {k: v for k, v in self.ORDER_ROW.items() if k != "mat_qty_share"}
        p, _calls, _ = self._provider(rows=[row])
        res = p.cancel_remaining("0050", {"ord_no": "Z0040"}, 1)
        self.assertTrue(res["ok"], res)
        self.assertIsNone(res["filled_qty"])


class TestSourceGuards(unittest.TestCase):
    def _read(self, rel):
        return (_ROOT / rel).read_text(encoding="utf-8")

    def test_resend_only_after_confirmed_cancel(self):
        src = self._read("core/live_utils.py")
        i_cancel_ok = src.index('out["cancelled"] = True')
        i_resend = src.index("ret2 = _place_sell(")
        self.assertLess(i_cancel_ok, i_resend,
                        "重送必須排在『券商確認取消』之後（取消未確認就重送＝賣超違約）")

    def test_all_sell_paths_settle(self):
        trader = self._read("selfselect_trader.py")
        self.assertGreaterEqual(trader.count("settle_unfilled_sell("), 2,
                                "策略賣出與停泊釋出都要走同一套收尾")
        self.assertIn("settle_unfilled_sell(", self._read("core/live_utils.py"),
                      "孤兒清倉（sell_with_fill_check）也要走同一套收尾")

    def test_provider_exposes_cancel(self):
        self.assertIn("def cancel_remaining", self._read("data/esun_provider.py"))

    def test_cancel_reports_filled_qty(self):
        """v1.1.67：撤單要回報券商記的成交股數，上層才有第三個成交來源。"""
        self.assertIn('"filled_qty"', self._read("data/esun_provider.py"))
        self.assertIn("mat_qty_share", self._read("data/esun_provider.py"))

    def test_zero_fill_release_books_nothing(self):
        """券商回報 0 成交的停泊釋出 ⇒ 不動帳本／不記流水／不發 TG（v1.1.67 才可達的路徑）。"""
        trader = self._read("selfselect_trader.py")
        i_guard = trader.index("if done <= 0:")
        i_book = trader.index("_park_log_trade({'ts': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'), 'action': 'SELL'")
        self.assertLess(i_guard, i_book, "0 成交的守衛必須排在記帳與流水之前")

    def test_trader_hard_stop_uses_same_path(self):
        """硬停損改由 `signal=-1` 驅動、走同一條賣出（不得另外寫一條下單路徑）。"""
        trader = self._read("selfselect_trader.py")
        self.assertIn("_stop_exit = True", trader)


if __name__ == "__main__":
    unittest.main()
