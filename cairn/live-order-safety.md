---
type: project_topic
status: active
summary: "實盤下單的致命模式：重複下單（成交查不到當成 0）、收盤後送單、記帳股數用計畫值而非券商實際送單、未成交餘量留在市場上；含已落地的不變式、事故時間軸與 VM 對帳清單"
tags: [實盤, 下單, 停泊, 事故, 對帳]
contains: [lesson, procedure, open_question]
created: "2026-11-04"
updated: "2026-12-23"
related: [total-assets-reconciliation.md, deploy-pipeline.md, environment-scope.md]
authoring_mode: ai_generated
---
# 實盤下單安全：重複下單與收盤後送單

> 起點：2026-11-04 使用者貼來的 VM log（v1.1.21）。兩個症狀都追到程式缺陷，已在 v1.1.22 修掉。

## 事故長相

```
✅ E.Sun 下單成功: 盤中零股 buy 0050 282 股 @ 100.60      ← 連續 4 筆，金額完全相同
✅ E.Sun 下單成功: 盤中零股 buy 0050 282 股 @ 100.60
✅ E.Sun 下單成功: 盤中零股 buy 0050 282 股 @ 100.60
✅ E.Sun 下單成功: 盤中零股 buy 0050 282 股 @ 100.60
（而且**沒有**任何 `🅿️ 閒置資金停泊` 記帳行）

... 13:45 收盤報告／睡前報告之後 ...
⚠️ E.Sun 下單失敗（000017: 非該盤別盤中或預約時間，停止收單）→ 強制重登後重試一次
❌ E.Sun 下單失敗: 000017: 非該盤別盤中或預約時間，停止收單
```

## 缺陷一：重複下單（成交「查不到」被當成「沒成交」）

`resolve_fill()` 的契約是 **`None` ＝ 查不到成交，視為全成交**（`core/live_utils.py:253-274`），
但停泊 `park_idle_if_due()` 寫成 `done = int(filled or 0)` ⇒ `None` 變 0 ⇒ `return 0.0` ⇒ **不記帳**。

於是三件事同時成立：
1. 停泊帳沒更新 ⇒ `idle_amount()` 算出同一個金額 ⇒ 下一圈再買同樣的股數（主迴圈 `sleep(60)`）。
2. 防重複的 `last_park_ts` 是**死碼**：`core/park_asset.load_state()` 只回 symbol/shares/cost/opened/updated/last_park_date，
   **沒有 `last_park_ts`** ⇒ `selfselect_trader.py` 的「5 分鐘內不重複下單」永遠拿到 `None` ⇒ 永遠通過。
3. 13:25–13:30 的窗口剛好夠跑 4~5 圈 ⇒ 實測就是 4 筆相同金額。

**修法（v1.1.22）**：`None` 一律沿用送單股數記帳（與其他 4 條買單路徑一致）；`load_state()` 補回
`last_park_ts`；送單**失敗**也寫時間戳（不再每 60 秒重試）。回歸測試 `test/test_park_no_duplicate.py` 用 AST 釘住。

## 缺陷二：收盤後送單（下單窗口沒有上限）

`close_order_window_open()` 原本只判斷 `>= 13:25`（沒有上限）⇒ **整個下午都算「可下單」**。
13:45 的「收盤報告＋睡前報告」那一輪仍在同一輪迴圈裡 ⇒ 停泊走到下單分支 ⇒ 零股單 13:45 送出 ⇒ `000017`。
`000017` 是「時間／盤別錯」，但 `esun_provider` 一律當 session 失效去 `force_relogin()` 重試 ⇒ 重試同樣在 13:45 ⇒ 再失敗
（log 的 ⚠️／❌ 成對就是這樣來的）。

**修法（v1.1.22）**：窗口改為 `[CLOSE_ORDER_FROM, CLOSE_ORDER_TO]`（預設 **13:25–13:30**，新增 `CLOSE_ORDER_TO`）；
停泊送單前再檢查一次時間；`NON_RETRYABLE_ORDER_ERRORS`（含 `000017`）不做重登重試。
原測試 `test_window_opens_at_1325_and_has_no_upper_bound` **更正**為 `test_window_is_bounded_1325_to_1330`。

## 已落地的不變式（改動時不可破壞）

1. 「成交查不到」≠「沒成交」：`resolve_fill() is None` 一律沿用送單股數，**不得** `int(x or 0)`。
2. 任何會送單的路徑都要有**上下界**的時間閘門（不是只有下限）。
3. 任何「送單後才記帳」的路徑，**無論成敗**都要先落地冷卻時間戳，否則 60 秒迴圈會重送。
4. 時間／盤別類錯誤（`000017`）**重試無用**：重登不會改變現在幾點。
5. **成交股數的權威來源是券商委託明細的 `mat_qty_share`**（v1.1.67 起，撤單回報會帶成
   `filled_qty`）：成交回報／庫存 `qty_sm` 查不到時要用它；欄位缺席回 `None`＝不知道，
   **不得當 0**（0 成交是可以拿去重送的結論）。

## VM 對帳清單（發現重複下單時照這個順序查）

> ⚠️ 這些指令要在 **VM 上**跑（`gcloud compute ssh tw-autotrader --zone=asia-east1-b --command="…"`），
> 容器名是 `tw_selfselect_bot`（`docker-compose.yml` 的 `container_name`）。本機 WSL **沒有**這個容器。
> 2026-11-16：本節原本抄成 `selfselect_trader`（那是 Python 檔名）⇒ 照抄只會得到
> `Error response from daemon: No such container`，白跑一趟。

```bash
# 1) 停泊帳（自建的帳）——shares 是否遠小於實際成交？
docker exec tw_selfselect_bot sh -lc 'cat /app/logs/park_position.json'
# 2) 停泊稽核流水（每次買/賣一筆 JSON）——08:xx 之後 13:25–13:30 內有幾筆 BUY 0050？
docker exec tw_selfselect_bot sh -lc 'tail -20 /app/logs/park_trades.jsonl'
# 3) 三本帳（performance.csv / holdings.json / stock_allocation.json）
docker exec tw_selfselect_bot sh -lc 'tail -20 /app/logs/performance.csv; cat /app/logs/holdings.json'
# 4) 帶時間戳的完整 log（才能確認「哪一輪」送的單）
docker logs -t --since 48h tw_selfselect_bot | grep -E '下單|停泊|000017' | tail -50
# 5) 券商實際成交：以玉山 App／API 的委託與成交明細為準（本機看不到就無法定案）
#    若 (3) 與券商不一致 ⇒ 跑 scripts/reconcile_broker_books.py 產出稽核報告再決定補記或作廢
```

**判讀原則**：停泊帳 `shares` 是「我們以為買到的」，玉山成交明細是「真的買到的」。
兩者不一致時**以券商為準**，且要先確認現金是否足以支撐（4 筆 × 282 股 ≈ 11.3 萬 vs idle 2.8 萬 ⇒ 可能動用到股票部位的現金）。

## 開放問題

1. 停泊「成交未確認」時目前選擇「先依送單股數記帳」——若券商最後退單，帳上會多一筆不存在的持股。
   要不要改成「pending 佇列 + 隔日以 `get_transactions_by_date` 對帳」？（本輪選了較簡單的作法止血。）
2. 停泊買進沒有經過 `MAX_DAILY_TRADES_PER_SYMBOL`／`place_buy()` 的既有護欄（它直接呼叫 `broker.place_order`）。
   是否要讓停泊也受單日次數上限約束？
3. `NET_QUOTE_TIMEOUT_SEC=8` 在 5 分鐘窗口裡仍偏長（逐檔串行）⇒ 是否降到 5 秒？

## 模擬環境的對帳 API 限制（2026-11-05 實測，重要）

11/03 那 4 筆 0050 到底有沒有成交，**用模擬帳的 API 查不出來**。逐項實測（都在 container 內跑）：

| API | 實測結果 | 為什麼不能當證據 |
|---|---|---|
| `get_transactions_by_date('2026-11-03','2026-11-03')` | **0 筆** | 那天我們確定買了 2603／2609／2408／2615，卻也是 0 筆 ⇒ **API 不保留歷史**，11/05 才查得到當天的 2615 賣出 |
| `get_order_results_by_date(11-03 / 11-04 / 11-05)` | **全部 0 筆** | 連當天已知成交的委託也查不到 ⇒ 模擬環境不提供委託查詢歷史 |
| `get_inventories()` | **只有 1 筆**（2615，`qty_s=2000`＝當日賣出未交割） | 我們確定持有的 2603／2609／2408 都不在 ⇒ 只回「當日有異動／未交割」的部位，**不能證明沒有 0050** |
| `get_balance()` | 全 0（`available_balance: 0`） | 模擬帳不追現金餘額 ⇒ 無法用現金反推有沒有扣款 |

**結論**：這批 0050 委託的最終狀態在模擬環境**不可回溯**（模擬資金，實質損失為零）。
⇒ 教訓：**對帳必須在資料還查得到的時候落地**。建議每天 13:45 把
`inventories`／`transactions`／`order_results` 原始回傳寫成 `logs/broker_snapshot_<date>.json`，
之後任何爭議都能用 `scripts/reconcile_broker_books.py --from-json` 重跑（該工具已支援這個模式）。

**判讀紀律**：模擬環境的「查不到」≠「沒發生」。真錢上線前，這個缺口必須先補（否則無法回答「券商到底有沒有那筆」）。

## 缺陷三：停泊的呼叫點**不可達**（2026-11-05 修，v1.1.24）

`park_idle_if_due()` 原本寫在 `main()` 主迴圈、**兩個「必定 `time.sleep(60); continue`」的分支之後**：

| 位置 | 條件 | 結果 |
|---|---|---|
| 交易日主區塊（`selfselect_trader.py:796`） | 08:45–13:30 | 跑完 → `continue` |
| 收盤報告區塊（`:1262`） | 13:31 以後 | 跑完 → `continue` |
| 停泊（舊位置，`:1307`） | 其餘時段 | **交易日永遠到不了** |

⇒ v1.1.22 之前停泊「看起來有作用」，其實是**收盤後**才下單（`close_order_window_open()` 當時沒有上限）：
那 4 筆 0050 是 13:30 之後的單，也正是 `000017` 的由來。
v1.1.22 補上窗口上限後，停泊就**完全不會執行**（實測 2026-11-05 13:25–13:30：idle 30.6 萬、
所有前置條件（immediate／0050／can_park=True／無冷卻）全成立，卻一筆都沒送）。
**修法**：把呼叫移到交易日主區塊內、`continue` 之前 → 13:25–13:30 正常執行、收盤後不送。
**不變式**：停泊呼叫點必須（a）只有一個、（b）在交易日主區塊內、（c）在該區塊 `continue` 之前
（`test/test_park_no_duplicate.py::TestParkCallIsReachable` 用 AST 釘住）。

## 缺陷四：停泊金額用「額度」而不是「現金」（2026-11-05 修，v1.1.24）

`idle_amount()` ＝ 腿額度 − 持股市值 − 停泊市值，那是**額度**：股票跌了額度會變大，但現金不會變多。
當天實例：腿額度 100 萬、持股市值 69.4 萬 ⇒ idle **30.6 萬**，但實際現金只有十幾萬
（11/03 買 98.6 萬、賣回 11.3 萬）⇒ 照 idle 停泊 3,000 股（約 29 萬）＝ **下單超過現金**，真錢就是交割違約。

**修法**：新增 `core.park_asset.cash_available()` ＝ 本金 − 持股成本（`logs/stock_allocation.json` 的
`ledger_cost`）− 已停泊成本，停泊金額取 `min(額度, 現金)`。**刻意保守**：賣出回款不加回，
因為模擬帳 `get_balance()` 一律回 0（見上一節），寧可少停泊也不要下單超過現金。
**真錢上線前**應改成向券商查可用餘額。

## 補救機制：每日券商原始快照（v1.1.25）

因為模擬環境不保留歷史，**證據必須當天落地**。`scripts/snapshot_broker.py`（唯讀）：

```bash
# 主程式會在交易日 13:45 收盤報告那一輪自動跑一次（同日已成功就跳過）
docker exec tw_selfselect_bot python scripts/snapshot_broker.py --date 2026-11-05   # 手動補跑
```

- 產出 `logs/broker_snapshot_<日期>.json`（`inventories`／`transactions`／`order_results`／`balance` 原始回傳
  ＋ `summary` ＋ `errors`），同日重跑會把上一次收進 `previous`（保留 5 份），**不覆蓋先前證據**。
- 另追加 `logs/broker_snapshot_history.jsonl`（每次執行一筆摘要，只追加）。
- 取不到 SDK ⇒ 離開碼 `2` 且**不寫檔**（不留假的空快照）。
- 事後重跑對帳：`python scripts/reconcile_broker_books.py --from-json logs/broker_snapshot_<日期>.json`
- 真錢上線前要改用券商**可用餘額**（`get_balance()` 在正式環境應有值；模擬環境一律 0，
  所以 `cash_available()` 目前用「本金 − 持股成本」保守估計）。

## 缺陷五：賣出「部分成交」沒有防護（2026-11-05 修，v1.1.26）

11/05 實例：2615 送出 **2 張（2,000 股）整股賣單**，券商成交回報只有 **1,000 股**
（`qty_s=2000`／`qty_sm=1000`／`1 筆 mat_dat 1000 股`），但帳本記成「賣出 2,000 股」⇒ `holdings.json` 變 0。
若那 1,000 股其實還在手上，明天同檔出現買訊就會**重複建倉**（再買一整個 25 萬部位）。

既有的校正關卡（`broker_holding_qty`）只覆蓋「下單逾時（unknown）的**買單**」；賣出方向沒有防護，
而 `resolve_fill()` 的契約在「查不到成交」時回 `None`，各呼叫端一律「視為全成交」⇒ 部分成交無從得知。

**修法（v1.1.26）**：交易日 13:45（快照之後）跑 `core.broker_sync.run_daily()`，比對
`performance.csv` 當日成交 vs 券商 `get_transactions_by_date`：

| 情況 | 處置 | 理由 |
|---|---|---|
| 賣出少成交 | **預設自動補回 holdings** | 保守方向；最壞只是少買一次 |
| 買進少成交 | **預設只告警**（`BROKER_SYNC_TRIM=1` 才減） | 減錯會造成重複建倉 |
| 券商回報沒有這筆 | 不動帳、只告警 | 模擬環境只回當日、「查不到」≠「沒發生」 |

稽核：`logs/broker_reconcile.jsonl`（每次一筆 plan/changed/errors）；有修正或差異都發 TG。
**不變式**：`core/broker_sync.py` 只修帳、**不得**呼叫 `place_order`／`cancel_order`（`test/test_broker_sync.py` 釘住）。

## 缺陷六：停泊「成功才有聲音」（2026-11-05 修，v1.1.27）

使用者問「沒看過停泊 0050 的通知，停泊的話 TG 會通知嗎？」——查證後發現三件事：

1. TG 只在**停泊成交那一刻**發（`selfselect_trader.py` 的買進／釋出），而停泊因前述缺陷從未真正成交。
2. **收盤／睡前報告完全沒有停泊欄位**，而且 `_build_holdings_message()` 在 `holdings.json` 空的時候直接
   `return None` ⇒ **錢全押在 0050 時整份報告不發**。
3. 「沒停泊」與「停泊失敗」幾乎全靜默（只有 print）⇒ 壞了四天沒人發現。

**修法（v1.1.27）**：把停泊變成「每天都有一句話」，並**區分「應該停泊」與「實際停泊」**：

```
🅿️ 停泊（閒置資金）
   0050 1,000 股 @ 均價 97.15（現價 98.00，市值 NT$98,000）
   應該停泊：額度 NT$305,689｜現金上限 NT$12,823 ⇒ 目標 NT$12,823（約 131 股 @ 97.15）
   實際停泊：**無**（可用現金 NT$12,823 不足）
   差額：少停泊 131 股（約 NT$12,728）
```

- 資料來源：每次嘗試由 `park_idle_if_due()` 落地 `logs/park_plan.json`（`idle`／`cash`／`cap`／`price`／
  `target_shares`／`actual_shares`／`status`／`reason`／`unknown`），報告與 TG 共用同一份。
- 收盤／睡前報告新增停泊區塊；**持股全清空但仍有停泊部位時仍會發報告**。
- 每天一則 `🅿️ 停泊狀態` TG（成功／失敗／沒做都有；以 `report_state['park_status']` 去重）。
- **不變式**：任何「應該做但沒做」的動作都要留下理由，否則故障會再次靜默（`test/test_park_report.py` 釘住）。

## 缺陷七：記帳股數用「計畫股數」而不是「券商實際送單股數」（2026-11-06 修，v1.1.34）

VM 實測（v1.1.33 上線首日 13:25，三行日誌連著看就露出來）：

```
↻  0050 4122 股餘數 <500，捨去為 4 張               ← 券商整股規則只送 4,000 股
✅ E.Sun 下單成功: 整股 buy 0050 4000 股 @ 92.55     ← 真正送出去 4,000 股
🅿️ 閒置資金停泊：買進 0050 4122 股 @ 92.55（NT$381,491）   ← 帳上記 4,122 股 ❌
```

券商快照（`logs/broker_snapshot_2026-11-06.json`）確認：`qty_b=4000`、`price_avg=92.55`、
`price_qty_sum=370200`、`fee=527`（實付 370,727）⇒ 帳面多記 **122 股／NT$11,291（3.05%）**。

### 根因

13:25 送整股單時 `resolve_fill()` 查不到成交（整股 13:30 才撮合）⇒ 回 `None` ⇒ 走「成交未確認，
先依送單股數記帳」分支；但這裡的「送單股數」不是真的送單股數——`data/esun_provider.place_order`
的整股規則會把數量四捨五入到「張」（餘數 ≥500 進位、<500 捨去）。2026-09-23 修過同一類 bug，
但只修在「策略訊號買進」那一條；稽核後共 **5 條路徑**有缺陷：

| # | 路徑 | 位置 |
|---|---|---|
| 1 | 停泊買進 | `selfselect_trader.py` `park_idle_if_due()` |
| 2 | 停泊釋出（賣） | `park_release_all()` |
| 3 | 買入補足（DCA／top-up） | 主迴圈補足區塊 |
| 4 | `keep_wait` 資金加碼 | 入金加碼區塊 |
| 5 | 孤兒清倉 | `core/live_utils.sell_with_fill_check()` |

### 修法與新不變式

- 五條路徑一律 `reconcile_order_qty(requested, order_ret)`（provider 回 `sent_qty` 就用它）；
  股數被改動時印 `⚠️ … 記帳股數依實際送單：X → Y 股`。
- **不變式（新增，改動時不可破壞）**：任何「成交查不到 ⇒ 先記帳」的分支，股數都必須先過
  `reconcile_order_qty()`；**賣出方向同樣適用**（賣 1,584 股可能只送 1,000 股）。
- 測試：`test/test_park_lot_bookkeeping.py`（11 支：事故數字語意、三個呼叫點 AST 守門、
  「不得退回計畫股數」、`sell_with_fill_check` 回傳對帳後股數、資金加碼守門）。

### 為什麼對帳沒抓到（盲點，尚未修）

停泊交易寫 `logs/park_trades.jsonl`，**不在** `performance.csv` ⇒ `scripts/reconcile_broker_books.py`
與 `scripts/broker_shortfall_repair.py` 都看不到停泊帳；當天「成交比對 1 筆」只比到 2609 的賣單。
⇒ 停泊股數目前**沒有任何自動對帳**，只能靠快照人工比對。

### 修帳陷阱：`logs/` 的狀態檔是 root 擁有的

容器以 root 身分（`python:3.11-slim`、無 `USER`、`WORKDIR /app`）寫入 bind mount `./logs` ⇒
主機使用者對這些檔案**只能讀**：`cat`／`cp` 會成功（`logs/` 目錄本身可寫，所以備份建得起來），
但 `open(path, 'w')` 直接 `PermissionError: [Errno 13]`（2026-11-06 實際踩到）。改這類檔案二選一：

```bash
# A. 用容器身分寫（root、CWD=/app）
docker exec -i tw_selfselect_bot python - <<'EOF'
... /app/logs/park_position.json ...
EOF

# B. 主機端「暫存檔 + os.replace」（靠目錄權限覆蓋，不需 sudo）
open(p + '.tmp', 'w').write(...); os.replace(p + '.tmp', p)
```

⚠️ `park_trades.jsonl` 也一樣：不能用 `>>` 追加（那會寫原檔），要走 B 的 read+append+replace 或 A。

### 本次修帳處置（2026-11-06）

依券商快照把 `logs/park_position.json` 由 4,122 股／381,491 元改為 **4,000 股／370,200 元**
（成本口徑＝股數 × 均價、**不含手續費**；實付 370,727 含手續費 527 屬現金流，不進停泊成本），
舊檔備份 `park_position.json.bak_parkfix_*`，並在 `park_trades.jsonl` 追加一筆 `REPAIR`（不靜默覆蓋）。

### 已補的防護：停泊帳納入每日對帳（v1.1.35）

`core/park_asset.check_position()` ＋ 收盤區塊（13:31+，每天一次 `report_state['park_recon']`）做三重比對：

| 比對 | 來源 | 抓什麼 |
|---|---|---|
| 帳本 × 稽核檔重播 | `park_position.json` vs `ΣBUY−ΣSELL`（`REPAIR` 視為覆寫絕對值） | **我們自己的帳壞了**（人工改過、寫檔中斷） |
| 帳本 × 券商庫存 | vs `broker_holding_qty()` | 成交當天就對不上（＝2026-11-06 這種） |
| 當日是否有停泊成交 | `park_trades.jsonl` 的 `ts` | 決定券商那一側可不可信 |

- `ledger_mismatch`／`broker_mismatch` → 發 TG 告警；`broker_unverified`（帳本≠券商但當日沒成交）→ **只寫 log**。
  理由：`get_inventories()` 只回「當日未交割」部位，長期持有的停泊可能整檔不出現，照它告警會天天誤報。
- **不變式**：這支只判定、**不改帳**（`test/test_park_reconcile.py` 用 `inspect.getsource` 釘住「不得寫檔」）。
- 回歸測試含事故劇本：帳本 4,122／券商 4,000／當日有成交 ⇒ 必須 `broker_mismatch`。


## 缺陷八：買單「整股進位」讓實付金額超過現金／額度上限（2026-11-09 修，v1.1.36）

VM 日誌（2026-11-09 13:25 停泊，四行連著看）：

```
🅿️ 停泊額度 213,152 受限於可用現金 152,360（額度≠現金）       ← 現金上限 152,360
↻  0050 2000 股餘數 ≥500，進位至 2 張                         ← 計畫 1,561 股被進位成 2,000 股
🅿️ 閒置資金停泊：買進 0050 2000 股 @ 97.60（NT$195,200）       ← 實付 195,200 ❌
⚠️ 停泊 0050 記帳股數依實際送單：1561 → 2000 股（差 -439 股）   ← 知道多買 439 股，卻沒擋
```

計畫 1,561 × 97.60 ＝ **NT$152,354**（貼齊上限，正確）；券商整股規則把 1,561 進位成 2,000 股
⇒ 實付 **NT$195,200**，**超支 NT$42,840（+439 股、+28%）**，還沒算手續費。
下一圈的 `停泊額度 19,980 受限於可用現金 0` 就是被這一筆吃乾的結果。

### 根因

同一條整股規則（餘數 ≥500 進位、<500 捨去）只寫在 `data/esun_provider.place_order()` 裡，
**上層 sizing 完全不知道**：

- `core/park_asset.park_shares()` 取整到「**股**」（`int(idle // price)`）；
- `data/esun_provider` 取整到「**張**」（四捨五入）⇒ **買進方向的進位就是多花錢**；
- `check_monthly_budget`／`check_stock_cap`／`cash_available()` 檢查的都是「計畫股數 × 價格」
  ⇒ 進位後的實付金額從來沒有被檢查過。

這是缺陷七的**鏡像**：缺陷七是「帳」（記帳股數），這裡是「**錢**」（實付金額）。
2026-11-05 的「額度≠現金」修正（缺陷四）刻意保守（賣出回款不加回），但保守前提在下游被進位打穿。

另外 `cash_available()` 用 `max(0.0, …)` 夾住負數 ⇒ 超支在日誌上只剩「可用現金 0」，**看不出已透支**。

### 修法（v1.1.36）

- 新增 `core/lots.py`：`board_lot_qty()`（規則本身，回傳「股」）、`fit_buy_qty()`（對齊後金額
  **不得超過上限**，超過降一張、不降成零股）、`sell_lot_qty()`（對齊後**不得超過持有**）。
- `data/esun_provider.place_order()` 改呼叫 `board_lot_qty()`，**不再自己寫第二份規則**；
  並修掉誤導的日誌——舊版印出的是進位**後**的股數（`2000 股餘數 ≥500`），原始 1,561 股完全看不到。
- 五條路徑送單前先對齊：**停泊買進**（`fit_buy_qty(n, px, idle)`）、**停泊釋出**（`sell_lot_qty(sh, sh)`）、
  **孤兒清倉**（`sell_lot_qty(old_shares, old_shares)`，2026-11-09 一併補上，缺陷七的第 5 條路徑）、
  **策略買進**（`fit_buy_qty(planned, px)`，所以 `check_monthly_budget`／`check_stock_cap` 看到的是實付金額）、
  **策略賣出**（`sell_lot_qty(planned, held)`——賣出方向的進位會送出**超過庫存**的委託，
  2026-11-05 實例：持有 1,000 股卻送 2 張 ⇒ 只成交 1,000 股）。
- **不變式（新增）**：任何買單在**檢查金額上限之前**必須先 `fit_buy_qty()`；任何賣單在送單前必須先
  `sell_lot_qty()` 且不得超過持有。對齊＝預防，`reconcile_order_qty()`＝事後校正，**兩者都要有**。
- 測試：`test/test_board_lot_guard.py`（18 支：規則表、1,561→1,000 事故回歸、
  「對齊後金額 ≤ 上限」性質測試、五條路徑的原始碼順序守門、provider 單一出處守門）。

### 行為改變（要知道）

- 買單可能因此**變小**：計畫 1,584 股 @45.45（NT$71,993）現在會送 1,000 股（NT$45,450），
  而不是進位成 2,000 股（NT$90,900）。這是刻意的——進位本來就超支了 26%。
- 停泊金額剛好卡在半張邊界時（例如上限只夠 1,561 股）會**少停泊約半張**（NT$48.8K 閒置），
  比超支好；停泊的目的是吃掉閒置額度，不是精準到股。
- 賣出清倉若持有非整張股數（例：1,584 股），現在會先賣 1,000 股、留 584 股走零股，
  而不是送一張會被退單／部分成交的 2,000 股委託。

## 缺陷九：買單只檢查「額度」不檢查「現金」（2026-11-09 修，v1.1.37）

**缺陷四**（2026-11-05 額度≠現金）的修法 `core.park_asset.cash_available()` **只接到停泊一條路徑**。
策略買進／資金加碼／買入補足比的是：

- `check_monthly_budget()`：當月這檔花掉多少 ≤ `monthly_budget`（額度）；
- `check_stock_cap()`：`total_buy_cost + cost ≤ get_stock_capital(symbol)`（`alloc × 本金`，也是額度）。

**兩個都不是現金。** 2026-11-09 的帳上實況就足以讓它爆：

| 時序 | 金額 |
|---|---|
| 停泊釋出 0050 4,000 股 @97.60 | +NT$390,400（估值） |
| 買 2609 4,000 股 @57.30 | −NT$229,200 |
| 停泊回買 0050 2,000 股 | −NT$195,200 ⇒ 模型現金 0（實際超支 NT$42,840，見缺陷八） |

如果同一天 2603 也給買訊，那筆 NT$250,000 的買單會**通過**額度檢查（該檔這月還沒花錢、離 `alloc` 上限還滿遠），
但帳戶現金是 0 ⇒ 交割風險（模擬環境只是帳面失真，切 real 就是違約）。

### 修法

`fit_cash(symbol, qty, px)`（`selfselect_trader.py`，`place_buy()` 旁）：

```
可用現金 ＝ cash_available(本金, Σ分帳本 total_buy_cost, already_parked_cost=0)
qty' ＝ fit_buy_qty(qty, px, 可用現金)      # 共用整股對齊，超過就降一張
```

三條買單路徑在 `place_buy()` **之前**一律先過它：策略訊號買進、`keep_wait` 資金加碼、買入補足。
被砍時印 `💰 … 買單受限於可用現金 NT$X：A → B 股（額度檢查已通過，但現金不夠交割）`。

### 兩個設計判斷（改動時要想清楚）

1. **停泊部位計入可動用**（`already_parked_cost=0.0`）：`place_buy()` 下單前一定先
   `ensure_park_released_for_buy()` 把它賣掉，所以停泊對買單是**準現金**。若照停泊那條的口徑把它扣掉，
   有停泊部位的日子會變成「明明有錢卻買不了」。
2. **停泊本身不用 `fit_cash`**：`park_idle_if_due()` 的 `idle` 已經是 `min(額度, 現金)`，再加一層會重複扣除。
3. **估算失敗不套用上限**：任何例外都 `return int(qty)`，寧可照原計畫送單——一個估價錯誤不該讓整排買單消失
   （`test/test_cash_cap_guard.py` 用原始碼守門釘住這條）。

### 已知限制

`cash_available()` 的口徑仍是「本金 − 持股成本」，**賣出回款不加回**（刻意保守）⇒ 賣出後騰出的額度
要等分帳本成本被調降才算得出來。真錢上線前應改成向券商查可用餘額（`get_balance()` 在正式環境應有值，
模擬環境回 0）。

## 診斷：連續多日零成交怎麼查（2026-11-18 實例）

症狀：收盤每天都是「今日帳本沒有成交紀錄」、停泊每天「受限於可用現金 0」⇒ 直覺懷疑「訊號被吞」。
三段證據由硬到軟，順序別顛倒（先排除「有沒有動」，再談「該不該動」）：

1. **有沒有成交（權威）**：`logs/performance.csv` 的最後一列。停泊交易**不在**這份檔裡（另一本帳 `park_trades.jsonl`），
   所以它回答的是「策略單有沒有成交」。旁證：`logs/broker_reconcile.jsonl` 每個交易日一列
   ——沒成交的日子會明寫「今日帳本沒有成交紀錄 ⇒ 無需對帳」（有這列＝當天收盤對帳確實跑過，不是程式沒跑到）。
2. **有沒有送單嘗試**：容器 log 的 `🔔 交易通知`（送單成功才印）、`❌ … 錯誤`、`⚠️`（排除 `⚠️ <代號> 報價` 這類診斷）、
   `logs/order_unknown*.json`、`logs/entry_attempts.json`（只有「試過買但沒成交」才會出現）。
   全都沒有 ⇒ 連嘗試都沒有，不是被擋或失敗被吞。
3. **該不該有訊號**：訊號本身不落紀錄，要自己重建。`logs/auto_resolved.json` 是 auto 的**鎖定型態**
   （買進後 `AUTO_FIXED_CACHE` 固定，不再每日重路由）；配上 `.env` 的 `PC_*`（本專案的 `PC_*` 只有
   `strategy/alloc/max_entry_price`，策略參數不存在 ⇒ 函式預設值），用官方日 K 逐日跑
   `strategies.*_strategy(df)['signal'].iloc[-1]` 即可。

2026-11-18 實測（11/10–11/18 七個交易日，四檔 signal 全 0）：

| 代號 | 鎖定策略 | 賣出條件 | 11/18 實況 |
|---|---|---|---|
| 2408 | bollinger | 收盤 > 上軌 **且** RSI > 70 | 收 325 vs 上軌 494.7 |
| 2609 | bollinger | 同上 | 收 60.5 vs 上軌 64.95／RSI 67.5 |
| 2615 | ma_cross | MA9 下穿 MA21（ATR 過濾） | MA9 早已在 MA21 下、沒有**新**交叉 |
| 2603 | breakout | 收盤 < Donchian 低（20 日） | 收 257.5 vs Donchian 低 236.5 |

判讀：**滿倉把買方鎖死**（本金 1,000,000 ＝ 持股成本 847,640 ＋ 停泊 195,200 ⇒ 現金 0），
賣方則由鎖定型態的嚴格條件決定。這不是故障；真要「跌了就出場」是策略決策（Bollinger 反轉沒有停損概念，
2408 在 2026-11 這波 −21% 不會自動出場），不要在診斷時把「沒停損」誤當成 bug。
⇒ 2026-11-20 已把它變成一個**可設定的開關**（`STOP_LOSS_PCT`，預設 0＝維持原本行為），見下一節「缺陷十」。


## 缺陷十：實盤**完全沒有停損**（2026-11-20 修，v1.1.44）

### 症狀

`core/backtest_rules.stop_hit()` 從 2026-09-16 就存在（回測 `STOP_LOSS_PCT` 用的），
但 `selfselect_trader.py`、`strategies/`、`core/live_*` **一處都沒有引用它**
（`grep -rn "hard_stop\|stop_pct\|STOP_LOSS_PCT"` 只打到回測腳本與測試）。
⇒ 回測可以把「−10% 出場」當成一個維度掃，實盤卻只能抱住。

2026-11-18／11-20 撞到的實例（追零成交時才發現，見上一節）：

| 日期 | 2408（608 股 @ 411） | 意義 |
|---|---|---|
| 11/18 收盤 | 325（−20.9%／約 −52k） | Bollinger 賣訊「收盤 > 上軌 且 RSI > 70」不成立 |
| 11/20 開盤 | 276.50（−32.7%／約 −82k） | 同上，且沒有任何機制會出場 |

停泊的 0050 同理：`park_release_all()` 只在「要買股票」時觸發，不看停泊部位的損益。

### 修法（v1.1.44）

1. **判定與旋鈕直接共用回測**：`from core.backtest_rules import stop_hit, stop_loss_env`，
   `stop_loss_pct_now()` 每次呼叫都讀 env（`.env` 熱重載後立刻生效，不必重啟）。
   `STOP_LOSS_PCT` 未設或 0 ⇒ **完全停用**，行為與 v1.1.43 逐位相同（換版本身不動任何倉位）。
2. **判定點**：`main()` 每檔迴圈裡、「策略訊號之後、下單之前」⇒ 停損會覆蓋策略訊號，
   但**仍走同一條下單路徑**（整股對齊／風控／成交確認／分帳本／`🔔 交易通知`），不另寫一套下單邏輯。
3. **只在 13:25–13:30 下單窗口**判定（`_close_order_window`；`keep_wait` 也一樣）⇒ 與回測
   「當日收盤判定、以收盤價成交」同口徑。判定價＝本圈 `px`（`acd` 最新收盤＝現價）。
4. **均價口徑**：`avg_entry_cost()` 取分帳本 `total_buy_cost ÷ total_buy_shares`
   （賣出時按比例扣減 ⇒ 是**現有部位**的均價，與賣出路徑算 `avg_cost` 同一個來源）。
5. **全數出場**：`signal=-1`、`position_size=holdings`。
6. `PROFIT_MARGIN`（防 churn、省手續費）以 `_stop_exit` 放行 —— 它不是風控，
   擋住停損就等於沒有停損（實測 −82k 這種大額本來會過門檻，但 −1% 的小額停損會被吃掉）。
7. 診斷：`🛑 2408 觸發硬停損 −10%：現價 276.50 ≤ 均價 411.00×(1−10%)=369.90 ⇒ 全數出場 608 股`
   ＋ TG 每日每檔一次（`_stop_notified` 去重）。

### 改動時不可破壞的不變式

- 停損**必須**留在「`signal` 算完之後、`if (signal != 0)` 派送之前」（抱怨：不然覆蓋不到策略訊號）。
- 停損**必須**只活在 `_close_order_window` 內（窗口外賣出＝回測不會做的交易，2026-09-16 2006 實例）。
- `stop_hit` 的語意（`≤`、0＝停用、entry/px 壞值不觸發）**不得**在實盤另寫一份。
- `_stop_exit` 只放行 `PROFIT_MARGIN`，**不可**拿去放行風控（`rm.check_trade_allowed`）或整股對齊。
- 停在 `MAX_DAILY_TRADES_PER_SYMBOL`（現行 1）與 30 分鐘賣出冷卻之下：當天已交易過就當天不再停損，
  這是刻意的（避免同日來回），不是漏洞。

### 已知限制

- 一天只有一個判定時點（13:25–13:30 的第一圈起算）：盤中崩跌要等收盤前那一圈才會出場。
- **整股對齊會留零股殘尾**：`sell_lot_qty()` 對 1,584 股回 1,000（避免券商進位送超過庫存）⇒ 剩 584 股
  當天受 `MAX_DAILY_TRADES_PER_SYMBOL=1` 與 30 分鐘冷卻限制不再送，**隔天窗口仍在停損線下就再砍一次**。
  608 股這種本來就是零股的部位會直接送 608 股（不需要拆）。
- 停損只認**均價**，沒有 ATR／移動停利／分層出場（keep_wait 的 `tp_tiers` 只管停利，不管停損）。
- **停泊部位不在停損範圍**：0050 是「閒置資金停泊」，出場條件是「要買股票時釋出」，不是策略部位
  （它的損益照 v1.1.40 口徑顯示在報告裡，但不會被 `STOP_LOSS_PCT` 砍）。
- `STOP_LOSS_PCT` 不隨 `deploy_source.sh` 同步（該腳本保留 VM 既有 `.env`）⇒ 換版≠啟用。

### 現行設定與操作陷阱（2026-11-20）

- **現值：`STOP_LOSS_PCT=40`**（使用者 2026-11-20 裁定）。定位是**災難保險**，不是短線停損：
  對已持有的部位設成 10% 等於「用今天的價格立刻認賠」，要把「要不要停損」跟「這筆要不要認賠」分開決定。
- **怎麼改（熱重載，不必重啟）**：`.env` 是**單檔 bind mount**（`docker-compose.yml` 的 `./.env:/app/.env`），
  ⚠️ **不要用 `sed -i`** —— 它會建新 inode 再 rename，宿主檔案與容器內的 `/app/.env` 就脫鉤
  （之後改宿主檔案、容器看不到，而且看起來一切正常）。用「原地覆寫同一 inode」：

  ```bash
  docker exec tw_selfselect_bot sh -c \
    "python3 -c \"p='/app/.env'; s=open(p).read(); open(p,'w').write(s.replace('STOP_LOSS_PCT=40','STOP_LOSS_PCT=10'))\"; grep -n '^STOP_LOSS_PCT=' /app/.env"
  ```

  驗收：60 秒內應出現 `📥 偵測到 .env 內容變更（<md5> → <md5>）⇒ 立即套用` ＋ `🔄 … .env 完成`。
  沒出現 ⇒ 主迴圈沒在跑（看 `🐕 watchdog`）或檔案真的脫鉤了（比對 `ls -li /app/.env` 的 inode）。
- 觸發後的驗收行（13:25–13:30）：`🛑 <代號> 觸發硬停損 −40%：現價 … ≤ 均價 … ⇒ 全數出場 N 股`
  ＋ 一般 `🔔 交易通知 … 動作: 賣出`。

## 缺陷十：未成交餘量留在市場上（2026-12-02 事故，2026-12-03 修，v1.1.57）

**事故**（VM log）：2603 於 13:25 送 **772 股盤中零股賣單**，限價 `264.50`（＝當時成交價）。
之後價格走低，13:45 快照顯示該股 `price_mkt = 256.00` ⇒ **那張限價單整天只撮到 1 股、其餘留在市場上**。
帳本當天已由 `_reconcile_stock_pending()` 把沒賣掉的 771 股加回 ⇒ 若那張活單之後成交，
**帳本與券商再次分岔**，而且只能靠事後補帳發現（12/02 的「雙重補帳」也同源）。

### 根因

1. 送單價＝`get_current_price()`（最後成交價）。賣單掛在「剛剛的價格」上，只要價格一走低就變成
   「掛在市價上方」的 ROD 限價單 —— **不是券商故障，是掛價與市場的關係**。
2. 成交不足時，程式只處理「帳本怎麼記」，**沒有人去撤單**。`resolve_fill()` 回 `None` 或部分成交後，
   這張單仍然活著；零股盤薄時「成交未確認」其實是常態。

### 修法（v1.1.57）

| 步驟 | 行為 |
|---|---|
| 1 | 成交不足（查不到／部分成交）⇒ `broker.cancel_remaining()` **取消未成交餘量** |
| 2 | **券商回報取消成功** ⇒ 重新確認成交量（成交回報 → 庫存 `qty_sm`）並**重算剩餘股數** |
| 3 | 仍在允許下單窗口內、且成交量已確認 ⇒ 用 `現價 ×(1−SELL_RESEND_SLIP_PCT)` 重送**一次** |
| 4 | 取消未確認／成交量仍查不到 ⇒ **不重送**，走既有 `stock_pending` 待對帳 |

適用：策略賣出（含硬停損）、停泊 0050 釋出、孤兒清倉 —— 三條賣出全部走 `settle_unfilled_sell()`。

### SDK 陷阱（讀 `esun_trade/sdk.py` 原始碼確認，別憑直覺）

- `cancel_order(order_result)` **不帶參數 = 取消全部剩下的量**（內部 `modify_volume(order_result, 0)`）。
- 帶 `cel_qty`／`cel_qty_share` 的語意是「改完之後**保留**多少」，而且零股（`ap_code` 5／3／4）在
  `recover_order_result()` 裡會被 **× `get_volume_per_unit()`（1000）** 再換算
  ⇒ 想「取消 772 股」若照直覺傳 `cel_qty_share=772`，很可能變成**保留 772 股**（＝什麼都沒取消）。
  **本專案只用不帶參數的形式**，避開單位陷阱。
- 取消需要 `order_ret` 內有可辨識該委託的欄位（`order_no` 等）。**拿不到就回 `ok=False`、不猜、不重送**。
- 逾時（`place_order` 回 `unknown=True`，沒有 `order_no`）的委託**無法取消** ⇒ 仍靠 `unknown_orders` 追蹤，
  這是已知限制。

### 驗證方式

- 單元測試：`test/test_exit_cancel_resend.py`（21 支，含「重送必須排在確認取消之後」的原始碼守門）。
- **實機探針**（外部 SDK 行為只能實跑確認）：`scripts/probe_cancel.py`，預設 dry-run、
  只在模擬環境、只在 09:00–13:30 動作、只掛 1 股零股買單後立刻取消；
  要真跑：`docker exec tw_selfselect_bot python scripts/probe_cancel.py --apply`。
  它會回答兩件事：`place_order` 回報是否含 `order_no`／`ap_code`、模擬環境支不支援 `cancel_order`。
- 上線後驗收：賣出訊號的 log 應出現 `🧾 <sym> 未成交餘量已取消（券商確認…）`
  或 `↻ <sym> 已取消餘量 ⇒ 用 <價> 重送 1 次`；收盤對帳不該再需要補帳。

### 後續（2026-12-02 深夜）：panic 被誤判成「取消成功」（v1.1.58）

v1.1.57 上線後，用**編造的 `order_no`** 實打一次取消（`scripts/probe_cancel.py --fake-cancel`）得到兩個結論：

1. **取消請求真的會走到玉山核心**（不是空殼）：缺 `work_date` 等欄位時核心在
   `order_model.rs:126` panic（`KeyError('work_date')`）⇒ 端點存在，缺的是「`place_order` 回報裡的完整欄位」。
2. **發現自身缺陷**：`pyo3_runtime.PanicException` **不是 `Exception` 的子類**，舊碼的 `except Exception`
   接不到 ⇒ 執行緒死掉、`raw` 留空，`cancel_remaining()` 卻回 `ok=True` ⇒ `settle_unfilled_sell()`
   接著**重送** ⇒ 真錢上就是「該撤的沒撤、又送一張」＝賣超。
   修法（v1.1.58）：worker 改接 `BaseException`，且**回應為 `None` 不算成功**；測試＋2 支釘住。

教訓：**「沒有拋出例外」不等於「成功」**，尤其面對 pyo3／Rust 擴充——它們的錯誤型別可能不繼承
`Exception`。凡是「成功之後會做不可逆動作（重送、加減帳）」的判斷，都要驗**回應內容**，不能只看有沒有例外。

### 2026-12-03 10:27–10:32 實測（模擬帳）：撤單可用，但有三個欄位／形狀陷阱

| 事實 | 證據 |
|---|---|
| `place_order()` 回報**沒有** `ap_code`／`stock_no` | `{ord_date, ord_time, ord_type, ord_no, ret_code, ret_msg, work_date, sent_qty, sent_price}` |
| 識別碼欄位叫 **`ord_no`**（不是 `order_no`） | `ord_no: "Z0040"`；v1.1.57／58 找 `order_no` ⇒ 永遠 `no_order_id`，撤單等於沒接上 |
| `cancel_order()` 要的是**委託明細那一列** | `get_order_results()` 的列：`{ord_no, work_date, stock_no, ap_code, org_qty(張), org_qty_share(股), mat_qty_share, cel_qty_share, celable, …}`；直接丟 `place_order` 的回報 ⇒ 核心在 `order_model.rs:126` panic |
| 撤單真的會成功 | `cancel_order(那一列)` → `{"ret_code":"000000"}`；事後 `celable` 由 `"1"`→`"2"`、`cel_qty_share` 由 0→1（撤 1 股、`mat_qty_share` 仍 0＝沒成交） |
| 模擬撮合**不看價格** | 掛低於市價 5% 的 1 股買單照樣成交（`Z0044`：@93.81、手續費 1、交割 −94）⇒ 探針可能「還沒撤就成交」，那是環境行為不是程式錯 |

因此 v1.1.59 的 `cancel_remaining()` 流程固定為：
`place_order` → 取 `ord_no` → `get_order_results()` 找到那一列（只找 `celable=="1"`；沒有 `ord_no` 時只在「同代號可取消委託剛好一張」才動）→ `cancel_order(那一列)`（不帶參數＝取消全部）→
**驗回應**（`ret_code=="000000"` 且事後 `celable!="1"`）→ 才回 `ok=True`。

⚠️ 模擬帳**在券商 App 看不到**（App 只顯示真錢帳戶），所以核對一律用 API：
`get_order_results()`（委託）、`get_transactions_by_date()`（成交）、`query_inventories()`（只有當日未交割）。

⚠️ 探針本身會留下 1 股買單（若在撤單前成交）：2026-12-03 那次成交 `Z0044`（0050 1 股 @93.81＋手續費 1）
⇒ 券商實際部位比 `park_position.json` 多 1 股，屬「診斷成本」，記錄於 `cairn/LOG.md`。

### 2026-12-03 撤單路徑第一次實戰（v1.1.60 的由來）

```
✅ 盤中零股 sell 2603 771 股 @ 270.00
⚠️ 2603 取消未確認（找不到可取消的委託（委託明細沒有 ord_no=Z0059…））⇒ 不重送
🧾 2603 賣出成交未確認 ⇒ 已記錄待對帳（771 股 @ 270.00）
…（下一圈）…
🧾 自選股待對帳佇列：1 → 0 筆            ← 全額成交，帳本不用改
🧾 收盤對帳：成交比對 1 筆｜調整 0 筆
```

**結果正確**（沒重送、帳本乾淨、2603 出清），但白繞一圈。原因是「找不到」有三種，程式當時分不出來：

| 情況 | 當時的判定 | 正確處理 |
|---|---|---|
| 成交回報還沒更新（幾秒延遲） | 查不到成交 ⇒ 走撤單 | 等/重查一次就知道成交了 |
| 委託明細還沒出現那筆（幾秒延遲） | 當成「取消未確認」 | 等/重查一次 |
| 真的已成交、不可撤（`celable≠1`） | 同上（訊息混在一起） | 回報「已不可取消（多半已成交）」 |

v1.1.60 的做法：`settle_unfilled_sell()` 先 `recheck_fill()`（預設 3 次 ×1.5 秒）；
`cancel_remaining()` 在明細找不到時等 1.5 秒再查一次，並把「已不可取消」與「查不到」分成兩種訊息。
最壞多花約 4.5 秒，仍在 13:25–13:30 的 5 分鐘窗口內；`SELL_FILL_RECHECK_TRIES=0`／`CANCEL_LOOKUP_RETRY_SEC=0` 可回退。

⚠️ 另一個限制（本次確認）：**委託明細收盤後查不到**——12/03 13:45 的快照 `order_results` 是空的，
而盤中 10:2x 查得到 ⇒ 撤單只能在盤中做，「事後補救撤單」不可行。

## 缺陷十一：成交股數只有兩個查詢來源，模擬環境兩個都回空 ⇒ 停泊釋出連兩天沒賣掉（2026-12-23，v1.1.67）

**使用者問題**：「買賣了 0050 但查不到?」——查證結果是**沒賣成**，而且**連兩天**（12/22、12/23）。

| 日期 | 動作 | 券商自己的資料（唯讀 SSH ＋委託明細） |
|---|---|---|
| 12/21 13:26 | 買 4,000 @93.25 | **有成交**：12/21 快照 `transactions: 0050 B 4000`、庫存 `qty_b=4000`（成本 373,531，含費 531） |
| 12/22 13:26 | 賣 4,000 @90.40 | **0 成交**：12/22 快照空（`ok=true`、`errors={}`）⇒ 12/23 13:25 對帳 +4,000 修正 |
| 12/23 13:26 | 賣 4,000 @87.05 | **0 成交**：`ord_no=Z0100`，`org_qty_share=4000`／**`mat_qty_share=0`**／`cel_qty_share=4000`／`celable=2` |

### 根因

1. `resolve_fill()` 只認兩個來源：成交回報 `get_transactions_by_date(今天)`、庫存 `qty_sm`。
   模擬環境在 **13:25–13:30 這兩個一律回空**（12/21 的買進同樣是「成交未確認，先依送單股數記帳」，
   隔天才由快照證實）⇒ 一律 `None`。
2. `settle_unfilled_sell()` 的設計是「查不到成交量就**不重送**」（v1.1.57 的保守規則）⇒
   程式 4.5 秒後撤單、撤完整張單、**不再送** ⇒ C 閘門（大盤 < MA200 釋出停泊）每天都只「送了又撤」。
3. 而**判定成交股數的欄位 `mat_qty_share` 就在 `cancel_remaining()` 已經抓到的那一列委託明細裡**
   （`grep mat_qty_share` 在整個程式碼 0 筆）⇒ 手上明明有答案卻沒讀。

### 修法（v1.1.67）

- `data/esun_provider.cancel_remaining()`：撤單成功時把 `mat_qty_share` 帶成回傳欄位 `filled_qty`
  （先取撤單後的列、再退回撤單前那一列；**欄位缺席 → `None`＝不知道，不當 0**）。
- `core/live_utils.settle_unfilled_sell()`：新增 `_cancel_reported_filled()`，在成交回報與庫存都查不到時
  當第三個來源 ⇒ 拿到「確定 0 成交」才接上既有的「確認取消後用可成交價重送一次」
  （`SELL_RESEND_SLIP_PCT` 0.3%、`SELL_RESEND_MAX` 1，皆為 0 則回到不重送）。
- `selfselect_trader.park_release_all()`：券商回報 0 成交時**不動帳本、不記流水、不發 TG**、回 0.0
  （上層寫 `last_park_ts` 冷卻 5 分鐘；C 閘門當天最多 3 次）。這條路 v1.1.67 才第一次可達。
- 訊息改寫：`🧾 未成交餘量已取消（券商確認，撤 {X} 股）`、`⚠️ 已成交股數仍查不到 ⇒ 不重送，留待對帳（送單 {N} 股）`
  —— 舊字串「**剩** 4000 股」指的是**撤掉 4,000 股**，讀起來像「還持有 4,000 股」，正是這次誤解的來源。

### 為什麼「查不到」不會讓帳本亂掉（已驗證的安全網）

- 停泊帳當下記成 0 股，但 `cash_available()` 會扣掉 `unverified_proceeds`
  （`core.park_asset.unverified_sell_value()`，v1.1.52）⇒ 不會拿不存在的現金去下單。
- 12/24 13:25 的 `_reconcile_park_pending()` 讀 12/23 快照（存在、`ok`）⇒ `matched=0` ⇒ +4,000 股、
  成本 +373,000（`avg=93.25`，與原記帳一致，不含手續費 531）⇒ 帳本回到 4,000 股。
- 錯的只有報告/TG：`🅿️ 停泊狀態已發送：無停泊部位`（當天）、儀表板的停泊欄。

### 判讀口訣（下次看到同樣的字）

`⚠️ <sym> 已成交股數仍查不到 ⇒ 不重送，留待對帳` ＝ **券商兩個查詢來源都回空**，不是「成交了查不到」。
要 30 秒確認「到底成交沒」：在 container 內讀 `order_results()`，看那張 `ord_no` 的
`mat_qty_share`（成交股數）／`cel_qty_share`（撤銷股數）／`celable`（1=還可取消、2=已終結）：

```bash
docker exec -i tw_selfselect_bot python - <<'PY'
from data.esun_provider import EsunProvider
p = EsunProvider(); p.login()
for r in p.order_results():
    if str(r.get("stock_no")) == "0050":
        print({k: r.get(k) for k in ("ord_no", "buy_sell", "od_price", "org_qty_share",
                                     "mat_qty_share", "cel_qty_share", "celable")})
PY
```

（唯讀、不下單、不重啟；`ord_no` 只在**當天**查得到，隔天只能靠 `logs/broker_snapshot_<日期>.json`。）
