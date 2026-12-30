"""TW SelfSelect Trader 版本（單一來源，所有模組共用）

## 版號規則（2026-10-29 使用者裁定，**這是硬規則**）

1. **只要程式有修改，版號就要 +1**（`1.1.0` → `1.1.1` → `1.1.2`…），文件-only 的修改不必動版號。
2. **大升版（跳到 `1.2.0` / `2.0.0` 這種）由使用者主動通知**，不要自己決定。
3. 版號會出現在：啟動 banner、Telegram 啟動／收盤訊息、儀表板標題 ⇒ 換版後 VM 上一眼就能確認跑的是哪一版。
4. `deploy_source.sh` 一律**由使用者手動執行**，任何自動化流程（含 AI agent）不得代跑部署。

## 版本沿革

> **線上部署狀態（2026-12-30 更新）**：VM `tw_selfselect_bot` 跑 **v1.1.68**
> （12/30 18:44:25 重啟 banner `v1.1.68｜build 2026-12-29 20:53:39｜bfbf0f3a`，與本機逐位一致；
> 12/30 首日驗收三點全中，見 `cairn/LOG.md`）。
> **v1.1.69 待部署**：報價備援插入**第二階＝玉山自己的 1 分K 最後一根收盤**（真成交價），
> 之後才輪到 TWSE MIS（`z` → 成形價）。`deploy_source.sh` 一律由使用者手動執行。
> ⚠️ `.env` **不隨部署同步**（`deploy_source.sh` 會保留 VM 上既有的 `.env`）⇒ A/C 閘門預設就開，
> 不需要加任何設定；要關閉才需要在 VM 的 `.env` 加 `PARK_MARKET_FILTER=false` 並重啟容器。

- `1.0.0`（2026-08）由 tw-autotrader v4.54 的自選股腿拆出後重新起版。
- `1.1.0`（2026-10-29）AI 選股模式（`SELFSELECT_AI`，D1 手動／逾期 fallback）＋ zscore 評分器（`SELFSELECT_SCORING_MODEL`，預設）
  ＋ 選股口徑 preset（`SELFSELECT_PRESET`，預設 `revenue`：池 100＋營收因子）＋實盤與回測逐位一致的驗證；
  同批把宇宙補回 62 檔已下市個股、PER 補到 672/672、月營收補到 645/672。
- 2026-10-30 更正：`1.1.4`～`1.1.8` 五個版號是為**教材變更**（`plans/ppt` W7 講稿版、解說腳本、mp4）誤升的，
  依使用者裁定「**非程式本身的變更不要動版號**」**撤回**，程式版本回到 `1.1.3`。
  教材／文件／`.env`／cache／報告 JSON 的變更一律不升版號；只有 `core/`、`scripts/`、`strategies/`、`data/`、`utils/`、
  `selfselect_trader.py` 這類執行期程式的修改才 +1。
- `1.1.69`（2026-12-30）**報價備援第二階＝玉山自己的 1 分K 最後一根收盤（真成交價）**
  （`data/esun_provider`）：`intraday.quote` 沒有 `lastPrice` 時，先用
  `intraday.candles(timeframe=1)` 的**今日**最後一根收盤，拿不到才輪到 TWSE MIS。
  為什麼：舊版一缺價就直接跳 MIS，而 MIS 先拿到的常是**成形價（最佳買賣價中價）**——
  12/30 09:00 的 2207 是 563.50，而該檔當天真成交價開在 **569**（差 0.97%）；1 分K 收盤
  則是同一個來源的真成交價，還省掉一次外部請求（MIS 是 cookie＋查詢兩個請求、吃 3 秒預算）。
  log：`🩹 2207 玉山報價沒有 lastPrice ⇒ 改用玉山分鐘K收盤 570.00（09:23 那根，真成交價）`；
  新 `px_source` 值 `esun_minute_close`（真成交價，分析端不排除）。
  ⚠️ **實測的適用範圍（12/30 2207）**：1 分K 第一根 = **09:23**＝該檔當日第一筆成交的那一分鐘
  ⇒ **今天還沒成交過的檔，這一階是空的**，照樣落到 MIS（"尚未成交" 那句現在有分鐘K 當證據）。
  不變式：**永不退昨收**——只接受今天（台北時間）的 bar，開盤前 `candles` 可能回前一天的 bar。
  旋鈕：`.env` 的 `ESUN_MINUTE_CLOSE_FALLBACK=0` 可關掉這一階。取價鏈（v1.1.69）＝
  ①玉山 `quote.lastPrice` → ②玉山 1 分K 收盤 → ③MIS `z` → ④MIS 成形價 → ⑤不給（回 0）。
  測試：`test/test_quote_mis_fallback.py` +4 支（第二階生效且不打 MIS、昨天的 bar 不用、
  例外全吞、旋鈕可關）。
- `1.1.68`（2026-12-29）**報價診斷三件修正＋現價快照標價格來源（取價行為零變動）**
  （`data/esun_provider`、`selfselect_trader.py`、`scripts/intraday_gap_analysis.py`）：
  ①「玉山**有回應**但沒有 `lastPrice`」改印 `🩹 2207 玉山回應無成交價（該檔尚未成交，回應沒有
  lastPrice）⇒ …`，**不再寫「玉山取價失敗」**（那兩個字留給真的有 ⚠️／❌ 的逾時／其他錯誤兩條路）；
  ②`_mis_fallback_price()` **不再 pop `_quote_missing`** ⇒ 備援價（含成形價）不算恢復，之後玉山真的
  拿回 `lastPrice` 才補印 `✅ 2207 報價已恢復（567.00，缺價 165 秒）`；
  ③`get_current_price()` 另記**報價來源**（`quote_source()`：`esun_last`／`mis_last`／
  **`mis_bid_ask_mid`＝成形價、不是成交價**）⇒ `logs/intraday_buckets.jsonl` 每列多寫 `px_source`
  （報價拿不到改用今天分鐘K收盤時標 `minute_close`），`intraday_gap_analysis.py` 讀檔時排除中價
  （與壞行一起計入「略過」；沒有 `px_source` 的舊資料仍當成交價）。
  為什麼要 ③：12/29 09:00 那格 `px=561` 是 MIS 中價，拿它當成交價會讓「盤中最好價」憑空多一個低點、
  **高估價差**（該工具是「要不要更勤盯盤」的唯一證據來源）。
  起因：使用者貼 12/29 VM log 問「為何一直取無價格?」（`[09:00:00]／[09:01:01]／[09:02:03] 🩹 2207`）。
  唯讀探針（`docker exec -i … python -` 讀玉山 `intraday.quote`／分鐘K）定案：**玉山沒壞**——該檔當日
  `openPrice 567`、**`openTime 09:02:45`＝第一筆成交**，三次取價全在它之前 ⇒ `lastPrice` 必為 0；
  同圈其他持股（2618 4,000 股、5876 3,000 股）零 🩹，當天到 12:24 只成交 72 筆／87 張（超稀疏）。
  成形價 561（09:00、09:01）→ 563（09:02）貼著盤面（561 即當日最低價，`lowTime 09:04:43`）。
  影響 0：下單在 13:25–13:30，屆時早有成交價；主迴圈沒停（`intraday_buckets.jsonl` 一路到 12:24）。
  測試：`test/test_quote_mis_fallback.py`（+3 支：三圈 🩹 後接一行 ✅ 恢復、跨日清掉缺價名單、
  報價來源分辨中價與成交價；兩支斷言改守「備援不算恢復」）、`test/test_intraday_gap_analysis.py`
  （+2 支：成形價被排除、`mis_last` 與舊資料仍可用）、`test/test_intraday_stop.py`
  （+1 支：快照每列要有 `px_source`）。配套：`_roll_day_if_needed()` 一併清 `_quote_missing`
  與 `_quote_src`（都是日界狀態）。⚠️ 1.1.68 從未部署過 ⇒ 第 ③ 項**併入同一版**
  （不出現沒上線的 1.1.69）。
- `1.1.67`（2026-12-23）**撤單回報的成交股數（委託明細 `mat_qty_share`）＝第三個成交來源**
  （`data/esun_provider.cancel_remaining`、`core/live_utils.settle_unfilled_sell`、
  `selfselect_trader.park_release_all`）。
  12/23 的 VM log 出現 `⚠️ 0050 已成交股數仍查不到 ⇒ 不重送，留待對帳`，使用者問「買賣了 0050 但查不到?」。
  查證（唯讀 SSH ＋券商委託明細）：①**沒有賣成**——`ord_no=Z0100`（12/23 13:26:04）賣 4,000 @87.05，
  `org_qty_share=4000`／**`mat_qty_share=0`**／`cel_qty_share=4000`／`celable=2`（0 成交、整張撤掉），
  12/22 也一樣（12/22 快照空、12/23 開機 +4,000 修正）；②12/21 買的 4,000 @93.25 **有成交**（12/21 快照
  `transactions: 0050 B 4000`、庫存 `qty_b=4000`）⇒ 手上還是 4,000 股 0050，帳本卻一度記成 0 股。
  根因：`resolve_fill()` 只有兩個來源（成交回報 `get_transactions_by_date`、庫存 `qty_sm`），
  模擬環境在 13:25–13:30 **兩個都回空** ⇒ 判「不知道成交多少」⇒ 依規則不重送 ⇒ **C 閘門連兩天只送出單**。
  修法：撤單函式本來就抓著那張委託明細，順手把 `mat_qty_share` 帶成 `filled_qty`（**欄位缺席回 `None`
  ＝不知道，不當 0**）；`settle_unfilled_sell()` 在兩個查詢來源都空時採用它 ⇒ 「確定 0 成交」才接得上
  既有的「確認取消後用可成交價重送一次」（滑價 0.3%、最多 1 次）。配套：
  ①`park_release_all()` 券商回報 0 成交時**不動帳本、不記流水、不發 TG**（這條路 v1.1.67 才第一次可達）；
  ②訊息改寫（`撤 {X} 股`／`送單 {req} 股`）——舊字串「剩 4000 股」會被讀成「還持有 4,000 股」，
  正是這次誤解的來源。
  測試：`test/test_exit_cancel_resend.py`（+8 支：委託明細的 0 成交解鎖重送、部分成交只重送餘量、
  欄位缺席回 None、0 成交不記流水）。
- `1.1.66`（2026-12-14）**停泊 A 閘門的訊息三態拆分**（`selfselect_trader.park_idle_if_due`）。
  12/14 的 VM log 出現同一秒的自相矛盾：`📉 大盤過濾（停泊·即時）：指數 36,959 < MA200 38,560，留現金`
  下一行卻是 `🅿️ 大盤 < MA200／年線判斷未知 ⇒ 依 A 留現金、不停泊`。根因：閘門的 `_why` 是**寫死的字串**，
  而條件 `_park_market_ok() is not True` 把 **False（確定跌破）** 與 **None（今天取不到即時指數）** 併成同一條。
  **判斷結果一直是對的**（兩種都留現金、單一樣沒送）、帳務無影響 ⇒ 本次只拆訊息：先取一次三態 `_mk`，
  `False` ⇒「大盤跌破年線（即時指數 < MA200）」、`None` ⇒「大盤年線判斷查不到（今日即時指數取不到）」；
  條件仍為 `_mk is not True`（False/None 都擋）、去重 key 仍用 `park_gate:<sym>:market`（不新增槽位）。
  測試：`test/test_park_gates.py::test_gate_requires_explicit_verdict` 改守「先取三態＋兩種訊息都在」。
- `1.1.65`（2026-12-10）**交易日曆缺 2027 ⇒ 1 月換股會被整月跳過**（`scripts/update_taiwan_holidays.py`、
  `core/trading_calendar.py`、`core/selfselect_scheduler.py`、`selfselect_trader.py`）
  ＋盤中價差的量測工具（`scripts/intraday_gap_analysis.py`）＋停泊回檔加碼的回測旋鈕（`PARK_DIP_PCT`）。
  ①**日曆缺口（實測）**：`config/taiwan_holidays.json` 的 `_years_fetched` 寫 `[2026, 2027]`，
  但 `holidays` 只有 2026 的 18 筆、**2027 一個日期都沒有**。`is_trading_day()` 對沒資料的年份退化成
  「非週末即交易日」⇒ 2027-01-01（五，元旦休市）被當成交易日 ⇒ 1 月 D1 判定成 1/1 ⇒ 選股的
  「基準日落後」把關拒絕 `--apply`、1/4 早上補跑也被拒 ⇒ **整個月換股被跳過**。
  ②修法：`fetch_twse_calendar()` 空回傳視為失敗；`save()` 改成**合併**且 `_years_fetched` **由實際日期
  推導**（結構上不可能再說謊）；新增 `--check`；`TradingCalendar.coverage()／missing_years()／
  warn_if_uncovered()`；`selfselect_scheduler.run_if_due()` 在缺年份時**不跑**（避免燒掉重試次數）
  並每日 TG 一次；主程式 08:40 更新完也印一次警告。已補上 2027 全年 19 個休市日（2027-01-04＝D1）。
  ③`scripts/intraday_gap_analysis.py`：算「當日 09:00–13:25 最佳的 10 分鐘價」相對 13:25 下單價的
  價差（bp），與來回成本（≈59 bp）比較 ⇒ 回答「值得更勤盯盤嗎」。純分析、不下單。
  ④回測 `PARK_DIP_PCT`／`DIP_NOTIONAL_NTD`：持股回檔 X% 時用停泊的錢加碼（每個進場週期一次）。
  測試 `test/test_holiday_calendar_coverage.py`（10 支）、`test/test_intraday_gap_analysis.py`（12 支）。
- `1.1.64`（2026-12-10）**修帳工具的 `REPAIR` 判讀＋C 閘門殘量釋出**（`scripts/repair_park_ledger.py`、
  `core/park_asset.c_release_allowed()`、`selfselect_trader.py`）。
  ①**工具判讀錯**：`REPAIR` 的 `shares` 欄記的是「**更正後的總股數**」不是增量（12/03 那筆寫 `780`、
  `reconcile_pending` 的更正也是這樣），v1.1.63 的重放把它當「+780 股」⇒ 780 被算成 **1,559**。
  修法：`price>0` ⇒ `shares=總股數、cost=shares×price`；`price<=0` ⇒ 只重設股數、成本不動。
  ②**護欄**：只要重放會**改動股數**就拒絕寫入（要 `--force`）；成本差異只印幅度（本次要修的正是成本）。
  理由：股數偏多會送出超過庫存的賣單（12/02 的 2603 同型），成本偏保守則不會害人。
  ③**C 閘門只賣一半**：`park_release_all()` 依整股規則在 2,780 股時只送得出去 2,000
  （剩 780 零股「留待下一輪」），而舊條件用「今天有 SELL 就不再釋出」⇒ 大盤已跌破年線，
  剩的 780 股**整天不再賣**（12/09 實例）。改用 `c_release_allowed(shares, market_ok, tries_today)`
  ＝還有持股＋確定在年線下＋今日未達 3 次就再送（殘量走盤中零股）；「賣掉又買回」的守門不動。
  ④**定案數字**（券商快照證實）：12/09 13:25/13:26 成交 2×1,000 股（90.30／90.00、均價 90.15）
  ⇒ 2,780−2,000＝**780 股**，帳本股數本來就對，**只有成本要修成 75,284.90（均價 96.5191）**；
  已實現約 −12,738（另手續費 256＋稅 540）。測試 `test/test_park_partial_release.py` 23 支。
- `1.1.63`（2026-12-10）**停泊「部分釋出」的成本基數修正**（`core/park_asset.cost_after_exit()`、
  `selfselect_trader.park_release_all()`）＋修帳工具 `scripts/repair_park_ledger.py`。
  12/10 的停泊狀態訊號：「0050 780 股 @ 均價 344.00（現價 91.10）損益 −197,265（−73.52%）」——
  **那不是行情，是帳算錯**：12/04 買進 2,000 股後帳本是 2,780 股／成本 268,323.11（均價 96.52），
  之後某天釋出時依整股規則（`core.lots.sell_lot_qty`：2,780 股只送得出去 2,000）**只賣掉 2,000 股**、
  剩 780 股零股，而舊版 `park_release_all()` 只在「全部賣完」時把成本歸零、**部分釋出時整包成本留著**
  ⇒ 780 股背著 2,780 股的成本。影響：①均價／損益顯示錯（真值均價 96.52、780 股損益約 −4,200）；
  ②`cash_available()` 把 26.8 萬當成「已停泊成本」在扣 ⇒ **可用現金低估約 19.3 萬**；
  ③之後若再停泊買進，新成本會疊加在錯誤基數上（錯誤固化）。股數一路正確 ⇒ 交易安全未受影響。
  修法：`cost_after_exit(cost, shares_before, shares_after)`＝`cost × after / before`（賣光歸零、
  壞值回 0），釋出時一併印出「成本依比例 …」一行；`scripts/repair_park_ledger.py` 用
  `logs/park_trades.jsonl` 重放重算（預設 dry-run、`--apply` 先備份＋追加 REPAIR 紀錄）。
  測試 `test/test_park_partial_release.py` 13 支（純函式／來源守門／重放／apply 備份／dry-run 不動檔）。
- `1.1.62`（2026-12-09）**盤中「每 N 分鐘一單位」的停損判定**（`core/bar_clock.py`、`core/live_stop.py`、
  `selfselect_trader.py`）＋回測的執行模型（`core/backtest_rules.py`、`scripts/backtest_plan2_monthly_3group.py`）。
  使用者原話：「當日之內可不可以改以每 10 分鐘或半小時為一單位，因為一日內的起伏也很大？」
  同一次對話裁定：**日K訊號不動**（仍只在 13:25–13:30 判定，與回測同口徑）、**不開現股當沖**（同日不可來回）、
  **不採購分K歷史**（玉山只給當天、FinMind 需訂閱）⇒ 只有「停損判定」與「進出成交時機」搬到盤中。
  `STOP_CHECK_WINDOW=close`（**預設**）＝與 v1.1.61 完全相同；設 `intraday` 才會 09:00–13:30 每
  `STOP_CHECK_MIN`（預設跟隨 `BAR_INTERVAL_MIN`＝10）分鐘判一次。決策順序在 `core/live_stop.decide_stop`：
  今天交易過（當沖防線）→ 無成本基礎 → 無報價 → 才比價格；`no_price` 不會被當成「跌到 0」。
  實盤停損賣出的撤單重送改用盤中時窗（`intraday_trade_window`），否則 10:0x 的停損拿不到「取消＋重送」。
  回測新增 `EXEC_MODEL=close|next_open|ladder`、`STOP_INTRADAY`（日K OHLC 近似盤中路徑，已知偏差寫在
  `core/backtest_rules.py`）；`results/*` 檔名帶 `_exec*`／`_stop*` 以免互相覆蓋。
  觀測：每 bucket 把現價寫進 `logs/intraday_buckets.jsonl`（`INTRADAY_SNAPSHOT=1`，純觀測、不下單）。
  知識：`cairn/bar-timeframe.md`。
- `1.1.61`（2026-12-04）**停泊對帳的同日誤報修正**（`core/park_asset.py`＋`selfselect_trader.py`）。
  12/04 實況：B 閘門延後一天後，13:25 停泊買進 0050 **2,000 股 @96.45**（整股對齊 2,068→2,000，全額成交，
  `transactions qty=2000`、`inventories qty_bm=2000`），帳本 780+2,000=**2,780 股**。
  13:45 停泊對帳卻發了 `broker_mismatch` TG 告警：「帳本 2,780 ≠ 券商庫存 2,000（差 +780）」——
  **這是誤報**：`get_inventories()` 只回**當日未交割**部位，780 股舊部位根本不在回傳裡，
  而舊邏輯「當日有成交 ⇒ 庫存可信」把 API 限制當成證據。
  修法：`check_position()` 多收 `today`，用新增的 `today_net_shares()` 算出當日停泊淨量；
  差額若剛好等於「庫存只看得到今天」（`broker ∈ {淨量, |淨量|, max(0, 淨量)}`）⇒ 降級成
  `broker_unverified`（只寫 log、不告警，訊息寫明「當日成交淨額 N 股 ⇒ 庫存只列當日未交割那一段」）；
  差額解釋不了 ⇒ 仍 `broker_mismatch` 告警（真正的缺口不能被這條規則吃掉）。
  沒傳 `today` 時維持舊語意（呼叫端忘了傳不會靜默放行）。測試 `test/test_park_reconcile.py` 23 支
  （+6：同日買／同日賣的庫存口徑、解釋不了的差額仍告警、沒傳 today 的舊行為、`today_net_shares` 正負號）。
- `1.1.60`（2026-12-04）**券商回報延遲的重查**（`core/live_utils.py`、`data/esun_provider.py`）。
  12/03 撤單路徑第一次實戰：2603 送 771 股零股賣單，下單後幾秒內 `resolve_fill()` 回 `None`
  ⇒ 企圖撤單，但 `get_order_results()` 也還沒那筆 ⇒ 判「取消未確認」、記一筆待對帳；
  下一圈對帳才看到**全額成交 771 股**（`inventories qty_sm=771`、收盤對帳「調整 0 筆」）。
  結果正確（沒重送、帳本乾淨），但白繞一圈。修法：① `settle_unfilled_sell()` 在判定「成交不足」前先
  `recheck_fill()`（重查 `SELL_FILL_RECHECK_TRIES`=3 次、每次間隔 1.5 秒）⇒ 今天這筆重查一次就會直接看到成交，
  連撤單都不必嘗試；② `cancel_remaining()` 在委託明細找不到那筆時，等 `CANCEL_LOOKUP_RETRY_SEC`=1.5 秒再查一次，
  仍找不到才放棄；「找到了但 `celable≠1`」另外回報成「已不可取消（多半已成交）」，訊息不再混在一起。
  最壞多花約 4.5 秒，仍在 13:25–13:30 的 5 分鐘窗口內；旋鈕設 0 ＝回到 v1.1.59 行為。
  測試：`test/test_exit_cancel_resend.py` 29 支（新增「重查看見成交就不撤單」「明細延遲重查一次」）。
- `1.1.59`（2026-12-03）**撤單真的能用了**：改用「查今日委託明細那一列」再撤（`data/esun_provider.py`）。
  盤中在模擬帳實測，抓到 v1.1.57／58 兩個讓撤單**永遠失敗**的原因：
  ① 欄位名是 **`ord_no`**，不是 `order_no`（舊碼 grep `order_no` ⇒ 永遠回 `no_order_id`）；
  ② `place_order()` 回報**不含 `ap_code`／`stock_no`**，把它當 `cancel_order(order_result)` 的參數會讓
     玉山核心在 `order_model.rs:126` panic（`KeyError('work_date')`）。
  ⇒ 新增 `order_results()`（今日委託明細，失敗回 `[]`）與 `_find_order_row()`：先用 `ord_no` 精確找，
  沒有 `ord_no` 時只在「同代號可取消委託剛好一張」才動（避免撤錯單）；`cancel_order(那一列)` 不帶參數＝
  取消全部餘量；成功要驗**回應內容**（`ret_code == "000000"` **且**事後 `celable != "1"`），
  任何一項不成立都回 `ok=False`（呼叫端就不重送）。
  **實測證據（2026-12-03 10:27–10:32，模擬帳）**：掛 1 股零股買單 → 委託明細拿到
  `{ord_no:"Z0040", work_date:"20261203", stock_no:"0050", ap_code:"5", org_qty:0.001, org_qty_share:1,
  celable:"1"}` → `cancel_order(那一列)` 回 `{"ret_code":"000000"}` → 事後 `celable:"2"`、`cel_qty_share:1`
  ⇒ **玉山模擬環境支援撤單**。另外發現模擬撮合**不看價格**（掛低於市價 5% 的買單照樣成交），
  所以探針可能出現「還沒撤就成交」，那是環境行為、不是程式錯誤。
  測試：`test/test_exit_cancel_resend.py` 26 支（改用真實 payload 形狀；新增委託明細查找、`ord_no`／
  `order_no` 相容、同代號多張不猜、事後仍 `celable=1` 不算成功、業務錯誤碼、查詢失敗降級）。
- `1.1.58`（2026-12-03）**取消功能的致命誤判修正**（`data/esun_provider.cancel_remaining()`）。
  發現方式：v1.1.57 上線後用**編造的 `order_no`** 實打一次取消（`scripts/probe_cancel.py --fake-cancel`，
  不建立任何委託），玉山編譯核心回 `PanicException: … KeyError('work_date')`（`order_model.rs:126` panic），
  而舊碼只寫 `except Exception` —— **`pyo3_runtime.PanicException` 不是 `Exception` 的子類**
  ⇒ 執行緒死掉、`raw` 留空，`cancel_remaining()` 卻回 `ok=True` ⇒ `settle_unfilled_sell()` 接著**重送**
  ⇒ 真錢上就是「該取消的單沒取消、又送了一張」＝賣超。
  修法：① worker 改接 `BaseException`（PanicException／KeyboardInterrupt 都會被記錄成失敗）；
  ② **回應為 `None` 不算成功**（沒有內容 ≠ 已取消）。測試 +2 支（`PanicException` 替身、空回應）。
  附帶確認（同一支探針）：玉山核心**確實會處理取消請求**（不是空殼），缺的是 `place_order` 回報裡的
  完整欄位（`work_date` 等）⇒ 真正的端到端驗證要盤中掛 1 股再撤（`probe_cancel.py --apply`）。
- `1.1.57`（2026-12-03）**賣單未成交餘量一律取消；確認取消後才用可成交價重送一次**。
  **交易行為變更**（`.env` 旋鈕全部有安全預設；`SELL_CANCEL_UNFILLED=0` 即回到 v1.1.56 行為）。
  起因（12/02）：2603 送 772 股零股賣單只成 1 股——限價掛在當時成交價、之後價格走低，
  **那張單整天留在市場上**（13:45 快照 `price_mkt=256` vs 送單價 `264.50`）。帳本當天已把沒賣掉的
  771 股加回，若那張活單之後成交，帳本與券商就再次分岔（12/02 的雙重補帳事故同源）。
  ① `data/esun_provider.py`：`place_order(..., price=None)` 可指定送單價（預設行為不變）；
  新增 `cancel_remaining(symbol, order_ret)` —— **只用 `sdk.cancel_order(order_result)` 不帶參數**
  （＝取消全部餘量），刻意避開 `cel_qty`／`cel_qty_share` 的「保留量」語意與零股 ×1000 的單位陷阱；
  缺 `order_no` 或 SDK 失敗一律回 `ok=False`（**不猜、不重送**）；獨立逾時 `CANCEL_TIMEOUT_SEC`（預設 10 秒）。
  ② `core/live_utils.py`：`settle_unfilled_sell()` ＝ 取消餘量 →（**券商確認取消後**）用
  `sell_limit_price(現價, SELL_RESEND_SLIP_PCT)` 重送**一次**；成交量以「當日累計」為準（成交回報優先、
  庫存 `qty_sm` 備援，兩者取 `max()` 不相加）；**取消成功但成交量仍查不到 ⇒ 不重送**（避免賣超）；
  取消後剩餘股數重算（第一版漏了這步，測試抓到會多賣已成交的部分）。
  ③ 三條賣出全部接線：策略賣出（含硬停損）、`park_release_all()`（0050 釋出）、
  `sell_with_fill_check()`（孤兒清倉）。待對帳只登記「重送那段仍查不到」的量。
  旋鈕：`SELL_CANCEL_UNFILLED=1`、`SELL_RESEND_SLIP_PCT=0.3`、`SELL_RESEND_MAX=1`（硬上限 1）、`CANCEL_TIMEOUT_SEC=10`。
  測試：`test/test_exit_cancel_resend.py` 21 支（取消＋重送成交、取消後量仍不明不重送、取消失敗不重送、
  足額成交不動用取消、窗口外不重送、庫存第二來源、累計量取 max、`place_order(price=…)`、
  provider 取消全部、原始碼守門「重送必須排在確認取消之後」）。
  ⚠️ 外部 SDK 行為未經實跑驗證 ⇒ 市場時段跑 `scripts/probe_cancel.py --apply`（預設 dry-run、
  只在模擬環境、只掛 1 股買單後立刻取消）確認 `place_order` 回報含 `order_no` 且取消可用。
- `1.1.56`（2026-12-02）**收盤對帳「雙重補帳」與記憶體漂移修正**（`core/broker_sync.py`＋`selfselect_trader.py`）。
  **帳務修正，交易行為不變**（還是在 13:45 只修帳、不下單）。
  事故（VM 12/02）：2603 送 772 股**零股**賣單，券商只成交 **1 股**（`qty_sm=1`、`transactions.qty=1`、`make=263`）。
  ① 13:2x `_reconcile_stock_pending()` 先把 771 股加回 holdings（771）；
  ② 13:45 `run_daily()` 又拿同一筆缺口再加一次 ⇒ **1,542 股幻影**（真值 771）；
  ③ 它只寫 `holdings.json`、沒同步記憶體 ⇒ `🚨 記憶體/磁碟漂移：2603 mem=771 disk=1542`，
  重啟後由磁碟版（錯的）勝出。當天 22:10 已用 `scripts/broker_shortfall_repair.py --snapshot … --apply` 修回
  （CSV SELL 772→1、holdings 1,542→771、分帳本 771）。
  修法：① `run_daily()` 改成「用 `rewrite_csv_text()` 把 CSV 成交股數改成券商實成量 → 以修正後 CSV 跑 FIFO
  重算受影響代號的 holdings 與 `stock_allocation`（原子寫入、CSV 先備份）」，**不再對現有 holdings 加減 delta**
  ⇒ 冪等（同一天再跑不會重複補）；CSV 沒有該代號買進列時（歷史人工建倉）退回舊 delta 語意
  （保守方向：寧可留住股票，也不要隔天重複建倉）。② 主程式把 `changed` 套回記憶體、分帳本重新載入，
  漂移警告消失；只有 CSV 被校正、持股未變時也發一則 TG（不再靜默）。
  測試：`test/test_broker_sync.py` 29 支（新增 6 支：12/02 情境不得重複補帳且冪等、沒跑當日對帳也能落到 FIFO、
  買進少成交預設不動／`apply_trim` 才動、券商查不到不動、CSV 備份、主程式記憶體同步守門）。
- `1.1.55`（2026-12-01）**「自選股自動選股」通知的 Telegram 400 修好**（純通知，交易行為完全不變）。
  背景（VM 12/01 log）：`⚠️ Telegram Markdown 被拒（400）⇒ 降級純文字：🤖 *自選股自動選股完成*…`
  ⇒ 每月 D1/D2 那 1–2 則選股通知掉格式。實測（用 `chat_id=0` 觀察 Telegram 的解析結果，不會真的送出）：
  `**粗體**`、`['2207']`、`` `.env` ``、`13:25–13:30` **都不會** 400 ⇒ 推翻 v1.1.39 註解「`**` 是 MarkdownV2
  語法會壞掉」的推論；**只有落單的 `_` 與落單的 `[` 會**（`keep_wait` → `can't parse entities`；
  `[abc` 會、`abc]` 不會）。
  根因：`_notify_text()` 把選股腳本 summary 原文塞進訊息（結尾就是 `（keep_wait 0.0%、合計 100.0%）`），
  而 `md_ok()` 只數整串奇偶 ⇒ `keep_wait` 那 1 個底線被 code span 內的 3 個
  （`` `VM_pick` ``／`` `VM_sync_env` ``）湊成偶數 ⇒ 閘門放行 ⇒ Telegram 仍 400 降級。
  ① `core/selfselect_scheduler.py::_notify_text()`：動態 body／picks／失敗原因一律過 `escape_md()`
  （`**` 改 `*`，legacy 只認單星號）；② `utils/telegram.py::md_ok()`：先剔除 code span 再數
  `*`／`_`／`` ` `` 奇偶，中括號改用**掃描**（每個未轉義的 `[` 都要有後續 `]`；多出來的 `]` 不算錯——
  舊的「數量相等」規則會把 `\\['2207']` 這種正確轉義判成壞訊息）。
  測試：`test/test_telegram_markdown_escape.py` +5 支（code span 內的底線不算、舊版放行的實例必須被抓、
  成功／失敗通知整則必須 `md_ok`）；`test/test_selfselect_scheduler.py` 成功案例加 `md_ok` 斷言。
- `1.1.54`（2026-11-26）**「從零重來」補清停泊帳與待對帳**（`scripts/reset_paper_trading.py` 的 `STATE_FILES`）。
  背景：模擬帳 11/09 起多次「送單全記、實際半成」累積出隱性槓桿（11/26 實測持股成本 617,555 ＋ 停泊 825,575
  ＝ 1,443,130 > 本金 100 萬，`cash_available` 永遠 0）；但 `STATE_FILES` 原本**沒有**停泊檔案
  ⇒ 跑完重置後 `park_position.json` 還留著 9,000 股、帳面照樣超額。現補上
  `park_position.json`／`park_trades.jsonl`／`park_plan.json`／`stock_pending.json`／`entry_attempts.json`。
  測試：`test/test_reset_paper_trading.py`（清單必須涵蓋停泊與待對帳）。
- `1.1.53`（2026-11-25）**自選股賣出也接「成交未確認 ⇒ 待對帳」佇列**（停泊那套推廣，v1.1.52 的延伸）。
  背景：策略賣出／硬停損與停泊走同一條 `resolve_fill()`；回 `None` 時帳本照送單股數記「全額賣出」，
  實際只成一部分 ⇒ `holdings` 與分帳本**多扣**、`fit_cash()` 的可用現金**高估**（真錢上會交割不足）。
  做法：① 新增 `core/stock_pending.py`（`logs/stock_pending.json` 佇列；`load/save/record`、
  `unverified_sell_value()`、`apply_deltas()`）；② 賣單記帳處：`action=='SELL'` 且 `_filled is None`
  ⇒ 記一筆待對帳並印 `🧾 … 賣出成交未確認 ⇒ 已記錄待對帳`；③ `fit_cash()` 把「停泊＋自選股」未確認的
  賣出金額一起扣掉；④ 新增 `_reconcile_stock_pending()`：下單窗口內、策略迴圈**之前**收斂——
  **當天**用即時庫存 `qty_sm`、**隔天**用快照 `transactions`，把沒賣掉的股數與成本加回 `holdings`／分帳本，
  並發 TG；`performance.csv` 那列仍留原值（隔天由 `core.broker_sync`／`broker_shortfall_repair` 正式修）。
  測試：`test/test_stock_pending.py` 11 支。
- `1.1.52`（2026-11-25）**停泊當日即時對帳 ＋ 未確認回款不得計入可用現金**（真錢風險修正）。
  背景（11/25 事故的延伸）：C 釋出 6,000 股只成交 1,000，帳本當天記全額 ⇒ `cash_available()` 把 541,800
  的回款算成現金（實際只進 90,081）⇒ 同一天若有股票買訊，真錢上是**交割款不足（違約）**。
  ① `park_asset.unverified_sell_value()`：`pending_verifies` 裡未確認的 SELL 金額合計；
  `cash_available(..., unverified_proceeds=…)` 直接扣掉 ⇒ `fit_cash()`（所有買單）與停泊自己的現金估算都保守。
  ② **當日即時對帳**：`_reconcile_park_pending()` 對「pending 日期＝今天」的項目，先用券商**即時庫存**
  （`qty_bm`／`qty_sm`）修正（不必等 13:45 快照）；此時**不傳 snapshot**（空快照會被判成 0 股成交）。
  ③ C 閘門：**今天已釋出過就不再重送**（部分成交後每 60 秒重送會洗版；剩餘股數隔天由 pending 收斂加回後再賣）。
  測試：`test/test_park_same_day.py` 11 支（未確認回款、佇列相容、即時庫存部分／全額、盤面缺該檔仍等、
  `fit_cash`／停泊現金／C 閘門的原始碼守門）。
- `1.1.51`（2026-11-25）**停泊閘門三個缺陷修正**（v1.1.48 的即時閘門實戰第一天就踩到）。**交易行為變更。**
  11/25 實況（VM log）：13:25 C 釋出 6,000 股 0050 @ 90.30（券商**只成 1,000**）⇒ 13:26–13:30 每圈印
  `停泊待對帳` ＋`依 A 留現金`（各 5 次）⇒ **13:30 突然買回 4,000 股 @ 90.30**（同價來回、白付費稅約 1,800）。
  ① **未知不得動作**：`is_above_ma200_live()` 取不到即時指數時，舊版退回**昨收**（11/24 的 40,1xx 在年線上）
  把 38,090<39,092 的判斷翻成「可停泊」；改為回 `None`＝未知，A/C 都**不動作**（C 只在明確 `False` 才釋出、
  A 只在明確 `True` 才放行）；並讓 `index_now()` 失敗時優先用**當天稍早的即時值**（≤30 分），不拿昨收當今天。
  ② **當日已釋出 ⇒ 當天不買回**（`park_asset.released_today()`）：B 閘門的擴充，直接堵住同價來回 churn。
  ③ **待對帳改佇列**（`pending_verifies: [...]`，舊單一欄位相容）：11/25 先 SELL 6,000、後 BUY 4,000，
  買進那筆把賣出的待對帳**蓋掉** ⇒ 少對 5,000 股。另修 `_park_notice_once()`（**多槽**去重）——
  `should_emit_idle_notice()` 是單槽，兩個 key 交替會互相踩掉、每圈重印（11/25 的 5 重複行就是這樣）。
  ⚠️ 真錢風險（未修，已記 LOG）：C 釋出若只部分成交，帳本當天仍記全額賣出 ⇒ `cash_available` 高估，
  當天若有股票買訊可能**交割款不足**。目前靠 ② 的「當日不買回」緩解，長期要靠當日即時對帳。
  測試：`test_park_gates.py`＋`test_park_pending_verify.py`＋`test_market_filter_live.py`（共 123 支）。
- `1.1.50`（2026-11-24）**breakout 出場確認旋鈕**（`BREAKOUT_CONFIRM_DAYS`／`BREAKOUT_MA_CONFIRM`，
  **預設 0／關閉 ⇒ 行為與 v1.1.49 完全相同**，換版本身不動任何部位）。
  起因：2603 於 11/20 依規則出場（236.00 跌破 20 日低點 236.50、−14.9%），之後 11/23 收 241、11/24 收 257
  ⇒ 使用者問「單日跌破就出」是不是太急，要求回測兩個變體：
  ① `BREAKOUT_CONFIRM_DAYS=2`：**連續 2 日**收盤都在各自前 20 日低點之下才賣（第 2 天才出場）。
  ② `BREAKOUT_MA_CONFIRM=1`：跌破前低**且**收盤 < MA20 才賣。
  實作：`strategies/breakout.py` 內以 `.env` 旋鈕讀取（呼叫時讀 ⇒ 熱重載有效），回測與實盤共用同一支。
  **回測結果（2022-01-01~2026-10-23、A+C 停泊口徑）**：變體 2 **逐位等於基準**（數學上是 no-op：
  收盤 < 前 20 日最低 ⇒ 必然 < MA20）；變體 1 總報酬 **+283.11% → +303.58%**、夏普 **1.30 → 1.35**、
  MDD −22.82% → −22.98%（幾乎不變）。要啟用只需在 `.env` 設 `BREAKOUT_CONFIRM_DAYS=2`（不需再改程式）。
  測試：`test/test_breakout_exit_confirm.py` 7 支（基準／連 2 日／非連續不觸發／不早於基準／壞值回基準／
  MA 確認等價性／truthy 字串）；`caliber_tag` 加 `_bo2`／`_boma` 後綴避免覆蓋。
  ⚠️ 同日補：`scripts/walk_forward.py` 的快取鍵 `_CACHE_KNOBS` 加入 `PARK_MA200`／`BREAKOUT_CONFIRM_DAYS`／
  `BREAKOUT_MA_CONFIRM`（否則兩個完整口徑會撞同一個快取檔、沿用舊結果——2026-10-31 `Z_OVERHEAT` 踩過同一個坑）。
  注意：這會讓既有 `results/walk_forward/cache/` 全部失效（檔名帶旋鈕值），下次 WF 一定重跑。
- `1.1.49`（2026-11-24）**停泊即時閘門的診斷行每天只印一次**（純診斷，交易行為與 v1.1.48 相同）。
  背景：`is_above_ma200_live()` 在 13:25–13:30 每圈會被呼叫兩次（C 閘門＋A 閘門），
  每次都會印一行 `📈 大盤過濾（停泊·即時）…` ⇒ 一天累積 10 行以上重複（與 v1.1.43 修的
  `🅿️ 停泊額度 …` 洗版同一類）。做法：`_log_live_once()` 每天第一次才印（跨日重置、重啟最多多一次）。
  測試：`test/test_market_filter_live.py` +2 支（同一天只印一次、跨日會再印）。
- `1.1.48`（2026-11-24）**停泊閘門改用當日即時指數**（使用者裁定）。**這是交易行為的變更。**
  背景：A/C 原本跟自選股買進共用 `is_above_ma200()`（TWSE FMTQIK 的**前一日收盤**，當日列要收盤後才有）
  ⇒ 跳空日會慢一天。2026-11-24 實例：台股 +9.0%、0050 漲停 95.70，但 13:25 的 A/C 只看到 11/23 收盤
  36,811（< MA200 38,984）⇒ 會把停泊賣在漲停、隔天再買回（來回成本 + 追高）。
  做法：`core.market_filter` 新增 `index_now()`（TWSE MIS 即時加權指數 `t00`，60 秒 TTL）與
  `is_above_ma200_live()`（**日K MA200 × 即時指數**）；`selfselect_trader._park_market_ok()` 改用它
  ⇒ A/C 兩個閘門同時生效。日K 序列與 MA200 按日快取（`self._df`／`_df_date`，原本每次重抓 15 次 TWSE）。
  取不到即時指數（MIS 掛掉／非交易時段）⇒ **退回日K收盤**（＝舊行為），不擋停泊。
  **刻意不動**：自選股買進仍走 `is_above_ma200()`（日K、與回測同口徑）；回測無法用即時指數
  ⇒ 實盤/回測在「停泊閘門用哪個價」上分岔，這條落差已記進 `cairn/selection-mix-and-parking.md`。
  測試：`test/test_market_filter_live.py` 8 支（跳空日不賣、即時在線下照擋、即時取不到退回日K、
  資料不足不擋、日K版行為不變、TTL 快取、trader 只用即時版於停泊）。
- `1.1.47`（2026-11-23）**停泊收斂語意修正**：快照檔存在且沒有錯誤時，**空紀錄＝這筆真的沒成交**。
  背景（v1.1.46 上線後推演出來的洞）：11/23 的券商快照 `transactions／inventories／settlements` 全空，
  而 v1.1.46 的 `reconcile_pending()` 在「查不到成交」時只會 `keep`（明天再試）⇒ 若隔天快照又是空的（模擬環境常態：
  11/10–11/19、11/23 全空），帳本會一直停在「賣出後記 0」的錯數字，5 天後 `expire` 就永久錯下去——跟 11/23 的事故同一形狀。
  修法：`reconcile_pending(..., snapshot=)` 新增快照本身；**檔案存在且 `errors` 為空、`ok` 不為 False`
  ⇒ 沒有該檔成交紀錄就當「0 股成交」，賣出把股數與成本加回、買進扣掉（即把 11/23 的人工修帳自動化）；
  只有「快照檔還沒產生」或「快照本身有 API 錯誤」才 `keep` 等明天。`expire` 同時發一則 TG（原本只有 log）。
  測試：`test/test_park_pending_verify.py` 25 支（新增 5 支：空快照＝沒成交／快照有錯仍等／無快照仍等／
  真實 11/23 快照形狀／trader 傳 snapshot 與 expire 發 TG）。
- `1.1.46`（2026-11-23）**停泊「成交未確認」改成隔天用券商快照收斂**＋**庫存口徑改用成交量**。
  背景（VM 11/23 部署 v1.1.45 當天）：C 閘門在 13:26 送出 `sell 0050 4,000 股 @ 87.20`，
  但 11/23 的券商快照 `transactions／inventories／settlements` 全空 ⇒ **實際 0 成交**，
  而帳本照「查不到成交 ⇒ 依送單股數記帳」把停泊帳歸零；回頭對快照才發現這不是第一次：
  **11/09 停泊釋出送 4,000 只成交 1,000**（`qty_sm=1000`）、**11/20 停泊買進送 2,000 只成交 1,000**
  （`qty_bm=1000`）⇒ 帳本 0 股 vs 券商實際約 **6,000 股**（成本 557,250、均價 92.875）。
  ① 送單當下仍依送單股數記帳（否則下一圈會重複下單），但把動作寫進 `park_position.json` 的
  `pending_verify`（act／shares／price／avg／date）——`load_state()` 同步保留（原本會丟掉這個鍵）。
  ② 下一個下單窗口先跑 `_reconcile_park_pending()`：讀當天落地的 `logs/broker_snapshot_<date>.json`，
  先看 `transactions`（成交回報）、沒有才看 `inventories.qty_bm`／`qty_sm` ⇒ 有成交量就修正帳本
  （賣：把沒賣掉的股數與成本加回；買：扣掉沒成交的股數與成本），並在 `park_trades.jsonl` 留一筆 `REPAIR`；
  查不到就明天再試，連續 5 天沒有才放棄（**不得**因為「查不到」把帳本歸零）。
  ③ `broker_holding_qty()`／`scripts/reconcile_broker_books.parse_inventories()` 的股數改**優先取 `qty_bm`**
  （成交量），沒有才退回 `qty_b`（委託量）→ `cost_qty`：11/20 那句「券商 2,000 股」實際只有 1,000。
  ⚠️ 真錢上線前要在真實券商資料上確認 `qty_b`／`qty_bm` 語意（已列開放問題）。
  測試：`test/test_park_pending_verify.py` 18 支（賣出部分／零成交、買進部分成交、快照無資料 keep、
  5 天 expire、壞 pending、`load_state` 保留、`qty_bm` 口徑、trader 接線）。
- `1.1.45`（2026-11-23）**停泊兩道閘門「A+B」**（使用者裁定）。**這是交易行為的變更，不是純診斷。**
  背景（11/20 實況）：13:25–13:30 breakout 把 2603 認賠出場（909 股 @ 236.00、−14.9%）後，
  **同一圈的停泊就把回款買成 0050**（2,000 股 @ 84.40 ≈ 16.9 萬）——當時大盤正在崩跌，
  等於「賣在低點、立刻全押另一檔也在跌的 ETF」；停泊帳本身已 −7.2%，這筆還是「越跌越買」。
  做法：① **A**：停泊前先問大盤年線（沿用 `core.market_filter.is_above_ma200()`，加權指數 MA200）
  ⇒ 跌破年線**不買 0050、留現金**；旋鈕 `PARK_MARKET_FILTER`（預設開、`false` 關閉）。
  ② **B**：當天只要有一筆**自選股賣出成交**（策略賣訊／硬停損／孤兒清倉；停泊釋出不算）
  ⇒ **當天不再停泊**，回款留現金，到**下一個交易日的下單窗口**才重新評估（仍要過 A）。
  判斷來源是 `performance.csv`（行程重啟也不會忘記今天賣過）。
  ③ **C**（同日追加，使用者裁定「大盤破年線就釋出停泊部位」）：跌破年線且**手上還有停泊部位**
  ⇒ 依 `park_release_all()` **全數賣出變現**、留現金；與 A 共用同一個旋鈕，且排在「名單已建倉完成」
  檢查**之前**（名單沒建倉也該先變現）。釋出失敗會寫 `last_park_ts` 冷卻 5 分鐘（不每圈重送）。
  ④ A/B 閘門在「名單已建倉完成」之後、算 idle 之前；命中就 `return 0.0`（不是只印訊息）；
  SKIP 訊息每天每檔只印一次（同 v1.1.43 去重機制），`logs/park_plan.json` 多一個 `gate` 欄位
  （`market`／`sold`），收盤報告沿用既有 `reason` 顯示。
  ⑤ `core.market_filter` 的結果**按日快取**（`self.cache`／`self.cache_date` 原本是死碼）——
  A/C 每圈問一次，不快取一天多出近百次 TWSE 請求。
  ⑥ 回測對齊：`scripts/backtest_plan2_monthly_3group.py` 新增 `PARK_MA200=1`（預設 0＝舊行為不變）——
  只在加權指數 > MA200 時停泊（＝A＋C 的回測版；回測本來就是「昨日閒置金額」起算，賣出回款天生隔日才停泊，
  與實盤 B 同向且更保守）。`caliber_tag()` 加 `_parkma200` 後綴，結果檔不會互相覆蓋。
  測試：`test/test_park_gates.py`（純函式＋`park_idle_if_due` 原始碼不變式 21 支）。
- `1.1.44`（2026-11-20）**實盤硬停損**（`STOP_LOSS_PCT`，0＝停用）。**這是交易規則的變更，不是純診斷。**
  背景（2026-11-18 追零成交時撞到）：`core.backtest_rules.stop_hit()` 從 09-16 就存在，但**只有回測在用**，
  實盤一處都沒引用 ⇒ 2408 608 股 @ 411、11/18 收 325（−21%）、11/20 開盤 276.50（−32.7%／約 −82k），
  而鎖定的 Bollinger 反轉只在「收盤 > 上軌 且 RSI > 70」給賣訊 ⇒ 一路陰跌**結構上永遠不會出場**。
  做法：① 主迴圈在「策略訊號之後、下單之前」加一段停損判定——`現價 ≤ 均價 ×(1−pct%)` ⇒ `signal=-1`、
  **全數出場**；均價取分帳本 `total_buy_cost ÷ total_buy_shares`（與賣出算 `avg_cost` 同一來源）。
  ② **只在 13:25–13:30 下單窗口**判定（keep_wait 也一樣）⇒ 與回測「當日收盤判定、收盤價成交」同口徑。
  ③ 判定與旋鈕**直接共用回測的 `stop_hit()`／`stop_loss_env()`**（同一組語意，不再寫第二套）。
  ④ `PROFIT_MARGIN`（防 churn、省手續費）以 `_stop_exit` 放行——那個門檻不是風控，擋住停損就等於沒停損。
  ⑤ log 印 `🛑 … 觸發硬停損 −10%`、TG 每日每檔一次；`_stop_notified` 去重。
  **安全預設**：`STOP_LOSS_PCT` 未設／0 ⇒ 行為與 v1.1.43 完全相同（換版本身不動任何倉位）；
  要啟用需在 `.env` 設定並重啟（`.env` 不隨 `deploy_source.sh` 同步）。
  測試：`test/test_live_stop_loss.py` 17 支（旋鈕語意、均價口徑、只在窗口、全出場、穿過 PROFIT_MARGIN、去重、env 文件）。
- `1.1.43`（2026-11-18）**停泊「額度≠現金」診斷行改成每天每檔只印一次**（純診斷，交易行為不變）。
  背景（VM 11/17、11/18 原文）：13:25–13:30 是每 60 秒一圈，現金不足時每圈都印一次
  `🅿️ 停泊額度 22,832 受限於可用現金 0（額度≠現金）`（兩天分別 5／6 行同字）⇒ 真正的事件被擠出
  `docker logs --tail 50`；而且 SKIP 不寫 `last_park_ts`（刻意）⇒ 每圈都會重新走到那段。
  做法：套用既有的 `core.live_utils.should_emit_idle_notice()` 去重（與「💤 非交易時段」同一機制），
  key＝`park_cash_short:{代號}:{YYYY-MM-DD}` ⇒ **每天每檔第一圈印一次、跨日再印**；`idle` 仍照舊封頂為現金。
  行程重啟後記憶歸零、最多多印一行（可接受，不需落檔）。測試：`test_park_no_duplicate.py`
  新增 `TestParkCashShortNotice` 2 支（print 必須被去重包住、key 必須含日期）。
- `1.1.40`（2026-11-09）**停泊損益與合計口徑進報告**。
  背景（VM 原文，2026-11-11 收盤）：報告寫「未實現損益 −26,620」，但那是**只有持股**；
  停泊 0050（成本 195,200、現價 103.20、市值 206,400）自己有 **+11,200（+5.74%）**，
  合計其實是 **−15,420**。停泊佔資產 20% 卻沒有自己的損益數字，看報告的人得自己按計算機。
  做法：① `core/park_asset.format_position()` 在「現價/市值」後接上「損益 +11,200（+5.74%）」
  （放在外層括號之後，避免嵌套括號；持倉報告與每日停泊狀態 TG 共用同一行）；
  ② 持倉報告尾端新增合計區塊：
  `總資產(持股+停泊): NT$1,027,420` / `合計未實現損益: -15,420（持股 -26,620｜停泊 +11,200）`
  （沒有停泊部位、或取不到停泊報價時不印，避免噪音與半截數字）。
  口徑提醒：這是**新的 D 口徑**（人眼總覽用）；`core/drawdown_guard.compute_equity()` 的 A 口徑
  與 B／C 都**不含停泊**（停泊交易不進 `performance.csv`，`compute_equity` 把停泊成本視為現金）
  ⇒ D 與 A/B/C 的差額就是停泊未實現損益。已寫進 `cairn/total-assets-reconciliation.md`。
  測試：`test_park_asset.py`（損益字串、虧損方向、禁止嵌套括號）、
  `test_telegram_markdown_escape.py`（停泊行損益、合計兩行、整則仍需通過 `md_ok`）。
- `1.1.42`（2026-11-16）**報價備援：玉山取不到價就抓 TWSE MIS**。
  背景：v1.1.41 只讓 log 說得出「有沒有恢復」，救不回那一分鐘的值；使用者裁定直接做備援。
  做法：`get_current_price()` 在**玉山全部失敗**時（兩次逾時／其他錯誤／有回應但沒有 `lastPrice`）
  改呼 `core.inst_data.fetch_intraday_quotes(..., allow_prev_close=False)`，成功就回 MIS 的
  **當日最後成交價**並印 `🩹 2408 玉山取價失敗（逾時／斷線）⇒ 改用 TWSE MIS 備援價 377.00`
  （拿不到成交價時改用成形價，見本版最後一條）。
  - ⚠️ **只用當日有成交的價**（`z`）：MIS 只剩昨收（`y`）時不用——把昨收當今天價格會讓停泊／買進
    股數用錯價，比回 0 更糟。（`fetch_intraday_quotes` 新增 `allow_prev_close`，預設 `True` ＝
    報告／儀表板行為不變；解析抽成純函式 `_parse_mis_quotes` 供測試。）
  - MIS 也拿不到 ⇒ 回 `0.0`，**行為與 v1.1.41 完全相同**；任何例外都吞掉不外拋。
  - 只在失敗路徑才打網路（玉山正常時 MIS 一次都不呼叫）；備援上限 3 秒（本體已卡 16 秒）。
  - 旋鈕：`.env` 的 `ESUN_MIS_QUOTE_FALLBACK=0` 可整支關掉（預設開）。
  - **2026-11-17 追加：取價順序改為 `z` → 成形價（最佳買賣價中價）→ 不給**（仍**永不退昨收**）。
    理由（實測）：MIS 的 `z` 只在「剛好有撮合到」的 snapshot 才有——隨機抽 12 檔只有 3 檔有值，
    **2615／2609／2603 連測 8 次（24 秒）一次都沒有** `z`（同批 2408 是 8/8 都有），
    而五檔 `b`／`a` 12/12 都有值 ⇒ 只認 `z` 的備援對那三檔等於不存在（只對 2408 有效）。
    成形價印 `🩹 2615 玉山取價失敗（…）⇒ 改用 TWSE MIS 成形價 109.25（該檔此刻無成交價，取最佳買賣價中價）`，
    與「備援價」（真成交價）分開標示；回傳多一個 `source` 欄位（`last`／`bid_ask_mid`／`prev_close`）。
  - **2026-11-17 追加（診斷，使用者裁定）：①「⚠️ 之後重試就成功」也要印 `✅ 恢復`；②診斷行加台北時間前綴。**
    ① 原本只記「兩次都失敗（❌）」⇒ 最常見的形狀（09:00 首圈逾時一次、重試即成功）**一句 ✅ 都不會印**，
    在 VM 上只能靠「沒有 ❌」反推（11/17 09:00:12／09:00:24 就是這樣）。現在**中途逾時也記**進
    `_quote_missing`，重試成功時印 `[09:00:16] ✅ 2615 報價已恢復（109.50，缺價 4 秒）`。
    ② 容器時區是 UTC，`docker logs -t` 是 `01:00:12Z` ⇒ 貼出來的 log 永遠像「啟動就出事」，
    每次都得回頭換算。現在 `⚠️`／`❌`／`🩹`／`✅` 四種報價診斷行都帶 `[HH:MM:SS]`（**台北 UTC+8**，
    `_tpe_ts()`）；其餘 log 不動。
  測試：新檔 `test/test_quote_mis_fallback.py` 14 支（逾時→備援、成形價、單邊掛價、MIS 也沒有→仍回 0、
  MIS 例外被吞、玉山正常不呼叫 MIS、沒有 `lastPrice` 也救、旋鈕可關、`z`／成形價／`y` 不可混用、
  11/17 真實 payload 形狀）；`test_close_window_timeout.py` 加 4 支（重試成功印恢復、時區＝UTC+8、
  ⚠️/❌/✅ 三種行都有前綴）；`preflight_deploy.sh` 全綠。
- `1.1.41`（2026-11-16）**報價「缺價 → 恢復」印一行**（純診斷：交易行為、逾時/重試預設值全部不變）。
  背景（VM 查 2408，使用者問「只是第一次逾時，後面還有查到嗎？」）：2408 每天 09:00 開盤首圈逾時一次
  （8+8 秒換 `px=0`）、下一圈恢復；但**成功的報價完全不落紀錄**，只能靠「沒有第二筆 ⚠️」反推，
  而 `get_current_price` 還有兩條**靜默回 0** 的路徑（`_ensure_available()` 為 False、回應沒有 `lastPrice`）
  ⇒ 沒有人能回答「後來到底查到沒有」。
  做法：`data/esun_provider` 新增模組級 `_quote_missing`（`quote_missing_snapshot()` 供診斷）；
  取價**確定失敗**時記住第一次失敗時間，同一檔下次拿到**正價格**時印
  `✅ 2408 報價已恢復（377.00，缺價 68 秒）` 並清除。只在恢復時輸出（正常盤零輸出、不洗版）；
  回 0（沒有 `lastPrice`）**不算**恢復。測試：`test_close_window_timeout.py` 新增
  `QuoteRecoveryNoticeTest` 5 支（該檔 22 支全綠）。
- `1.1.39`（2026-11-09）**通知顯示修正**（v1.1.38 轉義後才看得出來的問題）。
  實測 Telegram 原文：`📈 監控中: 2408auto, 2615auto…`（方括號不見了）、停泊區塊
  `目標 NT$0（不足最低門檻 … 或取不到報價 @ 97.45）`（報價明明有）、`實際停泊：**無**`（星號直接露出來）。
  三件事：
  ① **方括號會被 legacy Markdown 吃掉**（`[auto]` 是連結語法）⇒ 啟動清單改用括號 `2408(auto)`；
  ② `format_plan_vs_actual()`：現金上限為 **0** 時也要印（舊版 `if cash:` 把它藏起來，只剩
     「額度 19,980 ⇒ 目標 0」要人猜）；目標 0 的原因改成依序判斷「取不到報價／低於門檻／現金已用盡／
     算不出張數」；`**無**`／`**送單未成交**` 改成 legacy 合法的 `*無*`（`**` 是 MarkdownV2，會顯示字面星號）；
     失敗原因在**這裡**轉義（`escape_md`），`*粗體*` 保留 ⇒ 呼叫端不再整行轉義（否則 `\*無\*`）。
  ③ 持倉報告：停泊代號也納入報價抓取（`0050 2,000 股 @ 均價 97.60（現價 97.45，市值 NT$194,900）`）；
     「現有資本(可買股)」在有停泊部位時註明「（含停泊部位賣出後可動用）」——它與停泊區塊的
     「可用金額」是兩個不同問題（一個是買股前會先賣停泊、一個是不能把錢再押進停泊）。
  測試：`test_telegram_markdown_escape.py` 22 支（新增：停泊行有現價/市值、現金上限 0 可見、
  `*無*` 未被二次轉義、可買股註記、啟動清單不得用方括號）；`test_park_asset.py` 新增
  「現金上限 0 要印」「目標 0 的原因要說對」「原因要轉義」三支。
- `1.1.38`（2026-11-09）**Telegram legacy Markdown 動態內容轉義**——治好「Markdown 降級為純文字」。
  背景：`send_telegram_message()` 優先送 `parse_mode="Markdown"`，訊息裡只要有一個**落單**的
  `_`／`*`／`` ` ``／`[`，Telegram 就回 400 `can't parse entities` ⇒ 降級純文字，使用者看到的是
  「格式掉了」。本專案的策略名稱就是底線（`keep_wait`／`ma_cross`），加上券商狀態 `broker_mismatch`、
  對帳 `note`、例外字串、指令 `reconcile_broker_books.py` ⇒ **每天至少一則**（`啟動持倉報告` 是常客）。
  做法：① `utils/telegram.escape_md()` 轉義**動態內容**（訊息本身的 `*粗體*` 留在外面）；
  ② 靜態字面裡的底線直接寫 `keep\_wait`（raw f-string）；③ 全庫五個發送面的動態值都套上——
  `selfselect_trader`（17 處：啟動清單、停泊、風險、對帳、未知訂單…）、`core/live_notifications`
  （持倉報告的策略標籤／停泊行／日報明細）、`core/live_capital`、`utils/telegram.send_trade_alert`、
  `data/esun_provider`（維護中告警，該處沒有降級重送 ⇒ 壞了就整則發不出去）。
  ④ `md_ok()` 送出前粗檢標記是否成對，不成對就**直接發純文字並印出肇因**（省一次 400 往返，
  也讓「哪一則壞了」有名字）。
  測試：`test/test_telegram_markdown_escape.py`（16 支：escape 規則、md_ok、送出閘門、
  `keep_wait`／`auto→ma_cross` 的持倉報告必須通過、五個發送面的原始碼守門）。
- `1.1.37`（2026-11-09）**買單加上「現金」上限（`fit_cash()`）**——補完「額度≠現金」。
  背景：2026-11-05 的缺陷四修法（`core.park_asset.cash_available()`）**只接到停泊一條路徑**；
  策略買進／資金加碼／買入補足比的是 `check_monthly_budget`（月度預算）與 `check_stock_cap`
  （單檔 `alloc × 本金`）——**兩者都是額度**。2026-11-09 當天就出現實例：停泊釋出 0050（約 NT$390,400）
  → 買 2609（NT$229,200）→ 現金見底；若同一天 2603 也給買訊，那筆 NT$250,000 的買單照樣會過額度檢查，
  卻沒有現金交割。
  做法：新增 `fit_cash(symbol, qty, px)`（`place_buy()` 旁邊），可用現金 ＝ 本金 − 分帳本持股成本，
  **停泊部位計入可動用**（`place_buy()` 下單前一定先賣掉它；`already_parked_cost=0.0`），
  再由共用的 `fit_buy_qty()` 依整股規則對齊並降張。三條買單路徑（策略／加碼／補足）在 `place_buy()` 之前一律先過它；
  被砍時印 `💰 … 買單受限於可用現金`。**估算失敗時不套用上限**（寧可照原計畫，也不要因一個估價例外讓整排買單消失）。
  停泊本身不用它（停泊的現金上限已經是 `min(額度, 現金)`）。
  測試：`test/test_cash_cap_guard.py`（9 支：現金 0 全擋、當天 1,561→1,000、4 檔 × 25 萬額度但本金 50 萬
  ⇒ 第 3 檔被現金擋下、三條路徑的下單前順序守門、「估算失敗不得回 0」守門）。
- `1.1.36`（2026-11-09）**整股（board lot）規則收斂成單一出處 `core/lots.py`，買賣單送單前一律先對齊**。
  背景（VM 事故，2026-11-09 13:25 停泊）：現金上限 NT$152,360、0050 @97.60 ⇒ 計畫 1,561 股（NT$152,354，貼齊上限），
  券商的整股規則是「餘數 ≥500 進位」⇒ 實際送出 2,000 股、實付 **NT$195,200，超支 NT$42,840（+28%）**；
  日誌只印了「記帳股數依實際送單：1561 → 2000（差 -439 股）」，沒有任何東西擋下來。
  根因：同一條規則原本只寫在 `data/esun_provider.place_order()` 裡，上層 sizing 完全不知道 ⇒
  買進方向的「進位」＝多花錢，`core/park_asset.cash_available()` 刻意保守（賣出回款不加回）的前提被打穿。
  做法：新增 `core/lots.py`（`board_lot_qty()` 規則本身、`fit_buy_qty()` 對齊後金額不得超過上限、
  `sell_lot_qty()` 對齊後不得超過持有），provider 改呼叫它（並印出**原始**股數，舊版印進位後的數字會誤導）；
  停泊買進／停泊釋出／策略買進／策略賣出／孤兒清倉五條路徑都先對齊，`check_monthly_budget`／`check_stock_cap`
  因此看到的是真正會花掉的金額。這是 2026-11-06 那次（記「帳」：`reconcile_order_qty`）的鏡像——
  那次修帳本，這次修錢；兩者互補（對齊＝預防、reconcile＝事後校正）。
  測試：`test/test_board_lot_guard.py`（18 支，含 1,561→1,000 事故回歸、「五條路徑對齊順序」與
  「provider 不得再自己實作一份規則」守門）。
- `1.1.35`（2026-11-06）**停泊帳納入每日對帳**（`core/park_asset.check_position()` ＋ 收盤區塊）。
  背景：1.1.34 修掉了「記帳股數用計畫值」的 5 條路徑，但那筆 122 股幻影之所以能存在，
  根因是**停泊帳完全沒有自動對帳**——停泊交易寫 `logs/park_trades.jsonl`、不在 `performance.csv`
  ⇒ `reconcile_broker_books`／`broker_shortfall_repair` 都看不到它。
  做法：收盤後做三重比對（**帳本** `park_position.json` × **稽核檔重播** `ΣBUY−ΣSELL`，`REPAIR` 視為覆寫 ×
  **券商庫存** `broker_holding_qty()`），四種判定 `ok`／`ledger_mismatch`（帳本≠重播＝我們自己的帳壞了）／
  `broker_mismatch`（帳本≠券商且**當日有停泊成交**）／`broker_unverified`（帳本≠券商但當日沒成交）。
  **只告警不改帳**：`ledger_mismatch`／`broker_mismatch` 發 TG，`broker_unverified` 只寫 log——
  因為 `get_inventories()` 只回「當日未交割」部位，長期持有的停泊可能整檔不出現，照它告警會天天誤報。
  每天一次（`report_state['park_recon']`）。測試：`test/test_park_reconcile.py`（17 支，含事故回歸
  「帳本 4,122／券商 4,000／當日有成交 ⇒ 必須告警」與「check_position 不得寫檔」守門）。
- `1.1.34`（2026-11-06）**記帳股數一律以「券商實際送單股數」為準**（`reconcile_order_qty`）——把 2026-09-23 只修在
  「策略訊號買進」那一條的修正，補到**其餘四條**路徑（實盤事故：停泊 0050 計畫 4,122 股、券商整股捨去只送 4,000 股，
  帳上卻記 4,122 股／NT$381,491 vs 實際 NT$370,200 ⇒ 多記 122 股、停泊市值與總權益虛胖 3.05%，
  下次釋出的「估算可動用現金」也跟著偏；`logs/park_asset.json`／`park_trades.jsonl`／TG／儀表板全部沿用錯的股數）：
  ① `park_idle_if_due()` 停泊買進 ② `park_release_all()` 停泊釋出 ③ 買入補足（DCA／top-up）
  ④ `keep_wait` 資金加碼 ⑤ `core/live_utils.sell_with_fill_check()`（孤兒清倉；賣單同樣會被整股規則捨去／進位）。
  股數被改動時一律印出「記帳股數依實際送單：X → Y 股」（先前只能靠對帳才發現；停泊帳**不在** `performance.csv`
  ⇒ `reconcile_broker_books`／`broker_shortfall_repair` 都看不到它）。
  測試：`test/test_park_lot_bookkeeping.py`（11 支：事故數字語意、三個呼叫點的 AST 守門、「不得退回計畫股數」、
  `sell_with_fill_check` 回傳對帳後股數）；`test/test_order_unknown_recovery.py` 的原始碼守門同步更新。
- `1.1.33`（2026-11-05）**ATR 口徑統一**（`strategies/indicators.py` 新增；`ma_cross`／`breakout` 共用）。
  `breakout` 的 TR 原本寫 `max(high−low, |high−close|, |low−close|)`——因收盤恆在 `[low, high]` 內，
  後兩項永遠輸給 `high−low` ⇒ 退化為「當日振幅」、**跳空不算**（ATR 低估 3%~35%）；而 `ma_cross` 另一份是含前收的正確式。
  現統一走 `indicators.true_range()`（含 `prev_close`，首根 `high−low`）＋ `indicators.atr()`
  （**Wilder 平滑** α=1/14、以前 14 根平均起種）＝TA-Lib `TA_ATR`／TradingView `ta.atr(14)` 口徑。
  兩支的舊實作都用 `rolling().mean()`（簡單移動平均），一併改掉。
  行為差異（60 檔 × 近 500 根日 K 實測）：`breakout` 買訊 1359→1371、賣訊 1856→1851（逐日不同 333 根／30000）；
  `ma_cross` 買訊 860→815、賣訊 855→831（逐日不同 71 根）。ATR 前 13 根為 NaN（不發訊號；實盤取 260 天、回測快取有前置歷史）。
  測試：`test/test_atr_caliber.py`（14 支，含「退化式不得復活」與「兩支必須拿到同一份 ATR」守門）。
  文件：`策略說明.md` §5.3／§5.4／附錄 E 已同步更正；教材（`plans/ppt` 的 pptx／mp4／解說腳本）仍寫舊口徑，待重出時一起改。
- `1.1.32`（2026-11-05）新增 **`scripts/broker_shortfall_repair.py`**：用**當天落地的券商快照**補「部分成交」的帳。
  情境：2615 送出 2,000 股賣單、券商只成交 1,000 股，帳本記成「賣 2,000、2615 = 0 股」；
  `core/broker_sync` 是為「當天發現」設計的，而模擬環境查不到歷史 ⇒ 隔天只能靠快照救。
  三本帳一起修：`performance.csv`（該日該代號該方向的 `quantity` 改成券商實際成交、`cost` 改券商實收 fee+tax）、
  `holdings.json` 與 `stock_allocation.json`（用修正後的 CSV 重算 FIFO 未平倉，只動有落差的代號）。
  安全設計：**預設 dry-run**；`--apply` 才寫且先備份（`*.bak_shortfall_<ts>`）；賣出少成交才自動修（保守方向）、
  買進少成交要 `--allow-trim`；券商回報沒有的代號一律不動；只減不增（帳本少於券商只警告）；可重複執行。
  稽核 `logs/broker_shortfall_repair.jsonl`。規則函式在 `core/broker_sync.partial_fill_plan()`／`rewrite_csv_text()`。
  測試：`test/test_broker_shortfall_repair.py`（12 支）。
- `1.1.31`（2026-11-05）券商快照補上**未交割明細**：`data/esun_provider.query_settlements()` ＋
  `scripts/snapshot_broker.py` 的 `settlements`（摘要含筆數與交割日）。
  動機：11/05 補查發現 `get_settlements()` 只回「還沒交割」的義務（例：11/05 賣出、11/09 交割 113,496），
  **交割日一到就消失** ⇒ 不每天落地就查不到，現金流也無從回溯（`get_balance` 在模擬帳全 0）。
  測試：`test/test_snapshot_broker.py` 增 4 支（含 provider helper／SDK fallback／單項失敗不讓整份快照失敗）。
- `1.1.30`（2026-11-05）對帳工具 `scripts/reconcile_broker_books.py` 的輸出補上 **`broker_symbols`（含 0 股列）**，
  文字版也印「券商回傳：2615(0 股)」。
  動機（當天實測踩到）：2615 賣掉後券商端已無未交割部位 ⇒ `--json` 的 `rows`／`consistent` 都空，
  只剩一句「券商回傳只有 1 檔」，**看不出是哪一檔、股數多少**（`consistent` 的語義是「股數 > 0 且一致」，
  0 股列不會進去）。另加一條 note「…股數為 0（＝當日已無未交割部位；不代表沒有更早的舊部位）」，
  避免 0 股被讀成「券商很乾淨」。
  測試：`test/test_broker_reconcile.py` 增 4 支（build_report 的 mapping／0 股 note／無資料／JSON＋文字輸出）。
  只改報告內容，不動下單、帳務與對帳判定（`ok` 語義不變）。
- `1.1.29`（2026-11-05）**結果檔名帶上 `strat_mode`**：`group`（輪替口徑）加 `_group`、`form`（實盤口徑）維持不加註。
  事故：比較「輪替 vs 實盤」時，兩者跑同一窗口寫出**同一個** `results/*.json`（以及 `daily_*`／`exposure_*.csv`），
  後跑的把先跑的蓋掉（當天靠「跑一組先複製到 `TMP/`」才救回；沒發現就會拿 A 組的曲線解釋 B 組的數字）。
  檔名後綴原本只記 exec／鎖定時點／停泊／評分／池大小等，漏了最會改變結果的 `STRAT_MODE`。
  規則抽成 `core.backtest_rules.caliber_tag()`（純函式，JSON 與 CSV 兩處輸出共用），
  測試：新增 `test/test_backtest_caliber_tag.py`（9 支：form 不加註、group 加 `_group`、順序、基準值不加註、
  兩者永不撞名、腳本共用同一份規則）。實盤行為不變；既有（form）檔名與文件引用不變，舊的 group 結果檔仍可讀。
  ⚠️ `results/` 不進版控；要重跑才知道哪個舊檔是哪個口徑。
- `1.1.28`（2026-11-05）回測結果 `results/*.json` 的**檔頭補上選股口徑旋鈕**：`preset`／`z_overheat`／
  `imm_overheat`／`entry_overheat`／`oh_rsi_th`／`oh_dist_win`／`oh_dist_th`／`oh_entry_mode`／
  `pick_cooldown_months`／`prerank_r63_pct`／`w_dist`／`nonmom_slots`。
  動機（當天實測踩到）：要回答「現行預設口徑 vs 輪替四策略，選股差多少」時，檔頭沒有 `Z_OVERHEAT`／
  `IMM_OVERHEAT`／`ENTRY_OVERHEAT`／`preset`（正好是最會改變名單的開關）⇒ 兩份 JSON 看起來同口徑、
  實際可能差一整組名單，只能重跑一組控制變因的實驗才敢下結論（結果：58 個選股日 57 天名單逐位相同，
  唯一差異是 2022-11 的回撤防護，那是出場結果回饋到權益曲線才產生的）。
  測試：新增 `test/test_backtest_json_caliber_knobs.py`（5 支，`ast` 解析 `out = {...}`，不 import 腳本）。
  純研究工具變更，實盤行為不變；舊的 `results/` 檔仍是舊格式（不進版控，重跑即可）。
- `1.1.27`（2026-11-05）讓**停泊看得見**（使用者：「沒看過停泊通知／要能區分應該停泊與實際停泊」）：
  ① `logs/park_plan.json` 落地每次停泊尝试的**應該停泊**（額度、現金上限、目標股數）與**實際停泊**
  （買進／送單未成交／無＋原因）；② 收盤／睡前持倉報告新增 `🅿️ 停泊（閒置資金）` 區塊（部位＋應該/實際＋差額）；
  ③ 每天一則 `🅿️ 停泊狀態` TG（成功／失敗／沒做都有，含原因）；④ **持股全清空但仍有停泊部位時仍要發報告**
  （原本 `_build_holdings_message` 會 `return None` ⇒ 錢全押在 0050 時整份報告不發）。
  純格式化 `core.park_asset.format_position()`／`skip_reason()`／`format_plan_vs_actual()`。
  測試：新增 `test/test_park_report.py`（8 支）＋`test_park_asset.py` 增 15 支 ⇒ 全套 **937 passed**。
  ~~⚠️ 線上仍是 1.1.25（`a28b9882`）；1.1.26／1.1.27 都待部署~~ → **2026-11-05 18:29 已隨 1.1.29 一次上線**。
- `1.1.26`（2026-11-05）新增 **收盤「券商成交 vs 帳本」對帳** `core/broker_sync.py`（只修帳、不下單）：
  11/05 的 2615 送出 **2 張整股賣單**、券商成交回報只有 **1,000 股**（`qty_s=2000`／`qty_sm=1000`），
  帳本卻記成全部賣出（`resolve_fill()` 在 13:27 查不到成交時走「查不到＝全成交」）⇒ 若那 1,000 股還在手上，
  明天同檔出現買訊就會**重複建倉**。既有校正只覆蓋「下單逾時的買單」，賣出部分成交沒有防護。
  ⇒ 交易日 13:45（快照之後）比對 `performance.csv` 當日成交 vs 券商 `get_transactions_by_date`，
  **方向刻意不對稱**：賣出少成交 ⇒ 預設自動補回 holdings（保守方向）；買進少成交 ⇒ 預設只告警
  （`BROKER_SYNC_TRIM=1` 才真的減）；券商回報裡完全沒有 ⇒ 不動帳（模擬環境只回當日、可能缺漏）。
  稽核寫 `logs/broker_reconcile.jsonl`，有修正或差異都發 TG。測試 `test/test_broker_sync.py`（23 支）⇒ 全套 **917 passed**。
  ~~⚠️ 線上仍是 1.1.25；本版需再部署一次~~ → **2026-11-05 18:29 已上線**。真錢上線前仍應以券商 `qty_b` 為主並人工確認。
- `1.1.25`（2026-11-05）新增 **每日券商原始快照** `scripts/snapshot_broker.py`（唯讀）＋主程式整合：
  交易日 13:45 收盤報告那一輪把 `inventories`／`transactions`／`order_results`／`balance` 的**原始回傳**
  落地成 `logs/broker_snapshot_<日期>.json`，並在 `logs/broker_snapshot_history.jsonl` 追加一筆摘要。
  動機＝當天要查「11/03 的 4 筆 0050 成交幾筆」時發現**模擬環境的查詢 API 不保留歷史**
  （`get_transactions_by_date` 對 11/03 回 0 筆、連當天確定成交的 4 檔都沒有；`get_order_results_by_date` 全空；
  `get_inventories` 只回當日未交割；`get_balance` 全 0）⇒ **「查不到」≠「沒發生」**，證據必須當天落地。
  設計：同一天重跑不覆蓋先前證據（收進 `previous`，最多 5 份）；取不到 SDK 回 2 且**不寫假快照**；
  之後可用 `scripts/reconcile_broker_books.py --from-json logs/broker_snapshot_<日期>.json` 重跑對帳。
  測試 `test/test_snapshot_broker.py`（20 支）。整套 894 passed。~~⚠️ 仍需部署一次（1.1.24／1.1.25 都還沒上線）~~ → **2026-11-05 18:29 已上線**。
- `1.1.24`（2026-11-05）修**停泊的兩個致命問題**（都比前兩版更根本）：
  ① **呼叫點不可達**——`park_idle_if_due()` 原本放在兩個「必定 `time.sleep(60); continue`」的分支之後
  （交易日 08:45–13:30 主區塊、13:31+ 收盤報告區塊）⇒ **交易日在結構上永遠執行不到停泊**。
  v1.1.22 之前之所以「看起來有作用」，是因為 `close_order_window_open()` 當時沒有上限、停泊其實是
  **收盤後（多半 14:00+）**才下單 ⇒ 那 4 筆 0050 是收盤後的單，也正是 `000017` 的來源；
  v1.1.22 補上上限後停泊就完全不會動（實測 2026-11-05 13:25–13:30：idle 30.6 萬、前置條件全成立、一筆沒送）。
  ⇒ 移到交易日主區塊內、下單窗口時呼叫（收盤後一律不送）。
  ② **停泊金額用「額度」而不是「現金」**——`idle_amount()`＝腿額度−持股市值−停泊市值，股票跌了額度會變大、
  現金不會。當天實例：idle 30.6 萬但現金只有十幾萬 ⇒ 照 idle 停泊 3,000 股（約 29 萬）會**下單超過現金**
  （真錢＝交割違約）。新增 `core.park_asset.cash_available()`（本金−持股成本−已停泊成本，**刻意保守**：
  賣出回款不加回，因為模擬帳 `get_balance()` 回 0）並以 `min(額度, 現金)` 封頂。
  測試：`test/test_park_no_duplicate.py` 增「呼叫點必須在交易日主區塊內且在 continue 之前」與「必須以現金封頂」；
  `test/test_park_asset.py` 增 `TestCashAvailable`（5 支）。全套 874 passed。
  ⚠️ v1.1.23 已部署（`2399935c`）；**本版需再部署一次**。真錢上線前應改為向券商查可用餘額。
- `1.1.23`（2026-11-05）補 **v1.1.22 的鏡像缺陷：停泊「釋出（賣出）」也把「成交查不到」當成 0**。
  `park_release_all()` 的 `int(filled or 0)` 在 `resolve_fill()` 回 `None` 時算出 0 股 ⇒
  `left = sh - 0` ⇒ 帳上仍留著已賣出的停泊股 ⇒ 下次買股前再賣一次（重複賣出／賣不存在的股數）或永遠卡住。
  改為 `None` 沿用「全部賣出」記帳，並在流水／Telegram 標註「成交未確認」。
  同一輪複查全部 `resolve_fill()` 呼叫點：另外 3 條（策略訊號／孤兒清倉／買入補足）本來就正確處理 `None`，
  只有停泊的買、賣兩條漏了。`test/test_park_no_duplicate.py` 增第 6 支（AST 同時守 buy／sell 兩條路徑）。
  ⚠️ v1.1.22 已於 2026-11-05 12:32 部署到 VM（banner `5e175f9c`）；**本版需再跑一次 `./deploy_source.sh`**。
- `1.1.22`（2026-11-04）修**兩個實盤下單缺陷**（VM 2026-11-03/04 事故：0050 282 股 @100.60 連 4 筆、
  13:45 出現 `000017: 非該盤別盤中或預約時間`）：
  ① **停泊重複下單**——`resolve_fill()` 回 `None`（＝成交查不到，不是沒成交）時，
  `park_idle_if_due()` 的 `int(filled or 0)` 當成 0 ⇒ 不記帳 ⇒ 停泊帳不變 ⇒ 下一圈（60 秒後）
  用同一個 idle 再買一次。改為 None 就沿用送單股數記帳（與 `resolve_fill` docstring 及其他 4 條買單路徑一致）。
  ② **5 分鐘冷卻失效**——`core.park_asset.load_state()` 漏回 `last_park_ts`，`st.get('last_park_ts')`
  永遠 None ⇒ 防護是死碼；補回該鍵，且送單失敗（含被券商退單）也寫時間戳，不再每圈重試。
  ③ **收盤後仍下單**——`close_order_window_open()` 只有下限 ⇒ 13:30 之後一整段都算「可下單」
  ⇒ 13:45 收盤報告那一輪照樣送單。改為 `[CLOSE_ORDER_FROM, CLOSE_ORDER_TO]`（預設 13:25–13:30），
  停泊送單前再檢查一次（避免迴圈 13:29 起算、送單時已過 13:30）。
  ④ `data/esun_provider`：`000017` 這類**時間／盤別錯不再強制重登重試**（重登不會改變現在幾點，
  VM 那對 ⚠️／❌ 就是這樣來的）；報價逾時重試改為次數＋退避可調（`NET_QUOTE_RETRIES`／`NET_QUOTE_BACKOFF_SEC`）。
  測試：新增 `test/test_park_no_duplicate.py`（5 支，AST 釘住「None≠0、失敗也記時間戳、送單前再檢查窗口」）、
  `test/test_park_asset.py` 補 `last_park_ts` roundtrip（4 支）、`test/test_esun_relogin_retry.py` 補 000017 不重登（3 支）、
  `test/test_close_window_timeout.py` 原「無上限」斷言**更正**為有上限。全套 865 passed。
  ⚠️ 需使用者手動 `./deploy_source.sh`；部署後 banner／Telegram 應顯示 **v1.1.22**。
- `1.1.21`（2026-11-03）**儀表板的策略動畫連結修好**（動畫頁已搬到 `docs/`，但連結還指向頁面根目錄）：
  `scripts/generate_dashboard.py` 的「🎬 策略動畫說明」五個連結改成 `{PAGES_BASE}/docs/<檔名>`
  （`PAGES_BASE` 預設 `https://dinchentech.github.io/tw-selfselect`，可用 `DASHBOARD_PAGES_BASE` 覆寫；
  中文檔名 `keep_wait策略說明.html` 走 `quote()` 編碼）。
  `scripts/vm/publish_dashboard.sh` 同步發佈靜態頁：從 **main 分支**取 `docs/*.html`（排除 `index.html`）
  寫進 gh-pages 的 `docs/` 再一起 commit——原本 gh-pages 只有 `index.html`＋`.nojekyll`，
  五個動畫連結在線上**全是 404**（2026-11-03 實測：`/docs/bollinger-animation.html` 也是 404）。
  ⚠️ 要重新部署（VM 換 image）＋跑一次發佈，線上才會生效。
- `1.1.20`（2026-11-03）**殘留的舊專案名稱清乾淨**（tw-autotrader → tw-selfselect；純字串，行為不變）：
  `backtest.py` 啟動 banner 與 argparse 說明（`📊 開始回測 TW SelfSelect`／`TW SelfSelect - Backtest Mode`）、
  `utils/telegram.py` 每則訊息開頭的機器人標頭（`🤖 TW SelfSelect`）、`core/config_loader.py` 檔頭與註解的
  `live_trader_multi.py` → `selfselect_trader.py`。同批教材 `python_basic/` 已全面改用本專案程式舉例。
  ⚠️ Telegram 舊訊息（部署前）仍帶舊標頭，切換是**從部署後的新訊息**開始。
- `1.1.19`（2026-11-03）**所有記帳路徑改用「實際送單價」**（對帳缺口）：
  `place_order()` 送單前會自己再取一次現價當限價，所以「上層的報價」與「券商收到的價」可能不同
  （2026-11-03 實測：孤兒清倉 6505 上層取到 99.9、實際送單 **99.60** ⇒ 帳本多記約 NT$600，
  `reconcile_broker_books.py` 會報「CSV 價 ≠ 券商價」）。策略訊號那條 2026-10-19 已改用
  `order_fill_price(order_result, px)`；這次把其餘記帳路徑接上：`sell_with_fill_check()` 多回傳
  `order_ret`（孤兒清倉用它取 `sent_price`）、`keep_wait` 加碼／買入補足／停泊釋出／停泊買進
  都經 `selfselect_trader.book_price(order_ret, 舊價, 標記)`（價格有變印 `📌`）。
  顯示同步改為兩位小數（原本 `:.0f` 會把 99.9 印成 100）。測試：`test/test_order_unknown_recovery.py` 補 4 支。
- `1.1.18`（2026-11-02）**所有買單統一走 `place_buy()`**（補上 top-up／資金加碼漏釋出停泊的缺口）：
  v1.1.17 只讓「策略訊號」那條買單先賣掉停泊部位；`mock` 路徑、資金加碼（`capital.txt`）、
  買入補足（`BUY_AMOUNT_OFFSET`）三條仍會「現金還押在 0050 就送單」⇒ 整筆失敗。
  現在 4 條路徑都經 `place_buy()`（先 `ensure_park_released_for_buy()` 再下單）；
  直接呼叫 `broker.place_order(...,'buy',...)` 只准出現在 `place_buy()` 與 `park_idle_if_due()`（買 0050＝停泊本身）。
  回歸測試新增 `test/test_place_buy_single_exit.py`（AST 掃描：3 支）。
- `1.1.17`（2026-11-02）**「選到但買不到」不再讓資金空轉**（停泊缺口）：
  買入被「過熱閘門」擋下或下單失敗時，那筆錢既不買股也不會去停泊 0050（`can_park_after_build`
  原本只認『已持有／已買過』）⇒ 資金閒置。改法：① 新增 `logs/entry_attempts.json`（`{代號: 日期}`），
  把『今天嘗試買但沒成交』記下來，`core.park_asset.is_build_attempted()` 只認**當天**的紀錄 ⇒ 停泊可接手；
  ② 被過熱閘門擋下時發**一次 Telegram**（每日每檔）——原本只印 log，沒看 log 的人不會知道沒買到；
  ③ 停泊釋出改成**下單前一刻才賣**（原本窗口一開始就全賣）：否則天天『賣 0050→沒買到→再停泊』
  會產生約 0.39%／次 的來回 churn。測試：`test/test_park_asset.py` 23 支（新增 4 支）。
- `1.1.16`（2026-11-02）**報價（`intraday/quote`）獨立的較短逾時＋逾時重試一次**：
  2026-11-02 09:00 開盤首圈實測 `api.fugle.tw` 第一筆報價 **30 秒無回應**（Read timed out）才被
  全域 `NET_TIMEOUT_SEC=30` 切掉。13:25–13:30 下單窗口是**逐檔串行**取價 ⇒ 一檔卡 30 秒等於吃掉窗口 1/10。
  改法：`selfselect_trader.request_timeout_for(url)` 依 URL 選逾時（新增 `NET_QUOTE_TIMEOUT_SEC`，預設 8 秒；
  其他呼叫仍 30 秒，且在呼叫當下讀 env ⇒ 熱重載立即生效），`EsunProvider.get_current_price` 對
  **逾時／連線錯誤**重試一次（其他錯誤不重試）。最壞一檔 8+8=16 秒，不會讓 `place_order` 外層多等。
- `1.1.15`（2026-10-31）**閒置資金停泊改為預設開啟、停泊 `0050`**（使用者裁定）：
  `.env` 不寫 `SELFSELECT_PARK_ASSET` ⇒ 停泊 0050；明確留空（`SELFSELECT_PARK_ASSET=`）⇒ 不停泊；填代號 ⇒ 停泊該檔。
  `core/park_asset.py::park_symbol()` 的語義由「未設定＝關閉」改為「未設定＝0050」，`enabled()` 同步；
  測試改為釘住三種情況（未設定＝0050／留空＝關閉／指定＝該檔）。行為邊界不變：只在 immediate 模式、
  名單建倉完成後、13:25–13:30 窗口內才動作，買股前先全部釋出。
  ⚠️ 部署後的第一個交易日，空手資金就會開始買 0050（多頭年 +25pp、空頭年放大回撤，見使用手冊 §3-0d）。
- `1.1.14`（2026-10-31）實作**實盤「閒置資金停泊」**（`SELFSELECT_PARK_ASSET`；**預設關閉**，
  使用者裁定：留空＝不停泊，填代號才啟用，慣例 0050）。規則：只在 `SELFSELECT_EXEC_MODE=immediate`、
  且**本月名單已建倉完成**後，把閒置資金買進該檔；要買股票前**先全部賣出**停泊部位。
  停泊部位記在獨立帳本 `logs/park_position.json` ＋ `logs/park_trades.jsonl`（稽核），**不進** holdings／分帳本
  ⇒ 不被 N=5 上限／已持倉保留／孤兒清倉影響。純函式 `core/park_asset.py`（`test/test_park_asset.py` 18 tests）。
  動機：回測主表有一半報酬來自停泊（停泊 +1445.2% vs 純現金 +656.9%）；代價是放大回撤（2022 −8.2% → −24.0%）。
- `1.1.13`（2026-10-31）**釐清「停泊 0050」的貢獻並修正對外說法**：回測主表數字含「閒置資金押 0050」
  （平均約 35–40% 的資金），而**實盤不會自動買 ETF**（空手期領 0%）。以預設 `revenue`、2016-04~2026-10 實測：
  停泊 +1445.2%／MDD −56.7%／夏普 1.17 → **純現金（＝實盤真實）＋656.9%／−52.8%／1.02**（差 788pp）；
  2022 起 +283.1% → **+161.1%**（差 122pp）。⇒ **實盤兩個窗口的總報酬與夏普都輸 0050**（+793.4%／1.17）。
  停泊是放大器不是穩定器（2024 +25.2pp、2023 +27.6pp，但 2022 −15.7pp）。
  `core/selection_presets.py` 的啟動警語改報「無停泊」的實盤量級；純文件＋警語文字變更，交易邏輯未動。
- `1.1.12`（2026-10-31）**預設選股口徑改回 `revenue`**（使用者裁定；`aggressive` 僅在 10-30～10-31 期間是預設）：
  池 100＋營收因子、無產業上限。實盤口徑（含 `Z_OVERHEAT`）2016-04~2026-10 **+1445.2%／年化 29.60%／MDD −56.7%／夏普 1.17**
  （`aggressive` +1306.9%／28.45%／−46.1%／1.11）；2022-01~2026-10 **+283.1%／32.23%／−33.4%／1.18**（0050 +231.4%／−28.31%…／1.21）。
  代價：**回撤 −56.7% 比 0050 深 22.7pp、夏普只打平**。`.env` 的 `SELFSELECT_POOL_N` 由 150 → **100**、
  `SELFSELECT_PRESET` 改 `revenue`；測試（default knobs 100/1/0、picker 池 100）同步。
- `1.1.11`（2026-10-31）**「選股端過熱過濾」接進 zscore 並設為預設**（使用者裁定；A 實驗）：
  回測 `Z_OVERHEAT` 與實盤 `SELFSELECT_Z_OVERHEAT`／`Z_OVERHEAT` 預設皆為 `1`，`pick_zscore()` 現在會呼叫 `is_overheated()`。
  實測（2016-04~2026-10、實盤口徑）：報酬 +1408.6% → **+1306.9%**（−102pp）、夏普 1.08 → **1.11**、MDD −45.6% → −46.1%
  （剔除 10.4% 名單）。⚠️ 同時發現：開啟後 **`revenue`（+1445.2%／夏普 1.17／MDD −56.7%）在報酬與夏普上都勝過預設 `aggressive`**，
  代價是回撤深 10.6pp —— 預設 preset 是否要換回 `revenue` 待使用者裁定。
  另修 `walk_forward.py` 快取鍵：改為包含**所有會改變結果的旋鈕生效值**（含程式碼預設），
  避免「預設值改了但快取檔名沒變」而沿用舊結果（本次實際踩到：A 設為預設後整套 WF 數字一模一樣）。
- `1.1.10`（2026-10-31）新增兩個「避免追高」的回測旋鈕（**預設全關，行為不變**）：
  `Z_OVERHEAT`（把選股端人工降溫——距 52 週高 ≤7%、YTD >100%、PER >45——接進 **zscore** 路徑；
  原本只有 legacy 路徑會用，文件寫了但程式沒接）與 `PICK_COOLDOWN_MONTHS=N`（前 N 個月曾入選就不再選）。
  實測（2016-04~2026-10、實盤口徑）：接上過濾 +1306.9%／MDD −46.1%／**夏普 1.11**（現況 1.08，報酬 −102pp）；
  冷卻 3 個月 **+415.7%／0.77（−993pp）**、冷卻 1 個月 +1190.5%、冷卻 6 個月 +586.9%（**非單調 ⇒ 路徑雜訊**）。
  ⇒ 「前 3 個月就該被選中＝最佳點已過」在 2016-2026 不成立。文件：`策略說明.md` §6.9、README 第四輪。
- `1.1.9`（2026-10-31）walk-forward 改成**實盤口徑**重跑（`STRAT_MODE=form`＋`IMM_OVERHEAT=1`，快取已分口徑）：
  OOS 逐年串接 **+416.6%** vs 0050 +206.4%（**3 勝 3 敗**，輸 2022/2024/2025），換算年化 +31.5%；
  六輪挑中**兩組**（`aggressive` 4 次、`pool150_rev` 2 次），訓練段領先第二名的夏普差距**最小只有 +0.01**
  ⇒ 比輪替口徑的結論更不利（原本「六輪都挑回同一組」）。`core/selection_presets.py` 的啟動警語同步更新。
- `1.1.8`（2026-10-31）**回測主表改用「實盤口徑」**（使用者裁定）：`STRAT_MODE=form`（＝實盤 `strategy:"auto"`
  型態路由）＋`IMM_OVERHEAT=1`（＝實盤買進前過熱閘門），2016-2025 為 **+926.5%／年化 26.23%／MDD −45.6%／夏普 1.01**
  （0050 +477.6%／−34.0%／1.06）；舊的輪替口徑 +1323.6%／1.15 降級為「上限參考」。
  同批修掉兩個會**默默算錯**的問題：
  ① 回測端 preset 優先序——`active_name()` 原本是 `SELFSELECT_PRESET` 優先，本機 `.env` 有 `SELFSELECT_PRESET=aggressive` 時
  `PRESET=current` 會被忽略並照跑 aggressive（實測跑 current 得到 +1323.6% 的 aggressive 結果）⇒ 回測端改為 `PRESET` 優先；
  ② `walk_forward.py` 快取不分口徑 ⇒ 換口徑重跑會沿用舊結果，現改為檔名帶 `{mode}_{imm}`。
  同步更新 `core/selection_presets.py` 的 preset 說明與啟動警語（改報實盤口徑，並寫明夏普全部輸 0050）。
- `1.1.7`（2026-10-31）新增**選股口徑實驗旋鈕**（回測端、預設全關 ⇒ 行為不變）：
  `IMM_OVERHEAT`（immediate 買進也套實盤的過熱閘門）、`PRERANK_R63_PCT`／`W_DIST`（降低追高）、
  `NONMOM_SLOTS`／`NONMOM_QUANTILE`／`NONMOM_REV_MIN`（低基期＋營收轉機名額）。
  純函式工具進 `core/scoring.py`（`prerank`／`nonmom_picks`／`pick_sleeves`），`test/test_scoring.py` 加 12 個測試。
  當批測出兩個重要事實：① 實測 600 筆選股 98% 站上 MA60／MA200、r63 中位 +31.5%，實盤 `auto` 路由有 84.8% 落到順勢策略；
  ② 回測主表的輪替口徑（+1323.6%／夏普 1.15）**不是實盤路徑**，實盤口徑（`STRAT_MODE=form` ＋過熱閘門）為
  +926.5%／MDD −45.6%／夏普 1.01。三個修正方向在 2016-2025 上全部使總報酬變差（12 組網格無一勝出）。
- `1.1.6`（2026-10-30）新增 `scripts/walk_forward.py`（前向驗證）：擴張式訓練窗逐年挑參數、只用次一年 OOS 驗證，
  輸出 OOS 串接報酬／逐年勝負／in-sample→OOS 退化，並附全期 16 組參數鄰居表（in-sample 穩健性）。
  純新增分析工具，**不改變實盤預設口徑與任何交易邏輯**。
- `1.1.5`（2026-10-30）**預設選股口徑改為 `aggressive`**（使用者裁定；先前 `revenue`）：池 150＋營收因子＋產業上限 2，
  2016-2025 +1323.6%／年化 30.42%／MDD −40.2%／夏普 1.15（0050 +477.6%／−34.0%／1.06）。
  `monthly_rebalance_picker.py` 與回測在**預設口徑**時也會印代價警語（`warning_text(is_default=True)`）；
  文件（README／使用手冊／策略說明／.env.example）同步，`.env` 的 `SELFSELECT_POOL_N` 由 100 改 150。
- `1.1.4`（2026-10-30）修 `scripts/vm/publish_dashboard.sh`：`git fetch --depth 1 origin <branch>` **不會**建立
  remote-tracking ref，原本 `checkout -B "$BRANCH" "origin/$BRANCH"` 在 VM 上實測失敗
  （`fatal: 'origin/gh-pages' is not a commit`）⇒ 改用 `FETCH_HEAD`。此修正**只需重跑
  `./scripts/vm/install_dashboard_publish.sh`**（腳本住在 VM 主機 `/usr/local/bin`，不必重新部署 image）。
- `1.1.3`（2026-10-29）儀表板發佈改走 **`gh-pages` 分支（Pages 分支模式）**：`publish_dashboard.sh` 改寫
  `gh-pages` 根目錄的 `index.html`，移除 `.github/workflows/pages.yml`；GitHub Pages Source 已改為
  「Deploy from a branch → `gh-pages` / (root)」並驗證線上內容一致。先前試的 `dash`＋Actions 方案作廢（見下）。
- `1.1.2`（2026-10-29）修 `scripts/ai_pick_ab.py` 的 `NameError`：`load_historical_shares()` 只在 `honest_pool()` 內 import，
  實際呼叫在 `main()` ⇒ 執行會炸；CI 的 pyflakes「undefined name」檢查抓到。
- `1.1.1`（2026-10-29）儀表板發佈改推 **`dash` 分支**（`scripts/vm/publish_dashboard.sh`）＋ `pages.yml` 觸發分支加 `dash`：
  機器人不再往 `main` 推 commit，解決「人手 push 被拒（非 fast-forward）」。GitHub Pages 設定不用改。
"""
import hashlib
from datetime import datetime
from pathlib import Path

APP_VERSION = "1.1.69"

# ── 建置標記 ─────────────────────────────────────────────────────────────
# ⚠️ 這裡**不是**「程式啟動時間」。原本 banner 用 `datetime.now()` 當 BUILD_DATE，
# 結果「建置日期」永遠等於啟動時間（VM 實證 2026-09-14 18:57 啟動顯示 18:57），
# 無法回答「容器裡跑的是不是剛 deploy 的那版程式」（2026-09-15 修）。
# 建置時間 = 執行期原始碼檔的最新 mtime（容器內≈映像 COPY 進去的時間）；
# 指紋 = 檔案內容 sha1（與 mtime 無關）→ 內容一改就一定看得出來。
BUILD_PATHS = ('selfselect_trader.py', 'core', 'utils', 'strategies', 'config', 'data', 'scripts')


def _iter_source_files(root, paths):
  for rel in paths:
    p = Path(root) / rel
    if p.is_file():
      yield p
    elif p.is_dir():
      for f in sorted(p.rglob('*.py')):
        if '__pycache__' in f.parts:
          continue
        yield f


def build_info(root=None, paths=BUILD_PATHS):
  """回傳 (建置時間字串, 原始碼指紋 8 碼)。找不到任何來源檔時回 ('unknown', 'unknown')。"""
  try:
    files = sorted(_iter_source_files(root or Path(__file__).resolve().parent.parent, paths))
    if not files:
      return ('unknown', 'unknown')
    ts = max(f.stat().st_mtime for f in files)
    h = hashlib.sha1()
    for f in files:
      h.update(f.name.encode('utf-8'))
      h.update(f.read_bytes())
    return (datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S'), h.hexdigest()[:8])
  except Exception:
    return ('unknown', 'unknown')
