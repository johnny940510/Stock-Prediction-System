"""每日盤後排程:先把大盤與觀望股票的三大法人資料抓好,存到 data/。
由 GitHub Actions 在收盤後執行(.github/workflows/daily.yml),網頁開啟時直接讀,不用等。
要預抓哪些個股:寫在 watch_codes.txt(每行或空白分隔股號)。FinMind token 用環境變數 FINMIND_TOKEN(選填)。"""
import os
import re
import sys
from datetime import date, timedelta

import chips

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    fails = 0
    fl = chips.load_market_flows(30)
    if fl["df"].empty:
        print("大盤法人抓取失敗:", fl["errors"][:3])
        fails += 1
    else:
        old, _ = chips.read_cache("market_flows.csv")
        df = fl["df"]
        if old is not None:
            import pandas as pd
            df = pd.concat([old, df])
            df = df[~df.index.duplicated(keep="last")].sort_index()
        chips.write_cache("market_flows.csv", df.tail(120))
        print("大盤法人 OK,最後日期", df.index[-1].date())

    p = os.path.join(HERE, "watch_codes.txt")
    codes = []
    if os.path.exists(p):
        codes = [c for c in re.split(r"[\s,]+", open(p, encoding="utf-8").read()) if re.fullmatch(r"\d{4,6}", c)]
    start = (date.today() - timedelta(days=400)).isoformat()
    token = os.environ.get("FINMIND_TOKEN", "")
    for c in codes:
        try:
            df, src = chips.load_stock_chips(c, start, token)
            chips.write_cache(f"chips_{c}.csv", df)
            print(c, "OK", src, df.index[-1].date())
        except Exception as e:  # noqa: BLE001
            print(c, "失敗:", str(e)[:150])
            fails += 1
    return 0  # 部分失敗不讓 workflow 變紅,下次排程會補


if __name__ == "__main__":
    sys.exit(main())
