#!/usr/bin/env python
"""`core/broker_sync.py`（收盤「券商成交 vs 帳本」對帳）的回歸測試（2026-11-05）。

## 事故背景

2615 送 **2,000 股**整股賣單，券商只成交 **1,000 股**（`qty_s=2000`／`qty_sm=1000`），
但帳本記成「賣出 2,000 股」⇒ holdings 變 0。若那 1,000 股還在手上，
明天同檔出現買訊就會**重複建倉**。既有校正關卡只覆蓋「下單逾時的買單」，賣出部分成交沒有防護。

方向刻意不對稱（見模組 docstring）：
· 賣出少成交 ⇒ **預設自動補回持股**（保守方向）
· 買進少成交 ⇒ **預設只告警**（`BROKER_SYNC_TRIM=1` 才真的減）
· 券商回報裡完全沒有 ⇒ **不動帳**（「查不到」≠「沒發生」）
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.broker_sync import (apply_adjustments, book_trades_on, matched_by_symbol,  # noqa: E402
                             plan_adjustments, run_daily)


def _tx(sid, side, qty, mats=None):
    row = {"stk_no": sid, "buy_sell": side, "qty": str(qty)}
    if mats is not None:
        row["mat_dats"] = [{"qty": str(m)} for m in mats]
    return row


class TestMatchedBySymbol(unittest.TestCase):

    def test_single_row(self):
        self.assertEqual(matched_by_symbol([_tx("2615", "S", 1000)]), {("2615", "SELL"): 1000.0})

    def test_mat_dats_are_summed(self):
        got = matched_by_symbol([_tx("2615", "S", 9999, mats=[1000, 500])])
        self.assertEqual(got[("2615", "SELL")], 1500.0)

    def test_square_off_buy_maps_to_buy(self):
        self.assertEqual(matched_by_symbol([_tx("2603", "B", 909)]), {("2603", "BUY"): 909.0})

    def test_bad_rows_ignored(self):
        self.assertEqual(matched_by_symbol([None, {}, {"stk_no": "2615"}, {"buy_sell": "S"}]), {})
        self.assertEqual(matched_by_symbol(None), {})

    def test_multiple_orders_same_symbol_accumulate(self):
        got = matched_by_symbol([_tx("2615", "S", 1000), _tx("2615", "S", 1000)])
        self.assertEqual(got[("2615", "SELL")], 2000.0)


class TestBookTradesOn(unittest.TestCase):

    def _trades(self):
        return [
            {"timestamp": "2026-11-03T13:25:56", "symbol": "2615", "action": "BUY", "quantity": "2000"},
            {"timestamp": "2026-11-05T13:27:45", "symbol": "2615", "action": "SELL", "quantity": "2000"},
            {"timestamp": "2026-11-04T09:00:11", "symbol": "6505", "action": "SELL", "quantity": "2000"},
        ]

    def test_only_requested_date(self):
        got = book_trades_on(self._trades(), "2026-11-05")
        self.assertEqual(got, {("2615", "SELL"): 2000.0})

    def test_empty_date_returns_empty(self):
        self.assertEqual(book_trades_on(self._trades(), ""), {})


class TestPlanAdjustments(unittest.TestCase):

    def test_partial_sell_adds_holding_back(self):
        plan = plan_adjustments({("2615", "SELL"): 2000.0}, {("2615", "SELL"): 1000.0})
        self.assertEqual(len(plan), 1)
        p = plan[0]
        self.assertEqual(p["action"], "add_holding")
        self.assertTrue(p["apply"], "賣出少成交要預設自動修正")
        self.assertEqual(p["delta"], -1000.0)

    def test_full_fill_no_adjustment(self):
        self.assertEqual(plan_adjustments({("2615", "SELL"): 2000.0}, {("2615", "SELL"): 2000.0}), [])

    def test_partial_buy_alerts_by_default(self):
        plan = plan_adjustments({("2603", "BUY"): 1000.0}, {("2603", "BUY"): 600.0})
        self.assertEqual(plan[0]["action"], "trim_holding")
        self.assertFalse(plan[0]["apply"], "買進少成交預設只告警（避免減錯造成重複建倉）")

    def test_partial_buy_trims_when_enabled(self):
        plan = plan_adjustments({("2603", "BUY"): 1000.0}, {("2603", "BUY"): 600.0}, apply_trim=True)
        self.assertTrue(plan[0]["apply"])

    def test_env_switch(self):
        old = os.environ.get("BROKER_SYNC_TRIM")
        try:
            os.environ["BROKER_SYNC_TRIM"] = "1"
            plan = plan_adjustments({("2603", "BUY"): 1000.0}, {("2603", "BUY"): 600.0})
            self.assertTrue(plan[0]["apply"])
        finally:
            if old is None:
                os.environ.pop("BROKER_SYNC_TRIM", None)
            else:
                os.environ["BROKER_SYNC_TRIM"] = old

    def test_missing_in_broker_is_unknown_and_not_applied(self):
        plan = plan_adjustments({("2408", "BUY"): 608.0}, {})
        self.assertEqual(plan[0]["action"], "unknown")
        self.assertFalse(plan[0]["apply"])


class TestApplyAdjustments(unittest.TestCase):

    def test_add_holding_back(self):
        plan = [{"sid": "2615", "action": "add_holding", "delta": -1000.0, "apply": True}]
        self.assertEqual(apply_adjustments({"2615": 0}, plan)["2615"], 1000)

    def test_trim_holding(self):
        plan = [{"sid": "2603", "action": "trim_holding", "delta": -400.0, "apply": True}]
        self.assertEqual(apply_adjustments({"2603": 909}, plan)["2603"], 509)

    def test_not_applied_is_ignored(self):
        plan = [{"sid": "2603", "action": "trim_holding", "delta": -400.0, "apply": False}]
        self.assertEqual(apply_adjustments({"2603": 909}, plan)["2603"], 909)

    def test_never_negative_and_input_not_mutated(self):
        src = {"2615": 100}
        out = apply_adjustments(src, [{"sid": "2615", "action": "trim_holding", "delta": -999, "apply": True}])
        self.assertEqual(out["2615"], 0)
        self.assertEqual(src["2615"], 100, "不可就地改動傳入的 holdings")


class _FakeBroker:
    def __init__(self, tx):
        self._tx = tx

    def query_transactions(self, start, end):
        if isinstance(self._tx, Exception):
            raise self._tx
        return self._tx


class TestRunDaily(unittest.TestCase):

    def _env(self, d, holdings, rows=None):
        perf = Path(d) / "performance.csv"
        perf.write_text(
            "timestamp,symbol,signal,price,quantity,action,exclude_daily,cost\n"
            + (rows if rows is not None else
               "2026-11-05T13:27:45.279429,2615,-1,114.0,2000,SELL,0,1009.0\n"),
            encoding="utf-8")
        hold = Path(d) / "holdings.json"
        hold.write_text(json.dumps(holdings), encoding="utf-8")
        alloc = Path(d) / "stock_allocation.json"
        alloc.write_text(json.dumps({}), encoding="utf-8")
        return perf, hold, Path(d) / "audit.jsonl", alloc

    def test_partial_sell_is_written_back(self):
        with tempfile.TemporaryDirectory() as d:
            perf, hold, audit, alloc = self._env(d, {"2615": 0, "2603": 909})
            rep = run_daily(_FakeBroker([_tx("2615", "S", 1000)]), "2026-11-05",
                            perf_path=perf, holdings_path=hold, audit_path=audit,
                            alloc_path=alloc)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["changed"]["2615"], (0, 1000))
            saved = json.loads(hold.read_text(encoding="utf-8"))
            self.assertEqual(saved["2615"], 1000)
            self.assertEqual(saved["2603"], 909, "未調整的檔位必須原樣保留")
            self.assertTrue(audit.exists(), "必須留稽核紀錄")
            # v1.1.56：CSV 也必須改成券商實成量（成交權威），否則三本帳永遠各說各話
            self.assertIn(",1000,SELL,", perf.read_text(encoding="utf-8"))
            self.assertTrue(list(Path(d).glob("performance.csv.bak_booksync_*")), "改 CSV 前要先備份")

    def test_double_repair_is_not_applied_twice(self):
        """2026-12-02 事故：當天即時對帳已把 771 股加回，收盤對帳不許再加一次。

        CSV：11/30 買 772、12/02 賣 772（零股單只成交 1 股）；holdings 已被當日對帳修成 771。
        舊版會再 +771 ⇒ 1,542 股幻影；新版以 CSV FIFO 重算 ⇒ 停在 771。
        """
        with tempfile.TemporaryDirectory() as d:
            rows = ("2026-11-30T13:26:41.505216,2603,1,258.5,772,BUY,0,284.0\n"
                    "2026-12-02T13:25:42.468488,2603,-1,264.5,772,SELL,0,904.0\n")
            perf, hold, audit, alloc = self._env(d, {"2603": 771}, rows=rows)
            rep = run_daily(_FakeBroker([_tx("2603", "S", 1)]), "2026-12-02",
                            perf_path=perf, holdings_path=hold, audit_path=audit,
                            alloc_path=alloc)
            self.assertTrue(rep["ok"])
            saved = json.loads(hold.read_text(encoding="utf-8"))
            self.assertEqual(saved["2603"], 771, "不得重複補帳（幻影 1,542 股的來源）")
            self.assertIn(",1,SELL,", perf.read_text(encoding="utf-8"), "CPU 賣出股數要改成券商實成量")
            self.assertEqual(json.loads(alloc.read_text(encoding="utf-8"))["2603"]["total_buy_shares"], 771)
            # 再跑一次必須完全無動作（冪等）
            rep2 = run_daily(_FakeBroker([_tx("2603", "S", 1)]), "2026-12-02",
                             perf_path=perf, holdings_path=hold, audit_path=audit,
                             alloc_path=alloc)
            self.assertEqual(rep2["changed"], {})
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2603"], 771)

    def test_repair_not_run_still_lands_on_fifo(self):
        """當日即時對帳沒跑（holdings 還是 0）時，收盤對帳要自己修成 FIFO 的 771。"""
        with tempfile.TemporaryDirectory() as d:
            rows = ("2026-11-30T13:26:41.505216,2603,1,258.5,772,BUY,0,284.0\n"
                    "2026-12-02T13:25:42.468488,2603,-1,264.5,772,SELL,0,904.0\n")
            perf, hold, audit, alloc = self._env(d, {"2603": 0}, rows=rows)
            run_daily(_FakeBroker([_tx("2603", "S", 1)]), "2026-12-02",
                      perf_path=perf, holdings_path=hold, audit_path=audit, alloc_path=alloc)
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2603"], 771)

    def test_buy_shortfall_only_alerts_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            rows = "2026-12-02T13:25:00.000000,2603,1,258.5,2000,BUY,0,500.0\n"
            perf, hold, audit, alloc = self._env(d, {"2603": 2000}, rows=rows)
            rep = run_daily(_FakeBroker([_tx("2603", "B", 1000)]), "2026-12-02",
                            perf_path=perf, holdings_path=hold, audit_path=audit,
                            alloc_path=alloc)
            self.assertEqual(rep["changed"], {})
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2603"], 2000)
            self.assertIn(",2000,BUY,", perf.read_text(encoding="utf-8"), "預設不得改 CSV")
            self.assertTrue([p for p in rep["plan"] if p["action"] == "trim_holding" and not p["apply"]])

    def test_buy_shortfall_trims_when_enabled(self):
        with tempfile.TemporaryDirectory() as d:
            rows = "2026-12-02T13:25:00.000000,2603,1,258.5,2000,BUY,0,500.0\n"
            perf, hold, audit, alloc = self._env(d, {"2603": 2000}, rows=rows)
            run_daily(_FakeBroker([_tx("2603", "B", 1000)]), "2026-12-02",
                      perf_path=perf, holdings_path=hold, audit_path=audit,
                      alloc_path=alloc, apply_trim=True)
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2603"], 1000)
            self.assertIn(",1000,BUY,", perf.read_text(encoding="utf-8"))

    def test_unknown_symbol_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            perf, hold, audit, alloc = self._env(d, {"2615": 0, "2603": 909})
            rep = run_daily(_FakeBroker([]), "2026-11-05", perf_path=perf,
                            holdings_path=hold, audit_path=audit, alloc_path=alloc)
            self.assertEqual(rep["changed"], {})
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2603"], 909)
            self.assertIn(",2000,SELL,", perf.read_text(encoding="utf-8"))

    def test_full_fill_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            perf, hold, audit, alloc = self._env(d, {"2615": 0})
            rep = run_daily(_FakeBroker([_tx("2615", "S", 2000)]), "2026-11-05",
                            perf_path=perf, holdings_path=hold, audit_path=audit,
                            alloc_path=alloc)
            self.assertEqual(rep["changed"], {})
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2615"], 0)
            self.assertEqual(rep["csv_rewrites"], [])

    def test_broker_error_does_not_touch_books(self):
        with tempfile.TemporaryDirectory() as d:
            perf, hold, audit, alloc = self._env(d, {"2615": 0})
            rep = run_daily(_FakeBroker(RuntimeError("api down")), "2026-11-05",
                            perf_path=perf, holdings_path=hold, audit_path=audit,
                            alloc_path=alloc)
            self.assertFalse(rep["ok"])
            self.assertIn("broker", rep["errors"])
            self.assertEqual(json.loads(hold.read_text(encoding="utf-8"))["2615"], 0)
            self.assertIn(",2000,SELL,", perf.read_text(encoding="utf-8"))

    def test_no_trades_today_is_noop(self):
        with tempfile.TemporaryDirectory() as d:
            perf = Path(d) / "performance.csv"
            perf.write_text("timestamp,symbol,signal,price,quantity,action,exclude_daily,cost\n", encoding="utf-8")
            hold = Path(d) / "holdings.json"
            hold.write_text("{}", encoding="utf-8")
            rep = run_daily(_FakeBroker([]), "2026-11-05", perf_path=perf, holdings_path=hold,
                            audit_path=Path(d) / "a.jsonl", alloc_path=Path(d) / "alloc.json")
            self.assertTrue(rep["ok"])
            self.assertIn("沒有成交", rep["summary"])


class TestTraderIntegration(unittest.TestCase):

    def test_trader_runs_booksync_once_per_day(self):
        src = (_ROOT / "selfselect_trader.py").read_text(encoding="utf-8")
        self.assertIn("from core.broker_sync import run_daily", src)
        self.assertIn("_booksync_tried", src)
        self.assertLess(src.index("from core.broker_sync import run_daily"),
                        src.index("_bs_run(broker"), "匯入要在呼叫之前")

    def test_trader_syncs_memory_after_booksync(self):
        """2026-12-02（v1.1.56）：對帳寫了磁碟就必須套回記憶體，否則 memory/disk 漂移。"""
        src = (_ROOT / "selfselect_trader.py").read_text(encoding="utf-8")
        self.assertIn("holdings[_k] = int(_v[1])", src)
        self.assertIn("stock_alloc = load_stock_allocation()", src)

    def test_booksync_never_places_orders(self):
        src = (_ROOT / "core" / "broker_sync.py").read_text(encoding="utf-8")
        for bad in ("place_order", "cancel_order"):
            self.assertNotIn(bad, src, f"對帳模組不得呼叫 {bad}（只修帳、不下單）")


if __name__ == "__main__":
    unittest.main()
