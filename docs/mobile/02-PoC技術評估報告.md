# Video Helper Android — P0＋P1 技術評估報告（Go／No-Go）

> 2026-12-09｜依據：`01-Android架構評估報告.md` §11 決策 D1～D4、驗收 V-A／V-B／V-C
> 測試機：**Pixel 11 Pro、Android 17**｜GeckoView **162**（arm64）｜系統 WebView **Chrome 158.0.8127.92**｜Firefox 對照組
> PoC 程式：`android/`（PR #24、#25、#26、#28）、測試頁 `docs/android/isolation.html`、`docs/android/adblock.html`（PR #27）
> 更新（2026-12-23）：WebView 對照版、`isolation.html`、`android_shim_test.js` 已在 P5-1 拿掉，要看請翻 git 歷史（`faa47b5` 以前）
> **狀態：等使用者審核 Go／No-Go；確認前不進入完整 Android 瀏覽器開發**

---

## 0. 結論（一頁）

**建議：有條件 Go —— 正式產品採用 GeckoView（方案 B），WebView 不作為主架構（No-Go），只保留其相容層程式當備案。**

| | GeckoView 版 | WebView 版 |
|---|---|---|
| V-A 原版腳本跑得動 | ✅（Violentmonkey 從 AMO 裝，腳本不改） | ✅（自己的精簡相容層，腳本不改） |
| V-B uBlock Origin | ✅ Mozilla 已簽章、權限可看、**真的有擋（0→8／12）** | ❌ 不能裝任何擴充 |
| V-C 網頁↔擴充↔原生 隔離 | ✅ 網頁偽造全部被擋；只有內建擴充的 background 叫得到原生；白名單外 5 種全拒 | ✅ 網頁看不到橋接物件；但**原生端分不出是腳本還是網頁**（設計上較弱） |
| APK | 89.7 MB | 0.2 MB |
| 記憶體（播影片 60 秒，PSS） | **939 MB** | 174 MB |
| CPU（60 秒） | 97.9 秒 | 56.5 秒 |
| 耗電（估算） | 0.63 mAh | 0.51 mAh |

**為什麼還是選 GeckoView**：你定的三個必要條件（uBlock Origin、網路層真正擋廣告、保留以後裝其他擴充的能力）**只有 GeckoView 做得到**；WebView 是「做不到」，不是「比較難」。
**代價**：記憶體約 WebView 的 5.4 倍、CPU 1.7 倍、耗電約 +24%、APK 大 450 倍。但跟你現在每天用的 **Firefox＋暴力猴** 比，GeckoView App 是**同一個引擎、數字差不多**（記憶體 +10%、CPU −5%、耗電 −13%、APK 小 3 倍）——換成 App 不會比現況更耗資源。

**Go 的條件**（§6）：先修完 §4 的已知問題、下一階段（P2／P3）每段都保留 Go／No-Go 關卡。

---

## 1. 驗收結果

### V-A：現有 Userscript 透過 WebExtension 相容層執行 ✅

| 項目 | GeckoView（Violentmonkey） | WebView（精簡相容層） |
|---|---|---|
| 安裝腳本 | 點「安裝 Video Helper 腳本」→ **暴力猴跳出確認頁，使用者按安裝才裝**（PR #25 修好空白分頁後） | 打包在 APK 內，自動注入 |
| document-start 掛勾、盾牌、攔截數 | ✅ | ✅ |
| 找畫質（Pornhub、XVideos） | ✅ | ✅ |
| MP4 下載＋能播放 | ✅（多部影片）；1 部 Pornhub 影片固定 404（網站端，見 §4） | ✅（PR #28 修執行緒問題後） |
| 設定保留、老闆鍵（三指點） | ✅ | （腳本選單由 App 選單提供） |
| 自動測試 | — | `.github/android_shim_test.js`：原版腳本在模擬 WebView 裡 11 項全過（CI 每次跑） |

### V-B：uBlock Origin 實際驗證 ✅（只有 GeckoView）

- **安裝**：從 AMO 官方 xpi `install()`，安裝前顯示權限清單、使用者同意才裝（D3：預設不裝、使用者自己選）。
- **簽章**：擴充清單顯示 **「Mozilla 已簽章」**，id `uBlock0@raymondhill.net`、**版本 1.77.4**、停用旗標 0、來源 AMO 頁面。
- **權限**：alarms、dns、privacy、publicSuffix、storage、tabs、unlimitedStorage、webNavigation、webRequest、webRequestBlocking；網站權限 `<all_urls>` 等（App 的擴充清單可以看）。
- **授權**：uBO 是 GPLv3；App **不修改、不重新打包** uBO，只從 AMO 下載官方簽章版 → 不需要把 App 改成 GPL。
- **實際攔截**（自製測試頁 `adblock.html`，12 個常見廣告／追蹤網址＋2 個對照組；對照組都載入成功才算數）：

| 情況 | 擋下 |
|---|---|
| uBO 啟用 | **8 / 12**（TrafficJunky、ExoClick、Pornhub `/_xa/ads`、GTM、Facebook、Amazon、Taboola、Hotjar） |
| uBO 停用 | **0 / 12** |

- **跟 Video Helper 衝突**（風險 R8）：一部 Pornhub 影片下載失敗，**移除 uBO 後仍失敗** → 排除 uBO；換其他影片正常。
- **測試方法限制**：測試頁用 `fetch(no-cors)` 探測，uBO 有些規則只對「網頁程式（script）」生效（例如 Google 廣告、DoubleClick），所以**實際瀏覽時擋到的比這個分數多**。不改成真的載入廣告程式（會在測試頁執行廣告）。三種情況用同一方法比較仍公平。外觀過濾（藏廣告格子）0／2，待查。
- **以後裝其他擴充**：`WebExtensionController.install()` 對任何 AMO 已簽章擴充都適用（本次實際裝了兩個：Violentmonkey、uBO）。

### V-C：網頁、擴充、Android 原生的權限隔離 ✅

**GeckoView**（內建測試擴充 `vh-probe@app`＋`NativeBridge` 白名單；App 選單「原生紀錄」＝原生端實際收到什麼）

| 攻擊／測試 | 結果 |
|---|---|
| 網頁直接拿擴充 API（`window.browser`、`chrome.runtime`） | 拿不到 ✅ |
| 網頁偽造 `postMessage`、偽造事件、程式假點擊（`isTrusted=false`） | 在內容腳本那層丟掉，**原生端完全沒收到** ✅ |
| 原生白名單：`ping` | 接受 ✅ |
| `fs.read`（不在白名單）／http 網址／白名單外網域 `evil.example`／不是真的點擊／格式不是物件 | **全部拒絕** ✅ |
| 送給不存在的原生程式名稱 | 不會到我們的 App（GeckoView 也不會回應 → 擴充端要自己設逾時，已加 5 秒） |
| 使用者用手指點合法按鈕 | 接受，回 `{"ok":true}` ✅ |
| 原生紀錄 | **接受 2、拒絕 5，每一筆來源都是 env=1（background）** |

**WebView**：相容層在網頁程式執行前把注入的橋接物件收進閉包、從 `window` 拿掉 → 網頁看不到 ✅。
**但結構上比 Gecko 弱**：WebView 沒有 isolated world，原生端收到的訊息**分不出是我們的腳本還是網頁**；只要哪天收走失敗（例如網頁比我們早執行），網頁就能叫 App 下載、替它發跨網站請求。GeckoView 有獨立的擴充程序和內容腳本世界，多一層。

---

## 2. 量測數據（Pixel 11 Pro，同一頁、同一影片、各播 60 秒）

工具：`android/tools/measure.py`（adb）；網址 `https://dadanny1122.github.io/video-helper/practice/`；兩個擴充狀態＝V-A 設定。

| App | APK | 冷啟動 | 記憶體 PSS | CPU 秒（60 秒內） | 耗電估算 |
|---|---|---|---|---|---|
| **GeckoView 版** | 89.7 MB | 118 ms | **939 MB** | 97.9（約 1.6 核） | 0.63 mAh |
| **WebView 版** | 0.2 MB | 152 ms | 162＋12＝**174 MB** | 56.5（約 0.9 核） | 0.51 mAh |
| **Firefox（現況）** | 264.6 MB | 339 ms | 853 MB | 103.4 | 0.73 mAh |

**怎麼看這些數字**
- **記憶體、CPU 主要是引擎決定的**：GeckoView 版跟 Firefox 幾乎一樣（同一個 Gecko），WebView 明顯省很多（系統共用的 Chromium）。
- **冷啟動**量的是「畫面第一次出現」，GeckoView 版只有一個網址列，Firefox 有完整介面，**不能直接比**；PoC 兩版都在 0.2 秒內，體感沒差。
- **耗電**是 Android 依耗電模型估算，60 秒只有零點幾 mAh，**只能看相對**：Gecko 比 WebView 多約 24%、比 Firefox 少約 13%。
- **只量一次（n=1）**，沒有重複；正式版前要每種量 3 次取中位數、加上「下載中」和「螢幕關閉背景下載」兩種情境。
- 第一次量測發現量測腳本兩個 bug（把 WebView 版程序算進 Gecko；Android 17 讀不到 UID），已由電腦上的 Claude Code 修正後重量；表格是第二次的數字。修正也併進 repo 的 `measure.py`。

---

## 3. P0 技術結論（建置）

- **GeckoView 162 要 compileSdk 37.2、AGP 9.2.1、Kotlin 2.4.21、Gradle 9.9.3**：工具鏈組合是 CI 試出來的（AGP 8.13 不支援 37、AGP 內建 Kotlin 太舊讀不了 GeckoView 的 Kotlin 2.4 metadata）。**Gecko 每 4 週一版，工具鏈會跟著被推著走**，這是長期維護成本。
- 只打 arm64；原生程式庫壓縮存放：APK 190 MB → **89.7 MB**（代價是安裝時解壓一次）。
- CI：`android.yml` 鎖 Actions SHA、最小權限、GeckoView 版本寫死＋有新版時警告、mux.js 照腳本 `@require` 的 sha256 核對、APK 附 SHA-256、固定 PoC 測試簽章（指紋 `89:19:4C:…:EF:3C`，**只給測試**）。
- 這個開發環境連不到 Google／Mozilla Maven，Android 程式**只能在 GitHub Actions 編譯**；每次修改要等約 6 分鐘、使用者手動裝 APK。

---

## 4. 已知限制與問題

| # | 問題 | 影響 | 處理 |
|---|---|---|---|
| K1 | **App 存檔不檢查內容**：錯誤頁（213 B）也存成 .mp4 還顯示完成 | 會存到壞檔 | 下一階段原生下載引擎：存檔前驗大小＋檔頭（ftyp），比照腳本 `probeMp4` |
| K2 | Gecko＋暴力猴的 `GM_download` 路徑有一次沒帶 Referer（213 B），原因未確定 | 個別下載失敗 | P3 改由原生引擎下載（Kotlin 可自由設 header），不經暴力猴 |
| K3 | 一部 Pornhub 影片 MP4 固定 404 | 該影片下載不了 | 網站端，換影片正常；腳本已會顯示原因、不存檔 |
| K4 | 擴充開新分頁一開始是空白 | 暴力猴確認頁／設定頁打不開 | **已修（PR #25）**：交給 GeckoView 未開啟的 session |
| K5 | 原生回覆 JSONObject 傳不回擴充；送錯 nativeApp 會卡住 | 擴充收到錯誤 | **已修（PR #26）**：回 JSON 文字、5 秒逾時 |
| K6 | WebView 在背景執行緒碰 WebView 物件 | 下載當掉 | **已修（PR #28）** |
| K7 | V-C 測試頁的「自我測試表格」沒顯示 | 只是顯示 | 原生紀錄已證明結果；不修 |
| K8 | WebView 擋廣告只能回空回應，網頁看起來像「載入了」 | 測不出、也擋不乾淨 | WebView 結構限制 |
| K9 | WebView 版 HLS（720p 以上）走腳本的 Blob 下載，WebView 不支援 blob 下載 | 高畫質下載不了 | 未測；WebView 不作主架構，不修 |
| K10 | uBO 外觀過濾 0／2 | 測試頁上沒藏 | 待查（可能是測試頁寫法） |
| K11 | PoC 測試簽章放在 Actions 快取 | 快取 7 天沒用會不見 → 簽章變、要重裝 | 正式版改 Secrets 金鑰 |
| K12 | `remoteDebuggingEnabled(true)`、`setWebContentsDebuggingEnabled(true)` | 接電腦時可被檢查 | PoC 方便除錯；正式版關掉 |

---

## 5. 風險（更新 01 報告 §10）

| # | 風險 | P1 後的狀態 |
|---|---|---|
| R1 | MAIN world 沒比網頁早 | G0 用暴力猴已實證 document-start 掛勾可用；自建擴充（G1）時要再驗 |
| R2 | 同步設定預載 | WebView 相容層已實作並測過（快照嵌進注入腳本）；Gecko 自建擴充要再做 |
| R3 | Referer | WebView 原生端 OK；Gecko 經暴力猴有一次失敗（K2）→ 原生引擎解決 |
| R4 | HLS 轉 MP4 | 未測（P4） |
| R5 | APK 太大／太耗電 | **實測：跟 Firefox 同等級** → 可接受，不觸發改走 WebView |
| R6 | GeckoView 更新跟不上 | 已有「有新版就警告」；正式版要自動開 PR（比照 `ytdlp-update.yml`） |
| R7 | Android 15+ 背景限制 | 未測（P3） |
| R8 | uBO 跟 Video Helper 衝突 | **本次沒發現**（唯一的失敗移除 uBO 後仍失敗） |
| R9 | 不能上 Play 商店 | 不變；APK 簽章＋SHA-256＋說明書 |
| **R10（新）** | 工具鏈被 Gecko 推著升（compileSdk 37.2、Kotlin 2.4） | 每次升 GeckoView 都可能要升 AGP／Kotlin；CI 先試再合併 |

---

## 6. Go／No-Go 建議與下一步

**建議：GeckoView＝有條件 Go；WebView＝No-Go（主架構），程式保留作備案。**

Go 的條件與下一階段（每段結束都回到你這裡確認）：

| 段 | 內容 | 解決 | 關卡 |
|---|---|---|---|
| P2 | 內建擴充 `video-helper@app`：自己的 GM 相容層（取代暴力猴，WebView 版的相容層邏輯可以搬過來）、同步設定預載、MessageChannel 安全通道、App 原生選單 | 不依賴暴力猴；R1、R2 | 原版腳本核心功能全過＋攻擊測試（網頁冒充相容層）全擋 |
| P3 | 原生下載引擎：Native Messaging `download.start`、Referer、存檔前驗證、Android 14+ UIDT 背景下載、通知、續傳 | K1、K2、R3、R7 | 背景 5 分鐘／鎖螢幕／斷網 30 秒都能續傳 |
| P4 | HLS 原生合成 MP4 | R4 | 720p 能下載、能拖時間軸 |
| P5 | 正式簽章、自動更新提示、GeckoView 自動升級 PR、關掉除錯選項 | K11、K12、R6、R10 | 發布流程跟電腦版一樣有簽章＋指紋 |

**成本估計**（以這次 P0＋P1 的節奏：約 10 個 PR、使用者實機約 2 小時）：P2～P5 估 **12～18 個 PR**、使用者實機驗收 **4～6 次**；之後每 4 週一次 GeckoView 升級（多數只要按合併，偶爾要升工具鏈）。

**如果選 No-Go**：維持現況（Firefox＋暴力猴＋腳本 v3.29.0），手機上的功能已經齊全（M1＋老闆鍵三功能）；`android/` 程式和評估文件留著，以後要做隨時接續。

---

## 附錄：本階段的 PR

| PR | 內容 |
|---|---|
| #23 | 架構評估報告（01）＋決策紀錄 |
| #24 | P0＋P1：專案骨架、CI、GeckoView 基準版、WebView 對照版、V-C 隔離測試、量測工具 |
| #25 | 修：擴充開新分頁變空白 |
| #26 | 修：原生回覆格式、逾時 |
| #27 | V-B 擋廣告測試頁（外部測試站已關站） |
| #28 | 修：WebView 背景執行緒 |
| 本 PR | 技術評估報告（02）＋量測腳本修正 |
