"""
app.py — 股票攻防與當沖參考(Streamlit 網頁版,手機瀏覽器可用)
執行:streamlit run app.py
僅供學習研究,不構成投資建議。
"""
from __future__ import annotations

import html
import os
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import stock_core as sc

st.set_page_config(page_title="股票攻防", page_icon="📈", layout="centered",
                   initial_sidebar_state="collapsed")
st.markdown(
    """<style>
    .block-container {padding-top: 1.2rem; padding-bottom: 3rem; max-width: 760px;}
    [data-testid="stMetricValue"] {font-size: 1.3rem;}
    table {font-size: 0.88rem;}
    </style>""",
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------- 小工具
def secret(name: str, default: str = "") -> str:
    try:
        v = st.secrets.get(name, None)
        if v:
            return str(v)
    except Exception:  # 沒有 secrets 檔時會丟例外
        pass
    return os.environ.get(name, default)


TOKEN = secret("FINMIND_TOKEN")


def fp(x) -> str:
    return "-" if x is None or pd.isna(x) else f"{x:,.2f}"


def pc(x, signed: bool = False, digits: int = 2) -> str:
    if x is None or pd.isna(x):
        return "-"
    return f"{x:+.{digits}%}" if signed else f"{x:.{digits}%}"


# ---------------------------------------------------------------- 快取的資料載入
@st.cache_data(ttl=3600, show_spinner=False)
def c_candidates(text: str, token: str):
    return sc.find_candidates(text, token)


@st.cache_data(ttl=3600, show_spinner=False)
def c_symbol(key: str, token: str):
    return sc.to_symbol(key, token)


@st.cache_data(ttl=1800, show_spinner=False)
def c_daily(symbol: str, start: str, token: str):
    return sc.load_price(symbol, start, None, token)


@st.cache_data(ttl=900, show_spinner=False)
def c_inst(code: str, start: str, token: str):
    try:
        return sc.load_institutional(code, start, None, token)
    except Exception:
        return None


@st.cache_data(ttl=900, show_spinner=False)
def c_macro(start: str):
    try:
        return sc.load_macro(start, None)
    except Exception:
        return None


@st.cache_data(ttl=120, show_spinner=False)
def c_intraday(symbol: str):
    return sc.load_intraday(symbol)


@st.cache_data(ttl=300, show_spinner=False)
def c_index(symbol: str):
    try:
        return sc.load_index_move(symbol)
    except Exception:
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def c_model(symbol: str, last_date: str, cost_rt: float, _df, _inst, _macro):
    return sc.run_direction_model(_df, _inst, _macro, cost_rt)


# ---------------------------------------------------------------- 輸入區
st.title("📈 股票攻防與當沖參考")
st.caption("持股攻防價位、葛蘭碧法則、當沖進出場價位(規則式)。僅供學習研究,不構成投資建議。")

text = st.text_input("股票代號或名稱", placeholder="例:2330、台積電、AAPL")

with st.expander("⚙️ 設定"):
    c1, c2 = st.columns(2)
    open_in = c1.number_input("今日開盤價(已開盤才填,0=未開盤)", min_value=0.0, value=0.0,
                              step=0.1, format="%.2f")
    fee_discount = c2.number_input("手續費折扣(2.8 折填 0.28)", min_value=0.05, max_value=1.0,
                                   value=1.0, step=0.01, format="%.2f")
    tax_pct = c1.number_input("當沖證交稅率(%)", min_value=0.0, max_value=1.0, value=0.15,
                              step=0.01, format="%.2f")
    allow_short = c2.checkbox("包含放空(先賣後買)", value=True)
    lots = c1.number_input("持有張數(0=未持有)", min_value=0, max_value=1000, value=1, step=1)
    cost_in = c2.number_input("成本價(0=不填)", min_value=0.0, value=0.0, step=0.1, format="%.2f")
    or_minutes = c1.select_slider("開盤區間(分鐘)", options=[5, 10, 15, 30], value=15)
    r_mult = c2.select_slider("目標報酬風險比(R)", options=[1.0, 1.5, 2.0, 3.0], value=1.5)
    exit_before = c1.select_slider("強制出場:收盤前幾分鐘", options=[30, 20, 15, 10], value=15)
    run_model = c2.checkbox("執行 AI 方向模型(較慢)", value=False)
    st.caption("放空需確認該股票可『資券當沖』或有券源;ETF 的證交稅率與個股不同,請自行調整。")

if not text.strip():
    st.info("輸入股票代號或名稱開始分析,例如 2330、台積電、AAPL。")
    st.stop()

cands = c_candidates(text.strip(), TOKEN)
if not cands:
    st.error("找不到這支股票,請確認代號或名稱。")
    st.stop()
if len(cands) > 1:
    labels = [lab for _, lab in cands]
    pick = st.selectbox("找到多檔,請選擇", labels)
    key = cands[labels.index(pick)][0]
    label = pick
else:
    key, label = cands[0]

symbol = c_symbol(key, TOKEN)
if not symbol:
    st.error(f"抓不到 {label} 的行情,請確認代號。")
    st.stop()

# ---------------------------------------------------------------- 載入資料
start = (date.today() - timedelta(days=365 * 9)).isoformat()
try:
    with st.spinner("載入資料中…"):
        df = c_daily(symbol, start, TOKEN)
except Exception as e:  # noqa: BLE001
    st.error(f"抓不到日線資料:{e}")
    st.stop()

is_tw = sc.is_tw_symbol(symbol)
if is_tw:
    df = sc.drop_unfinished_bar(df)
if len(df) < 120:
    st.error(f"{symbol} 只有 {len(df)} 天資料,太少無法分析。")
    st.stop()

inst = c_inst(symbol.split(".")[0], start, TOKEN) if is_tw else None
macro = c_macro(start)
intra = c_intraday(symbol)

cost_rt, cost_note = sc.roundtrip_cost(is_tw, fee_discount, tax_pct / 100)
mk = sc.market_of(symbol)
params = sc.OrbParams(or_minutes=int(or_minutes), r_multiple=float(r_mult),
                      exit_before_close=int(exit_before),
                      entry_cutoff_before_close=max(60, int(exit_before)),
                      allow_short=bool(allow_short))
open_price = float(open_in) if open_in and open_in > 0 else None
plan = sc.build_plan(symbol, df, intra, params, cost_rt, open_price)
idx_move = c_index(symbol)
short_name = label.split(" ", 1)[1] if " " in label else symbol
tactics = sc.build_tactics(symbol, short_name, df, intra, int(lots),
                           float(cost_in) if cost_in and cost_in > 0 else None, index_move=idx_move)

last, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
st.subheader(f"{label}({symbol})" if label != symbol else symbol)
m1, m2, m3 = st.columns(3)
m1.metric("最近收盤", fp(last), pc(last / prev - 1, True))
m2.metric("日線資料到", str(df.index[-1].date()))
m3.metric("當沖來回成本", pc(cost_rt, digits=3))


# ---------------------------------------------------------------- 各分頁
def plan_table(pl: dict, levels: dict) -> pd.DataFrame:
    e = pl["entry"]

    def row(name, price):
        return {"項目": name, "價格": fp(price),
                "距進場": "—" if price == e else pc(price / e - 1, True),
                "附近價位": sc.nearest_level(price, levels)}

    rows = [row("進場價", e), row("停損價", pl["stop"]), row(f"目標價({pl['rr']:.1f}R)", pl["target"]),
            row("損益兩平(含成本)", pl["breakeven"]),
            {"項目": "時間出場", "價格": pl["t_exit"], "距進場": "不論盈虧", "附近價位": ""}]
    return pd.DataFrame(rows).set_index("項目")


def candle_chart(sess: pd.DataFrame, plan: dict, title: str) -> go.Figure:
    red, green = "#e53935", "#2e7d32"            # 台股慣例:紅漲綠跌
    fig = go.Figure(go.Candlestick(
        x=sess.index, open=sess["Open"], high=sess["High"], low=sess["Low"], close=sess["Close"],
        increasing_line_color=red, increasing_fillcolor=red,
        decreasing_line_color=green, decreasing_fillcolor=green, name="5分K"))
    fig.add_trace(go.Scatter(x=sess.index, y=sc.vwap(sess), mode="lines", name="VWAP",
                             line=dict(width=1.5, color="#f9a825")))

    def hline(y, text, color, dash="dash"):
        if y is not None and pd.notna(y):
            fig.add_hline(y=float(y), line_dash=dash, line_color=color, line_width=1,
                          annotation_text=text, annotation_position="top left",
                          annotation_font_size=10)

    sim, lv = plan["sim"], plan["levels"]
    if plan["mode"] == "pre":                      # 盤前:畫前一日的關鍵價位
        for name in ("R1", "P", "S1", "前日高", "前日低"):
            hline(lv.get(name), f"{name} {fp(lv.get(name))}", "#90a4ae", "dot")
    else:
        hline(sim.get("or_high"), "區間高", "#1e88e5", "dot")
        hline(sim.get("or_low"), "區間低", "#1e88e5", "dot")
        if sim.get("side"):
            hline(sim["entry"], f"進 {fp(sim['entry'])}", "#6a1b9a")
            hline(sim["stop"], f"損 {fp(sim['stop'])}", "#757575")
            hline(sim["target"], f"標 {fp(sim['target'])}", "#ef6c00")
        else:
            hline(sim.get("trig_long"), f"多進 {fp(sim.get('trig_long'))}", red)
            if plan["plans"].get("short"):
                hline(sim.get("trig_short"), f"空進 {fp(sim.get('trig_short'))}", green)
    fig.update_layout(height=380, margin=dict(l=8, r=8, t=36, b=8), title=title,
                      xaxis_rangeslider_visible=False, legend=dict(orientation="h", y=1.1))
    return fig


def card(label: str, value: str, note: str, color: str):
    st.markdown(
        "<div style='padding:.55rem .8rem;border:1px solid rgba(128,128,128,.3);border-radius:.8rem;"
        "margin-bottom:.5rem'>"
        f"<div style='font-size:.8rem;opacity:.7'>{html.escape(label)}</div>"
        f"<div style='font-size:1.5rem;font-weight:700;color:{color}'>{html.escape(value)}</div>"
        f"<div style='font-size:.75rem;opacity:.7'>{html.escape(note)}</div></div>",
        unsafe_allow_html=True)


def tab_tactics():
    t = tactics
    if not t["ok"]:
        st.warning(t["reason"])
        return
    st.markdown(f"**{t['header']}**")
    st.markdown(t["hold_line"] + (f"(判斷依據:{t['state_reason']})" if t["state_reason"] else ""))
    if t["last_time"] is not None:
        st.caption(f"價格取自 {t['last_time']:%m/%d %H:%M} 的 5 分 K(Yahoo 可能有延遲,請以券商報價為準)。")

    st.markdown("##### 攻防價位")
    red, green = "#e53935", "#2e7d32"
    a1, a2, d1, d2 = t["attack"][0], t["attack"][1], t["defense"][0], t["defense"][1]
    c1, c2 = st.columns(2)
    with c1:
        card("第一攻擊", a1["text"], a1["why"], red)
    with c2:
        card("第二攻擊", a2["text"], a2["why"], red)
    c3, c4 = st.columns(2)
    with c3:
        card("第一防守", d1["text"], d1["why"], green)
    with c4:
        card("第二防守", d2["text"], d2["why"], green)

    st.markdown("##### 情境操作參考")
    rows = pd.DataFrame(t["rows"], columns=["走勢", "操作參考", "剩餘持股"]).set_index("走勢")
    if t["lots"] == 0:
        rows = rows.drop(columns=["剩餘持股"])
    st.table(rows)

    st.markdown("##### 葛蘭碧法則")
    st.markdown("\n".join(f"- {b}" for b in t["bullets"]))
    st.markdown(f"**{t['summary']}**")

    vr = t["vol_ratio"]
    if vr == vr:
        st.caption(("盤中累計成交量" if t["live"] else "今日成交量") + f"約為前 5 日均量的 {vr:.0%}。"
                   + (" " + t["big_note"] if t["big_note"] else ""))
    if is_tw and inst is not None:
        r = sc.institutional_recent(inst, 3)
        if r is not None:
            tot = r.sum()
            st.caption(f"三大法人近 3 日合計(張):外資 {tot['foreign']:+,.0f}、投信 {tot['trust']:+,.0f}、"
                       f"自營商 {tot['dealer']:+,.0f}(法人資料收盤後才公布)。")
    st.caption("價位由均線、前高前低、長 K 棒與樞紐點等統計規則產生,『考慮減碼』是參考情境,不是買賣指令;"
               "實際操作請依自己的資金與風險承受度判斷。")


def tab_plan():
    if plan is None:
        st.warning("盤中進出場規則目前只支援台股與美股。這個市場請看其他分頁的日線統計。")
        return
    sim, cfg = plan["sim"], plan["cfg"]
    mode_name = {"pre": "盤前(預估)", "live": "盤中", "closed": "收盤後"}[plan["mode"]]
    (st.warning if plan["estimated"] else st.info)(f"**{mode_name}**:{plan['status']}")
    if plan["last_bar_time"] is not None:
        st.caption(f"最後一根 5 分 K:{plan['last_bar_time']:%m/%d %H:%M},價 {fp(plan['last_price'])}"
                   "(Yahoo 台股資料可能有延遲,請以券商報價為準)")
    elif intra.empty:
        st.caption("目前抓不到 5 分 K(Yahoo 只提供近 60 天,雲端主機有時會被擋),價位改用日線估計。")

    st.markdown(
        f"**規則**:開盤後 {params.or_minutes} 分鐘形成區間 → {plan['t_start']}~{plan['t_cut']} 之間,"
        f"價格突破區間高點就買進(跌破低點就放空)→ 碰到**停損價、目標價**或 **{plan['t_exit']}** 其中先到的就出場。")

    if pd.notna(sim.get("or_high")):
        a, b = st.columns(2)
        a.metric("開盤區間低", fp(sim["or_low"]))
        b.metric("開盤區間高", fp(sim["or_high"]))

    if open_price:
        gap = open_price / last - 1
        tb = sc.gap_table(df)
        lab = sc.classify_gap(gap)
        r = tb.loc[lab]
        st.markdown(f"**今日跳空 {pc(gap, True)}**(屬於『{lab}』):歷史上同類 {int(r['n'])} 天,"
                    f"收盤高於開盤的比例 {pc(r['p_up'], digits=0)}。")

    if plan["state"] in ("closed",) and sim.get("side"):
        names = {"target": "達到目標", "stop": "停損", "time": "時間出場", "eod": "收盤出場"}
        st.success(f"模擬結果:{'做多' if sim['side'] == 'long' else '放空'} "
                   f"{sim['entry_time']:%H:%M} 以 {fp(sim['entry'])} 進場 → "
                   f"{sim['exit_time']:%H:%M} 以 {fp(sim['exit'])} 出場({names.get(sim['exit_reason'], '')}),"
                   f"扣成本後 {pc(sim['net'], True)}。")
    elif plan["state"] == "open":
        st.success(f"模擬持倉中:{'做多' if sim['side'] == 'long' else '放空'} 進場 {fp(sim['entry'])},"
                   f"現價 {fp(sim['last'])},未實現(扣成本)約 {pc(sim['net'], True)}。")

    for side in ("long", "short"):
        pl = plan["plans"].get(side)
        if not pl:
            continue
        st.markdown(f"##### {'📈' if side == 'long' else '📉'} {pl['label']}"
                    f"{'(預估)' if plan['estimated'] else ''}")
        st.table(plan_table(pl, plan["levels"]))
        x, y, z = st.columns(3)
        x.metric("每股風險", pc(pl["risk_pct"]))
        y.metric("目標淨報酬", pc(pl["net_reward_pct"], True))
        z.metric("報酬風險比", f"{pl['rr']:.2f}")

    if plan["chart_session"] is not None:
        d = plan["chart_date"]
        title = f"{d} 5 分 K" + ("(前一交易日,盤前參考)" if plan["mode"] == "pre" else "")
        st.plotly_chart(candle_chart(plan["chart_session"], plan, title))

    st.markdown("##### 這套規則最近的歷史表現(扣成本)")
    if intra.empty:
        st.caption("沒有 5 分 K 資料,無法回測。")
    else:
        trades, sm = sc.backtest_orb(intra, cfg, params, mk, cost_rt)
        if sm["trades"] == 0:
            st.caption("近期沒有觸發任何交易,無法回測。")
        else:
            a, b, c = st.columns(3)
            a.metric("交易 / 天數", f"{sm['trades']} / {sm['days']}")
            b.metric("勝率", pc(sm["win"], digits=0))
            c.metric("平均每筆", pc(sm["avg_net"], True))
            st.caption(f"目標 {sm['target_n']} 次、停損 {sm['stop_n']} 次、時間出場 {sm['time_n']} 次;"
                       f"各筆相加 {pc(sm['total_net'], True)}。樣本只有約 {sm['days']} 個交易日,參考性有限。")
            if sm["avg_net"] <= 0:
                st.warning("近期這套規則扣成本後平均沒有賺。價位只當參考,不要當成必勝訊號。")
            sw = sc.sweep_exit_time(intra, cfg, params, mk, cost_rt)
            sw_t = pd.DataFrame({"強制出場": sw["exit_time"], "交易數": sw["trades"],
                                 "勝率": sw["win"].map(lambda v: pc(v, digits=0)),
                                 "平均每筆": sw["avg_net"].map(lambda v: pc(v, True))}).set_index("強制出場")
            st.markdown("**不同出場時間的歷史表現**(回答『幾點出場比較好』)")
            st.table(sw_t)
            with st.expander("逐日明細"):
                c = trades[trades["state"] == "closed"]
                names = {"target": "目標", "stop": "停損", "time": "時間", "eod": "收盤"}
                det = pd.DataFrame({
                    "日期": c["date"].astype(str), "方向": c["side"].map({"long": "多", "short": "空"}),
                    "進": c["entry"].map(fp), "出": c["exit"].map(fp),
                    "原因": c["exit_reason"].map(names), "淨損益": c["net"].map(lambda v: pc(v, True))})
                st.table(det.set_index("日期"))


def tab_levels():
    levels, (H, L, C) = sc.pivot_levels(df)
    st.markdown("##### 前日關鍵價位")
    names = {"R2": "壓力2 R2", "R1": "壓力1 R1", "P": "樞紐 P", "S1": "支撐1 S1", "S2": "支撐2 S2"}
    t = pd.DataFrame([{"層級": names[k], "價位": fp(v), "相對前收": pc(v / C - 1, True)}
                      for k, v in levels.items()]).set_index("層級")
    st.table(t)
    st.caption(f"前日 高 {fp(H)}|低 {fp(L)}|收 {fp(C)}")

    lim = sc.price_limits(C, mk)
    if lim:
        a, b, c = st.columns(3)
        a.metric("跌停價", fp(lim[0]))
        b.metric("漲停價", fp(lim[1]))
        c.metric("升降單位", f"{mk.tick(C):g}")

    rs = sc.range_stats(df)
    st.markdown("##### 波動範圍")
    a, b = st.columns(2)
    a.metric("ATR(14)", f"{fp(rs['atr'])}({pc(rs['atr_pct'])})")
    b.metric("日內振幅中位數", pc(rs["range_med"]))
    st.caption(f"近 {rs['n']} 日 開盤後最高點漲幅:中位數 {pc(rs['up_med'])},75 百分位 {pc(rs['up_q75'])};"
               f"開盤後最低點跌幅:中位數 {pc(rs['dn_med'])},75 百分位 {pc(rs['dn_q75'])}。")

    st.markdown("##### 流動性")
    if is_tw:
        lots = rs["vol20"] / 1000
        st.write(f"近 20 日平均成交量 **{lots:,.0f} 張**,平均成交值約 **{rs['value20'] / 1e8:,.1f} 億元**。")
        if lots < 1000:
            st.warning("成交量偏低:當沖容易滑價,也有較高的『來不及回補』風險。")
    else:
        st.write(f"近 20 日平均成交量 **{rs['vol20']:,.0f} 股**。")

    st.markdown("##### 成本門檻")
    cs = sc.cost_stats(df, cost_rt)
    st.write(f"來回成本約 **{pc(cost_rt, digits=3)}**({cost_note})。"
             "價格至少要朝你有利的方向走超過這個幅度才會賺錢;未計入券商最低手續費(通常每筆 20 元)與滑價。")
    st.caption(f"近 {cs['n']} 日:每天開盤買、收盤賣,平均每筆 {pc(cs['long_avg'], True, 3)},賺錢天數 {pc(cs['long_win'], digits=0)};"
               f"開盤放空、收盤回補,平均 {pc(cs['short_avg'], True, 3)},賺錢天數 {pc(cs['short_win'], digits=0)}。")


def tab_time():
    st.markdown("##### 開盤跳空統計")
    tb = sc.gap_table(df)
    show = pd.DataFrame({"天數": tb["n"].astype(int), "收>開": tb["p_up"].map(lambda v: pc(v, digits=0)),
                         "平均開→收": tb["mean_oc"].map(lambda v: pc(v, True)),
                         "平均最高": tb["mean_up"].map(pc), "平均最大跌": tb["mean_dn"].map(pc)})
    show.index = [f"{i} *" if (open_price and str(i) == sc.classify_gap(open_price / last - 1)) else str(i)
                  for i in show.index]
    st.table(show)
    st.caption("近 750 個交易日。『收>開』= 收盤高於開盤的天數比例;* = 今日所屬類型。")

    st.markdown("##### 一天中的時間分布(近 60 天 5 分 K)")
    cfg = sc.session_cfg(symbol)
    ts = sc.time_stats(intra, cfg) if (cfg is not None and not intra.empty) else None
    if ts is None:
        st.caption("沒有足夠的 5 分 K 資料。")
        return
    d = pd.DataFrame({"日高出現機率": ts["high"], "日低出現機率": ts["low"]})
    st.bar_chart(d)
    st.caption(f"{ts['n_days']} 個交易日:一天的最高點與最低點,最常出現在哪個時段。")
    st.bar_chart(ts["volume"].rename("成交量占比"))
    st.caption("成交量在一天中的分布(每 30 分鐘)。量集中的時段,價位較容易成交、也較容易大幅波動。")


def tab_market():
    if is_tw:
        st.markdown("##### 三大法人近 5 日買賣超(張)")
        t = sc.institutional_recent(inst)
        if t is None:
            st.caption("目前抓不到三大法人資料(FinMind 可能暫時無法連線或超過額度)。")
        else:
            show = pd.DataFrame({"外資": t["foreign"], "投信": t["trust"], "自營商": t["dealer"], "合計": t["total"]})
            show = show.map(lambda v: f"{v:+,.0f}")
            show.index = [i.strftime("%m/%d") for i in show.index]
            st.table(show)
            st.caption("法人資料收盤後才公布,所以最新一列是前一個交易日。")
    st.markdown("##### 國際市場與總經(前一晚)")
    mo = sc.macro_overnight(macro)
    if mo is None or mo.empty:
        st.caption("目前抓不到國際市場資料。")
    else:
        show = pd.DataFrame({"指標": mo["name"], "最新": mo["last"].map(lambda v: f"{v:,.2f}"),
                             "單日變化": [pc(c, True) if ip else f"{c:+.3f}" for c, ip in zip(mo["chg"], mo["is_pct"])],
                             "日期": mo["date"].astype(str)}).set_index("指標")
        st.table(show)
        st.caption("美債殖利率的變化是點數差,其餘是漲跌幅。美股收盤在台灣時間凌晨,對隔天台股開盤有參考價值。")


def tab_model():
    st.caption("預測今天『收盤 > 開盤』的機率,只用前一個交易日為止的資料(價量、法人、前一晚國際盤),"
               "並用 walk-forward 驗證:每次只用過去資料訓練、預測未來。")
    if not run_model:
        st.info("到上方『⚙️ 設定』勾選『執行 AI 方向模型』才會計算,約 1~3 分鐘。")
        return
    with st.spinner("訓練與驗證中,請稍候…"):
        m = c_model(symbol, str(df.index[-1].date()), cost_rt, df, inst, macro)
    if m is None:
        st.warning("資料不足 300 天,無法驗證模型。")
        return
    a, b, c = st.columns(3)
    a.metric("AUC", f"{m['auc']:.3f}")
    b.metric("準確率", pc(m["acc"]), f"基準線 {pc(m['base'])}", delta_color="off")
    c.metric("今日 收>開 機率", pc(m["p_today"], digits=1) if m["p_today"] is not None else "-")
    st.write(f"驗證 {m['days']} 天。模型說會漲才進場:{m['n_trades']} 筆,勝率 {pc(m['win'], digits=1)},"
             f"平均每筆(扣成本){pc(m['avg_trade'], True, 3)};對照『每天都做多』{pc(m['always_long'], True, 3)}。")
    if m["edge"]:
        st.success("驗證期出現一些優勢,但不保證延續,務必設停損。")
    else:
        st.warning("驗證期沒有顯示可靠優勢(AUC 接近 0.5,或扣成本後不賺)。機率只當參考,別當進場依據。")


t0, t1, t2, t3, t4, t5 = st.tabs(["🛡 攻防", "📍 進出場", "📊 價位", "⏱ 時間", "🌏 盤勢", "🤖 模型"])
with t0:
    tab_tactics()
with t1:
    tab_plan()
with t2:
    tab_levels()
with t3:
    tab_time()
with t4:
    tab_market()
with t5:
    tab_model()

st.divider()
st.caption("資料來源:Yahoo Finance(行情)、FinMind(三大法人、台股清單)。價位由歷史統計與固定規則產生,"
           "不是買賣建議;當沖風險高,請自行評估並控管部位。")
