# 📈 當沖參考(手機可用的網頁版)

輸入任何一支股票(代號、中文名稱、美股代號都可以),一頁看完當沖需要的資訊,並給出**規則式的參考進場價、停損價、目標價與出場時間**。僅供學習研究,不構成投資建議。

## 功能

| 分頁 | 內容 |
|---|---|
| 📍 進出場 | 開盤區間突破(ORB)規則產生的進場價、停損價、目標價、損益兩平價、強制出場時間;5 分 K 圖(含 VWAP);規則的近期回測與「不同出場時間」比較 |
| 📊 價位 | 前日樞紐點與壓力/支撐、漲跌停價、升降單位、ATR 與日內振幅、流動性、成本門檻 |
| ⏱ 時間 | 開盤跳空統計、日高/日低最常出現的時段、成交量的時間分布 |
| 🌏 盤勢 | 三大法人近 5 日買賣超、前一晚美股/費半/VIX/美元/美債/台幣/原油 |
| 🤖 模型 | (選用)開盤前方向模型,附 walk-forward 驗證,並誠實標示有沒有優勢 |

**三種模式,依現在時間自動切換**
- 盤前:用前日收盤(或你輸入的今日開盤價)加上歷史典型開盤區間,**預估**價位
- 盤中:開盤 15 分鐘後改用**實際**開盤區間,並重播規則顯示目前狀態(等待突破 / 持倉中 / 已出場)
- 收盤後:回顧今天的模擬交易

## 規則怎麼算(ORB)

1. 開盤後 15 分鐘(可調)形成「開盤區間」的高點與低點
2. 價格突破高點一檔 → 做多;跌破低點一檔 → 放空(可關閉放空)
3. 停損 = 區間另一端(限制在 0.3%~1.5% 風險內);目標 = 進場價 ± R × 風險(預設 1.5R),價位會對齊台股升降單位
4. 碰到停損、目標,或收盤前 15 分鐘(13:15)誰先到就出場;收盤前 60 分鐘後不再進場
5. 回測的保守假設:同一根 K 棒同時碰到停損與目標算停損;進場那根只檢查停損;跳空越過價位以開盤價成交;同一根 K 棒兩邊都突破則不交易

## 本機執行

```bash
pip install -r requirements.txt
streamlit run app.py
```

想用手機連同一個 Wi-Fi 的電腦:

```bash
streamlit run app.py --server.address 0.0.0.0
```

手機瀏覽器開 `http://電腦的區網IP:8501`(Windows 用 `ipconfig` 查 IPv4 位址)。

## 上傳到 GitHub(不用打指令)

1. 登入 github.com → 右上角 **+ → New repository**,取名(例如 `stock-daytrade`),選 **Public**(最簡單),按 Create
2. 在新 repo 頁面點 **uploading an existing file**(或 Add file → Upload files)
3. 把 `app.py`、`stock_core.py`、`requirements.txt`、`README.md`、`.gitignore` 拖進去(`.streamlit` 資料夾可有可無)
4. 按 **Commit changes**

> 用指令也可以:`git init` → `git add .` → `git commit -m "init"` → `git remote add origin <你的 repo 網址>` → `git push -u origin main`

## 部署成手機可開的網址(Streamlit Community Cloud,免費)

1. 到 https://share.streamlit.io ,用 GitHub 登入
2. **New app** → 選你的 repo、分支 `main`、Main file path 填 `app.py`
3. 展開 **Advanced settings**:Python 版本建議選 3.11 或 3.12;要用 FinMind token 的話,在 **Secrets** 貼上:
   ```toml
   FINMIND_TOKEN = "你的token"
   ```
4. 按 **Deploy**,等幾分鐘。完成後會得到一個 `xxx.streamlit.app` 網址
5. 手機開網址 →  iPhone:Safari 分享 → 加入主畫面;Android:Chrome 選單 → 加到主畫面

**不要把 token 寫進程式碼或上傳到 GitHub**,只放在 Secrets。預設情況下知道網址的人都能開;想限制檢視者,到 App settings → Sharing 調整。

## 已知限制

- **Yahoo 資料**:台股有延遲(請以券商報價為準);5 分 K 只提供近 60 天;雲端主機的 IP 有時會被 Yahoo 擋,擋到時日線會改用 FinMind 備援,5 分 K 抓不到就改用日線估計價位。要最穩定可以改在自己電腦上跑。
- **成本**:手續費預設牌告價(0.1425%×2)加當沖證交稅 0.15%(現股,目前的減稅期限到 2027 年底),請依你的券商折扣調整。**未計入每筆最低手續費(通常 20 元)與滑價**;ETF 稅率不同。
- **放空**:需要該股票可資券當沖或有券源,請先在券商確認。
- **回測樣本很小**(約 40 個交易日),勝率與報酬只能當參考,不代表未來。
- 當沖風險高,**價位是統計與規則的產物,不是買賣建議**。

## 檔案

```
app.py            Streamlit 介面
stock_core.py     資料載入、特徵、ORB 規則、回測、方向模型(不含 UI)
requirements.txt  套件清單
.streamlit/       Streamlit 設定(選用)
```
