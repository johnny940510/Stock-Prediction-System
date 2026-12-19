"""
stock_core.py — 資料載入、特徵、台股當沖規則(開盤區間突破)與回測。不含任何 UI。
介面在 app.py(Streamlit)。僅供學習研究,不構成投資建議。
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, roc_auc_score

FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"

# 國際市場 / 總經代理指標(yfinance 代號)
MACRO_TICKERS = {
    "sp500": "^GSPC",       # 美股大盤
    "sox": "^SOX",          # 費城半導體
    "vix": "^VIX",          # 恐慌指數
    "usd_idx": "DX-Y.NYB",  # 美元指數
    "us10y": "^TNX",        # 美國 10 年期公債殖利率
    "usdtwd": "TWD=X",      # 美元兌台幣
    "oil": "CL=F",          # 原油
}
MACRO_LABELS = {
    "sp500": "美股 S&P500", "sox": "費城半導體", "vix": "VIX 恐慌指數", "usd_idx": "美元指數",
    "us10y": "美債10年殖利率", "usdtwd": "美元/台幣", "oil": "原油",
}

_STOCK_LIST = None  # 台股清單快取


def _clean_index(idx) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(idx))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def load_institutional(stock_id: str, start: str, end: str | None, token: str = "") -> pd.DataFrame:
    """三大法人買賣超(單位:股)。回傳 index=日期, 欄位 foreign / trust / dealer(買進-賣出)。"""
    params = {
        "dataset": "TaiwanStockInstitutionalInvestorsBuySell",
        "data_id": stock_id,
        "start_date": start,
    }
    if end:
        params["end_date"] = end
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = requests.get(FINMIND_URL, params=params, headers=headers, timeout=60)
    r.raise_for_status()
    js = r.json()
    if js.get("status") not in (200, None) or not js.get("data"):
        raise RuntimeError(f"FinMind 沒有回傳資料:{js.get('msg')}")

    raw = pd.DataFrame(js["data"])
    raw["net"] = raw["buy"] - raw["sell"]

    def group(name: str) -> str:
        if name.startswith("Foreign"):
            return "foreign"
        if name.startswith("Investment_Trust"):
            return "trust"
        if name.startswith("Dealer"):
            return "dealer"
        return "other"

    raw["grp"] = raw["name"].map(group)
    out = raw[raw["grp"] != "other"].pivot_table(
        index="date", columns="grp", values="net", aggfunc="sum"
    )
    out.index = _clean_index(out.index)
    for k in ("foreign", "trust", "dealer"):
        if k not in out:
            out[k] = 0.0
    return out[["foreign", "trust", "dealer"]].sort_index()


def load_macro(start: str, end: str | None) -> pd.DataFrame:
    """回傳各指標的收盤水位(欄位 = MACRO_TICKERS 的 key)。抓不到的會略過。"""
    import yfinance as yf

    raw = yf.download(
        list(MACRO_TICKERS.values()), start=start, end=end,
        auto_adjust=True, progress=False,
    )["Close"]
    inv = {v: k for k, v in MACRO_TICKERS.items()}
    raw = raw.rename(columns=inv)
    missing = [c for c in MACRO_TICKERS if c not in raw or raw[c].isna().all()]
    if missing:
        print(f"[警告] 這些總經指標抓不到,已略過:{missing}")
    raw = raw.drop(columns=missing, errors="ignore")
    raw.index = _clean_index(raw.index)
    return raw.sort_index()


def _has_data(symbol: str) -> bool:
    import yfinance as yf

    try:
        return not yf.download(symbol, period="10d", auto_adjust=True, progress=False).empty
    except Exception:
        return False


def tw_stock_list(token: str = "") -> pd.DataFrame:
    """FinMind 的台股清單(代號、名稱、上市/上櫃)。失敗回傳空表,不影響其他功能。"""
    global _STOCK_LIST
    if _STOCK_LIST is None:
        try:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            r = requests.get(FINMIND_URL, params={"dataset": "TaiwanStockInfo"},
                             headers=headers, timeout=60)
            r.raise_for_status()
            df = pd.DataFrame(r.json()["data"])
            _STOCK_LIST = (df.drop_duplicates("stock_id")[["stock_id", "stock_name", "type"]]
                           .reset_index(drop=True))
        except Exception as e:
            print(f"[提示] 無法載入台股名稱清單({e}),目前只能用代號查詢")
            _STOCK_LIST = pd.DataFrame(columns=["stock_id", "stock_name", "type"])
    return _STOCK_LIST


def _tw_symbol(code: str, token: str) -> str | None:
    """台股代號 → yfinance 代號。上市 .TW、上櫃 .TWO;清單查不到就兩種都試。"""
    lst = tw_stock_list(token)
    row = lst[lst["stock_id"] == code]
    is_otc = len(row) > 0 and str(row.iloc[0]["type"]).lower() == "tpex"
    for suf in ((".TWO", ".TW") if is_otc else (".TW", ".TWO")):
        if _has_data(code + suf):
            return code + suf
    return None


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).rolling(n).mean()
    down = (-d.clip(upper=0)).rolling(n).mean()
    return 100 - 100 / (1 + up / down)


def price_features(df: pd.DataFrame) -> pd.DataFrame:
    c, v = df["Close"], df["Volume"]
    f = pd.DataFrame(index=df.index)
    f["ret_1"] = c.pct_change()
    f["ret_5"] = c.pct_change(5)
    f["ret_10"] = c.pct_change(10)
    f["ma5_ratio"] = c / c.rolling(5).mean() - 1
    f["ma20_ratio"] = c / c.rolling(20).mean() - 1
    f["ma60_ratio"] = c / c.rolling(60).mean() - 1
    f["volatility_20"] = f["ret_1"].rolling(20).std()
    f["rsi_14"] = rsi(c)
    macd = c.ewm(span=12).mean() - c.ewm(span=26).mean()
    f["macd_hist"] = (macd - macd.ewm(span=9).mean()) / c
    f["vol_ratio"] = v / v.rolling(20).mean()
    return f.replace([np.inf, -np.inf], np.nan)


def inst_features(inst: pd.DataFrame, volume: pd.Series) -> pd.DataFrame:
    """法人買賣超 / 當日成交量,避免數值隨股價與成交量規模漂移。"""
    net = inst.reindex(volume.index)
    f = pd.DataFrame(index=volume.index)
    for k in ("foreign", "trust", "dealer"):
        f[f"{k}_net_ratio"] = net[k] / volume
    f["total_net_ratio"] = net.sum(axis=1, min_count=3) / volume
    f["foreign_5d"] = f["foreign_net_ratio"].rolling(5).sum()
    f["trust_5d"] = f["trust_net_ratio"].rolling(5).sum()
    return f.replace([np.inf, -np.inf], np.nan)


def macro_features(macro: pd.DataFrame, idx: pd.DatetimeIndex) -> pd.DataFrame:
    # 先把水位對齊到「本檔股票的交易日曆」(休市日用前值),再算變化,避免日曆錯位
    lv = macro.reindex(macro.index.union(idx)).ffill().reindex(idx)
    f = pd.DataFrame(index=idx)
    for k in lv.columns:
        if k == "us10y":                      # 殖利率用差分
            f[f"{k}_chg1"] = lv[k].diff()
            f[f"{k}_chg5"] = lv[k].diff(5)
        else:
            f[f"{k}_ret1"] = lv[k].pct_change()
            f[f"{k}_ret5"] = lv[k].pct_change(5)
    if "vix" in lv:
        f["vix_level"] = lv["vix"]
    return f.replace([np.inf, -np.inf], np.nan)


def make_model() -> RandomForestClassifier:
    return RandomForestClassifier(
        n_estimators=150, max_depth=5, min_samples_leaf=20,
        random_state=42, n_jobs=-1,
    )


def walk_forward(data: pd.DataFrame, cols: list[str], init_train: int = 750,
                 step: int = 20, gap: int = 1, window: int | None = None) -> pd.Series:
    """
    滾動式驗證:
        |---- 訓練(過去) ----| gap |-- 測試 step 天 --|
        往後滑動 step 天,重新訓練,再測下一段……直到資料結束。
    window=None → 擴張視窗(用所有過去資料);window=N → 只用最近 N 天(滾動視窗)。
    回傳每個測試日「隔天上漲」的預測機率。
    """
    proba = pd.Series(np.nan, index=data.index)
    n = len(data)
    if n <= init_train + step:
        raise ValueError(f"資料只有 {n} 筆,不夠做 walk-forward(init_train={init_train})")

    i = init_train
    while i < n:
        train_end = i - gap
        train_start = 0 if window is None else max(0, train_end - window)
        tr, te = data.iloc[train_start:train_end], data.iloc[i:i + step]
        if tr["y"].nunique() == 2:
            model = make_model().fit(tr[cols], tr["y"])
            proba.iloc[i:i + len(te)] = model.predict_proba(te[cols])[:, 1]
        i += step
    return proba.dropna()


def build_daytrade_dataset(df, inst=None, macro=None):
    """
    預測「開盤買、收盤賣」會不會賺(收盤 > 開盤)。
    決策時間點是開盤前,所以所有特徵都只用到『前一個交易日』為止(全部 shift(1)):
      價量指標、前一天的法人買賣超、前一晚的美股/總經。
    回傳 data、groups、latest(最新一筆特徵,用來預測下一個交易日)。
    """
    idx = df.index
    blocks = {"price": price_features(df)}
    if inst is not None:
        blocks["inst"] = inst_features(inst, df["Volume"])
    if macro is not None and not macro.empty:
        blocks["macro"] = macro_features(macro, idx)
    groups = {k: list(v.columns) for k, v in blocks.items()}
    X = pd.concat([b.shift(1) for b in blocks.values()], axis=1)
    latest = pd.concat([b.iloc[[-1]] for b in blocks.values()], axis=1)
    intraday = (df["Close"] / df["Open"] - 1).replace([np.inf, -np.inf], np.nan)
    data = (X.join((intraday > 0).astype(int).rename("y"))
             .join(intraday.rename("next_ret")).dropna())
    return data, groups, latest


def evaluate_daytrade(data: pd.DataFrame, proba: pd.Series, cost_rt: float) -> dict:
    y, r = data.loc[proba.index, "y"], data.loc[proba.index, "next_ret"]
    go = proba > 0.5                       # 模型說會漲才進場(開盤買、收盤賣)
    net = r - cost_rt
    try:
        auc = roc_auc_score(y, proba)
    except ValueError:
        auc = np.nan
    return {
        "days": len(y),
        "auc": auc,
        "acc": accuracy_score(y, go.astype(int)),
        "base": max(y.mean(), 1 - y.mean()),
        "n_trades": int(go.sum()),
        "win": float((net[go] > 0).mean()) if go.any() else np.nan,
        "avg_trade": float(net[go].mean()) if go.any() else np.nan,
        "always_long": float(net.mean()),   # 對照:不看模型、每天都做多
    }


# =====================================================================
# 行情載入
# =====================================================================
def is_tw_symbol(symbol: str) -> bool:
    return symbol.upper().endswith((".TW", ".TWO"))


def is_etf(symbol: str) -> bool:
    """台股代號以 00 開頭視為 ETF / ETN(升降單位與證交稅和個股不同)。"""
    return is_tw_symbol(symbol) and symbol.split(".")[0].startswith("00")


def _flatten(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


def _load_price_finmind(code: str, start: str, end, token: str = "") -> pd.DataFrame:
    """Yahoo 抓不到時的備援(只支援台股日線,未還原權息)。"""
    params = {"dataset": "TaiwanStockPrice", "data_id": code, "start_date": start}
    if end:
        params["end_date"] = end
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = requests.get(FINMIND_URL, params=params, headers=headers, timeout=60)
    r.raise_for_status()
    js = r.json()
    if not js.get("data"):
        raise RuntimeError(f"FinMind 沒有 {code} 的日線資料:{js.get('msg')}")
    raw = pd.DataFrame(js["data"]).rename(columns={
        "open": "Open", "max": "High", "min": "Low", "close": "Close", "Trading_Volume": "Volume"})
    raw.index = _clean_index(raw["date"])
    df = raw[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    return df[df["Close"] > 0].sort_index()


def load_price(ticker: str, start: str, end=None, token: str = "") -> pd.DataFrame:
    """日線 OHLCV。先用 yfinance,台股失敗時改用 FinMind。"""
    import yfinance as yf

    err = None
    try:
        df = yf.download(ticker, start=start, end=end, auto_adjust=True, progress=False)
        if df is not None and not df.empty:
            df = _flatten(df)
            df.index = _clean_index(df.index)
            df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
            return df[df["Close"] > 0]
    except Exception as e:  # noqa: BLE001
        err = e
    if is_tw_symbol(ticker):
        return _load_price_finmind(ticker.split(".")[0], start, end, token)
    raise ValueError(f"抓不到 {ticker} 的資料" + (f"({err})" if err else ""))


@dataclass(frozen=True)
class SessionCfg:
    open: time
    close: time
    tz: str


TW_SESSION = SessionCfg(time(9, 0), time(13, 30), "Asia/Taipei")
US_SESSION = SessionCfg(time(9, 30), time(16, 0), "America/New_York")


def session_cfg(symbol: str):
    """盤中規則只支援台股與美股;其他市場回傳 None。"""
    s = symbol.upper()
    if is_tw_symbol(s):
        return TW_SESSION
    if "." not in s and not s.startswith("^") and "=" not in s:
        return US_SESSION
    return None


def load_intraday(symbol: str, interval: str = "5m", period: str = "60d", cfg=None) -> pd.DataFrame:
    """5 分 K(Yahoo 最多提供近 60 天)。index = 交易所當地時間(無時區),只保留正規盤。"""
    cfg = cfg or session_cfg(symbol)
    if cfg is None:
        return pd.DataFrame()
    import yfinance as yf

    try:
        df = yf.download(symbol, period=period, interval=interval, auto_adjust=True, progress=False)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    df = _flatten(df)
    idx = pd.DatetimeIndex(df.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx
    df.index = idx.tz_convert(cfg.tz).tz_localize(None)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    return df.between_time(cfg.open, cfg.close)


def drop_unfinished_bar(df: pd.DataFrame, now=None) -> pd.DataFrame:
    """台股盤中執行時,日線最後一筆是還沒收盤的資料,要排除。"""
    from zoneinfo import ZoneInfo

    now = now or datetime.now(ZoneInfo("Asia/Taipei"))
    if df.index[-1].date() == now.date() and (now.hour, now.minute) < (13, 45):
        return df.iloc[:-1]
    return df


# =====================================================================
# 代號 / 名稱查詢(讓使用者可以輸入「任何」股票)
# =====================================================================
def find_candidates(text: str, token: str = "") -> list:
    """回傳 [(代號或 ticker, 顯示名稱)]。名稱有多檔時回傳多筆,讓使用者選。"""
    t = text.strip()
    if not t:
        return []
    if "." in t or re.fullmatch(r"\^?[A-Za-z][A-Za-z0-9\-=]*", t):
        return [(t.upper(), t.upper())]
    lst = tw_stock_list(token)
    if re.fullmatch(r"\d{4,6}[A-Za-z]?", t):
        code = t.upper()
        row = lst[lst["stock_id"] == code]
        name = str(row.iloc[0]["stock_name"]) if len(row) else ""
        return [(code, f"{code} {name}".strip())]
    hits = lst[lst["stock_name"] == t]
    if hits.empty:
        hits = lst[lst["stock_name"].str.contains(t, regex=False, na=False)]
    return [(str(r["stock_id"]), f"{r['stock_id']} {r['stock_name']}") for _, r in hits.head(10).iterrows()]


def to_symbol(key: str, token: str = ""):
    """find_candidates 的結果 → 可下載的 yfinance 代號(順便確認抓得到資料)。"""
    if re.fullmatch(r"\d{4,6}[A-Z]?", key):
        return _tw_symbol(key, token)
    return key if _has_data(key) else None


# =====================================================================
# 台股交易規則:升降單位、漲跌停、成本
# =====================================================================
@dataclass(frozen=True)
class Market:
    tw: bool = True
    etf: bool = False

    def tick(self, price: float) -> float:
        if not self.tw:
            return 0.01
        if self.etf:
            return 0.01 if price < 50 else 0.05
        for limit, t in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
            if price < limit:
                return t
        return 5.0

    def snap(self, price: float, mode: str = "nearest") -> float:
        tick = self.tick(price)
        q = price / tick
        if mode == "down":
            n = math.floor(q + 1e-9)
        elif mode == "up":
            n = math.ceil(q - 1e-9)
        else:
            n = math.floor(q + 0.5)
        return round(n * tick, 4)


def market_of(symbol: str) -> Market:
    return Market(tw=is_tw_symbol(symbol), etf=is_etf(symbol))


def price_limits(prev_close: float, mk: Market):
    """台股漲跌幅 10%:跌停價無條件進位、漲停價無條件捨去到升降單位。非台股回傳 None。"""
    if not mk.tw:
        return None
    return mk.snap(prev_close * 0.9, "up"), mk.snap(prev_close * 1.1, "down")


def roundtrip_cost(is_tw: bool, fee_discount: float = 1.0, tax: float = 0.0015, override=None):
    """當沖來回成本(比例)。台股:手續費 0.1425% 買賣各一次 × 折扣 + 當沖證交稅。"""
    if override is not None:
        return override, "自訂"
    if is_tw:
        return (2 * 0.001425 * fee_discount + tax,
                f"手續費 0.1425%×{fee_discount:g} 買賣各一次 + 證交稅 {tax:.2%}")
    return 0.0, "非台股,未計入成本"


# =====================================================================
# 日線統計:關鍵價位、波動、跳空、成本
# =====================================================================
def pivot_levels(df: pd.DataFrame):
    last = df.iloc[-1]
    H, L, C = float(last["High"]), float(last["Low"]), float(last["Close"])
    P = (H + L + C) / 3
    levels = {"R2": P + (H - L), "R1": 2 * P - L, "P": P, "S1": 2 * P - H, "S2": P - (H - L)}
    return levels, (H, L, C)


def range_stats(df: pd.DataFrame, n: int = 60) -> dict:
    C = float(df["Close"].iloc[-1])
    tr = pd.concat([df["High"] - df["Low"],
                    (df["High"] - df["Close"].shift()).abs(),
                    (df["Low"] - df["Close"].shift()).abs()], axis=1).max(axis=1)
    atr = float(tr.rolling(14).mean().iloc[-1])
    up = (df["High"] / df["Open"] - 1).iloc[-n:]          # 開盤後最高點漲幅
    dn = (1 - df["Low"] / df["Open"]).iloc[-n:]           # 開盤後最低點跌幅
    rng = ((df["High"] - df["Low"]) / df["Open"]).iloc[-n:]
    return {
        "atr": atr, "atr_pct": atr / C,
        "up_med": float(up.median()), "up_q75": float(up.quantile(.75)),
        "dn_med": float(dn.median()), "dn_q75": float(dn.quantile(.75)),
        "range_med": float(rng.median()),
        "vol20": float(df["Volume"].tail(20).mean()),
        "value20": float((df["Close"] * df["Volume"]).tail(20).mean()),
        "n": n,
    }


GAP_BINS = [-np.inf, -0.01, -0.003, 0.003, 0.01, np.inf]
GAP_LABELS = ["跳空下跌 >1%", "低開 0.3~1%", "平開 ±0.3%", "高開 0.3~1%", "跳空上漲 >1%"]


def classify_gap(gap: float) -> str:
    return str(pd.cut([gap], GAP_BINS, labels=GAP_LABELS, right=False)[0])


def gap_table(df: pd.DataFrame, n: int = 750) -> pd.DataFrame:
    t = pd.DataFrame({
        "gap": df["Open"] / df["Close"].shift(1) - 1,
        "oc": df["Close"] / df["Open"] - 1,
        "up": df["High"] / df["Open"] - 1,
        "dn": 1 - df["Low"] / df["Open"],
    }).iloc[-n:].replace([np.inf, -np.inf], np.nan).dropna()
    t["bin"] = pd.cut(t["gap"], GAP_BINS, labels=GAP_LABELS, right=False)
    g = t.groupby("bin", observed=False)
    return pd.DataFrame({
        "n": g.size(),
        "p_up": g["oc"].apply(lambda s: float((s > 0).mean()) if len(s) else np.nan),
        "mean_oc": g["oc"].mean(), "mean_up": g["up"].mean(), "mean_dn": g["dn"].mean(),
    })


def cost_stats(df: pd.DataFrame, cost_rt: float, n: int = 750) -> dict:
    oc = (df["Close"] / df["Open"] - 1).iloc[-n:]
    lng, sht = oc - cost_rt, -oc - cost_rt
    return {"n": len(oc), "long_avg": float(lng.mean()), "long_win": float((lng > 0).mean()),
            "short_avg": float(sht.mean()), "short_win": float((sht > 0).mean())}


def nearest_level(price: float, levels: dict, tol: float = 0.0025) -> str:
    """價格附近(±tol)有沒有關鍵價位,有就回傳說明文字。"""
    best, best_d = None, None
    for name, v in levels.items():
        d = abs(price / v - 1) if v else None
        if d is not None and d <= tol and (best_d is None or d < best_d):
            best, best_d = (name, v), d
    return f"接近 {best[0]} {best[1]:,.2f}" if best else ""


# =====================================================================
# 籌碼與國際盤
# =====================================================================
def institutional_recent(inst, n: int = 5):
    """最近 n 日三大法人買賣超(張)。沒有資料回傳 None。"""
    if inst is None or len(inst) == 0:
        return None
    t = (inst.tail(n) / 1000).copy()
    t["total"] = t.sum(axis=1)
    return t


def macro_overnight(macro):
    """最新一筆國際市場/總經指標與單日變化。"""
    if macro is None or len(macro) == 0:
        return None
    rows = []
    for k in macro.columns:
        s = macro[k].dropna()
        if len(s) < 2:
            continue
        last, prev = float(s.iloc[-1]), float(s.iloc[-2])
        is_yield = k == "us10y"
        rows.append({"name": MACRO_LABELS.get(k, k), "last": last,
                     "chg": last - prev if is_yield else last / prev - 1,
                     "is_pct": not is_yield, "date": s.index[-1].date()})
    return pd.DataFrame(rows)


# =====================================================================
# 開盤區間突破(Opening Range Breakout, ORB)規則 —— 進出場價格的來源
#
#   1. 開盤後 or_minutes 分鐘(預設 15)形成「開盤區間」高點 / 低點
#   2. 區間形成後,價格突破高點 +1 檔 → 做多;跌破低點 -1 檔 → 放空(可關閉)
#   3. 停損 = 區間另一端(限制在 min~max 風險比例內);目標 = 進場價 ± R × 風險
#   4. 目標 / 停損 / 時間(收盤前 exit_before_close 分鐘)誰先到就出場
#   5. 進場截止:收盤前 entry_cutoff_before_close 分鐘後不再進場
#
#   回測的保守假設:同一根 K 棒同時碰到停損與目標 → 算停損;進場那根只檢查停損;
#   跳空越過價位 → 以開盤價成交;同一根 K 棒兩邊都突破 → 不交易。
# =====================================================================
@dataclass(frozen=True)
class OrbParams:
    or_minutes: int = 15
    r_multiple: float = 1.5
    min_risk_pct: float = 0.003
    max_risk_pct: float = 0.015
    exit_before_close: int = 15
    entry_cutoff_before_close: int = 60
    allow_short: bool = True


def split_sessions(intra: pd.DataFrame) -> dict:
    if intra is None or intra.empty:
        return {}
    return {d: g for d, g in intra.groupby(intra.index.date)}


def session_complete(s: pd.DataFrame, cfg: SessionCfg, tol_min: int = 10) -> bool:
    end = datetime.combine(s.index[-1].date(), cfg.close) - timedelta(minutes=tol_min)
    return s.index[-1] >= end


def vwap(s: pd.DataFrame) -> pd.Series:
    tp = (s["High"] + s["Low"] + s["Close"]) / 3
    v = s["Volume"].replace(0, np.nan)
    return (tp * v).cumsum() / v.cumsum()


def _risk_plan(side: str, entry: float, or_high: float, or_low: float, p: OrbParams, mk: Market):
    tick = mk.tick(entry)
    raw = (entry - or_low) if side == "long" else (or_high - entry)
    risk = min(max(raw, entry * p.min_risk_pct, 2 * tick), entry * p.max_risk_pct)
    risk = max(risk, tick)
    if side == "long":
        stop = mk.snap(entry - risk, "down")
    else:
        stop = mk.snap(entry + risk, "up")
    risk = abs(entry - stop)                      # 停損對齊升降單位後,以實際風險計算目標
    target = mk.snap(entry + p.r_multiple * risk if side == "long" else entry - p.r_multiple * risk, "nearest")
    return stop, target, risk


def simulate_orb(s: pd.DataFrame, cfg: SessionCfg, p: OrbParams, mk: Market,
                 cost_rt: float, complete: bool = True) -> dict:
    """單日模擬。complete=False 代表盤中(資料還沒到收盤),可能回傳 or_forming / waiting / open。"""
    day = s.index[0].date()
    open_dt, close_dt = datetime.combine(day, cfg.open), datetime.combine(day, cfg.close)
    or_end = (open_dt + timedelta(minutes=p.or_minutes)).time()
    t_exit = (close_dt - timedelta(minutes=p.exit_before_close)).time()
    t_cut = (close_dt - timedelta(minutes=p.entry_cutoff_before_close)).time()
    res = {"date": day, "state": "or_forming", "side": None, "or_open": np.nan, "or_high": np.nan,
           "or_low": np.nan, "trig_long": np.nan, "trig_short": np.nan, "entry": np.nan, "stop": np.nan,
           "target": np.nan, "risk": np.nan, "exit": np.nan, "entry_time": None, "exit_time": None,
           "exit_reason": None, "gross": np.nan, "net": np.nan, "r": np.nan, "last": np.nan,
           "t_exit": t_exit, "t_cut": t_cut}
    or_bars = s[s.index.time < or_end]
    rest = s[s.index.time >= or_end]
    if or_bars.empty:
        res["state"] = "no_data"
        return res
    res["or_open"] = float(or_bars["Open"].iloc[0])
    res["or_high"] = float(or_bars["High"].max())
    res["or_low"] = float(or_bars["Low"].min())
    res["last"] = float(s["Close"].iloc[-1])
    if rest.empty:
        res["state"] = "or_forming" if not complete else "no_data"
        return res

    trig_l = mk.snap(res["or_high"] + mk.tick(res["or_high"]), "up")                 # 高點上方一檔
    trig_s = mk.snap(res["or_low"] - mk.tick(res["or_low"] - 1e-6), "down")          # 低點下方一檔
    res["trig_long"], res["trig_short"] = trig_l, trig_s

    side = entry = stop = target = risk = entry_ts = None
    exit_px = exit_ts = reason = None
    cut = False
    for ts, b in rest.iterrows():
        tm = ts.time()
        o, h, l = float(b["Open"]), float(b["High"]), float(b["Low"])
        if side is None:
            if tm >= t_cut:
                cut = True
                break
            hit_l = h >= trig_l
            hit_s = p.allow_short and l <= trig_s
            if hit_l and hit_s:
                res["state"], res["entry_time"] = "ambiguous", ts
                return res
            if not (hit_l or hit_s):
                continue
            side = "long" if hit_l else "short"
            entry = max(trig_l, o) if side == "long" else min(trig_s, o)
            stop, target, risk = _risk_plan(side, entry, res["or_high"], res["or_low"], p, mk)
            entry_ts = ts
            if (side == "long" and l <= stop) or (side == "short" and h >= stop):
                exit_px, exit_ts, reason = stop, ts, "stop"      # 進場同一根:順序未知,保守算停損
                break
            continue
        if tm >= t_exit:
            exit_px, exit_ts, reason = o, ts, "time"
            break
        if side == "long":
            if l <= stop:
                exit_px, reason = min(stop, o), "stop"
            elif h >= target:
                exit_px, reason = max(target, o), "target"
        else:
            if h >= stop:
                exit_px, reason = max(stop, o), "stop"
            elif l <= target:
                exit_px, reason = min(target, o), "target"
        if reason:
            exit_ts = ts
            break

    if side is None:
        res["state"] = "no_trade" if (complete or cut) else "waiting"
        return res

    res.update(side=side, entry=entry, stop=stop, target=target, risk=risk, entry_time=entry_ts)
    if reason is None:
        last = float(rest["Close"].iloc[-1])
        if not complete:
            res["state"] = "open"
            gross = ((last - entry) if side == "long" else (entry - last)) / entry
            res.update(gross=gross, net=gross - cost_rt, r=gross / (risk / entry), last=last)
            return res
        exit_px, exit_ts, reason = last, rest.index[-1], "eod"
    gross = ((exit_px - entry) if side == "long" else (entry - exit_px)) / entry
    res.update(state="closed", exit=exit_px, exit_time=exit_ts, exit_reason=reason,
               gross=gross, net=gross - cost_rt, r=gross / (risk / entry))
    return res


def summarize_trades(t: pd.DataFrame) -> dict:
    empty = {"days": 0, "trades": 0, "win": np.nan, "avg_net": np.nan, "avg_r": np.nan,
             "total_net": np.nan, "best": np.nan, "worst": np.nan, "target_n": 0, "stop_n": 0,
             "time_n": 0, "long_n": 0, "short_n": 0, "ambiguous": 0}
    if t is None or t.empty:
        return empty
    c = t[t["state"] == "closed"]
    out = dict(empty, days=len(t), trades=len(c), ambiguous=int((t["state"] == "ambiguous").sum()))
    if c.empty:
        return out
    out.update(
        win=float((c["net"] > 0).mean()), avg_net=float(c["net"].mean()), avg_r=float(c["r"].mean()),
        total_net=float(c["net"].sum()), best=float(c["net"].max()), worst=float(c["net"].min()),
        target_n=int((c["exit_reason"] == "target").sum()), stop_n=int((c["exit_reason"] == "stop").sum()),
        time_n=int(c["exit_reason"].isin(["time", "eod"]).sum()),
        long_n=int((c["side"] == "long").sum()), short_n=int((c["side"] == "short").sum()))
    return out


def backtest_orb(intra: pd.DataFrame, cfg: SessionCfg, p: OrbParams, mk: Market, cost_rt: float):
    """用近 60 天 5 分 K 回測同一套規則。回傳 (逐日結果 DataFrame, 摘要 dict)。"""
    rows = [simulate_orb(s, cfg, p, mk, cost_rt, complete=True)
            for s in split_sessions(intra).values() if session_complete(s, cfg)]
    trades = pd.DataFrame(rows)
    return trades, summarize_trades(trades)


def sweep_exit_time(intra, cfg, p, mk, cost_rt, offsets=(150, 90, 30, 15)) -> pd.DataFrame:
    """比較不同『強制出場時間』的歷史表現,回答『什麼時候出場比較好』。"""
    rows = []
    for off in offsets:
        pp = replace(p, exit_before_close=off, entry_cutoff_before_close=max(p.entry_cutoff_before_close, off))
        _, sm = backtest_orb(intra, cfg, pp, mk, cost_rt)
        t_exit = (datetime.combine(datetime.today().date(), cfg.close) - timedelta(minutes=off)).strftime("%H:%M")
        rows.append({"exit_time": t_exit, **sm})
    return pd.DataFrame(rows)


def typical_or_width(sessions: dict, cfg: SessionCfg, p: OrbParams) -> float:
    vals = []
    for s in sessions.values():
        or_end = (datetime.combine(s.index[0].date(), cfg.open) + timedelta(minutes=p.or_minutes)).time()
        ob = s[s.index.time < or_end]
        if len(ob) >= max(1, p.or_minutes // 5):
            vals.append((ob["High"].max() - ob["Low"].min()) / ob["Open"].iloc[0])
    return float(np.median(vals)) if vals else float("nan")


def time_stats(intra: pd.DataFrame, cfg: SessionCfg):
    """日高/日低最常出現在哪個時段、成交量在一天中的分布(近 60 天 5 分 K)。"""
    sessions = [s for s in split_sessions(intra).values() if session_complete(s, cfg)]
    if not sessions:
        return None
    total = int((datetime.combine(datetime.today().date(), cfg.close)
                 - datetime.combine(datetime.today().date(), cfg.open)).total_seconds() // 60)
    edges = [0, 30, 90, int(round(total * 0.67 / 5) * 5), int(round(total * 0.89 / 5) * 5), total]
    base = datetime.combine(datetime.today().date(), cfg.open)
    labels = [f"{(base + timedelta(minutes=a)).strftime('%H:%M')}-{(base + timedelta(minutes=b)).strftime('%H:%M')}"
              for a, b in zip(edges[:-1], edges[1:])]
    hi, lo, vol_share = [], [], []
    for s in sessions:
        o = datetime.combine(s.index[0].date(), cfg.open)
        mins = np.array([(ts - o).total_seconds() / 60 for ts in s.index])
        hi.append(mins[int(np.argmax(s["High"].values))])
        lo.append(mins[int(np.argmin(s["Low"].values))])
        vb = pd.Series(s["Volume"].values, index=(mins // 30).astype(int)).groupby(level=0).sum()
        vol_share.append(vb / vb.sum())

    def dist(xs):
        c = pd.cut(pd.Series(xs), bins=edges[:-1] + [total + 1], labels=labels, right=False)
        return c.value_counts(normalize=True).reindex(labels).fillna(0.0)

    vp = pd.concat(vol_share, axis=1).mean(axis=1).sort_index()
    vp.index = [f"{(base + timedelta(minutes=30 * int(i))).strftime('%H:%M')}" for i in vp.index]
    return {"n_days": len(sessions), "high": dist(hi), "low": dist(lo), "volume": vp}


# =====================================================================
# 進出場計畫(給 UI 直接顯示)
# =====================================================================
def _side_plan(side, entry, stop, target, risk, cost_rt, p, t_exit):
    sign = 1 if side == "long" else -1
    return {
        "side": side, "label": "做多(突破買進)" if side == "long" else "放空(跌破賣出)",
        "entry": entry, "stop": stop, "target": target,
        "breakeven": entry * (1 + sign * cost_rt),
        "risk_pct": risk / entry, "reward_pct": abs(target - entry) / entry,
        "net_reward_pct": abs(target - entry) / entry - cost_rt,
        "rr": abs(target - entry) / risk if risk else np.nan,
        "t_exit": t_exit.strftime("%H:%M") if hasattr(t_exit, "strftime") else str(t_exit),
    }


def build_plan(symbol: str, df: pd.DataFrame, intra: pd.DataFrame, p: OrbParams, cost_rt: float,
               open_price=None, now=None):
    """
    依目前時間決定模式並產生進出場價位:
      pre    盤前:用『前日收盤(或你輸入的開盤價)+ 歷史典型開盤區間』估計價位
      live   盤中:用今天實際的開盤區間,並重播規則顯示目前狀態
      closed 收盤後:重播今天的模擬交易
    """
    from zoneinfo import ZoneInfo

    cfg = session_cfg(symbol)
    if cfg is None:
        return None
    mk = market_of(symbol)
    now = now or datetime.now(ZoneInfo(cfg.tz)).replace(tzinfo=None)
    levels, (H, L, C) = pivot_levels(df)
    all_levels = dict(levels)
    all_levels.update({"前日高": H, "前日低": L, "前日收": C})
    lim = price_limits(C, mk)
    if lim:
        all_levels.update({"跌停": lim[0], "漲停": lim[1]})

    sessions = split_sessions(intra)
    today = now.date()
    today_s = sessions.get(today) if now.time() >= cfg.open else None
    hist = {d: s for d, s in sessions.items() if session_complete(s, cfg) and d != today}
    if today_s is not None and session_complete(today_s, cfg):
        hist[today] = today_s

    mode, estimated, sim = "pre", False, None
    plans = {}
    if today_s is not None:
        close_plus = (datetime.combine(today, cfg.close) + timedelta(minutes=5)).time()
        complete = now.time() >= close_plus
        mode = "closed" if complete else "live"
        sim = simulate_orb(today_s, cfg, p, mk, cost_rt, complete=complete)
    else:
        w = typical_or_width(hist, cfg, p)
        if not np.isfinite(w):                                  # 沒有盤中資料:用日線估計
            w = 0.35 * range_stats(df)["range_med"]
        estimated = True
        base = open_price if open_price else C
        or_h, or_l = base * (1 + w / 2), base * (1 - w / 2)
        t_exit = (datetime.combine(today, cfg.close) - timedelta(minutes=p.exit_before_close)).time()
        t_cut = (datetime.combine(today, cfg.close) - timedelta(minutes=p.entry_cutoff_before_close)).time()
        sim = {"state": "pre", "date": None, "or_open": base, "or_high": or_h, "or_low": or_l,
               "trig_long": mk.snap(or_h + mk.tick(or_h), "up"),
               "trig_short": mk.snap(or_l - mk.tick(or_l - 1e-6), "down"),
               "side": None, "t_exit": t_exit, "t_cut": t_cut, "or_width": w}

    for side in ("long", "short"):
        if side == "short" and not p.allow_short:
            continue
        if sim.get("side") == side and np.isfinite(sim.get("entry", np.nan)):
            e, st, tg, rk = sim["entry"], sim["stop"], sim["target"], sim["risk"]
        else:
            e = sim.get("trig_long") if side == "long" else sim.get("trig_short")
            if e is None or not np.isfinite(e):
                continue
            st, tg, rk = _risk_plan(side, e, sim["or_high"], sim["or_low"], p, mk)
        plans[side] = _side_plan(side, e, st, tg, rk, cost_rt, p, sim["t_exit"])

    chart_date = today if today_s is not None else (max(hist) if hist else None)
    chart_s = today_s if today_s is not None else (hist.get(chart_date) if chart_date else None)
    state = sim["state"]
    t_open_str = (datetime.combine(today, cfg.open) + timedelta(minutes=p.or_minutes)).strftime("%H:%M")
    texts = {
        "pre": f"尚未開盤:以下為預估價位。開盤後 {p.or_minutes} 分鐘({t_open_str})會用實際開盤區間更新,屆時請重新整理。",
        "or_forming": f"開盤區間形成中,{t_open_str} 後才有進場價位。",
        "waiting": "等待突破:價格觸及下列進場價才進場。",
        "open": f"已模擬進場({'做多' if sim.get('side') == 'long' else '放空'}),目前持倉中,請依停損/目標/時間出場。",
        "closed": "今日模擬交易已結束(見下方結果)。",
        "no_trade": "今日沒有觸發進場(收盤前或進場截止前都沒突破)。",
        "ambiguous": "同一根 K 棒同時突破兩邊,規則不進場。",
        "no_data": "今天的盤中資料不足,無法判斷。",
    }
    return {
        "mode": mode, "state": state, "estimated": estimated, "cfg": cfg, "mk": mk, "sim": sim,
        "plans": plans, "levels": all_levels, "chart_session": chart_s, "chart_date": chart_date,
        "last_price": float(chart_s["Close"].iloc[-1]) if chart_s is not None else None,
        "last_bar_time": chart_s.index[-1] if chart_s is not None else None,
        "status": texts.get(state, ""), "or_minutes": p.or_minutes,
        "t_start": t_open_str, "t_cut": sim["t_cut"].strftime("%H:%M"), "t_exit": sim["t_exit"].strftime("%H:%M"),
    }


# =====================================================================
# 開盤前方向模型(選用,較慢)
# =====================================================================
def run_direction_model(df, inst, macro, cost_rt, init_train: int = 750, step: int = 120):
    data, groups, latest = build_daytrade_dataset(df, inst, macro)
    if len(data) < 300:
        return None
    cols = [c for g in groups.values() for c in g]
    proba = walk_forward(data, cols, min(init_train, len(data) // 2), step, gap=0)
    m = evaluate_daytrade(data, proba, cost_rt)
    m["p_today"] = None
    if not latest[cols].isna().any(axis=None):
        m["p_today"] = float(make_model().fit(data[cols], data["y"]).predict_proba(latest[cols])[0][1])
    m["edge"] = bool(m["auc"] >= 0.53 and m["avg_trade"] > 0 and m["avg_trade"] > m["always_long"])
    m["features"] = list(groups)
    return m


# =====================================================================
# 持股攻防戰術:均線、葛蘭碧八大法則、攻擊/防守價位、情境操作表
#
#   * 價格取「目前最新價」:盤中用 5 分 K 最新價(Yahoo 可能延遲),收盤後用收盤價
#   * 攻擊價位 = 上方最近的壓力(前高、均線、長 K 棒 3/4 與 1/2、等幅測量、樞紐點…)
#   * 防守價位 = 下方最近的支撐(前低、均線、起漲點、樞紐點、成本價…)
#   * 情境表依持有張數分批:每碰到一道防守就「考慮減碼」,措辭是參考,不是指令
# =====================================================================
CIRCLED = {1: "①", 2: "②", 3: "③", 4: "④", 5: "⑤", 6: "⑥", 7: "⑦", 8: "⑧"}
MA_SLOPE_THR = {5: 0.002, 10: 0.0015, 20: 0.001, 60: 0.0005}   # 3 日斜率門檻
DIR_TEXT = {"up": "向上", "down": "向下", "flat": "走平"}


def index_symbol(symbol: str) -> str:
    return "^TWII" if is_tw_symbol(symbol) else "^GSPC"


def load_index_move(symbol: str):
    """大盤(台股加權 / S&P500)最新漲跌幅。Yahoo 日線最後一根盤中就是最新價。失敗回傳 None。"""
    import yfinance as yf

    sym = index_symbol(symbol)
    try:
        d = yf.download(sym, period="10d", interval="1d", auto_adjust=True, progress=False)
        d = _flatten(d).dropna(subset=["Close"])
        if len(d) < 2:
            return None
        return {"symbol": sym, "name": "大盤" if sym == "^TWII" else "S&P500",
                "chg": float(d["Close"].iloc[-1] / d["Close"].iloc[-2] - 1),
                "date": _clean_index(d.index)[-1].date()}
    except Exception:  # noqa: BLE001
        return None


def with_live_bar(df: pd.DataFrame, intra: pd.DataFrame, cfg, now):
    """今天的日線還沒出來時,把今天的 5 分 K 彙整成一根日 K 接在後面。回傳 (df_ext, 今日盤中資料或 None, 是否盤中)。"""
    if cfg is None or intra is None or intra.empty or now.time() < cfg.open or df.index[-1].date() >= now.date():
        return df, None, False
    s = split_sessions(intra).get(now.date())
    if s is None:
        return df, None, False
    bar = pd.DataFrame({"Open": [float(s["Open"].iloc[0])], "High": [float(s["High"].max())],
                        "Low": [float(s["Low"].min())], "Close": [float(s["Close"].iloc[-1])],
                        "Volume": [float(s["Volume"].sum())]}, index=[pd.Timestamp(now.date())])
    close_plus = (datetime.combine(now.date(), cfg.close) + timedelta(minutes=5)).time()
    return pd.concat([df, bar]), s, now.time() < close_plus


def _dir(series: pd.Series, back: int, thr: float):
    r = float(series.iloc[-1] / series.iloc[-1 - back] - 1)
    return ("up" if r > thr else "down" if r < -thr else "flat"), r


def granville(df: pd.DataFrame, n: int, lookback: int = 5) -> dict:
    """葛蘭碧八大法則(以 n 日均線判斷):買點 ①突破 ②假跌破 ③回測不破 ④超跌反彈;賣點 ⑤跌破 ⑥假突破 ⑦反彈不過 ⑧超漲回落。"""
    close, high, low = df["Close"], df["High"], df["Low"]
    ma = close.rolling(n).mean()
    if ma.dropna().shape[0] < 40:
        return {"n": n, "ok": False}
    thr = MA_SLOPE_THR.get(n, 0.001)
    cur_dir, slope = _dir(ma, 3, thr)
    prior_dir, _ = _dir(ma.iloc[:-3], 5, thr)
    dev = (close / ma - 1).dropna()
    hist = dev.iloc[-250:]
    lo_thr, hi_thr = float(hist.quantile(0.05)), float(hist.quantile(0.95))
    c, m = close.iloc[-lookback:].values, ma.iloc[-lookback:].values
    h, l = high.iloc[-lookback:].values, low.iloc[-lookback:].values
    above = bool(c[-1] > m[-1])
    dev_now = float(dev.iloc[-1])
    bounce = bool(close.iloc[-1] >= close.iloc[-2])
    dipped = bool((c[:-1] < m[:-1]).any())
    popped = bool((c[:-1] > m[:-1]).any())
    rec_below = bool((c[-4:-1] < m[-4:-1]).any())
    rec_above = bool((c[-4:-1] > m[-4:-1]).any())
    mv = float(m[-1])
    hits = []

    def hit(no, name, side, desc):
        hits.append({"no": no, "mark": CIRCLED[no], "name": name, "side": side, "desc": desc})

    if above and rec_below and prior_dir == "down" and cur_dir in ("flat", "up"):
        hit(1, "突破(多頭起漲)", "buy", f"價格由下往上站回 {n} 日線 {mv:,.2f},均線由下彎轉為{DIR_TEXT[cur_dir]}")
    if above and cur_dir == "up" and prior_dir == "up" and dipped:
        hit(2, "假跌破", "buy", f"{n} 日線向上,近幾天曾跌破又站回 {mv:,.2f}")
    if above and cur_dir == "up" and bool((c >= m).all()) and bool((l <= m * 1.01).any()):
        hit(3, "回測不破", "buy", f"{n} 日線向上,回測 {mv:,.2f} 附近未跌破")
    if dev_now <= lo_thr and bounce:
        hit(4, "超跌反彈", "buy", f"乖離率 {dev_now:+.1%},落在近一年最低 5% 區間,出現反彈")
    if (not above) and rec_above and prior_dir in ("up", "flat") and cur_dir in ("flat", "down"):
        hit(5, "跌破(空頭起跌)", "sell", f"價格由上往下跌破 {n} 日線 {mv:,.2f},均線轉為{DIR_TEXT[cur_dir]}")
    if (not above) and cur_dir == "down" and prior_dir == "down" and popped:
        hit(6, "假突破", "sell", f"{n} 日線向下,近幾天曾站上又跌回 {mv:,.2f} 之下")
    if (not above) and cur_dir == "down" and bool((c <= m).all()) and bool((h >= m * 0.99).any()):
        hit(7, "反彈不過", "sell", f"{n} 日線向下,反彈到 {mv:,.2f} 附近無法站上")
    if dev_now >= hi_thr and not bounce:
        hit(8, "超漲回落", "sell", f"乖離率 {dev_now:+.1%},落在近一年最高 5% 區間,開始回落")
    return {"n": n, "ok": True, "ma": mv, "dir": cur_dir, "slope3": slope, "prior_dir": prior_dir,
            "above": above, "dev": dev_now, "hits": hits}


def _cluster(cands: list, price: float, side: str, min_dist: float, tol: float = 0.01, max_width: float = 0.02):
    """把相近的價位合併成一個區間。side='up' 找上方壓力,'down' 找下方支撐。"""
    if side == "up":
        pool = sorted([c for c in cands if c["price"] >= price * (1 + min_dist)], key=lambda c: c["price"])
    else:
        pool = sorted([c for c in cands if c["price"] <= price * (1 - min_dist)], key=lambda c: -c["price"])
    out = []
    for c in pool:
        cl = out[-1] if out else None
        if cl and abs(c["price"] / cl["edge"] - 1) <= tol and \
                max(cl["hi"], c["price"]) / min(cl["lo"], c["price"]) - 1 <= max_width:
            cl["lo"], cl["hi"] = min(cl["lo"], c["price"]), max(cl["hi"], c["price"])
            cl["edge"] = c["price"]
            cl["items"].append(c)
        else:
            out.append({"lo": c["price"], "hi": c["price"], "edge": c["price"], "items": [c]})
    return out


def _fmt_range(lo: float, hi: float, mk: Market) -> str:
    a, b = mk.snap(lo, "nearest"), mk.snap(hi, "nearest")
    f = lambda x: f"{x:,.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{int(x):,}"  # noqa: E731
    return f(a) if a == b else f"{f(a)}～{f(b)}"


def _labels(cl: dict, k: int = 3) -> str:
    seen, out = set(), []
    for it in sorted(cl["items"], key=lambda i: {"base": 0, "candle": 1, "ma": 2, "swing": 3, "prev": 4}.get(i["kind"], 9)):
        if it["label"] not in seen:
            seen.add(it["label"])
            out.append(it["label"])
    return "、".join(out[:k])


def build_tactics(symbol: str, name: str, df: pd.DataFrame, intra: pd.DataFrame, lots: int = 1,
                  cost=None, now=None, index_move=None) -> dict:
    """持股攻防戰術:狀態判斷、攻擊/防守價位、情境操作表、葛蘭碧法則說明。"""
    from zoneinfo import ZoneInfo

    if len(df) < 90:
        return {"ok": False, "reason": "日線資料不足 90 天,無法判斷均線與葛蘭碧法則。"}
    cfg = session_cfg(symbol)
    mk = market_of(symbol)
    now = now or datetime.now(ZoneInfo(cfg.tz if cfg else "Asia/Taipei")).replace(tzinfo=None)
    ext, sess, live = with_live_bar(df, intra, cfg, now)
    appended = len(ext) > len(df)
    hist = ext.iloc[:-1] if appended else ext             # 已完成的日 K
    cur = ext.iloc[-1]
    price = float(cur["Close"])
    prev_close = float(ext["Close"].iloc[-2])
    chg = price / prev_close - 1
    ref = hist.iloc[-1]                                    # 參考日(盤中 = 前一日;收盤後 = 今日)
    ref_name = "前日" if appended else "今日"
    rs = range_stats(hist)
    atr_pct = rs["atr_pct"]

    # ---- 均線與葛蘭碧 ----
    g5, g20, g60 = granville(ext, 5), granville(ext, 20), granville(ext, 60)
    if not (g5.get("ok") and g20.get("ok")):
        return {"ok": False, "reason": "資料不足,無法計算均線。"}
    ma = {n: float(ext["Close"].rolling(n).mean().iloc[-1]) for n in (5, 10, 20, 60)}

    # ---- 趨勢狀態 ----
    idx_chg = index_move["chg"] if index_move else None
    rel = None if idx_chg is None else chg - idx_chg
    above5 = price >= ma[5]
    if above5 and g5["dir"] == "up" and price >= ma[20]:
        state, state_text = "strong", "偏多"
    elif above5:
        state, state_text = "rebound", "反彈整理,不追高"
    elif g5["dir"] == "down":
        state, state_text = "weak", "弱勢,防守優先"
    else:
        state, state_text = "pullback", "拉回整理,觀察支撐"
    reason = ""
    if state != "weak" and (chg <= -0.03 or (rel is not None and rel <= -0.02)):
        state, state_text = "weak", "弱勢,防守優先"
        reason = "盤中跌幅大" if chg <= -0.03 else "明顯弱於大盤"

    # ---- 候選價位 ----
    cands = []

    def add(p_, label, kind):
        if p_ is not None and np.isfinite(p_) and p_ > 0:
            cands.append({"price": float(p_), "label": label, "kind": kind})

    for n in (5, 10, 20, 60):
        add(ma[n], f"{n}日線", "ma")
    add(ref["High"], f"{ref_name}高", "prev")
    add(ref["Low"], f"{ref_name}低", "prev")
    add(ref["Close"], f"{ref_name}收", "prev")
    if appended:
        add(cur["High"], "今日高", "prev")
        add(cur["Low"], "今日低", "prev")
    for n in (5, 20, 60):
        add(hist["High"].tail(n).max(), f"近{n}日高", "swing")
        add(hist["Low"].tail(n).min(), f"近{n}日低", "swing")
    for k, v in pivot_levels(hist)[0].items():
        if k != "P":
            add(v, k, "swing")
    # 大 K 棒:最近 3 根內漲跌幅 >= 5% 的那根
    ret = hist["Close"].pct_change()
    big = None
    for i in range(1, 4):
        if len(hist) > i and abs(ret.iloc[-i]) >= 0.05:
            big = (hist.iloc[-i], float(hist["Close"].iloc[-i - 1]), ret.iloc[-i])
            break
    big_note = ""
    if big:
        bar, pc0, r0 = big
        c1 = float(bar["Close"])
        if r0 > 0:
            add(pc0 + 0.5 * (c1 - pc0), "長紅K 1/2", "candle")
            add(pc0 + 0.75 * (c1 - pc0), "長紅K 3/4", "candle")
            add(pc0, "起漲點", "base")
            add(c1 + (c1 - pc0), "等幅測量", "candle")
            big_note = f"近期有長紅 K 棒(+{r0:.1%}),以其 1/2、3/4、起漲點與等幅測量作為攻防參考。"
        else:
            add(pc0 + 0.5 * (c1 - pc0), "長黑K 1/2", "candle")
            add(pc0, "起跌點", "base")
            big_note = f"近期有長黑 K 棒({r0:.1%}),以其 1/2 與起跌點作為壓力參考。"
    if cost:
        add(cost, "成本價", "base")

    min_dist = max(0.008, 0.3 * atr_pct)
    attack = _cluster(cands, price, "up", min_dist)[:3]
    defense = _cluster(cands, price, "down", min_dist)[:5]
    for k_ in (1.0, 2.0):                                # 上方沒壓力(創高)時,用 ATR 延伸補足
        if len(attack) < 2:
            v = price * (1 + k_ * atr_pct)
            attack.append({"lo": v, "hi": v, "edge": v, "items": [{"price": v, "label": f"ATR 延伸 +{k_:g}", "kind": "swing"}]})
    for k_ in (1.0, 1.8, 2.6):
        if len(defense) < 3:
            v = price * (1 - k_ * atr_pct)
            defense.append({"lo": v, "hi": v, "edge": v, "items": [{"price": v, "label": f"ATR 延伸 -{k_:g}", "kind": "swing"}]})
    attack.sort(key=lambda c: c["lo"])
    defense.sort(key=lambda c: -c["hi"])
    for cl in attack + defense:
        cl["text"] = _fmt_range(cl["lo"], cl["hi"], mk)
        cl["why"] = _labels(cl)
    A = attack[:2]
    D = defense[:2]

    # ---- 情境操作表 ----
    f1 = lambda x: _fmt_range(x, x, mk)  # noqa: E731
    fx = lambda x: f"{x:,.2f}".rstrip("0").rstrip(".")  # noqa: E731  現價用精確價格,不對齊升降單位
    N = max(int(lots), 0)
    holder = N > 0
    rows = []

    def rem(k):
        return f"{k} 張" if holder else "—"

    words = {
        "strong": ("中期轉強觀察", "繼續進攻", "偏多續抱", "正常拉回觀察", "提高警戒"),
        "rebound": ("強勢突破,轉強觀察", "站穩才算轉強,不追價", "反彈整理,不追高", "拉回觀察", "提高警戒"),
        "pullback": ("強勢突破,轉強觀察", "站穩才算轉強", "拉回整理,觀察支撐", "拉回觀察", "提高警戒"),
        "weak": ("恢復進攻", "止跌觀察", "防守警戒", "", ""),
    }[state]
    weak = state == "weak"
    if len(A) >= 2:
        rows.append((f"{'站回' if weak else '突破'} {f1(A[1]['hi'])}", words[0], rem(N)))
    if len(A) >= 1:
        rows.append((f"{'站回' if weak else '突破'} {f1(A[0]['hi'])}" + ("" if weak else " 並站穩"), words[1], rem(N)))
    rows.append((f"現價 {fx(price)}" if weak else f"{fx(price)}～{A[0]['text'].split('～')[0]}", words[2], rem(N)))

    per_step = -(-N // 3) if N else 0                       # 每道防守減幾張(最多分 3 批)
    need = min(3, -(-N // per_step)) if N else 1
    n_zone = 0 if weak else max(0, min(2 if need >= 2 else 1, len(defense) - need))
    if n_zone >= 1:
        rows.append((f"{D[0]['text'].split('～')[-1]}～{fx(price)}", words[3], rem(N)))
    if n_zone >= 2:
        rows.append((f"{D[1]['text'].split('～')[-1]}～{D[0]['text'].split('～')[0]}", words[4], rem(N)))
    triggers = defense[n_zone:n_zone + need]
    left, trig_rows = N, []
    for i, cl in enumerate(triggers):
        take = min(per_step, left) if holder else 0
        left -= take
        why = f"({cl['why']})" if cl["why"] else ""
        if not holder:
            act = "轉弱,不宜進場"
        elif left == 0:
            act = "考慮賣出最後 1 張" if take == 1 else f"考慮全數出場(剩 {take} 張)"
        else:
            act = f"考慮{'再' if i else ''}減碼 {take} 張"
        rows.append((f"有效跌破 {cl['text']}{why}", act, rem(left)))
        trig_rows.append((cl, take, left))

    # ---- 說明文字 ----
    pl = None if not cost else price / cost - 1
    tw_note = ""
    lim = price_limits(prev_close, mk)
    if lim and price >= lim[1]:
        tw_note = "漲停"
    elif lim and price <= lim[0]:
        tw_note = "跌停"
    if rel is None:
        rel_text = ""
    elif rel >= 0.01:
        rel_text = "明顯強於大盤"
    elif rel >= 0.004:
        rel_text = "略強於大盤"
    elif rel > -0.004:
        rel_text = "與大盤走勢相近"
    elif rel > -0.01:
        rel_text = "略弱於大盤"
    else:
        rel_text = "明顯弱於大盤"
    idx_text = f",{index_move['name']} {idx_chg:+.2%}" if index_move else ""
    if live and sess is not None:
        head = f"{sess.index[-1]:%H:%M},{name} {fx(price)} 元({chg:+.2%}){idx_text}" + (f",{rel_text}" if rel_text else "") + "。"
    else:
        head = f"{'今日' if appended or ref.name.date() == now.date() else '最近'}收盤 {fx(price)} 元({chg:+.2%}){'『' + tw_note + '』' if tw_note else ''}{idx_text}" \
               + (f",{rel_text}" if rel_text else "") + "。"
    hold_line = ""
    if holder:
        hold_line = f"目前持有 {N} 張" + (f",成本 {cost:,.2f},{'獲利' if pl >= 0 else '虧損'} {pl:+.2%}" if cost else "") \
                    + f",{state_text}。"
    elif cost is None:
        hold_line = f"未持有(以下為關鍵價位參考),{state_text}。"

    # ---- 葛蘭碧說明 ----
    bullets = []
    bullets.append(f"目前 5 日線推算約 {ma[5]:,.2f} 元,{DIR_TEXT[g5['dir']]};20 日線 {ma[20]:,.2f} 元{DIR_TEXT[g20['dir']]}"
                   + (f";60 日線 {ma[60]:,.2f} 元{DIR_TEXT[g60['dir']]}" if g60.get("ok") else "") + "。")
    for g in (g5, g20):
        for h in g["hits"]:
            bullets.append(f"【{g['n']}日線】{h['mark']}{h['name']}:{h['desc']}")
    if not (g5["hits"] or g20["hits"]):
        bullets.append("5 日線與 20 日線目前都沒有明確的葛蘭碧買賣點。")
    weak_msg = ("站回 5 日線前,反彈容易遇到 ⑦反彈不過;若站上後又跌破且無法收復,須提防 ⑥假突破賣出訊號。"
                if not above5 else
                f"股價仍在 5 日線 {ma[5]:,.2f} 之上,但{reason or '走勢偏弱'};若跌破 5 日線且無法收復,須提防 ⑤跌破 / ⑥假突破賣出訊號。")
    bullets.append({
        "weak": weak_msg,
        "strong": "回測 5 日線不破是 ③ 買點;若跌破 5 日線且 5 日線轉向下,須提防 ⑤ 跌破。",
        "pullback": "站穩 5 日線(②/③ 買點)前先觀察;跌破前低視為轉弱。",
        "rebound": "站上 5 日線但均線尚未向上,屬 ① 突破初期,要等均線走平/向上才算轉強;乖離過大須提防 ⑧ 超漲回落。",
    }[state])
    if price >= ma[20] and g20["dir"] == "up":
        mid = "中期多頭反轉成立(站上 20 日線且 20 日線向上)。"
    elif price >= ma[20] and g20["dir"] == "flat":
        mid = "中期多頭反轉接近成立(站上 20 日線,20 日線走平)。"
    else:
        mid = "中期多頭反轉尚未成立(" + ("20 日線仍向下" if g20["dir"] == "down" else "價格仍在 20 日線之下") + ")。"
    bullets.append(mid)
    if g5["hits"] and any(h["no"] == 4 for h in g5["hits"]):
        bullets.append("期待 ④ 超跌反彈轉為 ① 多頭起漲:需要站回 5 日線且 5 日線走平/向上。")

    vol_avg = float((hist if appended else hist.iloc[:-1])["Volume"].tail(5).mean())
    vol_ratio = float(cur["Volume"]) / vol_avg if vol_avg else float("nan")

    # ---- 結語 ----
    if holder and trig_rows:
        parts = [f"{f1(c['lo'])}(跌破考慮{'再' if i else ''}減碼 {t} 張)" for i, (c, t, _) in enumerate(trig_rows)]
        verb = "暫時續抱" if weak else "續抱"
        summary = f"現在 {fx(price)} 元,{verb} {N} 張;防守看 " + "、".join(parts) + "。"
        summary += f"站回 {f1(A[0]['hi'])} 才恢復偏多。" if weak else f"突破 {f1(A[0]['hi'])} 並站穩,偏多格局延續。"
    else:
        summary = (f"現在 {fx(price)} 元;站穩 {f1(A[0]['hi'])} 再觀察,跌破 {f1(D[0]['lo'])} 轉弱。")

    return {
        "ok": True, "live": live, "state": state, "state_text": state_text, "state_reason": reason,
        "price": price, "chg": chg, "lots": N, "cost": cost, "pl": pl, "rel": rel, "limit_note": tw_note,
        "last_time": sess.index[-1] if sess is not None else None,
        "header": head, "hold_line": hold_line, "ma": ma,
        "attack": attack, "defense": defense, "rows": rows, "bullets": bullets, "summary": summary,
        "g5": g5, "g20": g20, "big_note": big_note, "vol_ratio": vol_ratio,
        "ref_name": ref_name, "triggers": [(c["text"], t, l_) for c, t, l_ in trig_rows],
    }
