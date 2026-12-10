"""
scripts/update_taiwan_holidays.py — 自動更新台灣股市休市日曆

從 TWSE 官方 API 抓取每年開休市日期，自動更新 config/taiwan_holidays.json。
TWSE 每年 11~12 月公布隔年行事曆，本 script 可抓取任意年份（含今年+明年）。

Usage:
  python scripts/update_taiwan_holidays.py            # 更新今年 + 明年
  python scripts/update_taiwan_holidays.py --years 2025 2026 2027
  python scripts/update_taiwan_holidays.py --year 2026 --dry-run   # 預覽不寫檔
  python scripts/update_taiwan_holidays.py --check    # 只檢查涵蓋年份（不抓網路）

## 2026-12-10 修的三個坑（v1.1.65）

1. **空回傳被當成成功**：TWSE 在還沒公布某年行事曆時可能回 `data: []`（或整批是別年的）。
   舊版只在「回傳別的年份」時擋，空清單卻當成「這年 0 天休市」⇒ `_years_fetched` 記了
   2027、`holidays` 卻只有 2026 ⇒ 2027-01-01（五，元旦休市）被當成交易日
   ⇒ 1 月的 D1 判定錯位、選股因「基準日落後」被拒 ⇒ **整個月的換股被跳過**。
   現在：空清單＝失敗（跳過，不寫入該年）。
2. **`_years_fetched` 說謊**：舊版把「請求過的年份」全部寫進去（不管有沒有資料）。
   現在改成**從實際休市日期推導**（`{d[:4] for d in holidays}`），結構上不可能再說謊。
3. **替換而非合併**：舊版 `holidays` 整批覆寫 ⇒ 只跑 `--years 2027` 會把 2026 的休市日清空。
   現在合併（舊年份保留、新抓到的覆蓋同日說明）。

⚠️ TWSE 的 `queryYear` 有期間性：實測 2026-12-10 對 2026 與 2027 都回 **2027** 的行事曆
（隔年公布後、前端仍顯示當年度）。所以 `--years 2026 2027` 這種寫法在跨年前後是必要的，
而且要靠「合併」才不會把舊年份洗掉。
"""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.request import urlopen

TWSE_URL = "https://www.twse.com.tw/holidaySchedule/holidaySchedule?response=json&queryYear={year}"
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "taiwan_holidays.json"


def fetch_twse_calendar(year):
    """從 TWSE 官方 API 抓取指定年份開休市資料，回傳 [{date, name, note}]"""
    url = TWSE_URL.format(year=year)
    try:
        with urlopen(url, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"❌ 抓取 {year} 失敗: {e}")
        return None
    if payload.get("stat") != "ok":
        print(f"❌ {year} 回傳異常: {payload.get('stat')}")
        return None
    rows = []
    for row in payload.get("data", []):
        if len(row) < 2:
            continue
        rows.append({"date": row[0], "name": row[1], "note": row[2] if len(row) > 2 else ""})
    if not rows:
        # 2026-12-10（v1.1.65）：空清單**不等於**「這年沒有休市日」——多半是還沒公布。
        # 舊版當成成功 ⇒ 該年被記進 `_years_fetched` 卻沒有任何日期。
        print(f"⚠️ {year} 回傳 0 筆（尚未公布？）⇒ 視為抓取失敗，不寫入該年份")
        return None
    # 檢查回傳資料年份是否與請求相符（TWSE 尚未公布時會回傳去年資料）
    if rows and all(r["date"].startswith(str(year)) for r in rows) is False:
        actual_years = {r["date"][:4] for r in rows}
        print(f"⚠️ {year} 尚未公布，API 回傳 {sorted(actual_years)} 資料，跳過")
        return None
    return rows


def is_trading_day_marker(name):
    """名稱含「開始交易日/最後交易日」→ 當天有交易，非休市"""
    return ("開始交易日" in name) or ("最後交易日" in name)


def build_holidays(rows):
    """從 TWSE 資料推導休市日 + 補班日"""
    holidays = []
    makeup = []
    notes = {}
    for r in rows:
        d = r["date"]
        dt = date.fromisoformat(d)
        if dt.weekday() >= 5:
            continue
        if is_trading_day_marker(r["name"]):
            continue
        holidays.append(d)
        notes[d] = r["name"]
    return sorted(holidays), sorted(makeup), notes


def load_existing():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return {}


def save(existing, holidays, notes, years=None):
    """合併寫回。`holidays`／`_holiday_notes` 保留舊年份，新抓到的同日說明覆蓋。

    `_years_fetched` **由實際日期推導**（不再相信「請求過哪些年份」）——
    2026-12-10 實測：舊檔案寫 `[2026, 2027]` 但 2027 一個日期都沒有。
    """
    merged = sorted(set(existing.get("holidays", [])) | set(holidays))
    existing["holidays"] = merged
    existing["makeup_workdays"] = sorted(set(existing.get("makeup_workdays", [])))
    all_notes = dict(existing.get("_holiday_notes") or {})
    all_notes.update(notes or {})
    existing["_holiday_notes"] = all_notes
    existing["_last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    existing["_source"] = "TWSE 官方 API（scripts/update_taiwan_holidays.py 自動更新）"
    existing["_years_fetched"] = sorted({int(d[:4]) for d in merged if len(str(d)) >= 4})
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ 已更新: {CONFIG_PATH}")
    print(f"   休市日: {len(existing['holidays'])} 天（涵蓋 {existing['_years_fetched']}）")


def coverage_report(data=None):
    """每個年份有幾筆休市日（給 `--check` 與 D1 前的月前檢查用）。"""
    data = data if data is not None else load_existing()
    per = {}
    for d in (data.get("holidays") or []):
        y = str(d)[:4]
        if y.isdigit():
            per[int(y)] = per.get(int(y), 0) + 1
    return dict(sorted(per.items()))


def main():
    parser = argparse.ArgumentParser(description="自動更新台灣股市休市日曆")
    parser.add_argument("--years", type=int, nargs="*", help="要抓取的年份（預設: 今年+明年）")
    parser.add_argument("--dry-run", action="store_true", help="只預覽不寫檔")
    parser.add_argument("--check", action="store_true",
                        help="只檢查現有檔案的年份涵蓋（不抓網路）：列每年筆數，缺今年/明年就警告")
    args = parser.parse_args()

    if args.check:
        data = load_existing()
        per = coverage_report(data)
        print(f"日曆檔: {CONFIG_PATH}")
        print(f"_last_updated: {data.get('_last_updated')}")
        print(f"_years_fetched（檔案自稱）: {data.get('_years_fetched')}")
        print(f"實際有日期的年份: { {y: n for y, n in per.items()} }")
        cur = date.today().year
        missing = [y for y in (cur, cur + 1) if y not in per]
        claimed_only = [y for y in (data.get("_years_fetched") or []) if int(y) not in per]
        if claimed_only:
            print(f"⚠️ 自稱抓過但**沒有任何日期**: {claimed_only} ⇒ 該年會被當成「非週末即交易日」")
        if missing:
            print(f"❌ 缺少年份: {missing} ⇒ 請跑 `python scripts/update_taiwan_holidays.py "
                  f"--years {' '.join(str(y) for y in missing)}`")
            return 1
        print("✅ 今年與明年的休市日都有資料")
        return 0

    if args.years:
        years = args.years
    else:
        cur = date.today().year
        years = [cur, cur + 1]

    all_holidays = []
    all_notes = {}
    fetched_years = []          # 只有**真的產出休市日**的年份才算（v1.1.65）
    for year in years:
        rows = fetch_twse_calendar(year)
        if rows is None:
            continue
        holidays, _, notes = build_holidays(rows)
        all_holidays.extend(holidays)
        all_notes.update(notes)
        fetched_years.append(year)
        print(f"📅 {year}: {len(rows)} 筆資料，其中休市 {len(holidays)} 天")
        for h in holidays:
            print(f"   {h}  {notes[h]}")

    if not all_holidays:
        print("❌ 沒有抓到任何資料（TWSE 可能還沒公布；現有檔案未變動）")
        sys.exit(1)

    if args.dry_run:
        print(f"\n(dry-run) 將寫入 {len(all_holidays)} 個休市日")
        return

    existing = load_existing()
    save(existing, all_holidays, all_notes, fetched_years)


if __name__ == "__main__":
    raise SystemExit(main())
