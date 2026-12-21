"""
watchlist.py — 觀察清單:任意股號 → 進場區間 / 出場區間(只用 Yahoo 日線)

做法(波段「回檔承接、反彈出場」,持有幾天到幾週,不是當沖):
  1. 蒐集候選價位:5/10/20/60 日線、前日高低收、近 5/20/60 日高低、樞紐點、
     近 5 日內的長紅/長黑 K 棒(1/2、3/4、起漲點)
  2. 進場區間:現價下方「最有力的支撐區」(多個不同來源重疊,例如 起漲點 + 近期低點)
  3. 出場區間:進場區間上方、至少有一段報酬空間之後的第一個「壓力區」
  4. 停損:進場區間下緣再往下一小段
  5. 用同一套規則在這檔股票自己的歷史上回測(每 5 天算一次區間、之後 20 個交易日內看會不會成交、
     先到目標還是先到停損),讓你知道這套區間在這檔股票上的歷史表現

價位不是預測,是「歷史上有人在意的價位」的整理;不構成投資建議。
"""
from __future__ import annotations

import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import daytrade
import stock_core as sc
from stock_core import Market, _cluster, market_of, pivot_levels

MIN_HIST = 70                      # 至少要有幾根已完成的日 K
KIND_W = {"base": 3.0, "swing": 2.0, "ma": 2.0, "candle": 1.5, "prev": 1.0}
KIND_ORDER = {"base": 0, "candle": 1, "ma": 2, "swing": 3, "prev": 4}
STRONG_SCORE = 4.5                 # 分數 >= 此值才算「有力支撐」(至少兩種不同來源重疊)
HIGH_TYPE = {"前日高", "近5日高", "近20日高", "近60日高", "R1", "R2"}   # 高點類:通常是壓力
LOW_TYPE = {"前日低", "近5日低", "近20日低", "近60日低", "S1", "S2"}      # 低點類:通常是支撐


# ---------------------------------------------------------------- 輸入處理
def parse_codes(text: str, limit: int = 20) -> list:
    """把使用者輸入拆成代號清單:逗號、空白、換行、頓號都可以;全形數字也可以;自動去除重複。"""
    text = unicodedata.normalize("NFKC", text or "")
    seen, out = set(), []
    for p in re.split(r"[,\s;、，；]+", text.strip()):
        p = p.strip().strip("'\"")
        if not p or p.upper() in seen:
            continue
        seen.add(p.upper())
        out.append(p)
    return out[:limit]


def _try_load(sym: str, start: str):
    try:
        df = sc.load_price(sym, start, None, "", fallback=False)   # 只用 Yahoo
    except Exception:                                              # noqa: BLE001
        return None
    return df if df is not None and len(df) >= 1 else None


def resolve_and_load(token: str, finmind_token: str, start: str):
    """輸入一個代號或名稱 → (yfinance 代號, 中文名稱, 日線)。找不到就丟 LookupError(附說明)。
    價格只靠 Yahoo;FinMind 只用來把代號轉成中文名稱(連不上就沒有名稱,不影響價位)。"""
    t = unicodedata.normalize("NFKC", token).strip()
    lst = sc.tw_stock_list(finmind_token)

    def name_of(code: str) -> str:
        row = lst[lst["stock_id"] == code]
        return str(row.iloc[0]["stock_name"]) if len(row) else ""

    if re.fullmatch(r"\d{4,6}[A-Za-z]?", t):                       # 台股 / ETF 代號
        code = t.upper()
        row = lst[lst["stock_id"] == code]
        otc = len(row) > 0 and str(row.iloc[0]["type"]).lower() == "tpex"
        for suf in ((".TWO", ".TW") if otc else (".TW", ".TWO")):
            df = _try_load(code + suf, start)
            if df is not None:
                return code + suf, name_of(code), df
        raise LookupError(f"Yahoo 找不到台股代號 {code}(確認代號,或稍後再試)")

    if "." in t or re.fullmatch(r"\^?[A-Za-z][A-Za-z0-9\-=]*", t):    # 美股 / 指數 / 已帶後綴
        sym = t.upper()
        df = _try_load(sym, start)
        if df is None:
            raise LookupError(f"Yahoo 找不到 {sym}")
        code = sym.split(".")[0]
        return sym, (name_of(code) if sc.is_tw_symbol(sym) else ""), df

    if lst.empty:                                                  # 中文名稱
        raise LookupError("用名稱查詢需要連到 FinMind(目前連不上),請改輸入股票代號")
    hits = lst[lst["stock_name"] == t]
    if hits.empty:
        hits = lst[lst["stock_name"].str.contains(t, regex=False, na=False)]
    if hits.empty:
        raise LookupError(f"找不到名稱含「{t}」的股票")
    if len(hits) > 1:
        names = "、".join(f"{r.stock_id} {r.stock_name}" for r in hits.head(6).itertuples())
        raise LookupError(f"「{t}」有多檔符合:{names}…,請改用代號")
    return resolve_and_load(str(hits.iloc[0]["stock_id"]), finmind_token, start)


def split_live(df: pd.DataFrame, symbol: str, now=None):
    """把日線拆成『已完成的 K 棒』與『現價』。盤中時最後一根是還沒收完的,不能拿來算均線與區間。
    回傳 (hist, price, prev_close, live)。"""
    cfg = sc.session_cfg(symbol)
    live = False
    if cfg is not None and len(df) >= 2:
        from zoneinfo import ZoneInfo

        now = now or datetime.now(ZoneInfo(cfg.tz)).replace(tzinfo=None)
        done_at = (datetime.combine(now.date(), cfg.close) + timedelta(minutes=15)).time()
        live = df.index[-1].date() == now.date() and now.time() < done_at
    price = float(df["Close"].iloc[-1])
    if live:
        hist = df.iloc[:-1]
        prev = float(hist["Close"].iloc[-1])
    else:
        hist = df
        prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else price
    return hist, price, prev, live


# ---------------------------------------------------------------- 區間演算法
def _atr_pct(hist: pd.DataFrame, n: int = 14) -> float:
    c = hist["Close"]
    tr = pd.concat([hist["High"] - hist["Low"], (hist["High"] - c.shift()).abs(),
                    (hist["Low"] - c.shift()).abs()], axis=1).max(axis=1)
    return float(tr.rolling(n).mean().iloc[-1] / c.iloc[-1])


def zone_candidates(hist: pd.DataFrame) -> list:
    cands = []

    def add(p_, label, kind):
        if p_ is not None and np.isfinite(p_) and p_ > 0:
            cands.append({"price": float(p_), "label": label, "kind": kind})

    close = hist["Close"]
    for n in (5, 10, 20, 60):
        if len(hist) >= n:
            add(close.rolling(n).mean().iloc[-1], f"{n}日線", "ma")
    ref = hist.iloc[-1]
    add(ref["High"], "前日高", "prev")
    add(ref["Low"], "前日低", "prev")
    add(ref["Close"], "前日收", "prev")
    for n in (5, 20, 60):
        add(hist["High"].tail(n).max(), f"近{n}日高", "swing")
        add(hist["Low"].tail(n).min(), f"近{n}日低", "swing")
    for k, v in pivot_levels(hist)[0].items():
        if k != "P":
            add(v, k, "swing")
    ret = close.pct_change()                      # 近 5 根內的長紅 / 長黑 K 棒(漲跌幅 >= 5%)
    for i in range(1, 6):
        if len(hist) > i + 1 and abs(ret.iloc[-i]) >= 0.05:
            pc0, c1, r0 = float(close.iloc[-i - 1]), float(close.iloc[-i]), float(ret.iloc[-i])
            if r0 > 0:
                add(pc0 + 0.5 * (c1 - pc0), "長紅K 1/2", "candle")
                add(pc0 + 0.75 * (c1 - pc0), "長紅K 3/4", "candle")
                add(pc0, "起漲點", "base")
            else:
                add(pc0 + 0.5 * (c1 - pc0), "長黑K 1/2", "candle")
                add(pc0, "起跌點", "base")
            break
    return cands


def _score(cl: dict) -> float:
    """相同名稱只算一次;不同「種類」的來源重疊才加分(三條均線重疊只算一種)。"""
    kinds = {it["label"]: it["kind"] for it in cl["items"]}
    return sum(KIND_W[k] for k in set(kinds.values())) + 0.5 * (len(kinds) - 1)


def _why(cl: dict, k: int = 3) -> str:
    seen, out = set(), []
    for it in sorted(cl["items"], key=lambda i: KIND_ORDER.get(i["kind"], 9)):
        if it["label"] not in seen:
            seen.add(it["label"])
            out.append(it["label"])
    return "、".join(out[:k])


def _widen(lo: float, hi: float, w: float):
    """區間太窄就以中心為準擴到寬度 w(比例)。"""
    c = (lo + hi) / 2
    return (c * (1 - w / 2), c * (1 + w / 2)) if hi / lo - 1 < w else (lo, hi)


def trend_of(hist: pd.DataFrame) -> str:
    """多頭:收盤在 20 日線之上且 20 日線在 60 日線之上;空頭:兩者相反;其餘算盤整/轉折。"""
    c = hist["Close"]
    if len(c) < 60:
        return "盤整"
    ma20, ma60 = float(c.rolling(20).mean().iloc[-1]), float(c.rolling(60).mean().iloc[-1])
    last = float(c.iloc[-1])
    if last > ma20 and ma20 > ma60:
        return "多頭"
    if last < ma20 and ma20 < ma60:
        return "空頭"
    return "盤整"


def zone_status(z: dict, price: float):
    if price < z["stop"]:
        return "stopped", "跌破停損,區間失效"
    if price < z["entry_lo"]:
        return "below", "跌破進場區,觀察止跌"
    if price <= z["entry_hi"] * 1.003:
        return "in_entry", "已到進場區" + ("(空頭走勢,逆勢)" if z.get("trend") == "空頭" else "")
    if price > z["exit_hi"]:
        return "above_exit", "已過出場區,不追"
    if price >= z["exit_lo"]:
        return "in_exit", "已在出場區"
    return "wait", f"等回檔 {z['entry_hi'] / price - 1:+.1%}"


def bias_of(z: dict, price: float):
    """給出『做多 / 做空 / 觀望』方向與時機。方向順著走勢(空頭做空、多頭做多、盤整看離哪邊近),
    時機看現價離進場/出場區多遠。規則式參考,不是預測。回傳 (side, 原因)。"""
    t, k = z.get("trend"), z.get("status_kind")
    ez, xz = wl_zone(z["entry_lo"], z["entry_hi"]), wl_zone(z["exit_lo"], z["exit_hi"])
    long_now = f"現在可做多({ez}),停損 {fnum(z['stop'])},目標 {xz}"
    long_wait = f"等回檔到 {ez} 再做多,停損 {fnum(z['stop'])},目標 {xz}"
    short_now = f"現在可做空({xz}),停損站上 {fnum(z['exit_hi'])},目標 {ez}"
    short_wait = f"等反彈到 {xz} 再做空,停損站上 {fnum(z['exit_hi'])},目標 {ez}"
    if t == "空頭":
        if k in ("below", "stopped"):
            return "做空", f"已跌破支撐,不追空;等反彈到 {xz} 再做空,停損站上 {fnum(z['exit_hi'])},目標看前低"
        return "做空", short_now if k in ("in_exit", "above_exit") else short_wait
    if t == "多頭":
        if k == "stopped":
            return "觀望", f"跌破停損 {fnum(z['stop'])},多頭結構轉弱,先不做"
        if k in ("in_exit", "above_exit"):
            return "做多", "已在出場區不追;持有者分批出," + long_wait
        return "做多", long_now if k == "in_entry" else long_wait
    # 盤整:看離哪一側近
    if k in ("in_exit", "above_exit"):
        return "做空", short_now
    if k == "in_entry":
        return "做多", long_now
    if k in ("stopped", "below"):
        return "觀望", "跌破進場區,等止跌或反彈再看"
    near_entry = (price - z["entry_hi"]) <= (z["exit_lo"] - price)
    return ("做多", long_wait) if near_entry else ("做空", short_wait)


def add_trade_view(z: dict, P: float, mk) -> None:
    """依建議方向換成『實際操作』的進場/出場/停損。做多 = 進場區買、出場區賣;
    做空 = 出場區(壓力)放空、進場區(支撐)回補,停損在壓力區上方。寫進 z['t_*']。"""
    z["t_side"] = z["bias"]
    if z["bias"] != "做空":
        z.update(t_entry_lo=z["entry_lo"], t_entry_hi=z["entry_hi"], t_exit_lo=z["exit_lo"], t_exit_hi=z["exit_hi"],
                 t_stop=z["stop"], t_status=z["status"], t_kind=z["status_kind"], t_rr=z["rr"],
                 t_risk=z["risk_pct"], t_reward=z["reward_pct"])
        return
    atr = z["atr_pct"]
    stop = mk.snap(z["exit_hi"] * (1 + max(0.01, 0.4 * atr)), "up")
    e_mid, x_mid = (z["exit_lo"] + z["exit_hi"]) / 2, (z["entry_lo"] + z["entry_hi"]) / 2
    below = P < z["entry_lo"]                      # 已跌破支撐:回補目標改看前低,沒有現成區間
    risk = (stop - e_mid) / e_mid
    reward = (e_mid - x_mid) / e_mid
    if P > stop:
        kind, status = "stopped", "已突破停損,不空"
    elif P > z["exit_hi"] * 1.003:
        kind, status = "above_exit", "突破壓力區,不追空"
    elif P >= z["exit_lo"] * 0.997:
        kind, status = "in_exit", "已到做空區"
    else:
        kind, status = "wait", f"等反彈 {z['exit_lo'] / P - 1:+.1%}"
    z.update(t_entry_lo=z["exit_lo"], t_entry_hi=z["exit_hi"],
             t_exit_lo=None if below else z["entry_lo"], t_exit_hi=None if below else z["entry_hi"],
             t_stop=stop, t_status=status, t_kind=kind,
             t_rr=(reward / risk if risk > 0 and not below else float("nan")),
             t_risk=risk, t_reward=(float("nan") if below else reward))


def tz(lo, hi) -> str:
    return "看前低" if lo is None else zone_text(lo, hi)


def wl_zone(lo, hi):
    return zone_text(lo, hi)


def compute_zones(hist: pd.DataFrame, mk: Market, price=None):
    """用『已完成的日 K』算出進場區間、出場區間、停損。資料不足回傳 None。"""
    if hist is None or len(hist) < MIN_HIST:
        return None
    P = float(price) if price else float(hist["Close"].iloc[-1])
    atr = _atr_pct(hist)
    if not np.isfinite(atr) or atr <= 0:
        return None
    atr = min(max(atr, 0.006), 0.08)
    cands = zone_candidates(hist)

    # ---- 進場區間:現價下方最有力的支撐區 ----
    max_depth = min(0.18, max(0.10, 4 * atr))
    # 角色:高點類價位要現價已明顯高過它(>3%)才算支撐(突破後的壓力轉支撐);低點類同理反過來
    sup_c = [c for c in cands if not (c["label"] in HIGH_TYPE and c["price"] > P * 0.97)]
    res_c = [c for c in cands if not (c["label"] in LOW_TYPE and c["price"] < P * 1.03)]
    sup = _cluster(sup_c, P, "down", -0.005, tol=0.01, max_width=0.025)
    pool = [cl for cl in sup if (P - cl["hi"]) / P <= max_depth]
    est_entry = not pool
    if pool:
        strong = [cl for cl in pool if _score(cl) >= STRONG_SCORE]
        cl = strong[0] if strong else max(pool, key=lambda c: (_score(c), c["hi"]))
        e_lo, e_hi, e_why, e_score = cl["lo"], cl["hi"], _why(cl), _score(cl)
    else:                                          # 下方沒有支撐:用波動度估一個位置
        e_lo = e_hi = P * (1 - 2.0 * atr)
        e_why, e_score = "ATR 估計", 0.0
    e_lo, e_hi = _widen(e_lo, e_hi, min(max(0.016, 0.5 * atr), 0.03))
    e_lo, e_hi = mk.snap(e_lo, "down"), mk.snap(e_hi, "up")

    # ---- 停損:進場區間下緣再往下 ----
    stop = mk.snap(e_lo * (1 - max(0.01, 0.4 * atr)), "down")
    if stop >= e_lo:
        stop = mk.snap(e_lo - 2 * mk.tick(e_lo), "down")

    # ---- 出場區間:進場區間上方、至少有一段報酬空間之後的第一個壓力區 ----
    min_reward = max(0.03, 1.2 * atr)
    res = _cluster(res_c, e_hi, "up", min_reward, tol=0.02, max_width=0.04)
    est_exit = not res
    if res:
        cl = res[0]
        x_lo, x_hi, x_why = cl["lo"], cl["hi"], _why(cl)
    else:                                          # 上方沒有壓力(接近歷史高):用波動度估
        x_lo = x_hi = (e_lo + e_hi) / 2 * (1 + max(0.06, 3 * atr))
        x_why = "ATR 估計"
    x_lo, x_hi = _widen(x_lo, x_hi, min(max(0.025, 0.9 * atr), 0.05))
    x_lo, x_hi = mk.snap(x_lo, "down"), mk.snap(x_hi, "up")
    if x_lo < e_hi * 1.02:                         # 出場區間下緣至少高於進場區間上緣 2%
        x_lo = mk.snap(e_hi * 1.02, "up")
        x_hi = max(x_hi, mk.snap(x_lo * 1.02, "up"))

    mid_e, mid_x = (e_lo + e_hi) / 2, (x_lo + x_hi) / 2
    risk = mid_e - stop
    z = {"entry_lo": e_lo, "entry_hi": e_hi, "exit_lo": x_lo, "exit_hi": x_hi, "stop": stop,
         "entry_why": e_why, "exit_why": x_why, "entry_score": e_score,
         "entry_strong": e_score >= STRONG_SCORE, "est_entry": est_entry, "est_exit": est_exit,
         "rr": (mid_x - mid_e) / risk if risk > 0 else float("nan"),
         "risk_pct": risk / mid_e, "reward_pct": (mid_x - mid_e) / mid_e, "atr_pct": atr,
         "price": P, "ref_close": float(hist["Close"].iloc[-1]), "asof": hist.index[-1].date()}
    z["trend"] = trend_of(hist)
    z["status_kind"], z["status"] = zone_status(z, P)
    z["bias"], z["bias_why"] = bias_of(z, P)
    add_trade_view(z, P, mk)
    return z


def fnum(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def zone_text(lo: float, hi: float) -> str:
    return fnum(lo) if abs(hi - lo) < 1e-9 else f"{fnum(lo)}–{fnum(hi)}"


# ---------------------------------------------------------------- 歷史驗證(同一套規則在這檔股票上回測)
def _done(fill: float, exit_px: float, reason: str, held: int, cost_rt: float) -> dict:
    return {"state": "done", "reason": reason, "held": held, "net": exit_px / fill - 1 - cost_rt}


def simulate_zone_trade(z: dict, fut: pd.DataFrame, cost_rt: float) -> dict:
    """進場:價格碰到進場區間上緣就以上緣掛單成交(開盤直接跳到區間內就以開盤價成交)。
    進場後:碰到出場區間下緣算達標、碰到停損算停損;同一天兩者都碰到保守算停損;
    進場當天只檢查停損;期限內都沒結束就以最後一天收盤出場。"""
    ehi, xlo, stop = z["entry_hi"], z["exit_lo"], z["stop"]
    fill, fill_i = None, 0
    opens, highs, lows, closes = (fut[c].values for c in ("Open", "High", "Low", "Close"))
    for i in range(len(fut)):
        o, h, l = float(opens[i]), float(highs[i]), float(lows[i])
        if fill is None:
            if l <= ehi:
                px = min(o, ehi)
                if px <= stop:                       # 開盤就在停損之下:不會進場
                    return {"state": "invalid"}
                fill, fill_i = px, i
                if l <= stop:                        # 進場當天就碰到停損
                    return _done(fill, stop, "stop", 0, cost_rt)
            continue
        if l <= stop:                                # 同一天停損與目標都碰到 → 算停損
            return _done(fill, min(stop, o), "stop", i - fill_i, cost_rt)
        if h >= xlo:
            return _done(fill, max(xlo, o), "target", i - fill_i, cost_rt)
    if fill is None:
        return {"state": "nofill"}
    return _done(fill, float(closes[-1]), "time", len(fut) - 1 - fill_i, cost_rt)


def backtest_zones(df: pd.DataFrame, mk: Market, cost_rt: float, horizon: int = 20,
                   lookback: int = 500, step: int = 5):
    """df 必須是『已完成的日 K』。每 step 天用當時能看到的資料算一次區間,
    再看之後 horizon 個交易日的結果。回傳 (逐筆 DataFrame, 摘要 dict)。"""
    n = len(df)
    first = max(MIN_HIST, n - lookback - horizon)
    rows, base = [], []
    for t in range(first, n - horizon, step):
        z = compute_zones(df.iloc[max(0, t - 299): t + 1], mk)
        if z is None:
            continue
        r = simulate_zone_trade(z, df.iloc[t + 1: t + 1 + horizon], cost_rt)
        r["date"] = df.index[t].date()
        r["entry"], r["exit"], r["stop"] = z["entry_hi"], z["exit_lo"], z["stop"]
        rows.append(r)
        base.append(float(df["Close"].iloc[t + horizon] / df["Close"].iloc[t] - 1 - cost_rt))
    tr = pd.DataFrame(rows)
    return tr, summarize_zone_bt(tr, base, horizon)


def summarize_zone_bt(tr: pd.DataFrame, base: list, horizon: int) -> dict:
    out = {"horizon": horizon, "n": int(len(tr)), "n_fill": 0, "n_invalid": 0, "fill_rate": float("nan"),
           "win": float("nan"), "target": float("nan"), "stop": float("nan"), "time": float("nan"),
           "avg_net": float("nan"), "median_net": float("nan"), "avg_days": float("nan"),
           "base_avg": float(np.mean(base)) if base else float("nan")}
    if tr.empty:
        return out
    out["n_invalid"] = int((tr["state"] == "invalid").sum())
    done = tr[tr["state"] == "done"]
    out["n_fill"] = int(len(done))
    out["fill_rate"] = len(done) / len(tr)
    if len(done):
        out.update(win=float((done["net"] > 0).mean()), target=float((done["reason"] == "target").mean()),
                   stop=float((done["reason"] == "stop").mean()), time=float((done["reason"] == "time").mean()),
                   avg_net=float(done["net"].mean()), median_net=float(done["net"].median()),
                   avg_days=float(done["held"].mean()))
    return out


# ---------------------------------------------------------------- 單檔分析 / 多檔
def swing_cost(symbol: str, fee_discount: float = 1.0, tax=None) -> float:
    """波段(非當沖)來回成本:手續費 0.1425% × 折扣 × 買賣兩次 + 證交稅(個股 0.3%、ETF 約 0.1%)。
    未計入券商每筆最低手續費(通常 20 元)與滑價。非台股回傳 0。"""
    if not sc.is_tw_symbol(symbol):
        return 0.0
    if tax is None:
        tax = 0.001 if sc.is_etf(symbol) else 0.003
    return 2 * 0.001425 * fee_discount + tax


def analyze_symbol(token: str, finmind_token: str = "", start=None, now=None) -> dict:
    try:
        symbol, name, df = resolve_and_load(token, finmind_token, start)
        hist, price, prev, live = split_live(df, symbol, now)
        mk = market_of(symbol)
        z = compute_zones(hist, mk, price=price)
        if z is None:
            return {"ok": False, "token": token, "symbol": symbol, "name": name,
                    "error": f"只有 {len(hist)} 天資料,至少需要 {MIN_HIST} 天才能算區間(可能是新上市)"}
        code = symbol.split(".")[0] if sc.is_tw_symbol(symbol) else symbol
        return {"ok": True, "token": token, "symbol": symbol, "code": code, "name": name, "price": price,
                "chg": price / prev - 1 if prev else float("nan"), "live": live,
                "last_date": df.index[-1].date(), "z": z, "dt": daytrade.assess(hist, symbol),
            "tail": hist[["Open", "High", "Low", "Close", "Volume"]].tail(30)}
    except LookupError as e:
        return {"ok": False, "token": token, "error": str(e)}
    except Exception as e:                           # noqa: BLE001  網路或資料問題:不要讓整張表壞掉
        return {"ok": False, "token": token, "error": f"抓資料時出錯:{type(e).__name__}"}


def analyze_many(tokens: list, finmind_token: str = "", start=None, now=None, workers: int = 4) -> list:
    """多檔並行抓取(順序與輸入一致)。這裡面不能呼叫 Streamlit 的 st.*。"""
    if not tokens:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(tokens)))) as ex:
        return list(ex.map(lambda t: analyze_symbol(t, finmind_token, start, now), tokens))


def watch_text(rows: list) -> str:
    """純文字版(方便貼到 LINE / 備忘錄)。"""
    lines = []
    for r in rows:
        if not r.get("ok"):
            lines.append(f"{r['token']}  ✗ {r['error']}")
            continue
        z = r["z"]
        lines.append(f"{r['code']} {r['name'] or ''} 現價 {fnum(r['price'])}｜{z['bias']}｜進場 {zone_text(z['t_entry_lo'], z['t_entry_hi'])}"
                     f"｜出場 {tz(z['t_exit_lo'], z['t_exit_hi'])}｜停損 {fnum(z['t_stop'])}｜{z['t_status']}｜當沖:{r['dt']['verdict']}")
    return "\n".join(lines)


def long_view(z: dict) -> dict:
    """『預測系統』頁用:不分多空,一律用回檔承接/反彈出場(做多側)的進場區、出場區、停損。回傳複本。"""
    z = dict(z)
    z.update(bias="中立", t_side="中立", t_entry_lo=z["entry_lo"], t_entry_hi=z["entry_hi"], t_exit_lo=z["exit_lo"],
             t_exit_hi=z["exit_hi"], t_stop=z["stop"], t_status=z["status"], t_kind=z["status_kind"], t_rr=z["rr"],
             t_risk=z["risk_pct"], t_reward=z["reward_pct"])
    return z
