"""
daytrade.py — 當沖適合度評估 + 今日當沖推薦清單(資料只用 Yahoo)

assess(hist, symbol)   單檔:適合 / 普通 / 不適合,並列出原因(用日線資料,不需要盤中資料)
rank_pool(...)         從內建的熱門流動性股票池挑出今日較適合當沖的個股,附做多/做空參考價位

重要限制:
- 這裡評估的是『有沒有當沖的條件』(夠不夠量、振幅夠不夠大、會不會鎖死漲跌停),不是預測今天會漲還會跌。
- 該股是否在『可當沖名單』(處置股、全額交割股、禁當沖等)Yahoo 沒有資料,請以券商為準。
- 股票池是固定的約 100 檔熱門股,不是全市場掃描;想看別檔請直接在『自選觀察清單』輸入。
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

import stock_core as sc

COST_RT = 0.0043        # 當沖來回成本約 0.43%(手續費 0.1425%×2 無折扣 + 證交稅 0.15%)

# 名稱只用來辨識,以券商為準;代碼不存在或已下市會被自動略過。.TW 抓不到時會再試 .TWO(上櫃)。
POOL = {
    "2330": "台積電", "2317": "鴻海", "2454": "聯發科", "2303": "聯電", "3711": "日月光投控", "2308": "台達電",
    "2382": "廣達", "3231": "緯創", "2356": "英業達", "6669": "緯穎", "3034": "聯詠", "2379": "瑞昱",
    "3037": "欣興", "8046": "南電", "2409": "友達", "3481": "群創", "2344": "華邦電", "2337": "旺宏",
    "2408": "南亞科", "3443": "創意", "3661": "世芯-KY", "3008": "大立光", "2327": "國巨", "2449": "京元電子",
    "6770": "力積電", "2301": "光寶科", "2353": "宏碁", "2357": "華碩", "2324": "仁寶", "2376": "技嘉",
    "2377": "微星", "3017": "奇鋐", "3324": "雙鴻", "2383": "台光電", "2368": "金像電", "2313": "華通",
    "2345": "智邦", "4938": "和碩", "2603": "長榮", "2609": "陽明", "2615": "萬海", "2618": "長榮航",
    "2610": "華航", "1301": "台塑", "1303": "南亞", "1326": "台化", "6505": "台塑化", "2002": "中鋼",
    "1513": "中興電", "1519": "華城", "1504": "東元", "1605": "華新", "2014": "中鴻", "9921": "巨大",
    "2451": "創見", "6215": "和椿", "4566": "時碩工業", "3293": "鈊象", "2455": "全新", "3406": "玉晶光",
    "3044": "健鼎", "2360": "致茂", "2404": "漢唐", "6139": "亞翔", "2395": "研華", "2492": "華新科",
    "3702": "大聯大", "2347": "聯強", "2352": "佳世達", "2498": "宏達電", "3035": "智原", "3189": "景碩",
    "6239": "力成", "2401": "凌陽", "3665": "貿聯-KY", "3653": "健策", "6414": "樺漢", "2059": "川湖",
    "3596": "智易", "6285": "啟碁", "2481": "強茂", "2891": "中信金", "2881": "富邦金", "2882": "國泰金",
    # 上櫃
    "5483": "中美晶", "6488": "環球晶", "5347": "世界先進", "3105": "穩懋", "8069": "元太", "3529": "力旺",
    "6182": "合晶", "3227": "原相", "8299": "群聯", "5274": "信驊", "6121": "新普",
}


# ---------------------------------------------------------------- 單檔評估
def _clip_step(x: float, steps: list) -> float:
    """steps = [(門檻, 分數), ...] 由大到小,回傳第一個 x >= 門檻 的分數。"""
    for th, pts in steps:
        if x >= th:
            return pts
    return 0.0


def assess(hist: pd.DataFrame, symbol: str) -> dict:
    """回傳 {ok, verdict(適合/普通/不適合/無法評估), score, fails, warns, goods, metrics}。"""
    if not sc.is_tw_symbol(symbol):
        return {"ok": False, "verdict": "無法評估", "score": None, "fails": [], "warns": [],
                "goods": [], "short": "目前只評估台股的當沖適合度", "metrics": {}}
    if hist is None or len(hist) < 30:
        return {"ok": False, "verdict": "無法評估", "score": None, "fails": [], "warns": [],
                "goods": [], "short": "資料不足 30 天(可能是新上市)", "metrics": {}}

    d = hist.tail(20)
    prev = hist["Close"].shift(1).tail(20)
    rng = ((d["High"] - d["Low"]) / prev).dropna()
    range_med = float(rng.median())
    value20 = float((d["Close"] * d["Volume"]).mean())          # 元
    lots20 = float(d["Volume"].mean()) / 1000
    price = float(hist["Close"].iloc[-1])
    chg = (d["Close"] / prev - 1).abs()
    locked = int((((d["High"] - d["Low"]) / d["Close"] < 0.004) & (chg > 0.085)).sum())   # 一字鎖死漲跌停
    tick_ratio = sc.market_of(symbol).tick(price) / price
    last_vol = float(hist["Volume"].iloc[-1])
    rel_vol = last_vol / float(d["Volume"].mean()) if float(d["Volume"].mean()) > 0 else float("nan")
    v_e = value20 / 1e8
    etf = sc.is_etf(symbol)

    fails, warns, goods = [], [], []
    if v_e < 1:
        fails.append(f"成交值太低:近 20 日平均只有 {(f'{v_e:.2f} 億' if v_e >= 0.1 else f'{value20 / 1e4:,.0f} 萬')},進出容易滑價、掛單可能成交不了")
    elif v_e < 3:
        warns.append(f"成交值偏低({v_e:.1f} 億),大單進出會有滑價")
    else:
        goods.append(f"成交值足夠({v_e:.1f} 億/日,約 {lots20:,.0f} 張)")

    if range_med < 0.012:
        fails.append(f"日內振幅太小:中位數只有 {range_med:.1%},扣掉來回成本約 {COST_RT:.2%} 後幾乎沒有空間")
    elif range_med < 0.018:
        warns.append(f"日內振幅偏小({range_med:.1%}),成本占比高")
    elif range_med > 0.07:
        warns.append(f"日內振幅極大({range_med:.1%}),跳動劇烈、停損容易被掃,風險很高")
    else:
        goods.append(f"日內振幅 {range_med:.1%}(是來回成本的 {range_med / COST_RT:.0f} 倍)")

    if locked >= 2:
        fails.append(f"近 20 日有 {locked} 天一字鎖死漲/跌停,可能買不到或賣不掉")
    elif locked == 1:
        warns.append("近 20 日有 1 天鎖死漲/跌停")

    if etf:
        warns.append("ETF 的日內振幅通常較小;證交稅率與個股不同,請自行確認")
    if tick_ratio > 0.004:
        warns.append(f"升降單位占股價 {tick_ratio:.2%},一跳就是不小的成本")
    if rel_vol == rel_vol and rel_vol < 0.5:
        warns.append(f"最近一天量能只有 20 日均量的 {rel_vol:.0%},人氣偏冷")
    elif rel_vol == rel_vol and rel_vol > 3:
        warns.append(f"最近一天量能是 20 日均量的 {rel_vol:.1f} 倍,可能已過熱(消息面行情)")

    score = (_clip_step(v_e, [(10, 35), (5, 30), (2, 22), (1, 12)])
             + _clip_step(range_med, [(0.045, 40), (0.035, 34), (0.025, 26), (0.018, 15), (0.012, 6)])
             + _clip_step(range_med / COST_RT, [(8, 10), (5, 7), (3, 3)])
             + _clip_step(1 / max(tick_ratio, 1e-9), [(1000, 5), (500, 3), (250, 1)])
             + (10 if rel_vol == rel_vol and 0.8 <= rel_vol <= 3 else (6 if rel_vol == rel_vol and rel_vol > 3 else 2)))
    score = float(min(100, score))

    if fails:
        verdict = "不適合"
    elif score >= 65:
        verdict = "適合"
    elif score >= 45:
        verdict = "普通"
    else:
        verdict = "不適合"
        if not fails:
            fails.append(f"綜合條件偏弱(評分 {score:.0f}/100):量或振幅不足以支撐當沖")
    short = {"不適合": fails[0].split(":")[0] if fails else "條件偏弱",
             "普通": "條件普通,可小量或觀望", "適合": "量夠、振幅夠"}[verdict]
    return {"ok": True, "verdict": verdict, "score": score, "fails": fails, "warns": warns, "goods": goods,
            "short": short,
            "metrics": {"value20_e": v_e, "lots20": lots20, "range_med": range_med, "locked": locked,
                        "rel_vol": rel_vol, "price": price, "tick_ratio": tick_ratio}}


def direction_of(hist: pd.DataFrame) -> str:
    """盤前方向參考:收盤 > 5 日線 > 20 日線 → 偏多;反之偏空;其餘雙向(看開盤後突破哪邊)。"""
    c = hist["Close"]
    ma5, ma20 = float(c.tail(5).mean()), float(c.tail(20).mean())
    last = float(c.iloc[-1])
    if last > ma5 > ma20:
        return "偏多"
    if last < ma5 < ma20:
        return "偏空"
    return "雙向"


# ---------------------------------------------------------------- 股票池批次抓取
def _parse(data: pd.DataFrame, tickers: list) -> dict:
    out = {}
    if data is None or data.empty:
        return out
    for t in tickers:
        try:
            d = data[t] if isinstance(data.columns, pd.MultiIndex) else data
        except KeyError:
            continue
        try:
            d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
        except KeyError:
            continue
        d = d[d["Volume"] > 0]
        if len(d) >= 30:
            d = d.copy()
            d.index = sc._clean_index(d.index)
            out[t] = d
    return out


def load_pool_daily(codes: list, chunk: int = 40) -> dict:
    """批次抓日線。回傳 {symbol: df};抓不到的上市代碼會再試上櫃(.TWO)。"""
    import yfinance as yf

    def dl(tickers):
        got = {}
        for i in range(0, len(tickers), chunk):
            part = tickers[i:i + chunk]
            try:
                data = yf.download(part, period="8mo", interval="1d", auto_adjust=False, group_by="ticker",
                                   threads=True, progress=False)
            except Exception:  # noqa: BLE001
                continue
            got.update(_parse(data, part))
        return got

    res = dl([f"{c}.TW" for c in codes])
    missing = [c for c in codes if f"{c}.TW" not in res]
    if missing:
        res.update(dl([f"{c}.TWO" for c in missing]))
    return res


def rank_pool(loader=load_pool_daily, now=None) -> dict:
    """回傳 {rows(依評分高到低,不含不適合), n_pool, n_loaded, n_excluded, as_of}。"""
    import watchlist as wl           # 延遲載入,避免循環匯入

    codes = list(POOL)
    data = loader(codes)
    rows, excluded = [], 0
    as_of = None
    cost_day, _ = sc.roundtrip_cost(True, 1.0, 0.0015)
    params = sc.OrbParams()
    for sym, df in data.items():
        code = sym.split(".")[0]
        try:
            hist, price, prev, live = wl.split_live(df, sym, now)
            a = assess(hist, sym)
            if not a["ok"] or a["verdict"] == "不適合":
                excluded += 1
                continue
            as_of = hist.index[-1].date() if as_of is None or hist.index[-1].date() > as_of else as_of
            plan = None
            try:
                plan = sc.build_plan(sym, hist, pd.DataFrame(), params, cost_day, None)
            except Exception:  # noqa: BLE001
                plan = None
            rows.append({"code": code, "symbol": sym, "name": POOL.get(code, ""), "price": float(hist["Close"].iloc[-1]),
                         "chg": float(hist["Close"].iloc[-1] / hist["Close"].iloc[-2] - 1) if len(hist) > 1 else float("nan"),
                         "dir": direction_of(hist), "a": a, "plan": plan})
        except Exception:  # noqa: BLE001  單檔壞資料不影響整體
            excluded += 1
    rows.sort(key=lambda r: (-r["a"]["score"], -r["a"]["metrics"]["value20_e"]))
    return {"rows": rows, "n_pool": len(codes), "n_loaded": len(data), "n_excluded": excluded, "as_of": as_of}
