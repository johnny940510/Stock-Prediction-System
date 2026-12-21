"""
chips.py — 盤後籌碼:三大法人(外資、投信、自營商)買賣超 + 大盤技術面

資料來源(Yahoo 沒有法人資料,所以這部分用官方/公開資料):
  - 大盤三大法人買賣金額:證交所 BFI82U(上市,單位 元)
  - 個股三大法人買賣超:FinMind TaiwanStockInstitutionalInvestorsBuySell(上市+上櫃,單位 股);
    抓不到時,上市股票改用證交所 T86 日報當備援
  - 加權指數走勢:Yahoo ^TWII

重要:
  - 法人資料通常收盤後 15:00~17:00 陸續公布;還沒公布時,最新一天會是前一個交易日。
  - 『法人買超 → 偏多』只是常見解讀,不是定律。個股頁會用該股自己的歷史驗證,結果常常沒有明顯優勢。
  - 證交所/FinMind 偶爾會擋雲端主機或限流;抓不到時會回報原因,不會編造數字。
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; stock-watchlist/1.0)"}
FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"
BFI82U_URLS = ["https://www.twse.com.tw/rwd/zh/fund/BFI82U", "https://www.twse.com.tw/fund/BFI82U"]
T86_URLS = ["https://www.twse.com.tw/rwd/zh/fund/T86", "https://www.twse.com.tw/fund/T86"]
WHO = {"foreign": "外資", "trust": "投信", "dealer": "自營商"}


def _num(x) -> float:
    if x is None:
        return float("nan")
    s = str(x).replace(",", "").replace("+", "").strip()
    if s in ("", "--", "-", "N/A"):
        return float("nan")
    try:
        return float(s)
    except ValueError:
        return float("nan")


def _get_json(urls, params, get=requests.get, timeout=10, headers=None):
    last = None
    for u in urls:
        try:
            r = get(u, params=params, headers=headers or UA, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"{type(last).__name__}: {last}")


def streak(s: pd.Series) -> int:
    """連續買超(正)/賣超(負)的天數,從最新一天往回數。0 = 最新一天持平。"""
    n = 0
    sign = 0
    for v in s.dropna().iloc[::-1]:
        sg = 1 if v > 0 else (-1 if v < 0 else 0)
        if sg == 0:
            break
        if sign == 0:
            sign = sg
        if sg != sign:
            break
        n += 1
    return n * sign


# ============================================================ 大盤:三大法人買賣金額(證交所 BFI82U)
def parse_bfi82u(js: dict):
    """回傳 {'foreign','trust','dealer','total'}(單位 億元),或 None(沒有資料/非交易日)。"""
    if not js or js.get("stat") != "OK" or not js.get("data"):
        return None
    rows = {str(r[0]).strip(): _num(r[3]) for r in js["data"] if len(r) >= 4}
    f = rows.get("外資及陸資(不含外資自營商)", np.nan)
    fd = rows.get("外資自營商", 0.0)
    d1, d2 = rows.get("自營商(自行買賣)", np.nan), rows.get("自營商(避險)", np.nan)
    t = rows.get("投信", np.nan)
    tot = rows.get("合計", np.nan)
    if np.isnan(f) or np.isnan(t):
        return None
    out = {"foreign": (f + (0 if np.isnan(fd) else fd)) / 1e8, "trust": t / 1e8,
           "dealer": (np.nansum([d1, d2])) / 1e8, "total": tot / 1e8}
    return out


def load_market_flows(n_days: int = 10, today: date | None = None, get=requests.get, sleep: float = 0.3) -> dict:
    """往回找最近 n_days 個有資料的交易日。回傳 {'df': DataFrame(億元), 'errors': [..]}。"""
    today = today or date.today()
    rows, errors = [], []
    d, tried = today, 0
    while len(rows) < n_days and tried < n_days * 2 + 8:
        if d.weekday() < 5:
            tried += 1
            try:
                js = _get_json(BFI82U_URLS, {"type": "day", "dayDate": d.strftime("%Y%m%d"), "response": "json"}, get=get)
                r = parse_bfi82u(js)
                if r:
                    r["date"] = pd.Timestamp(d)
                    rows.append(r)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{d:%m/%d} {e}")
                if len(errors) >= 4 and not rows:       # 一直失敗就不要繼續打
                    break
            if sleep:
                time.sleep(sleep)
        d -= timedelta(days=1)
    if not rows:
        return {"df": pd.DataFrame(), "errors": errors}
    df = pd.DataFrame(rows).set_index("date").sort_index()
    return {"df": df[["foreign", "trust", "dealer", "total"]], "errors": errors}


# ============================================================ 個股:三大法人買賣超
def _finmind_chips(code: str, start: str, token: str = "", get=requests.get) -> pd.DataFrame:
    headers = dict(UA)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    js = _get_json([FINMIND_URL], {"dataset": "TaiwanStockInstitutionalInvestorsBuySell", "data_id": code,
                                   "start_date": start}, get=get, timeout=30, headers=headers)
    if js.get("status") not in (200, None) or not js.get("data"):
        raise RuntimeError(f"FinMind 沒有資料:{js.get('msg')}")
    raw = pd.DataFrame(js["data"])
    raw["net"] = raw["buy"].astype(float) - raw["sell"].astype(float)

    def grp(n: str) -> str:
        if n.startswith("Foreign"):
            return "foreign"
        if n.startswith("Investment_Trust"):
            return "trust"
        if n.startswith("Dealer"):
            return "dealer"
        return "other"

    raw["grp"] = raw["name"].map(grp)
    out = raw[raw["grp"] != "other"].pivot_table(index="date", columns="grp", values="net", aggfunc="sum")
    for k in ("foreign", "trust", "dealer"):
        if k not in out:
            out[k] = 0.0
    out.index = pd.to_datetime(out.index)
    out = out[["foreign", "trust", "dealer"]].fillna(0.0).sort_index()
    out["total"] = out.sum(axis=1)
    return out


def _t86_chips(code: str, n_days: int = 12, today: date | None = None, get=requests.get, sleep: float = 0.4) -> pd.DataFrame:
    """備援:證交所 T86(只有上市股票)。每個交易日打一次,只取近 n_days 天。"""
    today = today or date.today()
    rows = []
    d, tried = today, 0
    while len(rows) < n_days and tried < n_days * 2 + 8:
        if d.weekday() < 5:
            tried += 1
            try:
                js = _get_json(T86_URLS, {"date": d.strftime("%Y%m%d"), "selectType": "ALLBUT0999", "response": "json"}, get=get)
                if js.get("stat") == "OK" and js.get("data"):
                    fields = js["fields"]

                    def col(*keys):
                        for i, f in enumerate(fields):
                            if all(k in f for k in keys):
                                return i
                        return None

                    i_id = col("證券代號")
                    i_f, i_t = col("外陸資買賣超股數", "不含外資自營商") or col("外資買賣超股數"), col("投信買賣超股數")
                    i_d, i_all = col("自營商買賣超股數"), col("三大法人買賣超股數")
                    hit = next((r for r in js["data"] if str(r[i_id]).strip() == code), None)
                    if hit is not None and None not in (i_f, i_t, i_d):
                        rows.append({"date": pd.Timestamp(d), "foreign": _num(hit[i_f]), "trust": _num(hit[i_t]),
                                     "dealer": _num(hit[i_d]), "total": _num(hit[i_all]) if i_all is not None else np.nan})
            except Exception:  # noqa: BLE001
                pass
            if sleep:
                time.sleep(sleep)
        d -= timedelta(days=1)
    if not rows:
        raise RuntimeError("證交所 T86 也沒有資料(可能是上櫃股票,或被限流)")
    df = pd.DataFrame(rows).set_index("date").sort_index()
    df["total"] = df[["foreign", "trust", "dealer"]].sum(axis=1)
    return df


def load_stock_chips(code: str, start: str, token: str = "", get=requests.get, t86_days: int = 12):
    """回傳 (DataFrame 單位股, 來源說明)。失敗會丟出 RuntimeError,訊息說明原因。"""
    try:
        return _finmind_chips(code, start, token, get), "FinMind"
    except Exception as e1:  # noqa: BLE001
        if re.fullmatch(r"\d{4,6}", code):
            try:
                return _t86_chips(code, t86_days, get=get), "證交所 T86(備援,只有最近約 12 個交易日)"
            except Exception as e2:  # noqa: BLE001
                raise RuntimeError(f"FinMind:{e1};{e2}") from None
        raise RuntimeError(f"FinMind:{e1}") from None


# ============================================================ 個股籌碼判讀與回測
def summarize_stock(chips: pd.DataFrame, daily: pd.DataFrame | None = None) -> dict:
    """chips 單位股;daily 為日線(用成交量判斷買賣超是否有意義)。"""
    if chips is None or chips.empty:
        return {"ok": False}
    c = chips.tail(20)
    last = c.iloc[-1]
    vol5 = vol_last = None
    if daily is not None and len(daily):
        v = daily["Volume"].astype(float)
        vol5 = float(v.tail(5).sum())
        vol_last = float(v.iloc[-1])
    thr = 0.005 * vol5 if vol5 else 0.0                 # 5 日淨買賣要超過 5 日成交量的 0.5% 才算有意義

    def sgn(x, t):
        return 1 if x > t else (-1 if x < -t else 0)

    sums5 = {k: float(c[k].tail(5).sum()) for k in WHO}
    sums10 = {k: float(c[k].tail(10).sum()) for k in WHO}
    sts = {k: streak(c[k]) for k in WHO}
    score, reasons = 0.0, []
    w = {"foreign": 1.0, "trust": 1.0, "dealer": 0.5}
    for k in WHO:
        s5 = sgn(sums5[k], thr)
        if s5:
            score += w[k] * s5
            reasons.append(f"{WHO[k]}近 5 日{'買超' if s5 > 0 else '賣超'} {abs(sums5[k]) / 1000:,.0f} 張")
        if abs(sts[k]) >= 3 and k != "dealer":
            score += (1 if sts[k] > 0 else -1)
            reasons.append(f"{WHO[k]}連{'買' if sts[k] > 0 else '賣'} {abs(sts[k])} 日")
    verdict = "籌碼偏多" if score >= 2 else ("籌碼偏空" if score <= -2 else "籌碼中性")
    return {"ok": True, "last_date": chips.index[-1].date(), "last": {k: float(last[k]) for k in WHO},
            "last_total": float(last["total"]), "sums5": sums5, "sums10": sums10, "streaks": sts,
            "ratio_last": (float(last["total"]) / vol_last) if vol_last else float("nan"),
            "score": score, "verdict": verdict, "reasons": reasons, "n": len(chips)}


def chip_backtest(chips: pd.DataFrame, daily: pd.DataFrame, window: int = 5, fwd: int = 5) -> dict:
    """該股歷史:法人近 window 日合計買超(賣超)後,接下來 fwd 個交易日的報酬。"""
    if chips is None or daily is None or len(chips) < 60:
        return {"ok": False, "reason": "法人歷史資料不足 60 天(備援資料來源只有最近幾天)"}
    d = daily[["Close", "Volume"]].astype(float).copy()
    d.index = pd.DatetimeIndex(d.index).normalize()
    ch = chips.copy()
    ch.index = pd.DatetimeIndex(ch.index).normalize()
    j = d.join(ch[["total"]], how="inner")
    if len(j) < 60:
        return {"ok": False, "reason": "和日線對不上的天數太多"}
    j["net"] = j["total"].rolling(window).sum()
    j["thr"] = 0.005 * j["Volume"].rolling(window).sum()
    j["fwd"] = j["Close"].shift(-fwd) / j["Close"] - 1
    j = j.dropna(subset=["net", "thr", "fwd"])
    base = float(j["fwd"].mean())
    out = {"ok": True, "n": len(j), "window": window, "fwd": fwd, "base": base, "groups": {}}
    for name, m in (("法人買超", j["net"] > j["thr"]), ("法人賣超", j["net"] < -j["thr"])):
        g = j[m]["fwd"]
        out["groups"][name] = {"n": int(len(g)), "mean": float(g.mean()) if len(g) else float("nan"),
                               "win": float((g > 0).mean()) if len(g) else float("nan")}
    return out


# ============================================================ 大盤技術面 + 籌碼綜合判讀
def load_taiex(period: str = "2y") -> pd.DataFrame:
    import yfinance as yf

    import stock_core as sc

    df = yf.download("^TWII", period=period, interval="1d", auto_adjust=False, progress=False)
    df = sc._flatten(df).dropna(subset=["Close"])
    df.index = sc._clean_index(df.index)
    return df


def taiex_view(df: pd.DataFrame) -> dict:
    if df is None or len(df) < 65:
        return {"ok": False}
    c = df["Close"].astype(float)
    last, prev = float(c.iloc[-1]), float(c.iloc[-2])
    ma5, ma20, ma60 = (float(c.tail(n).mean()) for n in (5, 20, 60))
    trend = "多頭" if last > ma20 > ma60 else ("空頭" if last < ma20 < ma60 else "盤整")
    return {"ok": True, "date": df.index[-1].date(), "close": last, "chg_pts": last - prev, "chg": last / prev - 1,
            "ma5": ma5, "ma20": ma20, "ma60": ma60, "trend": trend,
            "r5": last / float(c.iloc[-6]) - 1, "r20": last / float(c.iloc[-21]) - 1,
            "d20": last / ma20 - 1, "high20": float(df["High"].tail(20).max()), "low20": float(df["Low"].tail(20).min())}


def market_chip_view(flows: pd.DataFrame) -> dict:
    """大盤三大法人(億元)綜合判讀。外資權重最大,金額 >= 100 億算明顯。"""
    if flows is None or flows.empty:
        return {"ok": False}
    last = flows.iloc[-1]
    s5 = {k: float(flows[k].tail(5).sum()) for k in WHO}
    sts = {k: streak(flows[k]) for k in WHO}
    score, reasons = 0.0, []
    f = float(last["foreign"])
    score += (2 if f >= 100 else 1 if f > 0 else -2 if f <= -100 else -1 if f < 0 else 0)
    reasons.append(f"外資當日{'買超' if f > 0 else '賣超'} {abs(f):,.0f} 億")
    t = float(last["trust"])
    score += (1 if t > 0 else -1 if t < 0 else 0)
    reasons.append(f"投信當日{'買超' if t > 0 else '賣超'} {abs(t):,.1f} 億")
    dl = float(last["dealer"])
    score += (0.5 if dl > 0 else -0.5 if dl < 0 else 0)
    if s5["foreign"] > 0:
        score += 0.5
    elif s5["foreign"] < 0:
        score -= 0.5
    reasons.append(f"外資近 5 日累計{'買超' if s5['foreign'] > 0 else '賣超'} {abs(s5['foreign']):,.0f} 億")
    if abs(sts["foreign"]) >= 3:
        reasons.append(f"外資連{'買' if sts['foreign'] > 0 else '賣'} {abs(sts['foreign'])} 日")
    verdict = "籌碼偏多" if score >= 2 else ("籌碼偏空" if score <= -2 else "籌碼中性")
    return {"ok": True, "date": flows.index[-1].date(), "last": {k: float(last[k]) for k in WHO},
            "total": float(last["total"]), "sums5": s5, "streaks": sts, "score": score, "verdict": verdict,
            "reasons": reasons}


def combine_view(chip: dict, tech: dict) -> str:
    """把籌碼與技術面放在一起說明(規則式)。"""
    if not chip.get("ok") and not tech.get("ok"):
        return "資料不足,無法判讀。"
    parts = []
    if tech.get("ok"):
        parts.append(f"技術面:加權指數 {tech['trend']},收盤 {tech['close']:,.0f},距 20 日線 {tech['d20']:+.1%}")
    if chip.get("ok"):
        parts.append(f"籌碼面:{chip['verdict']}({chip['date']})")
    if chip.get("ok") and tech.get("ok"):
        bull_c, bear_c = chip["verdict"] == "籌碼偏多", chip["verdict"] == "籌碼偏空"
        if (tech["trend"] == "多頭" and bull_c):
            parts.append("兩者同向偏多,短線資金面支持續強;仍要留意漲多後的獲利了結。")
        elif (tech["trend"] == "空頭" and bear_c):
            parts.append("兩者同向偏空,反彈宜保守,留意風險。")
        elif (tech["trend"] == "多頭" and bear_c):
            parts.append("趨勢偏多但法人在賣,可能是高檔調節,留意是否出現轉弱。")
        elif (tech["trend"] == "空頭" and bull_c):
            parts.append("趨勢偏空但法人在買,可能是低檔承接或反彈,需要等價格站回 20 日線確認。")
        else:
            parts.append("方向不明確,宜觀望或降低部位。")
    return "；".join(parts[:2]) + ("。" if len(parts) > 2 else "") + (parts[2] if len(parts) > 2 else "")


# ============================================================ 每日排程預先抓好的快取(data/ 資料夾)
import os as _os

DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "data")


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def read_cache(name: str, today: date | None = None, max_stale_ok: bool = False):
    """讀 data/<name>.csv。回傳 (df 或 None, 是否夠新)。夠新=最後日期 >= 上一個平日。"""
    p = _os.path.join(DATA_DIR, name)
    if not _os.path.exists(p):
        return None, False
    try:
        df = pd.read_csv(p, index_col=0, parse_dates=True)
    except Exception:  # noqa: BLE001
        return None, False
    if df.empty:
        return None, False
    today = today or date.today()
    fresh = df.index[-1].date() >= _prev_weekday(today)
    return df, fresh


def write_cache(name: str, df: pd.DataFrame) -> None:
    _os.makedirs(DATA_DIR, exist_ok=True)
    df.to_csv(_os.path.join(DATA_DIR, name), index_label="date")
