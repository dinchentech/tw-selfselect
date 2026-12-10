#!/usr/bin/env python
"""回歸測試：停泊「部分釋出」後的**成本基數**（2026-12-10 實例，v1.1.63）

## 事故

停泊 0050 有 2,780 股時要釋出，依玉山整股規則（`core.lots.sell_lot_qty`：餘數 ≥500 進位、
但不得超過持有）只送得出去 **2,000 股**，剩 780 股零股。舊版 `park_release_all()` 只在
「全部賣完」時把成本歸零、部分釋出時整包留著 ⇒ 帳本變成 `780 股／268,323.11 元`：

```
🅿️ 停泊狀態已發送：0050 780 股 @ 均價 344.00（現價 91.10，市值 NT$71,058）損益 -197,265（-73.52%）
```

真的均價是 96.52、剩下的 780 股損益約 −4,200。更嚴重的副作用：
`core.park_asset.cash_available()` 把 26.8 萬當成「已停泊成本」在扣 ⇒ 可用現金低估約 19.3 萬。

## 本檔釘住三件事

1. `cost_after_exit()` 的比例口徑（含賣光、異常輸入、沒有減少）。
2. `selfselect_trader.park_release_all()` 真的用它（且舊的一行式已消失）。
3. `scripts/repair_park_ledger.py` 的重放（BUY／SELL／REPAIR／略過）與 `--apply`
   （備份＋寫檔＋稽核軌跡留一筆 REPAIR）。
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.park_asset import cost_after_exit  # noqa: E402


def _load_repair():
    """載入 scripts/repair_park_ledger.py（scripts/ 不是套件，用 spec 載入）。"""
    path = _ROOT / "scripts" / "repair_park_ledger.py"
    spec = importlib.util.spec_from_file_location("repair_park_ledger", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestCostAfterExit(unittest.TestCase):
    def test_partial_release_is_proportional(self):
        """2,780 股／268,323.11 → 剩 780 股 ⇒ 75,284.90（均價仍是 96.52）。"""
        out = cost_after_exit(268323.11, 2780, 780)
        self.assertAlmostEqual(out, 75284.90, places=2)
        self.assertAlmostEqual(out / 780, 96.52, places=2, msg='均價不可以被墊高')

    def test_full_release_zeroes_cost(self):
        self.assertEqual(cost_after_exit(268323.11, 2780, 0), 0.0)
        self.assertEqual(cost_after_exit(268323.11, 2780, -5), 0.0)

    def test_unchanged_shares_keeps_cost(self):
        self.assertAlmostEqual(cost_after_exit(1000.0, 100, 100), 1000.0)

    def test_bad_inputs_return_zero(self):
        for args in ((None, 10, 5), ("x", 10, 5), (100, None, 5), (100, 0, 5), (0, 10, 5)):
            self.assertEqual(cost_after_exit(*args), 0.0, f"args={args}")

    def test_odd_lot_remainder_after_board_lot_sell(self):
        """與 `sell_lot_qty` 的口徑接起來：2,780 股實際只能送 2,000 股。"""
        from core.lots import sell_lot_qty
        held = 2780
        sent = sell_lot_qty(held, held)
        self.assertEqual(sent, 2000, '整股規則：餘數 780 ≥500 進位但不得超過持有 ⇒ 2,000')
        out = cost_after_exit(268323.11, held, held - sent)
        self.assertAlmostEqual(out / (held - sent), 96.52, places=2)


class TestReleasePathUsesIt(unittest.TestCase):
    def setUp(self):
        self.src = (_ROOT / 'selfselect_trader.py').read_text(encoding='utf-8')

    def test_release_path_uses_cost_after_exit(self):
        start = self.src.index('def park_release_all(')
        end = self.src.index('def _park_build_attempted', start) if 'def _park_build_attempted' in self.src else start + 12000
        blk = self.src[start:end]
        self.assertIn('cost_after_exit', blk, '停泊釋出必須按比例扣成本')

    def test_old_one_liner_is_gone(self):
        """舊寫法（left==0 才歸零、否則整包留著）不可以還在。"""
        self.assertNotIn("'cost': (0.0 if left == 0 else float(st.get('cost') or 0.0))", self.src)


class TestRepairReplay(unittest.TestCase):
    def setUp(self):
        self.mod = _load_repair()

    def test_buy_sell_repair_sequence_keeps_avg(self):
        recs = [
            {'ts': '1', 'action': 'BUY', 'symbol': '0050', 'shares': 780, 'price': 96.0},
            {'ts': '2', 'action': 'BUY', 'symbol': '0050', 'shares': 2000, 'price': 96.45},
            {'ts': '3', 'action': 'SELL', 'symbol': '0050', 'shares': 2000, 'price': 91.5},
        ]
        st = self.mod.replay(recs, symbol='0050')
        self.assertEqual(st['shares'], 780)
        self.assertAlmostEqual(st['cost'] / st['shares'], (780 * 96.0 + 2000 * 96.45) / 2780, places=2)

    def test_repair_record_is_a_total_not_a_delta(self):
        """`REPAIR` 的 `shares` 是**更正後的總股數**（12/03 探針那筆寫 780），不是增量。

        12/10 事故：把它當增量 ⇒ 780→1,559（多 779 股），差點寫進帳本。
        """
        st = self.mod.replay([{'action': 'BUY', 'symbol': '0050', 'shares': 779, 'price': 96.70},
                              {'action': 'REPAIR', 'symbol': '0050', 'shares': 780, 'price': 96.6963}],
                             symbol='0050')
        self.assertEqual(st['shares'], 780, 'REPAIR 是重設，不是 +780')
        self.assertAlmostEqual(st['cost'], 780 * 96.6963, places=2)
        self.assertEqual(st['repairs'], 1)

    def test_reconcile_repair_without_price_keeps_cost(self):
        """`reconcile_pending` 寫的更正記錄 `price=0`：只重設股數，成本不動。"""
        st = self.mod.replay([{'action': 'BUY', 'symbol': '0050', 'shares': 1000, 'price': 90.0},
                              {'action': 'REPAIR', 'symbol': '0050', 'shares': 800, 'price': 0.0}],
                             symbol='0050')
        self.assertEqual(st['shares'], 800)
        self.assertAlmostEqual(st['cost'], 90000.0, places=2)

    def test_real_20261210_audit_reproduces_780(self):
        """12/09 的實際稽核軌跡（券商快照證實當天成交 2,000 股）⇒ 780 股／75,284.90。"""
        recs = [
            {'ts': '2026-11-30T13:26:48', 'action': 'BUY', 'symbol': '0050', 'shares': 779, 'price': 96.7},
            {'ts': '2026-12-03T10:47:15', 'action': 'REPAIR', 'symbol': '0050', 'shares': 780,
             'price': 96.6963},
            {'ts': '2026-12-04T13:25:06', 'action': 'BUY', 'symbol': '0050', 'shares': 2000,
             'price': 96.45},
            {'ts': '2026-12-09T13:26:10', 'action': 'SELL', 'symbol': '0050', 'shares': 2000,
             'price': 90.0},
        ]
        st = self.mod.replay(recs, symbol='0050')
        self.assertEqual(st['shares'], 780)
        self.assertAlmostEqual(st['cost'], 75284.90, places=2)

    def test_other_symbols_and_unknown_actions_are_skipped(self):
        recs = [{'action': 'BUY', 'symbol': '2330', 'shares': 10, 'price': 100},
                {'action': 'VOID', 'symbol': '0050', 'shares': 1, 'price': 1}]
        st = self.mod.replay(recs, symbol='0050')
        self.assertEqual(st['shares'], 0)
        self.assertEqual(st['skipped'], 1)

    def test_sell_without_position_is_skipped_with_note(self):
        st = self.mod.replay([{'ts': 'x', 'action': 'SELL', 'symbol': '0050',
                               'shares': 100, 'price': 90}], symbol='0050')
        self.assertEqual(st['shares'], 0)
        self.assertTrue(st['notes'], '要有說明，不能靜默吞掉')

    def test_apply_writes_backup_and_audit_record(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / 'park_position.json'
            trades = Path(td) / 'park_trades.jsonl'
            state.write_text(json.dumps({'symbol': '0050', 'shares': 780, 'cost': 268323.11,
                                         'opened': '2026-11-20', 'last_park_ts': 0.0,
                                         'pending_verifies': [{'act': 'SELL'}]},
                                        ensure_ascii=False), encoding='utf-8')
            recs = [
                {'ts': '1', 'action': 'BUY', 'symbol': '0050', 'shares': 780, 'price': 96.52},
                {'ts': '2', 'action': 'BUY', 'symbol': '0050', 'shares': 2000, 'price': 96.45},
                {'ts': '3', 'action': 'SELL', 'symbol': '0050', 'shares': 2000, 'price': 91.5},
            ]
            trades.write_text('\n'.join(json.dumps(r) for r in recs) + '\n', encoding='utf-8')
            rc = self.mod.main(['--state', str(state), '--trades', str(trades), '--apply'])
            self.assertEqual(rc, 0)
            new = json.loads(state.read_text(encoding='utf-8'))
            self.assertEqual(int(new['shares']), 780)
            self.assertLess(new['cost'], 76000, '成本要回到 780 股的量級')
            self.assertEqual(new['pending_verifies'], [{'act': 'SELL'}], '待對帳佇列不可被清掉')
            self.assertEqual(new['opened'], '2026-11-20')
            self.assertTrue(list(Path(td).glob('park_position.json.bak_parkrepair_*')), '要先備份')
            last = json.loads(trades.read_text(encoding='utf-8').strip().splitlines()[-1])
            self.assertEqual(last['action'], 'REPAIR')
            self.assertIn('v1.1.63', last['reason'])

    def test_apply_refuses_share_change_without_force(self):
        """**股數**要改就得加 --force（成本差異不擋）。這是 12/10 事故缺的那道。"""
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / 'park_position.json'
            trades = Path(td) / 'park_trades.jsonl'
            state.write_text(json.dumps({'symbol': '0050', 'shares': 780, 'cost': 268323.11}),
                             encoding='utf-8')
            before = state.read_text(encoding='utf-8')
            trades.write_text(json.dumps({'action': 'BUY', 'symbol': '0050',
                                          'shares': 1559, 'price': 96.56}) + '\n', encoding='utf-8')
            rc = self.mod.main(['--state', str(state), '--trades', str(trades), '--apply'])
            self.assertEqual(rc, 2, '股數要從 780 改成 1,559 ⇒ 必須拒絕')
            self.assertEqual(state.read_text(encoding='utf-8'), before, '拒絕時不可寫檔')
            rc = self.mod.main(['--state', str(state), '--trades', str(trades), '--apply', '--force'])
            self.assertEqual(rc, 0)
            self.assertEqual(int(json.loads(state.read_text(encoding='utf-8'))['shares']), 1559)

    def test_cost_only_repair_needs_no_force(self):
        """股數不變、只有成本被修正（本次要修的就是這個）⇒ 直接可寫。"""
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / 'park_position.json'
            trades = Path(td) / 'park_trades.jsonl'
            state.write_text(json.dumps({'symbol': '0050', 'shares': 780, 'cost': 268323.11}),
                             encoding='utf-8')
            trades.write_text('\n'.join(json.dumps(r) for r in (
                {'action': 'BUY', 'symbol': '0050', 'shares': 780, 'price': 96.52},
                {'action': 'BUY', 'symbol': '0050', 'shares': 2000, 'price': 96.45},
                {'action': 'SELL', 'symbol': '0050', 'shares': 2000, 'price': 90.0})) + '\n',
                encoding='utf-8')
            rc = self.mod.main(['--state', str(state), '--trades', str(trades), '--apply'])
            self.assertEqual(rc, 0)
            new = json.loads(state.read_text(encoding='utf-8'))
            self.assertEqual(int(new['shares']), 780)
            self.assertLess(new['cost'], 76000)

    def test_dry_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / 'park_position.json'
            trades = Path(td) / 'park_trades.jsonl'
            state.write_text(json.dumps({'symbol': '0050', 'shares': 780, 'cost': 268323.11}),
                             encoding='utf-8')
            before = state.read_text(encoding='utf-8')
            trades.write_text(json.dumps({'action': 'BUY', 'symbol': '0050',
                                          'shares': 780, 'price': 96.52}) + '\n', encoding='utf-8')
            rc = self.mod.main(['--state', str(state), '--trades', str(trades)])
            self.assertEqual(rc, 0)
            self.assertEqual(state.read_text(encoding='utf-8'), before)
            self.assertFalse(list(Path(td).glob('*.bak_*')))


class TestCReleaseAllowed(unittest.TestCase):
    """C 閘門（大盤 < MA200 ⇒ 釋出停泊）要能把**殘量**賣完（2026-12-10，v1.1.64）。"""

    def setUp(self):
        from core.park_asset import c_release_allowed
        self.fn = c_release_allowed

    def test_requires_position(self):
        self.assertFalse(self.fn(0, False, 0))

    def test_only_when_market_below_ma200(self):
        self.assertTrue(self.fn(780, False, 0))
        self.assertFalse(self.fn(780, True, 0), '年線之上不釋出（A/C 都不作用）')
        self.assertFalse(self.fn(780, None, 0), '判斷未知 ⇒ 保守不釋出')

    def test_partial_release_can_continue(self):
        """12/09 實例：2,780 只賣掉 2,000 ⇒ 剩 780 股必須能再送一次（舊版被 released_today 擋住）。"""
        self.assertTrue(self.fn(780, False, 1), '還有殘量就要能再賣')
        self.assertTrue(self.fn(780, False, 2))

    def test_attempt_cap(self):
        self.assertFalse(self.fn(780, False, 3), '每日上限 3 次，避免失敗重送暴衝')
        self.assertFalse(self.fn(780, False, 99))

    def test_bad_inputs(self):
        for args in ((None, False, 0), (780, False, 'x'), ('y', False, 0)):
            self.assertFalse(self.fn(*args), f'args={args}')


class TestCGateWiring(unittest.TestCase):

    def test_gate_uses_counter_not_released_today(self):
        src = (_ROOT / 'selfselect_trader.py').read_text(encoding='utf-8')
        idx = src.index('大盤 < MA200 ⇒ 依 C 釋出停泊部位')
        window = src[max(0, idx - 600):idx + 200]
        self.assertIn('c_release_allowed', window, 'C 閘門必須用計次版（殘量要能賣完）')
        self.assertNotIn('_park_released_today(sym)', window,
                         'release 條件不可以再用「今天賣過就不再賣」；那個守門只留給「買回」閘門')


if __name__ == '__main__':
    unittest.main()
