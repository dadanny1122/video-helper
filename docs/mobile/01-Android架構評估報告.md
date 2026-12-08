# Video Helper Android 獨立 App — 架構評估報告（Phase 0）

> 2026-12-09｜狀態：**草稿，等使用者審核**；這份報告核准前不寫 App 程式
> 依據：使用者 2026-12-09「架構重新評估與技術驗證任務」；腳本 main 分支 v3.29.0；Pixel 11 Pro 實測（Firefox＋暴力猴，見 `00-安卓手機版規格.md`）
> 標記：**〔文件〕**＝有官方文件根據（附在最後「參考資料」）；**〔實測〕**＝在 Pixel 或本專案測試過；**〔待 PoC〕**＝目前沒有可靠根據，要在 PoC 量／驗證；**〔推估〕**＝依相近資料推估，PoC 要實測

---

## 0. 一頁結論

1. **推薦：GeckoView＋內建 WebExtension（裝 Video Helper 腳本相容層）＋Kotlin 原生下載引擎**，跟你給的目標架構一致；但**分兩步**走，先用「零改寫」方式確認引擎可行，再做內建擴充：
   - **PoC-G0（基準線，幾乎不寫程式）**：GeckoView App 裝 AMO 上已簽章的 **Violentmonkey＋uBlock Origin**，腳本原封不動。目的是確認「Gecko 引擎＋現有腳本」在 App 裡能跑，以及量 APK 大小、記憶體、耗電。
   - **PoC-G1（真正的架構）**：App 內建自己的擴充 `video-helper@app`，自帶 GM 相容層＋Native Messaging 到 Kotlin 下載引擎。
2. **WebView 做對照組（PoC-W）**，用同一套 GM 相容層的 Web 版本。它的優勢是 APK 小（約 3～6 MB〔推估〕），劣勢是**沒有擴充功能、裝不了 uBlock Origin**，網路層也沒有真正的「封鎖」，只能回假的空回應。
3. **不做 Fenix 分支**：Firefox Android 程式碼量太大，跟著上游合併的維護成本不划算。但可以評估只拿 Mozilla 的 **Android Components**（下載、分頁等現成元件）來省工〔待 PoC〕。
4. **最大風險**：
   - ① 現有腳本要求「**同步**讀設定（`GM_getValue`）」＋「**在網頁本身**執行（`@inject-into page`）」＋「**跨網站**請求並帶 Referer」，三個同時成立的做法要實測。
   - ② **HLS 切片在手機上用 JS 整包合併很吃記憶體**，大檔要改由原生處理。
   - ③ **GeckoView 版 APK 約 70～100 MB**〔推估〕。
   - ④ 上不了 Play 商店，只能自己發 APK，發布與更新要跟電腦版一樣有簽章和指紋。

---

## 1. 現有程式架構盤點（跟 Android 有關的部分）

| 項目 | 現況（main，v3.29.0） | 對 Android 的意義 |
|---|---|---|
| 腳本大小 | `video-helper.user.js` 3,150 行，單一檔案 | 核心邏輯（網站轉接器、擋廣告規則、HLS 解析）要**原封不動共用**，不分叉 |
| 執行時機 | `@run-at document-start`、`@inject-into page` | 必須在**網頁自己的程式之前**、在**網頁本身的環境**執行，才能攔 `window.open`、`fetch`、`XMLHttpRequest`、`setTimeout`（安全防護、省流模式靠這些） |
| 網頁掛勾 | `PW = unsafeWindow`，`PW.` 出現 45 次：`PW.open`（1200 行）、`PW.setTimeout`（1316）、`PW.fetch`（1498）、`PW.XMLHttpRequest.prototype`（1505） | 只在 isolated 世界跑不行，要 MAIN world（網頁本身）或等效做法 |
| GM API | 全部經過 v3.17.0 相容層：`gmXhr`、`gmDownload`、`gmGetValue`／`gmSetValue`、`gmMenu`、`gmClip`、`gmInfo`（腳本 98～134 行） | **好消息**：只要在 Android 提供這 7 個函式，腳本主體就不用改。這就是 Browser Adapter 的切入點 |
| 設定讀取 | `store.get()`（156 行）**同步**呼叫 `gmGetValue`；啟動時就讀 `settings`、配色、語言 | 擴充功能的 storage 是**非同步**的 → 相容層要在腳本執行前先把設定「預載」進去（見 §5） |
| 跨網站請求 | `@connect *`；Pornhub 取 `get_media`、量大小（HEAD）、`probeMp4`（Range 1KB）、HLS 片段 | 要能跨網站、**帶 Referer**（v3.27.1 實測：手機 Firefox 少了 Referer 只拿到 213 B 錯誤頁〔實測〕） |
| 下載 | MP4：`GM_download`；HLS：`downloadHls`（2368 行）把片段抓進記憶體 → `mux.js` 轉 MP4 → `defragmentMp4`（2143 行）→ Blob 存檔 | 手機記憶體小，長片整包放記憶體有風險 → 原生下載引擎接手（§3 第 6、7 點） |
| `@require` | `mux.js@6.3.0`＋`#sha256` 指紋 | 擴充內建一份、建置時核對指紋（沿用 security.yml 的做法） |
| 網站轉接器 | `SITES` 陣列（817 行）＋ 16 處 `find*Sources`；`nexus/net/sites.json` 是電腦版下載網站的唯一來源 | Android 原生下載引擎的「允許下載網域」也讀 `sites.json`（共用，不另外維護） |
| 電腦版連線 | `sendToDesktop`／`sendLater`／`sendToNode` 連 `127.0.0.1:47321～5` | 手機上用不到（M1 已藏起來）；之後要跨裝置得另外設計，不在這次範圍 |
| 手機適配 | v3.28.0 `IS_MOBILE`、`fitMobile`、老闆鍵手勢；v3.29.0 蓋假畫面／切出去暫停／預設靜音 | App 直接沿用，不用重做 |
| 測試 | `userscript_mobile_test.js`（Pixel 7 模擬）、`security_test.js`、`attack_test.js`、`hls_test.js` 等 | 相容層要能在 Playwright 裡用「假 Android 橋接」跑同一套測試 |
| 供應鏈 | build.yml：pip `--require-hashes`、pip-audit、SBOM、Sigstore attestation、`components.lock.json` | APK 發布沿用：Gradle 依賴驗證、APK 簽章、attestation、SHA-256 公告 |

**結論**：腳本已經把所有「瀏覽器專屬能力」集中在檔頭的相容層，所以 Android 不需要重寫網站邏輯，只要**換掉相容層底下的實作**。這也是「不要為了 GeckoView 不必要地重寫 Video Helper」的關鍵。

---

## 2. 方案比較（A／B／C／D）

A＝WebView＋Kotlin｜B＝GeckoView＋Kotlin＋WebExtensions｜C＝Fenix 分支｜D＝GeckoView＋Mozilla Android Components（B 的省工版）

| # | 項目 | A WebView | B GeckoView | C Fenix 分支 | D GeckoView＋Android Components |
|---|---|---|---|---|---|
| 1 | 引擎與更新 | 系統的 Chromium WebView，由 Play 商店自己更新；App 不用管引擎安全更新 | 引擎**包在 APK 裡**，安全更新要靠我們跟著 GeckoView 版本重發 APK（Mozilla Maven，跟 Firefox 同步發布）〔文件〕 | 同 B，還要合併 Fenix 上游 | 同 B |
| 2 | 腳本相容 | `addDocumentStartJavaScript` 可在文件開始載入時、在指定來源的每個框架執行〔文件〕；但沒有「腳本管理器」，GM API 全部自己做 | 兩條路：G0 直接用 Violentmonkey（Firefox Android 上已實測能跑現有腳本〔實測〕；嵌入 GeckoView 後是否一樣〔待 PoC〕）；G1 自己的擴充用 MAIN world 內容腳本（Firefox 128 起支援，MV2 也可以〔文件〕） | 同 B | 同 B |
| 3 | WebExtensions | **沒有** | 內建擴充不用簽章、可用 Native Messaging〔文件〕；外部擴充要 Mozilla 簽章才能 `install()`〔文件〕 | 完整（Fenix 的擴充管理） | 同 B，多了現成的擴充管理 UI 元件〔待 PoC〕 |
| 4 | uBlock Origin | **不行** | AMO 上的 uBO 已簽章，可用 `WebExtensionController.install()` 裝〔文件〕；有人嘗試用 `ensureBuiltIn` 當內建擴充裝 uBO 出錯〔文件：Mozilla 論壇〕→ 預期要走 `install()`〔待 PoC〕 | 可以 | 可以 |
| 5 | 網路層擋廣告 | `shouldInterceptRequest` 只能回假的空回應，Chromium 看來不算「真的擋」，而且拿不到 POST 內容〔文件：WebView 開發者群組〕 | 擴充的 `webRequest` 可以真的取消請求（uBO 就是這樣做）；Video Helper 的 `AD_DOMAINS` 也能搬進擴充用 `webRequest` 擋 | 同 B | 同 B |
| 6 | HLS／DASH | 播放：Chromium 本身不直接播 HLS，靠網站的 hls.js（跟現在一樣）。下載：同右 | 播放：一樣靠網站自己的播放器。下載：腳本負責找網址，**原生引擎**負責抓片段、合成 MP4（Media3 有 HLS／DASH 下載器，但存成快取格式不是 MP4〔文件〕；用系統 `MediaExtractor`＋`MediaMuxer` 轉封裝〔待 PoC〕） | 同 B | 同 B |
| 7 | 背景下載與續傳 | 跟引擎無關，兩邊一樣：Android 14+ 用 **使用者發起的資料傳輸工作（UIDT）**，專門給長時間下載用〔文件〕；Android 15 的 `dataSync` 前景服務 24 小時內最多 6 小時〔文件〕，不適合當主要做法 | 同左 | Fenix 已處理 6 小時限制（Mozilla 自己也有這個 bug）〔文件〕 | Android Components 的下載元件〔待 PoC〕 |
| 8 | Android 原生整合 | `addWebMessageListener` 可以限定來源的雙向訊息〔文件〕 | Native Messaging（`runtime.sendNativeMessage`／`connectNative`）只給內建擴充，App 決定要不要回應〔文件〕 | 同 B | 同 B |
| 9 | APK 大小 | App 本身約 3～6 MB〔推估〕 | GeckoView 範例 App（x86_64）約 64～67 MB〔文件：Mozilla bug〕；Fenix arm64 約 92～100 MB〔文件〕→ 我們只打 arm64 估 **70～90 MB**〔推估〕 | ~100 MB | 70～95 MB〔推估〕 |
| 10 | RAM／CPU／電池 | WebView 跟其他 App 共用系統元件，通常較省〔推估〕 | Gecko 自帶多程序引擎，記憶體通常較高〔推估〕 → **兩個 PoC 在 Pixel 同一網站同一影片實測**（§6） | 同 B | 同 B |
| 11 | 資安隔離 | Chromium 沙箱；但 JS 橋接直接暴露在頁面中，來源白名單要自己做好 | 擴充 isolated／MAIN 分開，原生能力只在 background；Gecko 的程序隔離（Fission）〔待 PoC 確認行動版狀態〕 | 同 B | 同 B |
| 12 | 維護成本 | 最低（引擎不用管），但所有擴充能力要自己重寫 | 中：要定期升 GeckoView；擴充 API 是 Firefox 標準，文件齊全 | **最高**：Fenix 很大、更新頻繁 | 中偏低：元件多但要追版本 |
| 13 | 未來 AI／智慧下載／多裝置 | 原生端都做得到；瀏覽器端受限（沒擴充） | 原生端同左；瀏覽器端擴充可加功能、可接 uBO | 同 B | 同 B |

**重點差異**：第 3、4、5 項是 WebView **做不到**的，不是比較麻煩。你的目標裡有「uBlock Origin 整合」「網路層擋廣告」「可擴充」，所以主架構選 GeckoView；WebView 留作對照組，量清楚大小與耗電的差距值不值得。

---

## 3. 推薦架構與理由

```mermaid
flowchart TB
  subgraph APK["Video Helper Android（單一 APK，arm64）"]
    subgraph UI["Kotlin UI 層"]
      Browser["瀏覽器畫面<br/>GeckoSession＋分頁"]
      DLUI["下載清單／歷史"]
      Settings["設定（含 AI 金鑰→Android Keystore）"]
    end
    subgraph Engine["GeckoView（Gecko 引擎）"]
      subgraph Ext["內建擴充 video-helper@app（不用簽章，有 Native Messaging）"]
        BG["background：<br/>• webRequest 擋 AD_DOMAINS<br/>• 跨網站請求（加 Referer）<br/>• 設定存取<br/>• 轉送下載要求"]
        Iso["ISOLATED 內容腳本：<br/>和 MAIN 之間的安全通道"]
        Main["MAIN world 內容腳本（document_start）：<br/>GM 相容層＋video-helper.user.js（原封不動）＋mux.js"]
      end
      uBO["uBlock Origin（AMO 簽章版，選用）"]
    end
    subgraph Native["Kotlin 原生"]
      Bridge["NativeBridge：<br/>動作白名單＋參數檢查"]
      DL["下載引擎：MP4 直連／HLS 片段→MP4<br/>UIDT 工作＋通知＋續傳"]
      Store["下載紀錄（Room/SQLite）＋MediaStore 存檔"]
    end
  end
  Main <-->|"MessageChannel（只有相容層拿得到）"| Iso
  Iso <--> BG
  BG <-->|"Native Messaging"| Bridge
  Bridge --> DL --> Store
  DLUI --> Store
  Shared["共用：video-helper.user.js、nexus/net/sites.json、AD_DOMAINS"] -.建置時打包.-> Main
  Shared -.建置時打包.-> Bridge
```

**理由**
1. **共用最大化**：網站轉接器、擋廣告規則、HLS 解析、手機介面都在腳本裡，App 只換相容層，不分叉。`sites.json` 同時給電腦版和 Android 原生端用。
2. **不重做不該重做的**：不在 Kotlin 重寫網站解析；不在 JS 硬撐大檔合併（交給原生）。
3. **可擴充**：Gecko 擴充可以裝 uBO、以後加別的擋廣告清單；原生端可以接 AI、智慧下載、多裝置。
4. **跟電腦版的安全制度一致**：原生能力只透過白名單動作開放（像 Bridge 和 Nexus 的 `ACTIONS`）。

**不推薦的部分**：Fenix 分支（C）維護成本太高。D 不是另一條路，而是「B 裡面哪些元件直接拿 Mozilla 現成的」，在 PoC-G1 一起評估。

---

## 4. 元件依賴關係

```mermaid
flowchart LR
  userjs["video-helper.user.js"] --> gm["GM 相容層（android-gm.js）"]
  muxjs["mux.js 6.3.0（sha256）"] --> userjs
  gm --> iso["isolated 通道"] --> bg["background.js"]
  bg --> nm["Native Messaging"] --> bridge["NativeBridge.kt"]
  sites["nexus/net/sites.json"] --> bridge
  sites --> bg
  bridge --> dl["DownloadEngine.kt"]
  dl --> uidt["JobScheduler UIDT（Android 14+）"]
  dl --> mux["MediaExtractor＋MediaMuxer（系統）"]
  dl --> ms["MediaStore Downloads"]
  bridge --> db["Room 下載紀錄"]
  gv["GeckoView（Mozilla Maven，鎖版本＋驗證）"] --> app["App"]
  bridge --> app
```

外部依賴（全部鎖版本，用 Gradle dependency verification 核對指紋，對應電腦版的 `--require-hashes`）：GeckoView、AndroidX（core、room、work 或 JobScheduler）、Kotlin 標準庫。不加 OkHttp 之類第三方網路庫，除非 PoC 證明有必要。

---

## 5. GM API 相容性分析

| 腳本用的 | 腳本裡的用途 | G1（GeckoView 內建擴充）怎麼做 | W（WebView 對照組）怎麼做 | 風險 |
|---|---|---|---|---|
| `unsafeWindow` | `PW`，掛勾 open／fetch／XHR／setTimeout | 腳本本來就在 MAIN world 跑 → `unsafeWindow = window` | `addDocumentStartJavaScript` 本來就在頁面環境 → 同左 | 低 |
| document-start | 搶在網頁程式前掛勾 | MAIN world 的 `content_scripts` `run_at: document_start`（Firefox 128+，MV2 也可以〔文件〕） | `addDocumentStartJavaScript`〔文件〕 | **中**：要實測真的比網頁 inline script 早（PoC 測項 G1-02） |
| `GM_getValue`／`GM_setValue`（**同步**） | 啟動就讀設定、黑名單、配色 | background 把設定快照**預先嵌進**要注入的腳本（例如動態註冊時帶進 JSON），讀取走記憶體快照；寫入非同步送回 background | Kotlin 在 `addDocumentStartJavaScript` 的字串裡嵌入快照；設定改了就重新註冊 | **中**：快照可能落後一頁（別的分頁剛改的設定）→ 下次載入就同步，可接受 |
| `GM_xmlhttpRequest`（跨網站、`@connect *`、自訂 header、`responseType`、`onprogress`） | 讀畫質大小、`get_media`、`probeMp4`、HLS 清單／片段 | background `fetch`＋`webRequest.onBeforeSendHeaders` 補 Referer（fetch 不准設 Referer）；回應用 transferable 傳回 MAIN | Kotlin 端 `HttpURLConnection` 代發，回應透過 WebMessage 傳回 | **中**：大量片段經訊息傳遞的效能 → 大檔改走原生下載就不需要 |
| `GM_download` | MP4 下載 | 轉成 Native Messaging `download.start` → 原生引擎（帶 Referer、先 probe、存 MediaStore） | 同左（WebMessage） | 低 |
| HLS 下載（`downloadHls`＋mux.js） | 720p 以上 | **新增 `download.hls` 原生動作**：腳本照樣解析出媒體清單網址 → 原生抓片段到暫存檔 → 系統轉封裝成 MP4；小檔仍可走原本的 JS 路徑 | 同左 | **中**：`MediaMuxer` 對 TS 輸入的支援要實測（PoC G1-07） |
| `GM_registerMenuCommand` | 回報、意見回饋、老闆鍵設定、手機模式… | 收集成清單，送到 App 原生選單顯示 | 同左 | 低 |
| `GM_setClipboard` | 診斷、複製黑名單 | `navigator.clipboard` 或原生 | 同左 | 低 |
| `GM_info` | 版本、管理器名稱 | 回報 `scriptHandler: "VideoHelperApp"`、版本 | 同左 | 低 |
| `@require mux.js` | HLS 轉 MP4 | 打包進擴充，建置時核對 sha256 | 打包進 assets | 低 |
| `@connect 127.0.0.1` | 送到電腦版 | 手機不提供（`desktopLacks` 已處理） | 同左 | 低 |

**MAIN world 的安全問題（重要）**：MAIN world 的程式網頁也看得到〔文件：MDN〕。所以相容層**不能**用網頁也能發的 `window.postMessage` 當通道，不然網頁可以冒充腳本叫原生下載或跨網站請求。做法跟暴力猴一樣：ISOLATED 腳本建立 `MessageChannel`，在網頁程式執行前只交給相容層，相容層收下後鎖在閉包裡。即使通道被搶，原生端還有第二道防線：動作白名單＋網域白名單（§7）。這點要在 PoC 用現有的 `attack_test.js` 思路寫攻擊測試（網頁嘗試冒充）。

---

## 6. APK／AAB 大小估算與實測計畫

| 版本 | 估算 | 根據 |
|---|---|---|
| PoC-W（WebView） | 3～6 MB | 只有 Kotlin＋AndroidX＋腳本〔推估〕 |
| PoC-G0（GeckoView＋外部擴充） | 65～90 MB（arm64 only） | GeckoView 範例 App x86_64 64～67 MB、Fenix arm64 約 92～100 MB〔文件：Mozilla bug〕〔推估〕 |
| PoC-G1 | 同 G0＋1 MB 以內 | 擴充＋腳本約 0.3 MB |

AAB 只在上 Play 商店時才有意義（Play 依裝置拆分）；我們自己發 APK，所以**只打 arm64-v8a 一個 ABI**，不用 universal。

**實測方法**（每個 PoC 都量，寫進 PoC 報告）：
- 大小：`apkanalyzer apk file-size`／`download-size`，release 建置、R8 開啟。
- 記憶體：Pixel 上同一部影片播放 60 秒後 `adb shell dumpsys meminfo <package>`（PSS 總和，Gecko 要加子程序）。
- CPU／電池：`adb shell dumpsys batterystats --reset` → 播放 10 分鐘＋下載 1 部 → `dumpsys batterystats <package>`；同時記錄機身溫度。
- 啟動：冷啟動到第一頁畫完（`am start -W`）。
- 對照組：同一網站、同一影片，用 Firefox＋暴力猴（現況）也量一次當基準。

---

## 7. 資安設計（延續電腦版原則）

| 要求 | 做法 |
|---|---|
| HTTPS／憑證 | 引擎預設驗證；原生下載引擎只收 `https://`、不關憑證驗證、不接受 IP 網址（比照 `nexus/net/guard.py`） |
| Native Messaging 限制 | `NativeBridge` 只認固定動作：`download.start`、`download.hls`、`download.list`、`menu.set`、`settings.get/set`；其他一律拒絕；每個參數型別、長度檢查 |
| 不讓網頁呼叫原生 API | 只有內建擴充能用 Native Messaging〔文件〕；MAIN↔ISOLATED 用 MessageChannel，不用 `window.postMessage`；攻擊測試驗證 |
| 網域與權限白名單 | 下載只允許 `sites.json` 的頁面網域＋媒體網域；擴充 `permissions` 只列需要的網站；App 不要求位置、相機、聯絡人等權限 |
| 檔案完整性 | 下載前 probe（跟 v3.27.1 同一套）；完成後檢查大小、檔頭（ftyp／TS 同步位元組）、記錄 SHA-256 到下載紀錄 |
| API 金鑰 | 存 Android Keystore 加密；不放進 JS、不放 localStorage、不放擴充 storage |
| 下載目錄 | 原生端用 MediaStore 寫到 `Download/VideoHelper/`；網頁和腳本只能拿到「下載編號」，拿不到路徑，也不能指定路徑 |
| 最小權限 | `INTERNET`、`POST_NOTIFICATIONS`、`RUN_USER_INITIATED_JOBS`（系統自動給〔文件〕）；不用 `MANAGE_EXTERNAL_STORAGE` |
| 發布 | GitHub Actions 建置、APK 簽章金鑰放 Secrets、`attest-build-provenance`、Release 附 SHA-256；說明書教朋友核對指紋；安裝後提醒關回「安裝不明應用程式」 |

---

## 8. Pixel 11 Pro 驗收測試規格（PoC 用）

測試網站：Pornhub（MP4＋HLS）、XVideos（MP4＋HLS）、Jable（只擋廣告）；練習頁 `docs/practice/`（可重現的 HLS）。

| 編號 | 測什麼 | 通過標準 |
|---|---|---|
| A-01 | App 安裝、開一般網站（google.com、wikipedia） | 正常顯示、可捲動、可輸入 |
| A-02 | document-start | 腳本的 `pageHooked`（診斷資料）＝是；網頁 inline script 的 `window.open` 被攔下 |
| A-03 | 盾牌、擋廣告 | 三個網站盾牌出現、攔截數 >0；Jable 無彈窗 |
| A-04 | GM 設定讀寫 | 改功能開關 → 重新整理後仍保留；`storageTest`＝ok |
| A-05 | MP4 下載（Pornhub 240p、XVideos 最低畫質） | 進度通知出現；檔案在「下載／VideoHelper」；可播放；大小與 probe 一致 |
| A-06 | HLS 下載（XVideos 720p、練習頁） | 原生引擎完成、輸出 MP4 可播放、可拖時間軸 |
| A-07 | 背景與續傳 | 下載中切到別的 App 5 分鐘、鎖螢幕 → 繼續；中途關飛航模式 30 秒再開 → 接著下載，不從頭 |
| A-08 | 錯誤處理 | 模擬 403（過期網址）→ 不存檔、顯示原因 |
| A-09 | 老闆鍵 | 三指點一下、快速點兩下盾牌、蓋假畫面再掀開 |
| A-10 | 攻擊測試 | 惡意測試頁嘗試冒充相容層叫 `download.start`、跨網站請求 → 全部被拒 |
| A-11 | uBlock Origin（只 G0／G1） | 安裝成功、在三個網站有效、跟 Video Helper 不衝突 |
| A-12 | 數字 | §6 的大小、記憶體、電池、啟動時間，三種（G、W、Firefox 基準）並列 |

---

## 9. PoC 工作分解

| 段 | 內容 | 交付／完成條件 | 估計 |
|---|---|---|---|
| P0 | Android 專案骨架（`android/` 資料夾，Kotlin、Gradle 鎖版本＋依賴驗證）、GitHub Actions 打 debug APK（arm64）、Release 附 SHA-256 | Actions 綠勾，下載 APK 裝得起來 | 1 次 PR |
| P1 | **PoC-G0**：GeckoView 瀏覽器（網址列、上一頁、分頁先 1 個）＋從 AMO 安裝 Violentmonkey、uBO（`install()`）＋使用者在 App 裡裝腳本 | A-01、A-03、A-05（走 VM 的 GM_download）、A-11、A-12 的 G0 數字 | 1 次 PR＋你實機 |
| P2 | **PoC-G1**：內建擴充 `video-helper@app`：MAIN world＋ISOLATED 通道＋GM 相容層（預載設定、跨網站請求加 Referer、選單）＋腳本建置時打包＋mux.js 指紋 | A-02、A-04、A-09；Playwright 用 Firefox 跑相容層單元測試 | 1～2 次 PR |
| P3 | Native Messaging＋`NativeBridge` 白名單＋MP4 原生下載（UIDT＋通知＋MediaStore＋probe＋續傳） | A-05、A-07、A-08、A-10 | 1～2 次 PR |
| P4 | HLS 原生：片段下載＋`MediaExtractor`／`MediaMuxer` 轉封裝；不行就評估 Media3（快取→匯出） | A-06 | 1 次 PR |
| P5 | **PoC-W**：WebView 版，重用 P2 的相容層（換成 WebMessage 橋接）＋P3 的原生下載 | A-01～A-08、A-10 的 W 欄 | 1 次 PR |
| P6 | 量測與比較報告 `docs/mobile/02-PoC實測報告.md` → 決定正式架構 | A-12 三方並列、建議 | 文件 |

P1 先做的原因：幾乎不寫程式就能確認「Gecko 引擎跑現有腳本＋大小／耗電能不能接受」。如果 G0 的數字就無法接受（例如太耗電），就提早改走 W，不用白做 P2～P4。

---

## 10. 主要技術風險與替代方案

| # | 風險 | 影響 | 先怎麼驗證 | 不行時的替代 |
|---|---|---|---|---|
| R1 | MAIN world 內容腳本沒有比網頁 inline script 早跑 | 安全防護、省流模式失效 | P2 測 A-02 | 改用 Violentmonkey 的做法：ISOLATED 腳本同步插入 `<script>`；或保留 G0（內建 VM） |
| R2 | 同步設定預載不可行（動態註冊不支援 `code`／MAIN） | 設定讀不到 | P2 | 設定改成存在擴充內建檔案、每次改設定重新註冊；或腳本改成啟動時等一次非同步讀取（要改腳本少量程式） |
| R3 | 跨網站請求補不了 Referer | Pornhub 下載拿到錯誤頁（已實測過這個症狀） | P2、P3 | 改由原生端發請求（Kotlin 可自由設 header） |
| R4 | `MediaMuxer` 不能直接讀 TS | HLS 轉不成 MP4 | P4 | Media3 HLS 下載器＋Transformer；最後手段才用 ffmpeg（要另外評估授權與大小） |
| R5 | APK 太大（>100 MB）或太耗電 | 朋友不想裝、手機發燙 | P1 量 | 改 W（WebView）為主，uBO 放棄、擋廣告靠腳本＋`shouldInterceptRequest` |
| R6 | GeckoView 版本更新跟不上 | 引擎安全漏洞 | P0 就建 Dependabot／每月檢查 | 自動 PR 升 GeckoView（比照 `ytdlp-update.yml`）＋你按合併 |
| R7 | Android 15 背景限制 | 大檔下載被系統停掉 | P3 測 A-07 | UIDT 為主；`dataSync` 前景服務只當 Android 13 以下的備案〔文件〕 |
| R8 | uBO 和 Video Helper 規則衝突（雙重封鎖、誤擋影片伺服器） | 影片播不了 | P1 測 A-11 | 預設不裝 uBO、讓使用者自己開；`ownDomains` 白名單同步給 uBO（可選） |
| R9 | 上不了 Play 商店、自己發 APK | 安裝門檻、假冒風險 | — | 已規劃簽章＋指紋＋說明書；不做自動更新繞過系統安裝畫面 |

---

## 11. 決策紀錄（2026-12-09 使用者正式確認）

| # | 決策 | 內容 |
|---|---|---|
| D1 | 範圍 | **先做 P0＋P1**，完成架構盤點、API 相容性分析、基準測試後，交正式技術評估報告（測試數據、已知限制、風險、成本、**Go／No-Go 建議**）；**使用者確認前不進入完整 Android 瀏覽器開發**，不得跳過技術驗證 |
| D2 | WebView 對照組 | **要做，但只做精簡 PoC**（不做完整瀏覽器）；同一台 Pixel、同網站、同條件，比 APK 體積、RAM、CPU、電池、啟動速度、Userscript 相容性、廣告攔截、下載能力 → 併入 P1（`webview` flavor），不等 P5 |
| D3 | uBlock Origin | **提供官方版（AMO 簽章），預設不啟用，由使用者自己選擇安裝／啟用**；要驗證 GeckoView 相容性、擴充簽章、授權（GPLv3，App 不修改、不重新打包，只從 AMO 安裝）、權限管理；保留以後安裝其他相容 WebExtensions 的能力 |
| D4 | 名稱 | App Name：**Video Helper**；Application ID：**io.github.dadanny1122.videohelper**（WebView 對照組用 `.webview` 後綴，兩個可以同時裝在 Pixel 上比較） |

### 追加驗收要求

| 編號 | 要求 | P1 怎麼驗 |
|---|---|---|
| **V-A** | **實際證明**現有 Video Helper Userscript 核心功能能透過 WebExtension 相容層執行 | Gecko：GeckoView 裡的 Violentmonkey（WebExtension）跑原版腳本；WebView：精簡 GM 相容層跑原版腳本。核心功能逐項打勾：盾牌／攔截數、`pageHooked`（document-start 掛勾）、找畫質、MP4 下載（帶 Referer）、設定保存、老闆鍵 |
| **V-B** | **實際驗證** uBlock Origin（不是只看 API 有沒有） | 從 AMO 安裝 → 檢查簽章狀態、權限清單、版本 → 在測試頁和三個網站確認真的擋到（uBO 的計數＋網路請求被取消）→ 停用後確認恢復 |
| **V-C** | 測試網頁、Extension、Android Native 之間的權限隔離 | 內建測試擴充 `vh-probe@app`＋公開測試頁：網頁嘗試直接呼叫擴充 API、偽造訊息給內容腳本、送不在白名單的動作、送壞參數 → 原生端紀錄必須是「全部拒絕」；只有使用者真的點擊（`isTrusted`）的合法動作被接受。WebView 用同一頁比對 |

## 參考資料

- GeckoView：Interacting with Web content（內建擴充、Native Messaging）— https://firefox-source-docs.mozilla.org/mobile/android/geckoview/consumer/web-extensions.html
- GeckoView：Extension Managing API — https://firefox-source-docs.mozilla.org/mobile/android/geckoview/design/managing-extensions.html
- GeckoView Javadoc：WebExtensionController（`install()` 需 Mozilla 簽章；built-in 不用簽章、可用 Native Messaging）— https://mozilla.github.io/geckoview/javadoc/mozilla-central/org/mozilla/geckoview/WebExtensionController.html
- Mozilla Add-ons Blog：Manifest V3 updates landed in Firefox 128（MAIN world、MV2 也支援）— https://blog.mozilla.org/addons/2024/07/10/manifest-v3-updates-landed-in-firefox-128/
- MDN：scripting.ExecutionWorld（MAIN world 網頁看得到）— https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/scripting/ExecutionWorld
- Mozilla 論壇：How to load uBlock Origin into GeckoView — https://discourse.mozilla.org/t/how-to-load-ublock-origin-into-firefox-geckoview/130449
- Bugzilla 1727150（geckoview_example APK 64～67 MB）、1845556（Fenix arm64 92 MB）、1865593（Fenix ~100 MB）
- Bugzilla 1903569（Firefox Android 下載也受 Android 15 dataSync 6 小時限制）
- Android：WebViewCompat.addDocumentStartJavaScript — https://developer.android.com/reference/androidx/webkit/WebViewCompat
- Android WebView 開發者群組：shouldInterceptRequest 不是真的封鎖 — https://groups.google.com/a/chromium.org/g/android-webview-dev/c/FzajQrxaG48
- Android：Foreground service timeouts（dataSync 6 小時）— https://developer.android.com/develop/background-work/services/fgs/timeout
- Android：User-initiated data transfer（UIDT，Android 14+）— https://developer.android.com/develop/background-work/background-tasks/uidt
- Android Media3：Downloading media（HLS／DASH 下載器存成快取）— https://developer.android.com/media/media3/exoplayer/downloading-media
