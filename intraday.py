"""
intraday.py — 用 Yahoo 5 分 K 判斷『下一步』的走勢,並回測這套判斷過去準不準

原理(規則式,每項 +1 / -1 / 0,加總 -6 ~ +6):
  1. VWAP     收盤價在今日成交量加權均價之上(+1)或之下(-1),差距小於 0.1% 算 0
  2. 開盤區間 收盤突破開盤區間高點(+1)或跌破低點(-1)
  3. 短線動能 最近 6 根(30 分鐘)漲跌幅超過門檻(+1 / -1)
  4. K 線結構 最近 3 根低點墊高(+1)或高點下移(-1)
  5. 量能     最近 3 根量放大(>1.3 倍)且收漲(+1)或收跌(-1)
  6. 相對昨收 今日漲跌超過 0.5%(+1 / -1)
  合計 >= +3 偏多;<= -3 偏空;其餘觀望。已漲停/跌停另外標示。

這是『目前盤勢的狀態描述 + 簡單規則』,不是預測模型;signal_backtest 會用近 60 天 5 分 K 檢驗它,
結果常常是沒有明顯優勢,請以回測數字為準。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import stock_core as sc

FWD_BARS = 6                 # 回測:往後看 6 根(30 分鐘)
BULL_TH, BEAR_TH = 3, -3


def _arrays(s: pd.DataFrame) -> dict:
    h, l, c, v = (s[k].to_numpy(float) for k in ("High", "Low", "Close", "Volume"))
    tp = (h + l + c) / 3
    cv = np.cumsum(v)
    vwap = np.cumsum(tp * v) / np.where(cv > 0, cv, np.nan)
    return {"h": h, "l": l, "c": c, "v": v, "cv": cv, "vwap": vwap, "o": s["Open"].to_numpy(float)}


def _score_at(i: int, A: dict, prev_close: float, or_h: float, or_l: float, or_bars: int, thr: float):
    """第 i 根(含)為止的分數與各項明細。"""
    c, h, l, v, vwap = A["c"], A["h"], A["l"], A["v"], A["vwap"]
    parts = {}
    last = c[i]
    d = last / vwap[i] - 1 if np.isfinite(vwap[i]) and vwap[i] > 0 else 0.0
    parts["VWAP"] = 1 if d > 0.001 else (-1 if d < -0.001 else 0)
    if i + 1 > or_bars and np.isfinite(or_h):
        parts["開盤區間"] = 1 if last > or_h else (-1 if last < or_l else 0)
    else:
        parts["開盤區間"] = 0
    if i >= 6:
        r6 = last / c[i - 6] - 1
        parts["動能"] = 1 if r6 > thr else (-1 if r6 < -thr else 0)
    else:
        parts["動能"] = 0
    if i >= 2:
        up = l[i] > l[i - 1] > l[i - 2]
        dn = h[i] < h[i - 1] < h[i - 2]
        parts["結構"] = 1 if up and not dn else (-1 if dn and not up else 0)
    else:
        parts["結構"] = 0
    if i >= 6:
        v3 = v[i - 2:i + 1].sum()
        base3 = A["cv"][i - 3] / (i - 2) * 3          # 之前每 3 根的平均量
        r3 = last / c[i - 3] - 1
        if base3 > 0 and v3 > 1.3 * base3:
            parts["量能"] = 1 if r3 > 0 else (-1 if r3 < 0 else 0)
        else:
            parts["量能"] = 0
    else:
        parts["量能"] = 0
    ch = last / prev_close - 1
    parts["相對昨收"] = 1 if ch > 0.005 else (-1 if ch < -0.005 else 0)
    return sum(parts.values()), parts


def _or_levels(s: pd.DataFrame, cfg, or_minutes: int):
    day = s.index[0].date()
    end = (datetime.combine(day, cfg.open) + timedelta(minutes=or_minutes)).time()
    ob = s[s.index.time < end]
    n = max(1, or_minutes // 5)
    if len(ob) < n:
        return np.nan, np.nan, n
    return float(ob["High"].max()), float(ob["Low"].min()), n


def _label(score: int) -> str:
    return "偏多" if score >= BULL_TH else ("偏空" if score <= BEAR_TH else "觀望")


def signal_now(s: pd.DataFrame, prev_close: float, mk, cfg, or_minutes: int = 15, thr: float = 0.003) -> dict | None:
    """今日(到目前為止)的 5 分 K → 走勢判斷與下一步。s 至少要有 1 根;太少會回傳資料不足的結果。"""
    if s is None or len(s) < 1:
        return None
    A = _arrays(s)
    n = len(s)
    or_h, or_l, or_bars = _or_levels(s, cfg, or_minutes)
    i = n - 1
    score, parts = _score_at(i, A, prev_close, or_h, or_l, or_bars, thr)
    lim = sc.price_limits(prev_close, mk)
    last = float(A["c"][i])
    hod, lod = float(A["h"].max()), float(A["l"].min())
    vwap = float(A["vwap"][i]) if np.isfinite(A["vwap"][i]) else last
    sn = lambda x, m="nearest": mk.snap(float(x), m)          # noqa: E731
    out = {"n_bars": n, "last": last, "last_time": s.index[-1], "open": float(s["Open"].iloc[0]), "hod": hod, "lod": lod,
           "vwap": sn(vwap), "or_high": or_h, "or_low": or_l, "score": int(score), "parts": parts,
           "prev_close": prev_close, "chg": last / prev_close - 1, "limits": lim, "or_ready": n >= or_bars}
    if lim:
        dn, up = lim
        out["to_up"] = up / last - 1
        out["to_dn"] = dn / last - 1
        out["locked_up"] = last >= up
        out["locked_dn"] = last <= dn
    else:
        out["locked_up"] = out["locked_dn"] = False

    if n < 3:
        out.update(label="資料不足", text="開盤後 5 分 K 還太少(不到 3 根),再等一下。", levels=[])
        return out

    label = _label(score)
    if out["locked_up"]:
        label = "鎖漲停"
    elif out["locked_dn"]:
        label = "鎖跌停"
    out["label"] = label

    orh = sn(or_h, "up") if np.isfinite(or_h) else None
    orl = sn(or_l, "down") if np.isfinite(or_l) else None
    lv = []                              # (名稱, 價位, 角色)
    if label == "偏多":
        text = (f"偏多:價格在 VWAP {fp(sn(vwap))} 之上"
                + (f"、突破開盤區間高 {fp(orh)}" if orh and last > or_h else "")
                + f"。下一步:守住 {fp(sn(max(vwap, or_l) if np.isfinite(or_l) else vwap))} 就續抱;"
                  f"站上今日高 {fp(sn(hod))} 偏強,下一個關卡是漲停 {fp(lim[1]) if lim else '—'};"
                  f"跌破 VWAP {fp(sn(vwap))} 且量放大,轉弱就出場。")
        lv = [("今日高", sn(hod), "壓力"), ("VWAP", sn(vwap), "支撐")] + ([("開盤區間高", orh, "支撐")] if orh else [])
    elif label == "偏空":
        text = (f"偏空:價格在 VWAP {fp(sn(vwap))} 之下"
                + (f"、跌破開盤區間低 {fp(orl)}" if orl and last < or_l else "")
                + f"。下一步:反彈不過 {fp(sn(min(vwap, or_h) if np.isfinite(or_h) else vwap))} 就偏空看待;"
                  f"跌破今日低 {fp(sn(lod))} 偏弱,下一個關卡是跌停 {fp(lim[0]) if lim else '—'};"
                  f"站回 VWAP {fp(sn(vwap))} 且量放大,轉強就回補。")
        lv = [("今日低", sn(lod), "支撐"), ("VWAP", sn(vwap), "壓力")] + ([("開盤區間低", orl, "壓力")] if orl else [])
    elif label == "鎖漲停":
        text = f"已漲停 {fp(lim[1])}:買進不容易成交,持有者留意開板(量突然放大、價格掉下來)。"
        lv = [("漲停", lim[1], "壓力")]
    elif label == "鎖跌停":
        text = f"已跌停 {fp(lim[0])}:賣出不容易成交;放空者留意開板回補。"
        lv = [("跌停", lim[0], "支撐")]
    else:
        text = ("多空不明(分數介於 -2 ~ +2)。下一步:等價格明確突破"
                + (f"開盤區間高 {fp(orh)} 才偏多、跌破低 {fp(orl)} 才偏空;" if orh and orl else "開盤區間;")
                + f"在 VWAP {fp(sn(vwap))} 附近來回時不要追。")
        lv = [("今日高", sn(hod), "壓力"), ("VWAP", sn(vwap), "中軸"), ("今日低", sn(lod), "支撐")]
    out["text"], out["levels"] = text, lv
    return out


def fp(x) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- 回測:這套判斷過去準不準
def signal_backtest(intra: pd.DataFrame, daily: pd.DataFrame, symbol: str, cost_rt: float,
                    or_minutes: int = 15, thr: float = 0.003) -> dict:
    """在每一根 5 分 K(9:30 之後、13:00 之前)計算分數,看之後 30 分鐘的報酬。
    daily:完整日線(用來取每天的昨收)。回傳各組(偏多/偏空/觀望)的樣本數、平均報酬、方向命中率。"""
    cfg = sc.session_cfg(symbol)
    mk = sc.market_of(symbol)
    if cfg is None or intra is None or intra.empty or daily is None or len(daily) < 2:
        return {"ok": False, "reason": "沒有 5 分 K 或日線資料"}
    sessions = sc.split_sessions(intra)
    prev_map = {d.date(): float(c) for d, c in daily["Close"].items()}
    days = sorted(prev_map)
    prev_of = {days[k]: prev_map[days[k - 1]] for k in range(1, len(days))}
    recs = []
    n_days = 0
    for day, s in sorted(sessions.items()):
        if not sc.session_complete(s, cfg) or day not in prev_of or len(s) < 20:
            continue
        pc = prev_of[day]
        A = _arrays(s)
        or_h, or_l, or_bars = _or_levels(s, cfg, or_minutes)
        n_days += 1
        t_last = (datetime.combine(day, cfg.close) - timedelta(minutes=5 * FWD_BARS + 30)).time()
        for i in range(6, len(s) - FWD_BARS):
            if s.index[i].time() > t_last:
                break
            sc_i, _ = _score_at(i, A, pc, or_h, or_l, or_bars, thr)
            recs.append((sc_i, A["c"][i + FWD_BARS] / A["c"][i] - 1))
    if not recs:
        return {"ok": False, "reason": "樣本不足"}
    df = pd.DataFrame(recs, columns=["score", "fwd"])
    base = float(df["fwd"].mean())
    out = {"ok": True, "n_days": n_days, "n": len(df), "base_mean": base, "cost": cost_rt, "groups": {}}
    for name, mask, sign in (("偏多", df["score"] >= BULL_TH, 1), ("偏空", df["score"] <= BEAR_TH, -1),
                             ("觀望", (df["score"] > BEAR_TH) & (df["score"] < BULL_TH), 0)):
        g = df[mask]["fwd"]
        if len(g) == 0:
            out["groups"][name] = {"n": 0}
            continue
        d = {"n": int(len(g)), "mean": float(g.mean()), "median": float(g.median())}
        if sign:
            d["hit"] = float((g * sign > 0).mean())
            d["mean_dir"] = float((g * sign).mean())          # 照方向做的平均報酬(偏空時符號反過來)
        out["groups"][name] = d
    return out
