"""
app.py — 觀察清單(任意股號 → 進場區間 / 出場區間)+ 單檔詳細分析
資料只用 Yahoo Finance;手機瀏覽器可用。僅供學習研究,不構成投資建議。

啟動方式(三選一):
  1. 直接在 VS Code 按 Run,或在終端機執行  python app.py   ← 會自動補裝套件並開啟網頁
  2. streamlit run app.py
  3. 部署到 Streamlit Community Cloud(見 README.md)
"""
# ======================================================================
# 啟動器:放在最前面、不依賴 streamlit,所以即使還沒安裝 streamlit 也能執行
# ======================================================================
import importlib.util
import os
import subprocess
import sys

_REQUIRED = {"streamlit": "streamlit", "yfinance": "yfinance", "pandas": "pandas", "numpy": "numpy",
             "plotly": "plotly", "requests": "requests", "tzdata": "tzdata"}


def _launched_by_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        return get_script_run_ctx() is not None
    except Exception:  # noqa: BLE001  streamlit 還沒裝或不在 streamlit 裡面
        return False


if __name__ == "__main__" and not _launched_by_streamlit():
    missing = [pkg for mod, pkg in _REQUIRED.items() if importlib.util.find_spec(mod) is None]
    if missing:
        print("缺少這些套件:", ", ".join(missing))
        ans = input("要現在自動安裝嗎?(直接按 Enter = 安裝,輸入 n = 取消):").strip().lower()
        if ans == "n":
            print("已取消。手動安裝指令:")
            print(f'  "{sys.executable}" -m pip install ' + " ".join(missing))
            sys.exit(1)
        code = subprocess.call([sys.executable, "-m", "pip", "install", *missing])
        if code != 0:
            print("安裝失敗,請把上面的錯誤訊息貼給我。")
            sys.exit(code)
    print("啟動網頁版中,瀏覽器會自動開啟(關閉請按 Ctrl+C)。")
    print("若出現『Email:』,直接按 Enter 跳過即可。")
    sys.exit(subprocess.call([sys.executable, "-m", "streamlit", "run", os.path.abspath(__file__)]))

# ======================================================================
# 以下才是網頁程式
# ======================================================================

import html  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

import daytrade as dtm  # noqa: E402
import intraday as itd  # noqa: E402
import stock_core as sc  # noqa: E402
import watchlist as wl  # noqa: E402

st.set_page_config(page_title="觀察清單", page_icon="📈", layout="centered", initial_sidebar_state="collapsed")
st.markdown(
    """<style>
    .block-container {padding-top: 2.4rem; padding-bottom: 3rem; max-width: 980px;}
    h1 {font-size: 1.7rem !important; letter-spacing: .02em; padding-bottom: .2rem;}
    [data-testid="stMetricValue"] {font-size: 1.2rem;}
    [data-testid="stMetricLabel"] {opacity: .7;}
    .stButton > button, .stFormSubmitButton > button {border-radius: 12px; font-weight: 600;}
    [data-testid="stExpander"] {border-radius: 14px; border-color: #e4ddd5; background: #fff;}
    textarea {border-radius: 12px !important;}
    .sub-cap {color: #8a8178; font-size: .85rem; margin: -.4rem 0 1rem 0;}
    .sc-grid {display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 14px; margin: .4rem 0 1rem;}
    .sc {background: #fff !important; border-radius: 18px; padding: 16px 16px 14px; border: 1px solid #ece6df;
         box-shadow: 0 2px 10px rgba(70,50,30,.06); color: #2b2b2b !important;}
    .sc-top {display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;}
    .sc-code {font-size: 1.15rem; font-weight: 700; margin-right: 6px;}
    .sc-name {color: #7a7068 !important; font-size: .98rem;}
    .sc-px {text-align: right; font-size: 1.2rem; font-weight: 700; line-height: 1.2;}
    .sc-chg {display: block; font-size: .8rem; font-weight: 600;}
    .up {color: #d64545 !important;} .dn {color: #2f8f5b !important;} .flat {color: #888 !important;}
    .sc-side {display: flex; align-items: center; gap: 10px; margin: 12px 0 10px;}
    .badge {display: inline-block; padding: 3px 14px; border-radius: 999px; font-weight: 700; font-size: .95rem; letter-spacing: .06em;}
    .b-做多 {background: #fdeaea !important; color: #c13030 !important;}
    .b-做空 {background: #e4f4ea !important; color: #23764a !important;}
    .b-觀望 {background: #eee !important; color: #666 !important;}
    .sc-stat {font-size: .88rem; font-weight: 600;}
    .s-in_entry, .s-in_exit {color: #b0432f !important;} .s-above_exit, .s-stopped {color: #8a8178 !important;}
    .s-below {color: #b06000 !important;} .s-wait {color: #6b625a !important;}
    .sc-row {display: grid; grid-template-columns: 1fr 1fr 0.8fr; gap: 8px; background: #faf7f3 !important; border-radius: 12px; padding: 10px 12px;}
    .sc-row label {display: block; font-size: .72rem; color: #8a8178 !important; margin-bottom: 2px;}
    .sc-row b {font-size: 1rem; color: #2b2b2b !important; white-space: nowrap;}
    .sc-row b.out {color: #9b1c1c !important;} .sc-row b.stp {color: #666 !important;}
    .sc-why {margin-top: 10px; font-size: .8rem; color: #7a7068 !important; line-height: 1.5;}
    .wl-wrap {overflow-x: auto; background: #f1f1f1; border-radius: 16px; padding: 12px 12px 14px 12px;}
    .wl-title {color: #222 !important; font-size: 1.05rem; margin: 0 0 8px 4px;}
    table.wl {border-collapse: collapse; width: 100%; min-width: 640px; background: #fafafa !important;}
    table.wl th {background: #d4a5a5 !important; color: #3b2323 !important; font-weight: 600; padding: 11px 6px;
                 border: 1px solid #b9b9b9 !important; text-align: center; font-size: .95rem; white-space: nowrap;}
    table.wl td {padding: 10px 6px; border: 1px solid #c9c9c9 !important; text-align: center; font-size: 1rem;
                 color: #222 !important; background: #fafafa !important; white-space: nowrap;}
    table.wl td.exit {color: #9b1c1c !important; font-weight: 500;}
    table.wl td.stat {white-space: normal; min-width: 96px; font-size: .88rem;}
    table.wl span.sub {font-size: .78rem; color: #666 !important;}
    .wl-foot {color: #666 !important; font-size: .78rem; margin: 8px 4px 0 4px;}
    .dt {display: inline-block; margin-top: 8px; padding: 2px 10px; border-radius: 8px; font-size: .78rem; font-weight: 600;}
    .dt-適合 {background: #e8f1fb !important; color: #1f5fa8 !important;}
    .dt-普通 {background: #fff3dc !important; color: #98640a !important;}
    .dt-不適合 {background: #fde8e8 !important; color: #b3261e !important;}
    .dt-無法評估 {background: #eee !important; color: #666 !important;}
    .rk {display: flex; align-items: center; justify-content: center; min-width: 26px; height: 26px; border-radius: 50%;
         background: #c2554f !important; color: #fff !important; font-weight: 700; font-size: .85rem; margin-right: 8px;}
    .sc-plan {margin-top: 10px; background: #faf7f3 !important; border-radius: 12px; padding: 8px 12px; font-size: .84rem; line-height: 1.7; color: #2b2b2b !important;}
    .sc-plan b {color: #2b2b2b !important;}
    .sc-met {margin-top: 8px; font-size: .78rem; color: #7a7068 !important;}
    .hero {background: linear-gradient(135deg, #fff, #f7f1ea) !important; border: 1px solid #ece6df; border-radius: 20px;
           padding: 16px 18px; margin: .4rem 0 1rem; box-shadow: 0 2px 10px rgba(70,50,30,.06); color: #2b2b2b !important;}
    .hero .h1 {font-size: 1.4rem; font-weight: 800;} .hero .h1 span {color: #7a7068 !important; font-weight: 500; font-size: 1.05rem; margin-left: 6px;}
    .hero .h2 {font-size: 1.9rem; font-weight: 800; line-height: 1.2;} .hero .h2 small {font-size: .95rem; margin-left: 8px;}
    .hero .h3 {margin-top: 8px; font-size: .88rem; color: #6b625a !important; line-height: 1.55;}
    </style>""",
    unsafe_allow_html=True)


# ---------------------------------------------------------------- 小工具
def secret(name: str, default: str = "") -> str:
    try:
        v = st.secrets.get(name, None)
        if v:
            return str(v)
    except Exception:  # noqa: BLE001  沒有 secrets 檔時會丟例外
        pass
    return os.environ.get(name, default)


FINMIND_TOKEN = secret("FINMIND_TOKEN")      # 選填:只用來查中文名稱,可不填


def fp(x) -> str:
    return "-" if x is None or pd.isna(x) else f"{x:,.2f}"


def pc(x, signed: bool = False, digits: int = 2) -> str:
    if x is None or pd.isna(x):
        return "-"
    return f"{x:+.{digits}%}" if signed else f"{x:.{digits}%}"


def now_tw() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Taipei"))
    except Exception:  # noqa: BLE001
        return datetime.now()


# ---------------------------------------------------------------- 快取的資料載入(都只用 Yahoo)
@st.cache_data(ttl=300, show_spinner=False)
def c_watch(tokens: tuple, finmind_token: str, start: str):
    return wl.analyze_many(list(tokens), finmind_token, start)


@st.cache_data(ttl=300, show_spinner=False)
def c_daily(symbol: str, start: str):
    return sc.load_price(symbol, start, None, "", fallback=False)


@st.cache_data(ttl=120, show_spinner=False)
def c_intraday(symbol: str):
    return sc.load_intraday(symbol)


@st.cache_data(ttl=300, show_spinner=False)
def c_index(symbol: str):
    try:
        return sc.load_index_move(symbol)
    except Exception:  # noqa: BLE001
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def c_backtest(symbol: str, last_date: str, cost_rt: float, horizon: int, _hist):
    return wl.backtest_zones(_hist, sc.market_of(symbol), cost_rt, horizon=horizon)


@st.cache_data(ttl=900, show_spinner=False)
def c_rank(day: str):
    return dtm.rank_pool()


def dt_pill(dt: dict) -> str:
    return f"<span class='dt dt-{dt['verdict']}'>當沖:{html.escape(dt['verdict'])}・{html.escape(dt['short'])}</span>"


# ---------------------------------------------------------------- 頁首與輸入
st.title("📈 觀察清單")
st.markdown("<div class='sub-cap'>輸入任何股票,算出進場、出場與停損價位,並建議做多或做空。資料來自 Yahoo Finance;僅供學習研究,不構成投資建議。</div>",
            unsafe_allow_html=True)

def chg_html(c) -> str:
    if c is None or pd.isna(c):
        return ""
    cls = "up" if c > 0 else ("dn" if c < 0 else "flat")
    return f"<span class='sc-chg {cls}'>{c:+.2%}</span>"


page = st.radio("頁面", ["📋 自選觀察清單", "🔥 今日當沖推薦"], horizontal=True, label_visibility="collapsed")


def render_recommend():
    st.markdown("#### 🔥 今日當沖推薦")
    st.caption("從內建約 100 檔熱門流動性股票挑出『有當沖條件』的個股(量夠大、振幅夠大、不會鎖死漲跌停),"
               "依評分排序。這是盤前參考,依最近一個完整交易日收盤與近 20 日統計,**不是預測今天會漲或會跌**。")
    c1, c2 = st.columns([2, 1])
    topn = c1.slider("顯示前幾檔", 3, 15, 8)
    if c2.button("🔄 重新掃描", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    with st.spinner("掃描股票池中(約需 20~60 秒)…"):
        res = c_rank(str(now_tw().date()))
    if res["n_loaded"] == 0:
        st.error("抓不到行情(Yahoo 可能暫時擋住雲端主機)。請稍後按『重新掃描』;若一直失敗,改用『自選觀察清單』輸入股號。")
        return
    rows = res["rows"][:topn]
    st.caption(f"掃描 {res['n_loaded']}/{res['n_pool']} 檔,{res['n_excluded']} 檔不適合當沖;資料到 {res['as_of']}。"
               f"更新 {now_tw():%m/%d %H:%M}。")
    if not rows:
        st.info("目前沒有符合條件的個股。")
        return
    e = html.escape
    out = ["<div class='sc-grid'>"]
    for i, r in enumerate(rows, 1):
        m, a_ = r["a"]["metrics"], r["a"]
        plan = r["plan"]
        plan_lines = ""
        if plan is not None:
            sides = {"偏多": ("long",), "偏空": ("short",), "雙向": ("long", "short")}[r["dir"]]
            for sd in sides:
                pl = plan["plans"].get(sd)
                if pl:
                    tag = "做多" if sd == "long" else "做空"
                    plan_lines += (f"<div><b>{tag}</b>:進 {e(fp(pl['entry']))}｜停損 {e(fp(pl['stop']))}｜目標 {e(fp(pl['target']))}"
                                   f"(淨 {pl['net_reward_pct']:+.2%},{pl['rr']:.1f}R)</div>")
            if plan_lines and plan.get("limits"):
                plan_lines += (f"<div style='color:#8a8178;font-size:.76rem'>昨收 {e(fp(plan['prev_close']))}｜跌停 {e(fp(plan['limits'][0]))}"
                               f"｜漲停 {e(fp(plan['limits'][1]))}</div>")
            if plan_lines:
                plan_lines += (f"<div style='color:#8a8178;font-size:.76rem'>盤前預估價;開盤 {plan['t_start']} 後突破開盤區間才進場,"
                               f"{e(str(plan['t_exit']))} 前出場。實際以開盤後的『單檔詳細 → 當沖』為準。</div>")
        met = (f"評分 {a_['score']:.0f}/100｜日均成交 {m['value20_e']:.1f} 億｜日內振幅 {m['range_med']:.1%}"
               + (f"｜昨量為均量 {m['rel_vol']:.1f} 倍" if m["rel_vol"] == m["rel_vol"] else ""))
        warn = ("<div class='sc-why'>⚠ " + e("；".join(a_["warns"])) + "</div>") if a_["warns"] else ""
        out.append(
            "<div class='sc'>"
            f"<div class='sc-top'><div style='display:flex;align-items:center'><span class='rk'>{i}</span>"
            f"<span class='sc-code'>{e(r['code'])}</span><span class='sc-name'>{e(r['name'])}</span></div>"
            f"<div class='sc-px'>{e(wl.fnum(r['price']))}{chg_html(r['chg'])}</div></div>"
            f"<div class='sc-side'><span class='badge b-{ {'偏多': '做多', '偏空': '做空'}.get(r['dir'], '觀望') }'>{e(r['dir'])}</span>"
            f"<span class='dt dt-{a_['verdict']}' style='margin:0'>當沖:{e(a_['verdict'])}</span></div>"
            f"<div class='sc-plan'>{plan_lines or '無法估算價位'}</div>"
            f"<div class='sc-met'>{e(met)}</div>{warn}</div>")
    out.append("</div>")
    st.markdown("".join(out), unsafe_allow_html=True)
    with st.expander("文字版(貼到 LINE 或備忘錄)"):
        lines = []
        for i, r in enumerate(rows, 1):
            lines.append(f"{i}. {r['code']} {r['name']} {r['dir']} 評分{r['a']['score']:.0f} 現價 {wl.fnum(r['price'])}")
        st.code("\n".join(lines), language=None)
    st.warning("提醒:當沖風險高,許多統計顯示多數當沖者長期是虧損的;評分高只代表『有條件做』,不代表會賺。"
               "是否可當沖(處置股、全額交割股、禁當沖)Yahoo 沒有資料,下單前請以券商為準。做空需有券源。")


if "codes" not in st.session_state:
    st.session_state["codes"] = st.query_params.get("codes", "")

if page.startswith("🔥"):
    render_recommend()
    st.stop()

with st.form("watch_form", border=False):
    st.text_area("股票代號或名稱", key="codes", height=76, label_visibility="collapsed",
                 placeholder="輸入股票代號或名稱,多檔用逗號、空白或換行分開\n例:1303, 6215, 台積電, 00878, AAPL")
    submitted = st.form_submit_button("開始分析", type="primary", use_container_width=True)

with st.expander("⚙️ 設定(手續費、稅率)"):
    s1, s2 = st.columns(2)
    fee_discount = s1.number_input("手續費折扣(2.8 折填 0.28)", min_value=0.05, max_value=1.0, value=1.0,
                                   step=0.01, format="%.2f")
    tax_override = s2.number_input("證交稅率 %(0=自動:個股 0.3、ETF 約 0.1)", min_value=0.0, max_value=1.0,
                                   value=0.0, step=0.05, format="%.2f")
    horizon = s1.select_slider("歷史驗證:成交後最多觀察幾個交易日", options=[10, 20, 40], value=20)
    st.caption("成本只用在『歷史驗證』的損益計算,不影響價位。未計入券商每筆最低手續費(通常 20 元)與滑價。")

tokens_all = wl.parse_codes(st.session_state["codes"], limit=200)
tokens = tokens_all[:20]
if not tokens:
    st.info("請輸入股票代號或名稱,例如 2330、台積電、AAPL,按「開始分析」。")
    if "codes" in st.query_params:
        del st.query_params["codes"]
    st.stop()
if len(tokens_all) > 20:
    st.warning(f"一次最多分析 20 檔,已取前 20 檔(多出 {len(tokens_all) - 20} 檔未分析)。")
st.query_params["codes"] = ",".join(tokens)         # 把清單放進網址,手機加書籤就能保存

start = (date.today() - timedelta(days=int(365 * 4.2))).isoformat()
with st.spinner(f"抓取 {len(tokens)} 檔行情中…"):
    rows = c_watch(tuple(tokens), FINMIND_TOKEN, start)
ok_rows = [r for r in rows if r.get("ok")]
if any("dt" not in r or "t_status" not in r["z"] for r in rows if r.get("ok")):
    st.error("程式檔版本不一致:`watchlist.py` 還是舊版。請把最新的 `watchlist.py`、`daytrade.py`、`stock_core.py`、`intraday.py` "
             "都上傳到 GitHub(同名覆蓋),然後在 Streamlit 右下角『管理應用』→ Reboot app。")
    st.stop()
bad_rows = [r for r in rows if not r.get("ok")]


# ---------------------------------------------------------------- 觀察清單表格(仿你給的圖)
def watch_table_html(rs: list) -> str:
    e = html.escape
    head = ["股票代號", "股票名稱", "進場區間", "出場區間", "現價", "停損", "建議", "狀態", "當沖"]
    out = ['<div class="wl-wrap"><div class="wl-title">觀察清單</div><table class="wl"><tr>'
           + "".join(f"<th>{h}</th>" for h in head) + "</tr>"]
    for r in rs:
        z = r["z"]
        short = z["bias"] == "做空"
        star_e = "*" if (z["est_exit"] if short else z["est_entry"]) else ""
        star_x = "*" if (z["est_entry"] if short else z["est_exit"]) else ""
        chg = f'<br><span class="sub">{r["chg"]:+.2%}</span>' if pd.notna(r["chg"]) else ""
        out.append(
            "<tr>"
            f"<td>{e(r['code'])}</td><td>{e(r['name'] or '—')}</td>"
            f"<td>{e(wl.zone_text(z['t_entry_lo'], z['t_entry_hi']))}{star_e}</td>"
            f"<td class='exit'>{e(wl.tz(z['t_exit_lo'], z['t_exit_hi']))}{star_x}</td>"
            f"<td>{e(wl.fnum(r['price']))}{chg}</td><td>{e(wl.fnum(z['t_stop']))}</td>"
            f"<td class='stat'><span class='b-{z['bias']}'>{e(z['bias'])}</span><br><span class='sub'>{e(z['bias_why'])}</span></td>"
            f"<td class='stat'><span class='s-{z['t_kind']}'>{e(z['t_status'])}</span></td>"
            f"<td class='stat'>{dt_pill(r['dt'])}</td></tr>")
    out.append("</table><div class='wl-foot'>進場區間 = 回檔時多個支撐重疊的位置;出場區間 = 反彈時壓力重疊的位置;"
               "停損 = 跌破代表這組支撐失效。建議 = 依走勢與現價位置的規則判斷(台股紅漲綠跌:做多紅、做空綠),不是預測,做空需確認可資券當沖或有券源。* = 附近沒有明顯價位,區間由波動度估計。</div></div>")
    return "".join(out)


def cards_html(rs: list) -> str:
    e = html.escape
    out = ["<div class='sc-grid'>"]
    for r in rs:
        z = r["z"]
        short = z["bias"] == "做空"
        sx_e = "*" if (z["est_exit"] if short else z["est_entry"]) else ""
        sx_x = "*" if (z["est_entry"] if short else z["est_exit"]) else ""
        in_lbl, out_lbl = ("放空進場", "回補出場") if short else (("買進", "賣出") if z["bias"] == "做多" else ("進場", "出場"))
        out.append(
            "<div class='sc'>"
            f"<div class='sc-top'><div><span class='sc-code'>{e(r['code'])}</span><span class='sc-name'>{e(r['name'] or '')}</span></div>"
            f"<div class='sc-px'>{e(wl.fnum(r['price']))}{chg_html(r['chg'])}</div></div>"
            f"<div class='sc-side'><span class='badge b-{z['bias']}'>{e(z['bias'])}</span>"
            f"<span class='sc-stat s-{z['t_kind']}'>{e(z['t_status'])}</span></div>"
            "<div class='sc-row'>"
            f"<div><label>{in_lbl}</label><b>{e(wl.zone_text(z['t_entry_lo'], z['t_entry_hi']))}{sx_e}</b></div>"
            f"<div><label>{out_lbl}</label><b class='out'>{e(wl.tz(z['t_exit_lo'], z['t_exit_hi']))}{sx_x}</b></div>"
            f"<div><label>停損</label><b class='stp'>{e(wl.fnum(z['t_stop']))}</b></div></div>"
            f"<div class='sc-why'>{e(z['bias_why'])}</div>{dt_pill(r['dt'])}</div>")
    out.append("</div>")
    return "".join(out)


top_l, top_m, top_r = st.columns([3, 2, 1.3])
top_l.markdown(f"<div class='sub-cap' style='margin:.5rem 0 0'>更新 {now_tw():%m/%d %H:%M}(台灣時間)· Yahoo 盤中可能延遲,以券商報價為準</div>",
               unsafe_allow_html=True)
view_mode = top_m.radio("檢視", ["卡片", "表格"], horizontal=True, label_visibility="collapsed")
if top_r.button("🔄 重新抓取", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

if ok_rows:
    if view_mode == "卡片":
        st.markdown(cards_html(ok_rows), unsafe_allow_html=True)
        st.caption("紅 = 做多、綠 = 做空(台股紅漲綠跌)。做空要確認可資券當沖或有券源。* = 附近沒有明顯價位,由波動度估計。")
    else:
        st.markdown(watch_table_html(ok_rows), unsafe_allow_html=True)
    with st.expander("文字版(長按複製,貼到 LINE 或備忘錄)"):
        st.code(wl.watch_text(ok_rows), language=None)
for r in bad_rows:
    st.warning(f"**{r['token']}**:{r['error']}")
if not ok_rows:
    st.stop()

# ---------------------------------------------------------------- 單檔詳細
st.divider()
labels = [f"{r['code']} {r['name']}".strip() for r in ok_rows]
st.markdown("### 單檔詳細分析")
pick = st.selectbox("選擇股票", labels, label_visibility="collapsed")
R = ok_rows[labels.index(pick)]


def card(label: str, value: str, note: str, color: str):
    st.markdown(
        "<div style='padding:.55rem .8rem;border:1px solid rgba(128,128,128,.3);border-radius:.8rem;"
        "margin-bottom:.5rem'>"
        f"<div style='font-size:.8rem;opacity:.7'>{html.escape(label)}</div>"
        f"<div style='font-size:1.5rem;font-weight:700;color:{color}'>{html.escape(value)}</div>"
        f"<div style='font-size:.75rem;opacity:.7'>{html.escape(note)}</div></div>",
        unsafe_allow_html=True)


def plan_table(pl: dict, levels: dict) -> pd.DataFrame:
    e = pl["entry"]

    def row(name, price):
        return {"項目": name, "價格": fp(price),
                "距進場": "—" if price == e else pc(price / e - 1, True),
                "附近價位": sc.nearest_level(price, levels)}

    rows_ = [row("進場價", e), row("停損價", pl["stop"]), row(f"目標價({pl['rr']:.1f}R)", pl["target"]),
             row("損益兩平(含成本)", pl["breakeven"]),
             {"項目": "時間出場", "價格": pl["t_exit"], "距進場": "不論盈虧", "附近價位": ""}]
    return pd.DataFrame(rows_).set_index("項目")


def intraday_chart(sess: pd.DataFrame, plan: dict, title: str) -> go.Figure:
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
                          annotation_text=text, annotation_position="top left", annotation_font_size=10)

    sim, lv = plan["sim"], plan["levels"]
    if plan["mode"] == "pre":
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


def daily_chart(df_all: pd.DataFrame, z: dict) -> go.Figure:
    red, green = "#e53935", "#2e7d32"
    d = df_all.tail(120)
    fig = go.Figure(go.Candlestick(
        x=d.index, open=d["Open"], high=d["High"], low=d["Low"], close=d["Close"],
        increasing_line_color=red, increasing_fillcolor=red,
        decreasing_line_color=green, decreasing_fillcolor=green, name="日K"))
    for n, col in ((20, "#f9a825"), (60, "#5c6bc0")):
        ma = df_all["Close"].rolling(n).mean().tail(120)
        fig.add_trace(go.Scatter(x=ma.index, y=ma, mode="lines", name=f"{n}日線", line=dict(width=1.2, color=col)))
    fig.add_hrect(y0=z["entry_lo"], y1=z["entry_hi"], fillcolor="rgba(46,125,50,0.20)", line_width=0,
                  annotation_text=f"{'回補' if z['t_side'] == '做空' else '做多進場'} {wl.zone_text(z['entry_lo'], z['entry_hi'])}", annotation_position="top left",
                  annotation_font_size=10)
    fig.add_hrect(y0=z["exit_lo"], y1=z["exit_hi"], fillcolor="rgba(229,57,53,0.20)", line_width=0,
                  annotation_text=f"{'做空進場' if z['t_side'] == '做空' else '做多出場'} {wl.zone_text(z['exit_lo'], z['exit_hi'])}", annotation_position="top left",
                  annotation_font_size=10)
    fig.add_hline(y=z["t_stop"], line_dash="dash", line_color="#757575", line_width=1,
                  annotation_text=f"停損 {wl.fnum(z['t_stop'])}", annotation_position="bottom left", annotation_font_size=10)
    fig.update_layout(height=400, margin=dict(l=8, r=8, t=24, b=8), xaxis_rangeslider_visible=False,
                      legend=dict(orientation="h", y=1.08))
    return fig


def render_detail(R: dict):
    symbol, name, code, z = R["symbol"], R["name"], R["code"], R["z"]
    is_tw = sc.is_tw_symbol(symbol)
    mk = sc.market_of(symbol)
    df_all = c_daily(symbol, start)
    hist, price, _prev, live = wl.split_live(df_all, symbol)
    swing_cost = wl.swing_cost(symbol, fee_discount, (tax_override / 100) if tax_override > 0 else None)

    chg = R["chg"]
    cls = ("up" if chg > 0 else ("dn" if chg < 0 else "flat")) if pd.notna(chg) else "flat"
    st.markdown(
        "<div class='hero'>"
        f"<div class='h1'>{html.escape(code)}<span>{html.escape(name or '')}</span></div>"
        f"<div class='h2'>{html.escape(wl.fnum(price))}<small class='{cls}'>{pc(chg, True) if pd.notna(chg) else ''}</small>"
        f"<span class='badge b-{z['bias']}' style='margin-left:12px;font-size:.9rem'>{html.escape(z['bias'])}</span></div>"
        f"<div class='h3'>走勢:{html.escape(z['trend'])}｜日線資料到 {df_all.index[-1].date()}<br>{html.escape(z['bias_why'])}<br>{dt_pill(R['dt'])}</div></div>",
        unsafe_allow_html=True)

    def tab_zone():
        # ---- 區間(依建議方向顯示實際操作的進場/出場/停損)----
        short = z["bias"] == "做空"
        c1, c2 = st.columns(2)
        with c1:
            if short:
                card("做空進場區(反彈到壓力)", wl.zone_text(z["t_entry_lo"], z["t_entry_hi"]),
                     z["exit_why"] + ("(估計)" if z["est_exit"] else ""), "#2e7d32")
            else:
                card("做多進場區(回檔承接)", wl.zone_text(z["t_entry_lo"], z["t_entry_hi"]),
                     z["entry_why"] + ("(估計)" if z["est_entry"] else ("" if z["entry_strong"] else "(支撐偏弱)")), "#c62828")
        with c2:
            if short:
                card("回補出場區(回落到支撐)", wl.tz(z["t_exit_lo"], z["t_exit_hi"]),
                     "已跌破支撐,目標改看前低" if z["t_exit_lo"] is None else z["entry_why"], "#c62828")
            else:
                card("做多出場區(反彈獲利)", wl.tz(z["t_exit_lo"], z["t_exit_hi"]),
                     z["exit_why"] + ("(估計)" if z["est_exit"] else ""), "#9b1c1c")
        c3, c4 = st.columns(2)
        with c3:
            card("停損", wl.fnum(z["t_stop"]), ("站上就認賠" if short else "跌破就認賠") + f",自進場區中點約 {z['t_risk']:.1%}", "#666")
        with c4:
            rr_ok = z["t_rr"] == z["t_rr"]
            card("報酬風險比", f"{z['t_rr']:.1f}" if rr_ok else "—",
                 f"目標約 {z['t_reward']:+.1%}(未扣成本)" if rr_ok else "沒有明確目標價", "#333")
        st.markdown(f"狀態:**{z['t_status']}**")
        if z["t_rr"] == z["t_rr"] and z["t_rr"] < 1.5:
            st.warning("報酬風險比偏低(< 1.5):進場區到出場區的空間相對於停損不夠大。")
        if short:
            st.warning("做空需確認該股可資券當沖或有券源;空頭反彈做空的勝率與報酬,下方沒有回測(下方歷史驗證是『做多回檔承接』那一側)。")
        elif z["trend"] == "空頭":
            st.warning("目前是空頭走勢。回檔承接在空頭裡是逆勢,支撐容易被跌破,請特別留意停損。")
        st.plotly_chart(daily_chart(df_all, z))

        # ---- 歷史驗證 ----
        st.markdown("##### 『做多:回檔承接』這套區間在這檔股票的歷史表現" + ("(僅供對照,不是做空的回測)" if short else ""))
        tr, sm = c_backtest(symbol, str(hist.index[-1].date()), swing_cost, int(horizon), hist)
        st.caption(f"規則:每 5 天用當時的資料算一次區間;之後 {sm['horizon']} 個交易日內,價格碰到進場區間上緣才算成交,"
                   f"先碰到出場區間下緣算『達標』、先碰到停損算『停損』(同一天都碰到算停損),期限到就用收盤價出場;"
                   f"已扣來回成本約 {swing_cost:.2%}。")
        if sm["n"] == 0:
            st.info("歷史資料不足,無法驗證。")
        else:
            a, b, c, d = st.columns(4)
            a.metric("樣本", f"{sm['n']} 次")
            b.metric("成交率", pc(sm["fill_rate"], digits=0), f"{sm['n_fill']} 筆")
            c.metric("成交後勝率", pc(sm["win"], digits=0))
            d.metric("平均每筆", pc(sm["avg_net"], True))
            if sm["n_fill"]:
                st.caption(f"成交後:達標 {pc(sm['target'], digits=0)}、停損 {pc(sm['stop'], digits=0)}、期限到出場 {pc(sm['time'], digits=0)};"
                           f"平均持有 {sm['avg_days']:.1f} 天。對照:同期間任意一天買進、持有 {sm['horizon']} 天的平均報酬 {pc(sm['base_avg'], True)}。")
            if sm["n_fill"] < 15:
                st.warning(f"成交次數只有 {sm['n_fill']} 筆,統計參考性很低。")
            elif sm["avg_net"] <= 0:
                st.warning("歷史上這檔股票用這套區間,扣成本後平均沒有賺。請把價位當成參考,不要當成必勝訊號。")
            elif sm["avg_net"] <= sm["base_avg"]:
                st.info("歷史上這套區間的平均報酬沒有比『任意一天買進持有』更好,區間的價值主要在於幫你控制停損。")
            st.caption("樣本之間有重疊(每 5 天算一次、各看 20 天),且只有約兩年的資料,結果只能當參考;過去的表現不代表未來。")

    # ---- 其他分頁 ----
    intra = c_intraday(symbol)
    idx_move = c_index(symbol)
    cost_day, cost_note = None, ""

    with st.expander("⚙️ 持股與當沖設定(張數、成本價、開盤價…)"):
        d1, d2 = st.columns(2)
        lots = d1.number_input("持有張數(0=未持有)", min_value=0, max_value=1000, value=1, step=1)
        cost_in = d2.number_input("成本價(0=不填)", min_value=0.0, value=0.0, step=0.1, format="%.2f")
        e1, e2 = st.columns(2)
        open_in = e1.number_input("今日開盤價(已開盤才填,0=未開盤)", min_value=0.0, value=0.0, step=0.1, format="%.2f")
        day_tax = e2.number_input("當沖證交稅率 %(現股 0.15)", min_value=0.0, max_value=1.0, value=0.15, step=0.01, format="%.2f")
        allow_short = e1.checkbox("包含放空(先賣後買)", value=True)
        or_minutes = e2.select_slider("開盤區間(分鐘)", options=[5, 10, 15, 30], value=15)
        r_mult = e1.select_slider("目標報酬風險比(R)", options=[1.0, 1.5, 2.0, 3.0], value=1.5)
        exit_before = e2.select_slider("強制出場:收盤前幾分鐘", options=[30, 20, 15, 10], value=15)
        st.caption("放空需確認該股票可『資券當沖』或有券源;ETF 的證交稅率與個股不同,請自行調整。")
    cost_day, cost_note = sc.roundtrip_cost(is_tw, fee_discount, day_tax / 100)
    params = sc.OrbParams(or_minutes=int(or_minutes), r_multiple=float(r_mult), exit_before_close=int(exit_before),
                          entry_cutoff_before_close=max(60, int(exit_before)), allow_short=bool(allow_short))
    open_price = float(open_in) if open_in and open_in > 0 else None
    plan = sc.build_plan(symbol, hist, intra, params, cost_day, open_price)
    tactics = sc.build_tactics(symbol, name or code, hist, intra, int(lots),
                               float(cost_in) if cost_in and cost_in > 0 else None, index_move=idx_move)
    last = float(hist["Close"].iloc[-1])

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
        a1, a2, d1_, d2_ = t["attack"][0], t["attack"][1], t["defense"][0], t["defense"][1]
        k1, k2 = st.columns(2)
        with k1:
            card("第一攻擊", a1["text"], a1["why"], red)
        with k2:
            card("第二攻擊", a2["text"], a2["why"], red)
        k3, k4 = st.columns(2)
        with k3:
            card("第一防守", d1_["text"], d1_["why"], green)
        with k4:
            card("第二防守", d2_["text"], d2_["why"], green)
        st.markdown("##### 情境操作參考")
        rows_ = pd.DataFrame(t["rows"], columns=["走勢", "操作參考", "剩餘持股"]).set_index("走勢")
        if t["lots"] == 0:
            rows_ = rows_.drop(columns=["剩餘持股"])
        st.table(rows_)
        st.markdown("##### 葛蘭碧法則")
        st.markdown("\n".join(f"- {b}" for b in t["bullets"]))
        st.markdown(f"**{t['summary']}**")
        vr = t["vol_ratio"]
        if vr == vr:
            st.caption(("盤中累計成交量" if t["live"] else "今日成交量") + f"約為前 5 日均量的 {vr:.0%}。"
                       + (" " + t["big_note"] if t["big_note"] else ""))
        st.caption("價位由均線、前高前低、長 K 棒與樞紐點等統計規則產生,『考慮減碼』是參考情境,不是買賣指令;"
                   "實際操作請依自己的資金與風險承受度判斷。")

    def signal_section():
        """漲跌停價(依昨收精準計算)+ 5 分 K 走勢判斷。"""
        mk_ = plan["mk"]
        live_today = plan["mode"] in ("live", "closed") and plan["chart_session"] is not None
        if live_today:
            sess = plan["chart_session"]
            day = sess.index[0].date()
            before = hist[hist.index.date < day]
            prev_c = float(before["Close"].iloc[-1]) if len(before) else float(hist["Close"].iloc[-1])
        else:
            prev_c = float(hist["Close"].iloc[-1])
        lim = sc.price_limits(prev_c, mk_)
        st.markdown("##### 今日價格範圍(漲跌停 ±10%)" if live_today else "##### 下一個交易日的價格範圍(漲跌停 ±10%)")
        cols = st.columns(4 if live_today else 3)
        cols[0].metric("昨收", fp(prev_c))
        if lim:
            cols[1].metric("跌停價", fp(lim[0]))
            cols[2].metric("漲停價", fp(lim[1]))
        if live_today:
            op = float(sess["Open"].iloc[0])
            cols[3].metric("今日開盤", fp(op), pc(op / prev_c - 1, True))
        st.caption("漲停價 = 昨收×1.1 無條件捨去到升降單位;跌停價 = 昨收×0.9 無條件進位。進出場價位、目標與停損都已對齊升降單位,"
                   "且目標價不會超過漲停/跌停價。")
        if not live_today:
            st.info("尚未開盤(或還沒有今天的 5 分 K)。開盤後這裡會用 5 分 K 判斷目前走勢與下一步。")
            return
        sg = itd.signal_now(sess, prev_c, mk_, plan["cfg"], params.or_minutes)
        if sg is None:
            return
        st.markdown("##### 📈 5 分 K 走勢判斷")
        color = {"偏多": "做多", "偏空": "做空"}.get(sg["label"], "觀望")
        st.markdown(f"<span class='badge b-{color}' style='font-size:1.05rem'>{html.escape(sg['label'])}</span>"
                    f"　<span style='opacity:.7'>分數 {sg['score']:+d}(-6 ~ +6)｜取至 {sg['last_time']:%H:%M},現價 {fp(sg['last'])}"
                    f"({pc(sg['chg'], True)})</span>", unsafe_allow_html=True)
        st.markdown(sg["text"])
        if sg["levels"]:
            st.table(pd.DataFrame([{"關卡": n, "價位": fp(v), "角色": r_} for n, v, r_ in sg["levels"]]).set_index("關卡"))
        if sg.get("to_up") is not None and not sg["locked_up"] and not sg["locked_dn"]:
            st.caption(f"距漲停 {sg['to_up']:+.2%}、距跌停 {sg['to_dn']:+.2%}。")
        with st.expander("判斷依據與這套判斷過去準不準"):
            st.markdown("每項 +1(偏多)/ -1(偏空)/ 0:" + "、".join(f"{k} {v:+d}" for k, v in sg["parts"].items()))
            st.caption("VWAP = 今日成交量加權均價;開盤區間 = 開盤後前 15 分鐘高低點;動能 = 最近 30 分鐘漲跌幅;"
                       "結構 = 最近 3 根低點墊高/高點下移;量能 = 最近 3 根量放大且收漲/收跌;相對昨收 = 漲跌超過 0.5%。")
            if intra.empty:
                st.caption("沒有 5 分 K 歷史,無法回測。")
            else:
                bt = itd.signal_backtest(intra, df_all, symbol, cost_day, params.or_minutes)
                if not bt["ok"]:
                    st.caption(bt["reason"])
                else:
                    st.markdown(f"**回測**:近 {bt['n_days']} 個交易日、{bt['n']} 個時間點,每個時間點算分數,看之後 30 分鐘的漲跌:")
                    rows_ = []
                    for nm, g in bt["groups"].items():
                        if g["n"] == 0:
                            continue
                        rows_.append({"分組": nm, "次數": g["n"], "之後30分鐘平均漲跌": pc(g["mean"], True, 3),
                                      "方向命中率": pc(g["hit"], digits=0) if "hit" in g else "—",
                                      "照方向做的平均": pc(g["mean_dir"], True, 3) if "mean_dir" in g else "—"})
                    st.table(pd.DataFrame(rows_).set_index("分組"))
                    st.caption(f"全部時間點平均 {pc(bt['base_mean'], True, 3)};當沖來回成本約 {pc(bt['cost'], digits=2)}。"
                               "若『照方向做的平均』沒有明顯大於成本,代表這個訊號只能描述盤勢,不能當作賺錢依據。"
                               "樣本在同一天內高度重疊,實際獨立樣本比次數少很多。")

    def tab_plan_body():
        if plan is None:
            st.warning("當沖進出場規則目前只支援台股與美股。")
            return
        sim, cfg = plan["sim"], plan["cfg"]
        mode_name = {"pre": "盤前(預估)", "live": "盤中", "closed": "收盤後"}[plan["mode"]]
        (st.warning if plan["estimated"] else st.info)(f"**{mode_name}**:{plan['status']}")
        if plan["last_bar_time"] is not None:
            st.caption(f"最後一根 5 分 K:{plan['last_bar_time']:%m/%d %H:%M},價 {fp(plan['last_price'])}"
                       "(Yahoo 台股資料可能有延遲,請以券商報價為準)")
        elif intra.empty:
            st.caption("目前抓不到 5 分 K(Yahoo 只提供近 60 天,雲端主機有時會被擋),價位改用日線估計。")
        signal_section()
        st.markdown(
            f"**規則**:開盤後 {params.or_minutes} 分鐘形成區間 → {plan['t_start']}~{plan['t_cut']} 之間,"
            f"價格突破區間高點就買進(跌破低點就放空)→ 碰到**停損價、目標價**或 **{plan['t_exit']}** 其中先到的就出場。")
        if pd.notna(sim.get("or_high")):
            a, b = st.columns(2)
            a.metric("開盤區間低", fp(sim["or_low"]))
            b.metric("開盤區間高", fp(sim["or_high"]))
        if open_price:
            gap = open_price / last - 1
            r_ = sc.gap_table(hist).loc[sc.classify_gap(gap)]
            st.markdown(f"**今日跳空 {pc(gap, True)}**(屬於『{sc.classify_gap(gap)}』):歷史上同類 {int(r_['n'])} 天,"
                        f"收盤高於開盤的比例 {pc(r_['p_up'], digits=0)}。")
        if plan["state"] == "closed" and sim.get("side"):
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
                if plan["plans"].get(side + "_blocked"):
                    st.markdown(f"##### {'📈 做多' if side == 'long' else '📉 放空'}")
                    st.warning(plan["plans"][side + "_blocked"] + ",這個方向今天進不去。")
                continue
            st.markdown(f"##### {'📈' if side == 'long' else '📉'} {pl['label']}{'(預估)' if plan['estimated'] else ''}")
            st.table(plan_table(pl, plan["levels"]))
            if pl.get("note"):
                st.caption("⚠ " + pl["note"] + ",報酬空間因此縮小。")
            x, y, z_ = st.columns(3)
            x.metric("每股風險", pc(pl["risk_pct"]))
            y.metric("目標淨報酬", pc(pl["net_reward_pct"], True))
            z_.metric("報酬風險比", f"{pl['rr']:.2f}")
        if plan["chart_session"] is not None:
            title = f"{plan['chart_date']} 5 分 K" + ("(前一交易日,盤前參考)" if plan["mode"] == "pre" else "")
            st.plotly_chart(intraday_chart(plan["chart_session"], plan, title))
        st.markdown("##### 這套當沖規則最近的歷史表現(扣成本)")
        if intra.empty:
            st.caption("沒有 5 分 K 資料,無法回測。")
            return
        trades, sm_ = sc.backtest_orb(intra, cfg, params, mk, cost_day)
        if sm_["trades"] == 0:
            st.caption("近期沒有觸發任何交易,無法回測。")
            return
        a, b, c = st.columns(3)
        a.metric("交易 / 天數", f"{sm_['trades']} / {sm_['days']}")
        b.metric("勝率", pc(sm_["win"], digits=0))
        c.metric("平均每筆", pc(sm_["avg_net"], True))
        st.caption(f"目標 {sm_['target_n']} 次、停損 {sm_['stop_n']} 次、時間出場 {sm_['time_n']} 次;"
                   f"各筆相加 {pc(sm_['total_net'], True)}。樣本只有約 {sm_['days']} 個交易日,參考性有限。")
        if sm_["avg_net"] <= 0:
            st.warning("近期這套規則扣成本後平均沒有賺。價位只當參考,不要當成必勝訊號。")
        sw = sc.sweep_exit_time(intra, cfg, params, mk, cost_day)
        sw_t = pd.DataFrame({"強制出場": sw["exit_time"], "交易數": sw["trades"],
                             "勝率": sw["win"].map(lambda v: pc(v, digits=0)),
                             "平均每筆": sw["avg_net"].map(lambda v: pc(v, True))}).set_index("強制出場")
        st.markdown("**不同出場時間的歷史表現**(回答『幾點出場比較好』)")
        st.table(sw_t)

    def tab_levels():
        levels, (H, L, C) = sc.pivot_levels(hist)
        st.markdown("##### 前日關鍵價位")
        names = {"R2": "壓力2 R2", "R1": "壓力1 R1", "P": "樞紐 P", "S1": "支撐1 S1", "S2": "支撐2 S2"}
        levels = {k: mk.snap(v, "nearest") for k, v in levels.items()}          # 對齊升降單位
        t_ = pd.DataFrame([{"層級": names[k], "價位": fp(v), "相對前收": pc(v / C - 1, True)}
                           for k, v in levels.items()]).set_index("層級")
        st.table(t_)
        st.caption(f"前日 高 {fp(H)}|低 {fp(L)}|收 {fp(C)}")
        lim = sc.price_limits(C, mk)
        if lim:
            a, b, c = st.columns(3)
            a.metric("跌停價", fp(lim[0]))
            b.metric("漲停價", fp(lim[1]))
            c.metric("升降單位", f"{mk.tick(C):g}")
        rs = sc.range_stats(hist)
        st.markdown("##### 波動範圍")
        a, b = st.columns(2)
        a.metric("ATR(14)", f"{fp(rs['atr'])}({pc(rs['atr_pct'])})")
        b.metric("日內振幅中位數", pc(rs["range_med"]))
        st.caption(f"近 {rs['n']} 日 開盤後最高點漲幅:中位數 {pc(rs['up_med'])},75 百分位 {pc(rs['up_q75'])};"
                   f"開盤後最低點跌幅:中位數 {pc(rs['dn_med'])},75 百分位 {pc(rs['dn_q75'])}。")
        st.markdown("##### 流動性")
        if is_tw:
            lots_ = rs["vol20"] / 1000
            st.write(f"近 20 日平均成交量 **{lots_:,.0f} 張**,平均成交值約 **{rs['value20'] / 1e8:,.1f} 億元**。")
            if lots_ < 1000:
                st.warning("成交量偏低:容易滑價,出場時也可能掛不到想要的價格。")
        else:
            st.write(f"近 20 日平均成交量 **{rs['vol20']:,.0f} 股**。")
        st.markdown("##### 當沖成本門檻")
        cs = sc.cost_stats(hist, cost_day)
        st.write(f"當沖來回成本約 **{pc(cost_day, digits=3)}**({cost_note})。價格至少要朝你有利的方向走超過這個幅度才會賺錢。")
        st.caption(f"近 {cs['n']} 日:每天開盤買、收盤賣,平均每筆 {pc(cs['long_avg'], True, 3)},賺錢天數 {pc(cs['long_win'], digits=0)};"
                   f"開盤放空、收盤回補,平均 {pc(cs['short_avg'], True, 3)},賺錢天數 {pc(cs['short_win'], digits=0)}。")

    def tab_time():
        st.markdown("##### 開盤跳空統計")
        tb = sc.gap_table(hist)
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
        st.bar_chart(pd.DataFrame({"日高出現機率": ts["high"], "日低出現機率": ts["low"]}))
        st.caption(f"{ts['n_days']} 個交易日:一天的最高點與最低點,最常出現在哪個時段。")
        st.bar_chart(ts["volume"].rename("成交量占比"))
        st.caption("成交量在一天中的分布(每 30 分鐘)。量集中的時段,價位較容易成交、也較容易大幅波動。")

    def tab_plan():
        dt = R["dt"]
        if dt["verdict"] == "不適合":
            st.error("❌ **不適合當沖**:" + "；".join(dt["fails"]))
            if dt["warns"]:
                st.caption("另外:" + "；".join(dt["warns"]))
            with st.expander("我還是想看當沖價位(僅供參考,不建議)"):
                tab_plan_body()
            return
        if dt["verdict"] == "普通":
            st.warning("⚠️ **當沖條件普通**:" + "；".join(dt["warns"] or ["量或振幅不算突出,建議小量或觀望"]))
        elif dt["verdict"] == "適合":
            st.success("✅ **適合當沖**:" + "；".join(dt["goods"]) + (("　⚠ " + "；".join(dt["warns"])) if dt["warns"] else ""))
        else:
            st.info(dt["short"])
        st.caption("是否在可當沖名單(處置股、全額交割股、禁當沖)Yahoo 沒有資料,請以券商為準。")
        tab_plan_body()

    tz_, t0, t1, t2, t3 = st.tabs(["📍 區間與驗證", "🛡 持股攻防", "⚡ 當沖", "📊 價位", "⏱ 時間"])
    with tz_:
        tab_zone()
    with t0:
        tab_tactics()
    with t1:
        tab_plan()
    with t2:
        tab_levels()
    with t3:
        tab_time()


try:
    render_detail(R)
except Exception as e:  # noqa: BLE001  單檔詳細失敗時,上面的觀察清單仍可使用
    st.error(f"載入 {R['code']} 的詳細分析時出錯:{type(e).__name__}: {e}")

with st.expander("區間是怎麼算出來的?"):
    st.markdown(
        "- **候選價位**:5/10/20/60 日線、前日高低收、近 5/20/60 日高低、樞紐點(R1、R2、S1、S2)、"
        "近 5 日內漲跌幅 ≥5% 的長 K 棒(1/2、3/4、起漲點)。\n"
        "- **進場區間**:現價下方『最有力的支撐區』——相近的價位合併成一區,不同種類的來源重疊越多越有力"
        "(例如『起漲點 + 近期低點』比『三條均線』更有力)。\n"
        "- **出場區間**:進場區間上方、至少有 3% 或 1.2 倍 ATR 報酬空間之後的第一個壓力區。\n"
        "- **停損**:進場區間下緣再往下約 1% 或 0.4 倍 ATR。價位會對齊台股升降單位。\n"
        "- **歷史驗證**:用同一套規則回測這檔股票自己的歷史,看成交率、達標率與扣成本後的平均報酬。\n"
        "- 這是『回檔承接、反彈出場』的波段觀察(持有幾天到幾週),**不是當沖**;當沖請看詳細分析裡的『當沖進出場』。")

st.divider()
st.caption("資料來源:Yahoo Finance(行情);FinMind 只用於把代號轉成中文名稱,連不上時名稱會留空,不影響價位。"
           "區間由歷史價格的統計規則產生,不是預測,也不是買賣建議;請自行評估並控管風險。")
