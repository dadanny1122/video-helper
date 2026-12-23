package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.ContentValues
import android.os.Bundle
import android.provider.MediaStore
import android.widget.PopupMenu
import android.widget.Toast
import org.json.JSONObject
import org.mozilla.geckoview.AllowOrDeny
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.GeckoRuntime
import org.mozilla.geckoview.GeckoRuntimeSettings
import org.mozilla.geckoview.GeckoSession
import org.mozilla.geckoview.GeckoView
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController
import org.mozilla.geckoview.WebResponse
import java.util.concurrent.Executors

/**
 * P1 PoC-G0（GeckoView 基準線）：docs/mobile/01-Android架構評估報告.md
 * - 極簡瀏覽器（多分頁只為了讓擴充能開新分頁／彈出頁）
 * - 從 AMO 安裝 Violentmonkey、uBlock Origin（使用者自己按、看權限再同意：D3）
 * - 擴充清單：簽章狀態、版本、權限、啟用／停用（V-B）
 * - 網頁／擴充的下載 → 存到「下載」
 */
class MainActivity : Activity() {
    private lateinit var shell: Shell
    private lateinit var view: GeckoView
    private val tabs = mutableListOf<GeckoSession>()
    private val pageUrl = mutableMapOf<GeckoSession, String>()      // 每個分頁真正載入的網址（不是網址列打的字）
    private val canBack = mutableMapOf<GeckoSession, Boolean>()
    private var current: GeckoSession? = null
    private val io = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        TestHooks.beforeStart(this, prefs, PREF_VH)     // P2-8：只有 debug 版有作用（模擬器 CI）
        val rt = runtime(this)
        shell = Shell(this, { current?.loadUri(it) }) { anchor -> showMenu(anchor) }
        view = GeckoView(this)
        shell.setContent(view)
        setContentView(shell.root)

        val ctl = rt.webExtensionController
        ctl.promptDelegate = InstallPrompts()
        ctl.setAddonManagerDelegate(object : WebExtensionController.AddonManagerDelegate {
            override fun onReady(extension: WebExtension) = wire(extension)
            override fun onInstalled(extension: WebExtension) = wire(extension)
            override fun onEnabled(extension: WebExtension) = wire(extension)
        })
        ctl.list().accept({ list -> BuiltIns.removeRetired(ctl, list.orEmpty()).forEach { wire(it) }; autoUpdate() }, {})
        TestHooks.afterStart(this, ctl) { wire(it) }    // P2-8：只有 debug 版有作用
        io.execute { MediaShelf.ifIdle { cleanupPending() } }     // P2-5c：上次沒寫完的下載
        io.execute {                        // P3-1b：下載工作資料庫；每次程序啟動只恢復一次（還沒接下載按鈕，壞了也不影響現有下載）
            runCatching { Downloads.get(applicationContext) }
                .onFailure { NativeBridge.note("下載工作資料庫打不開：${it.javaClass.simpleName}") }
        }
        // 內建擴充（不用簽章、可用 Native Messaging；只有登記在 BuiltIns 的拿得到 NativeBridge）
        // ensureBuiltIn：版本一樣不重裝、不一樣才換（P2-1 V5 實測，升降版設定都保留）
        BuiltIns.ALL.forEach { b ->
            ctl.ensureBuiltIn(b.uri, b.id).accept({ ext ->
                ext?.let { e ->
                    e.setMessageDelegate(NativeBridge.delegate(this), NativeBridge.APP); wire(e)
                    if (b.userToggle) applyToggle(e, vhOn())
                }
            }, { e -> toast("${b.id} 安裝失敗：$e") })
        }

        // Android 16 起（targetSdk 36）預設「預測返回」，不再呼叫 onBackPressed → 返回鍵直接離開 App（P2-3 實機發現）
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT) { goBackOrExit() }
        }
        // P5-1：別的 App 可以指名打開這個畫面並帶網址 → 正式版只收 https（模擬器的 http 備案只有 debug 版用得到）
        openFirst(intent?.dataString?.takeIf { TestHooks.ENABLED || it.startsWith("https://") } ?: Shell.HOME)
        appUpdate.auto()                                // P5-3：有新版就提示（一天最多問一次 GitHub）
    }

    // ---------- 內建版 Video Helper（P2：預設關，避免跟暴力猴同時跑兩份）----------
    private val prefs by lazy { getSharedPreferences("vh", MODE_PRIVATE) }
    private val appUpdate by lazy { AppUpdate(this, prefs) { u -> current?.loadUri(u) } }
    private fun vhOn() = prefs.getBoolean(PREF_VH, false)

    private fun applyToggle(e: WebExtension, on: Boolean) {
        if (e.metaData.enabled == on) return
        val ctl = runtime(this).webExtensionController
        (if (on) ctl.enable(e, WebExtensionController.EnableSource.USER) else ctl.disable(e, WebExtensionController.EnableSource.USER))
            .accept({ n -> n?.let { it.setMessageDelegate(NativeBridge.delegate(this), NativeBridge.APP); wire(it) } },
                { err -> toast("內建版${if (on) "開啟" else "關閉"}失敗：$err") })
    }

    /** docs/mobile/05 D1：內建版開著時，等擴充回報「內容腳本註冊好了」才開第一頁（最多 1 秒） */
    private fun openFirst(url: String) {
        val s = newTab(null)
        if (!vhOn()) { s.loadUri(url); return }
        val h = android.os.Handler(mainLooper)
        val t0 = System.currentTimeMillis()
        h.post(object : Runnable {
            override fun run() {
                val waited = System.currentTimeMillis() - t0
                if (VhReady.at > 0 || waited > TestHooks.readyWaitMs(this@MainActivity)) {
                    Metrics.log("ready-gate", JSONObject().put("waitedMs", waited).put("ready", VhReady.at > 0))
                    s.loadUri(url)
                } else h.postDelayed(this, 50)
            }
        })
    }

    /** 腳本的 GM_registerMenuCommand（暴力猴選單那些）→ 這裡列出來，點了送回網頁 */
    private fun scriptMenu() {
        if (!vhOn()) { toast("Video Helper 內建版沒開（選單 →「Video Helper 內建版」）"); return }
        if (!VhPort.connected) { toast("內建版還沒連上，等一下再試"); return }
        val url = current?.let { pageUrl[it] } ?: shell.url.text.toString()
        VhPort.requestMenu(url) { tab, names, how ->
            NativeBridge.note("腳本選單：${if (names.isEmpty()) "找不到" else "${names.size} 項"}（$how）")
            if (tab < 0 || names.isEmpty()) { toast("這個網頁沒有腳本選單（原因記在「原生紀錄」）"); return@requestMenu }
            AlertDialog.Builder(this).setTitle("腳本選單").setItems(names.toTypedArray()) { _, i -> VhPort.invoke(tab, i) }
                .setNegativeButton("關閉", null).show()
        }
    }

    private fun toggleVh() {
        val on = !vhOn()
        val ctl = runtime(this).webExtensionController
        fun apply() {
            prefs.edit().putBoolean(PREF_VH, on).apply()
            VhReady.reset()
            ctl.list().accept({ l ->
                l?.find { it.id == BuiltIns.VIDEO_HELPER.id }?.let { applyToggle(it, on) }
                toast(if (on) "已開啟內建版，重新整理網頁後生效" else "已關閉內建版，重新整理網頁後生效")
            }, {})
        }
        if (!on) { apply(); return }
        ctl.list().accept({ l ->
            val vm = l?.find { it.metaData.name?.contains("Violentmonkey", ignoreCase = true) == true && it.metaData.enabled }
            runOnUiThread {
                if (vm == null) apply()
                else AlertDialog.Builder(this).setTitle("暴力猴也開著")
                    .setMessage("兩個都開的話，同一份腳本會跑兩次。\n建議先到「擴充功能…」把 Violentmonkey 停用。")
                    .setPositiveButton("仍然開啟") { _, _ -> apply() }
                    .setNegativeButton("取消", null).show()
            }
        }, {})
    }

    // ---------- 分頁 ----------
    private fun configure(s: GeckoSession) {
        s.progressDelegate = object : GeckoSession.ProgressDelegate {
            // 下載用的導覽（已確認、要交給 onExternalResponse 的影片網址）不要顯示在網址列：網址含使用者 IP 參數（P2-5-0 §2-1）
            override fun onPageStart(session: GeckoSession, url: String) {
                if (session === current && NativeBridge.gateOrNull()?.isDownloadNavigation(url) != true) shell.url.setText(url)
            }
        }
        s.navigationDelegate = object : GeckoSession.NavigationDelegate {
            override fun onLocationChange(session: GeckoSession, url: String?, perms: MutableList<GeckoSession.PermissionDelegate.ContentPermission>, hasUserGesture: Boolean) {
                if (url == null || NativeBridge.gateOrNull()?.isDownloadNavigation(url) == true) return
                pageUrl[session] = url
                if (session === current) shell.url.setText(url)
            }
            override fun onCanGoBack(session: GeckoSession, canGoBack: Boolean) { canBack[session] = canGoBack }
        }
        s.contentDelegate = object : GeckoSession.ContentDelegate {
            override fun onExternalResponse(session: GeckoSession, response: WebResponse) = saveDownload(response)
            override fun onCloseRequest(session: GeckoSession) = closeTab(session)
        }
        s.promptDelegate = Prompts(this)
    }

    private fun newTab(url: String?): GeckoSession {
        val s = GeckoSession()
        configure(s)
        s.open(runtime(this))
        tabs += s
        show(s)
        url?.let { s.loadUri(it) }
        return s
    }

    /**
     * 擴充要開新分頁／彈出頁（例如暴力猴的安裝確認頁、設定頁）：
     * 交給 GeckoView 的分頁「不能先打開」，GeckoView 會自己打開並載入擴充的頁面；
     * 先打開的話會變成空白 about:blank（2026-12-09 Pixel 實測）。等它打開了再顯示。
     */
    private fun adoptTab(): GeckoSession {
        val s = GeckoSession()
        configure(s)
        tabs += s
        val h = android.os.Handler(mainLooper)
        var tries = 0
        h.post(object : Runnable {
            override fun run() {
                if (s.isOpen) show(s) else if (++tries < 50) h.postDelayed(this, 100)
            }
        })
        return s
    }

    private fun show(s: GeckoSession) {
        // 告訴擴充哪個分頁是「目前的」（tabs.query({active:true})；腳本選單靠它找分頁）
        runCatching { current?.let { runtime(this).webExtensionController.setTabActive(it, false) } }
        runCatching { runtime(this).webExtensionController.setTabActive(s, true) }
        current = s
        view.releaseSession()
        view.setSession(s)
    }

    private fun closeTab(s: GeckoSession) {
        tabs.remove(s); pageUrl.remove(s); canBack.remove(s); s.close()
        if (current === s) { if (tabs.isEmpty()) newTab(Shell.HOME) else show(tabs.last()) }
    }

    // ---------- 擴充：開分頁、彈出頁、下載 ----------
    private fun wire(ext: WebExtension) {
        ext.tabDelegate = object : WebExtension.TabDelegate {
            override fun onNewTab(source: WebExtension, details: WebExtension.CreateTabDetails): GeckoResult<GeckoSession> =
                GeckoResult.fromValue(adoptTab())
            override fun onOpenOptionsPage(source: WebExtension) { source.metaData.optionsPageUrl?.let { newTab(it) } }
        }
        ext.setActionDelegate(object : WebExtension.ActionDelegate {
            override fun onTogglePopup(extension: WebExtension, action: WebExtension.Action): GeckoResult<GeckoSession> =
                GeckoResult.fromValue(adoptTab())
            override fun onOpenPopup(extension: WebExtension, action: WebExtension.Action): GeckoResult<GeckoSession> =
                GeckoResult.fromValue(adoptTab())
        })
    }

    /**
     * 網頁或擴充觸發的下載（P2-5c，docs/mobile/03 §4.4）：
     * - 對得上「已確認」的 download.request（DownloadGate）→ 讀資料前先檢查狀態碼／類型／大小，通過才存
     * - 對不上（HLS blob、暴力猴、網頁自己的下載連結）→ 另外跳原生確認畫面，使用者按「下載」才存
     * 取消或檢查不過 → 關掉資料流（網路馬上停，P2-5-0 T4）
     */
    private fun saveDownload(r: WebResponse) {
        current?.let { s -> pageUrl[s]?.let { shell.url.setText(it) } }    // 網址列回到目前的網頁
        val type = header(r, "Content-Type")
        val len = header(r, "Content-Length")?.trim()?.toLongOrNull()
        val gate = NativeBridge.gate(this)
        val req = gate.match(r.uri)
        if (req != null) {
            val bad = gate.preflight(req, r.statusCode, type, len)
            if (bad != null) {
                drop(r)
                NativeBridge.log.add(BuiltIns.VIDEO_HELPER.id, "download.save", false, bad, req.host)
                NativeBridge.saved(req.id, false, bad, 0)
                toast("❌ 沒有下載：${why(bad)}")
                return
            }
            store(r, req.name, req.host, req.id, len ?: -1)
            return
        }
        val name = DownloadGate.fileName(header(r, "Content-Disposition"), r.uri)
        val from = DownloadGate.sourceText(r.uri)
        DownloadConfirm.ask(this, "要下載這個檔案嗎？", listOf("來源：$from", "檔名：$name", "大小：${DownloadGate.sizeText(len)}", "存到：下載/VideoHelper", "", DownloadConfirm.KEEP_NOTE)) { ok ->
            NativeBridge.log.add("", "download.other", ok, if (ok) "使用者按下載" else "使用者取消", DownloadGate.hostOrEmpty(r.uri.removePrefix("blob:")))
            if (ok) store(r, name, "", null, len ?: -1) else drop(r)
        }
    }

    private fun header(r: WebResponse, name: String): String? = r.headers.entries.firstOrNull { it.key.equals(name, true) }?.value

    private fun why(code: String) = when (code) {
        "HTTP_STATUS" -> "網站沒有給檔案（狀態碼不對）"
        "BAD_TYPE" -> "網站回的不是影片"
        "TOO_SMALL" -> "檔案太小，不像影片（可能是錯誤頁）"
        "SIZE_MISMATCH" -> "檔案大小跟查到的不一樣"
        else -> code
    }

    /** 不要了：關掉資料流（另開執行緒，免得排在正在存的下載後面） */
    private fun drop(r: WebResponse) { Thread { runCatching { r.body?.close() } }.start() }

    /** 邊收邊寫進 下載/VideoHelper；失敗刪掉半成品；id 不是 null 代表是 download.request，結果回報給 background */
    private fun store(r: WebResponse, name: String, host: String, id: String?, total: Long) {
        val body = r.body ?: run {
            toast("下載失敗：沒有內容"); id?.let { NativeBridge.saved(it, false, "NO_BODY", 0) }; return
        }
        toast("⬇ 下載中：$name")
        // GeckoView 預設 30 秒收不到資料就算失敗；影片網站有時會停一下（P2-5d 實機：停了 30 秒就失敗）→ 放寬到 120 秒
        runCatching { r.setReadTimeoutMillis(120_000) }
        // P2 收尾 F2：下載中讓螢幕保持亮著（只在 App 畫面上有效、只在下載期間；全部下載結束就恢復）
        if (saving.incrementAndGet() == 1) runOnUiThread { window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
        id?.let { active[it] = body }
        io.execute {
            val t0 = System.currentTimeMillis()
            var uri: android.net.Uri? = null
            var n = 0L
            var lastData = t0
            try {
                val cv = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, name)
                    put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper")
                    put(MediaStore.Downloads.IS_PENDING, 1)
                }
                val u = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv) ?: error("MediaStore insert")
                uri = u
                contentResolver.openOutputStream(u)!!.use { out ->
                    body.use { input ->
                        // 邊收邊寫；download.request 的下載每秒回報一次進度給 background（P2-5d）
                        val buf = ByteArray(256 * 1024)
                        var last = 0L
                        while (true) {
                            val k = input.read(buf)
                            if (k < 0) break
                            out.write(buf, 0, k)
                            n += k
                            val t = System.currentTimeMillis()
                            lastData = t
                            if (id != null && t - last >= 1000) { last = t; NativeBridge.progress(id, n, total) }
                        }
                    }
                }
                if (id != null && !active.containsKey(id)) error("aborted")          // 被中止（伺服器 IP 不安全）
                cv.clear(); cv.put(MediaStore.Downloads.IS_PENDING, 0); contentResolver.update(u, cv, null, null)
                Metrics.log("download", JSONObject().put("bytes", n).put("ms", System.currentTimeMillis() - t0).put("status", r.statusCode))
                NativeBridge.log.add(if (id != null) BuiltIns.VIDEO_HELPER.id else "", "download.save", true, "存好 ${DownloadGate.sizeText(n)}", host)
                id?.let { NativeBridge.saved(it, true, "", n) }
                toast("✅ 已存到 下載/VideoHelper：$name（${DownloadGate.sizeText(n)}）")
            } catch (e: Exception) {
                uri?.let { u -> runCatching { contentResolver.delete(u, null, null) } }      // 不留半成品
                val idle = (System.currentTimeMillis() - lastData) / 1000
                NativeBridge.log.add(if (id != null) BuiltIns.VIDEO_HELPER.id else "", "download.save", false,
                    "失敗：${e.javaClass.simpleName} ${e.message.orEmpty().take(50)}｜已收 ${DownloadGate.sizeText(n)}｜最後 ${idle} 秒沒資料", host)
                id?.let { NativeBridge.saved(it, false, "SAVE_FAILED", n) }
                toast("❌ 下載中斷，已刪掉沒寫完的檔案。常見原因：關了螢幕、切到別的 App 或網路斷了；請把 App 留在畫面上再試一次")
            } finally {
                if (saving.decrementAndGet() == 0) runOnUiThread { window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
                id?.let { active.remove(it) }
            }
        }
    }

    /** App 啟動時清掉上次沒寫完的下載（App 被關、當機留下的 IS_PENDING=1）；正在存的時候不清 */
    private fun cleanupPending() {
        if (saving.get() > 0) return
        val n = runCatching {
            val sel = "${MediaStore.Downloads.IS_PENDING}=1 AND ${MediaStore.Downloads.RELATIVE_PATH} LIKE ?"
            val args = arrayOf("Download/VideoHelper%")
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                contentResolver.delete(MediaStore.Downloads.EXTERNAL_CONTENT_URI, Bundle().apply {
                    putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION, sel)
                    putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, args)
                    putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_INCLUDE)
                })
            } else {
                @Suppress("DEPRECATION")
                contentResolver.delete(MediaStore.setIncludePending(MediaStore.Downloads.EXTERNAL_CONTENT_URI), sel, args)
            }
        }.getOrDefault(0)
        if (n > 0) runOnUiThread { NativeBridge.note("清掉上次沒寫完的下載 $n 個") }
    }

    // ---------- 選單 ----------
    private fun showMenu(anchor: android.view.View) {
        PopupMenu(this, anchor).apply {
            menu.add("上一頁").setOnMenuItemClickListener { current?.goBack(); true }
            menu.add("重新整理").setOnMenuItemClickListener { current?.reload(); true }
            menu.add("分頁（${tabs.size}）…").setOnMenuItemClickListener { pickTab(); true }
            menu.add("關閉這個分頁").setOnMenuItemClickListener { current?.let { closeTab(it) }; true }
            menu.add("Video Helper 內建版（測試中）：${if (vhOn()) "開" else "關"}").setOnMenuItemClickListener { toggleVh(); true }
            menu.add("下載清單…").setOnMenuItemClickListener { DownloadsScreen(this@MainActivity) { u -> current?.loadUri(u) }.show(); true }
            menu.add("腳本選單…").setOnMenuItemClickListener { scriptMenu(); true }
            menu.add("擴充功能…").setOnMenuItemClickListener { extensions(); true }
            // 測試、除錯用的放到「進階」裡（P2-7：一般使用不會看到）
            menu.add("進階…").setOnMenuItemClickListener { advanced(); true }
            menu.add("關於、更新與隱私…").setOnMenuItemClickListener { appUpdate.about(); true }
            show()
        }
    }

    /** 進階（P2-7）：原生紀錄、給暴力猴的腳本、下載方式（P5-1 拿掉隔離測試頁和 P2 驗證） */
    private fun advanced() {
        val items = arrayOf("原生紀錄", "安裝 Video Helper 腳本（給暴力猴）",
            "下載方式：" + (if (android.os.Build.VERSION.SDK_INT < 34) "舊方式（背景下載要 Android 14 以上）" else if (Downloads.alwaysOld(this)) "舊方式（點一下改成背景下載）" else "背景下載（點一下改成舊方式）"), "當機紀錄")
        AlertDialog.Builder(this).setTitle("進階").setItems(items) { _, i ->
            when (i) {
                0 -> showLog()
                1 -> current?.loadUri(USERSCRIPT)
                2 -> if (android.os.Build.VERSION.SDK_INT >= 34) {
                    val old = !Downloads.alwaysOld(this)
                    Downloads.setOld(this, old)
                    toast(if (old) "改成舊方式：下載時要把 App 留在畫面上" else "改成背景下載：可以關螢幕")
                }
                3 -> showCrash()
            }
        }.setNegativeButton("關閉", null).show()
    }

    /** 當機紀錄（P5-6）：只存在手機裡，按「複製」才帶得出去。系統的紀錄 App 刪不掉，所以記下清除時間，之前的不再顯示 */
    private fun showCrash() {
        val log = CrashLog.open(this)
        val exits = ExitLog.list(this, prefs.getLong(PREF_CRASH_CLEAR, 0))
        val own = log.list()
        val body = if (exits.isEmpty() && own.isEmpty()) "沒有當機紀錄。" else
            "App ${BuildConfig.VERSION_NAME}｜GeckoView ${BuildConfig.GECKOVIEW}｜Android ${android.os.Build.VERSION.RELEASE}｜${android.os.Build.MODEL}" +
                (if (exits.isEmpty()) "" else "\n\n【系統紀錄】\n" + exits.joinToString("\n")) + (if (own.isEmpty()) "" else "\n\n【閃退位置】\n" + own.joinToString("\n\n"))
        AlertDialog.Builder(this).setTitle("當機紀錄").setMessage("只存在這支手機裡，不會自動傳出去。沒有網址和檔名。\n\n$body")
            .setPositiveButton("複製") { _, _ ->
                (getSystemService(CLIPBOARD_SERVICE) as android.content.ClipboardManager).setPrimaryClip(android.content.ClipData.newPlainText("vh-crash", body))
                toast("已複製當機紀錄")
            }
            .setNeutralButton("清除") { _, _ -> log.clear(); prefs.edit().putLong(PREF_CRASH_CLEAR, System.currentTimeMillis()).apply(); toast("已清除當機紀錄") }
            .setNegativeButton("關閉", null).show()
    }

    private fun pickTab() {
        val names = tabs.mapIndexed { i, _ -> "分頁 ${i + 1}" + if (tabs[i] === current) "（目前）" else "" }.toTypedArray()
        AlertDialog.Builder(this).setItems(names) { _, i -> show(tabs[i]) }.show()
    }

    private fun installAmo(slug: String) {
        // 只從 AMO 官方下載已簽章的 xpi；install() 會檢查 Mozilla 簽章（未簽章的裝不進去）
        val url = "https://addons.mozilla.org/firefox/downloads/latest/$slug/latest.xpi"
        toast("從 AMO 下載 $slug …")
        runtime(this).webExtensionController.install(url).accept(
            { ext -> ext?.let { wire(it); toast("✅ 已安裝 ${it.metaData.name} ${it.metaData.version}") } },
            { e -> toast("❌ 安裝失敗：$e") })
    }

    /**
     * 擴充功能（P2-7）：內建的 Video Helper（開關）、從 AMO 裝的（啟用／停用／移除／權限）、推薦清單、檢查更新。
     */
    private fun extensions() {
        val ctl = runtime(this).webExtensionController
        ctl.list().accept({ list ->
            val exts = list.orEmpty().filter { !it.isBuiltIn }
            val items = (listOf("Video Helper（內建）\n${if (vhOn()) "✅ 開" else "⬜ 關"}｜點一下切換") + exts.map { e ->
                val m = e.metaData
                "${m.name} ${m.version}\n${if (m.enabled) "✅ 啟用" else "⬜ 停用"}｜${signed(m.signedState)}"
            }).toTypedArray()
            AlertDialog.Builder(this).setTitle("擴充功能").setItems(items) { _, i -> if (i == 0) toggleVh() else extDetail(exts[i - 1]) }
                .setPositiveButton("檢查更新") { _, _ -> updateAll(false) }
                .setNeutralButton("推薦擴充…") { _, _ -> recommended(exts.map { it.id }.toSet()) }
                .setNegativeButton("關閉", null).show()
        }, {})
    }

    /** 推薦清單：只列 AMO 上有 Mozilla 簽章的；裝之前一定先看權限（InstallPrompts） */
    private fun recommended(installed: Set<String>) {
        val recs = listOf(
            Triple("uBlock Origin（擋廣告，選用）", "ublock-origin", "uBlock0@raymondhill.net"),
            Triple("Violentmonkey（想用腳本最新版、或自己的其他腳本才需要）", "violentmonkey", "{aecec67f-0d10-4fa7-b7c7-609a2db280cf}"),
        )
        val items = recs.map { (name, _, id) -> name + if (id in installed) "（已安裝）" else "" }.toTypedArray()
        AlertDialog.Builder(this).setTitle("推薦擴充").setItems(items) { _, i ->
            if (recs[i].third in installed) toast("已經裝了") else installAmo(recs[i].second)
        }.setNegativeButton("關閉", null).show()
    }

    /** 從 AMO 裝的擴充每天檢查一次更新（安全更新要跟上）；要新權限的更新會先問使用者（onUpdatePrompt） */
    private fun autoUpdate() {
        if (System.currentTimeMillis() - prefs.getLong(PREF_UPDATE_AT, 0) > 24 * 3600_000L) updateAll(true)
    }

    private fun updateAll(silent: Boolean) {
        val ctl = runtime(this).webExtensionController
        prefs.edit().putLong(PREF_UPDATE_AT, System.currentTimeMillis()).apply()
        ctl.list().accept({ list ->
            val exts = list.orEmpty().filter { !it.isBuiltIn }
            if (exts.isEmpty()) { if (!silent) toast("沒有要更新的擴充"); return@accept }
            var left = exts.size
            val updated = mutableListOf<String>()
            fun done() { if (--left == 0 && (!silent || updated.isNotEmpty()))
                toast(if (updated.isEmpty()) "擴充都是最新版" else "已更新：${updated.joinToString("、")}") }
            exts.forEach { e ->
                ctl.update(e).accept({ n ->
                    if (n != null && n.metaData.version != e.metaData.version) { wire(n); updated += "${n.metaData.name} ${n.metaData.version}" }
                    runOnUiThread { done() }
                }, { err -> NativeBridge.note("更新 ${e.metaData.name} 失敗：${err?.javaClass?.simpleName}"); runOnUiThread { done() } })
            }
        }, {})
    }

    private fun extDetail(e: WebExtension) {
        val m = e.metaData
        val ctl = runtime(this).webExtensionController
        val info = "id：${e.id}\n版本：${m.version}\n簽章：${signed(m.signedState)}\n停用原因旗標：${m.disabledFlags}\n" +
            "必要權限：${m.requiredPermissions.joinToString()}\n網站權限：${m.requiredOrigins.joinToString()}\n" +
            "選用權限（已給）：${m.grantedOptionalPermissions.joinToString()}\n來源：${m.amoListingUrl ?: e.location}"
        val b = AlertDialog.Builder(this).setTitle(m.name).setMessage(info)
        if (!e.isBuiltIn) {
            b.setPositiveButton(if (m.enabled) "停用" else "啟用") { _, _ ->
                (if (m.enabled) ctl.disable(e, WebExtensionController.EnableSource.USER) else ctl.enable(e, WebExtensionController.EnableSource.USER))
                    .accept({ toast(if (m.enabled) "已停用" else "已啟用") }, { err -> toast("失敗：$err") })
            }
            b.setNeutralButton("移除") { _, _ -> ctl.uninstall(e).accept({ toast("已移除") }, { err -> toast("失敗：$err") }) }
        }
        m.optionsPageUrl?.let { u -> b.setNegativeButton("設定頁") { _, _ -> newTab(u) } }
        b.show()
    }

    private fun signed(s: Int) = when (s) {
        WebExtension.SignedStateFlags.SIGNED -> "Mozilla 已簽章"
        WebExtension.SignedStateFlags.PRIVILEGED -> "Mozilla 特權簽章"
        WebExtension.SignedStateFlags.SYSTEM -> "系統"
        WebExtension.SignedStateFlags.MISSING -> "沒有簽章"
        WebExtension.SignedStateFlags.PRELIMINARY -> "初步審查"
        else -> "未知（$s）"
    }

    private fun showLog() {
        val r = VhReady.info
        val t = "內建版：${if (vhOn()) "開" else "關"}｜${if (r == null) "還沒回報" else "版本 ${r.optString("version")}、${r.optInt("matches")} 個網站、註冊花 ${r.optLong("ms")} ms${r.optString("error").let { if (it.isNotEmpty()) "、錯誤：$it" else "" }}"}\n\n" + NativeBridge.summary()
        // 清除、匯出（JSON，給驗收用；只有網域，沒有網址和檔名）（P2-7、03 §4.2 第 12 條）
        AlertDialog.Builder(this).setTitle("原生紀錄").setMessage(t)
            .setPositiveButton("複製（JSON）") { _, _ ->
                val j = NativeBridge.log.toJson().put("app", JSONObject().put("builtinOn", vhOn()).put("ready", r ?: JSONObject.NULL))
                (getSystemService(CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                    .setPrimaryClip(android.content.ClipData.newPlainText("vh-log", j.toString(2)))
                toast("已複製原生紀錄（JSON）")
            }
            .setNeutralButton("清除") { _, _ -> NativeBridge.log.clear(); toast("已清除原生紀錄") }
            .setNegativeButton("關閉", null).show()
    }

    /** 安裝擴充前一定給使用者看權限（D3），使用者同意才裝 */
    private inner class InstallPrompts : WebExtensionController.PromptDelegate {
        override fun onInstallPromptRequest(extension: WebExtension, permissions: Array<String>, origins: Array<String>, dataCollectionPermissions: Array<String>): GeckoResult<WebExtension.PermissionPromptResponse> {
            val r = GeckoResult<WebExtension.PermissionPromptResponse>()
            runOnUiThread {
                AlertDialog.Builder(this@MainActivity).setTitle("安裝 ${extension.metaData.name}？")
                    .setMessage("簽章：${signed(extension.metaData.signedState)}\n\n權限：\n${permissions.joinToString("\n")}\n\n網站：\n${origins.joinToString("\n")}")
                    .setPositiveButton("安裝") { _, _ -> r.complete(WebExtension.PermissionPromptResponse(true, false, false)) }
                    .setNegativeButton("取消") { _, _ -> r.complete(WebExtension.PermissionPromptResponse(false, false, false)) }
                    .setOnCancelListener { r.complete(WebExtension.PermissionPromptResponse(false, false, false)) }
                    .show()
            }
            return r
        }
        /** 更新要新權限：先問使用者，不同意就不更新（P2-7） */
        override fun onUpdatePrompt(extension: WebExtension, newPermissions: Array<String>, newOrigins: Array<String>, newDataCollectionPermissions: Array<String>): GeckoResult<AllowOrDeny> {
            val r = GeckoResult<AllowOrDeny>()
            runOnUiThread {
                AlertDialog.Builder(this@MainActivity).setTitle("${extension.metaData.name} 的更新要新權限")
                    .setMessage("新權限：\n${newPermissions.joinToString("\n").ifEmpty { "（沒有）" }}\n\n新網站：\n${newOrigins.joinToString("\n").ifEmpty { "（沒有）" }}\n\n不同意就維持舊版。")
                    .setPositiveButton("同意並更新") { _, _ -> r.complete(AllowOrDeny.ALLOW) }
                    .setNegativeButton("不要") { _, _ -> r.complete(AllowOrDeny.DENY) }
                    .setOnCancelListener { r.complete(AllowOrDeny.DENY) }
                    .show()
            }
            return r
        }
    }

    private fun toast(s: String) = runOnUiThread { Toast.makeText(this, s, Toast.LENGTH_LONG).show() }

    /** 返回鍵：能回上一頁就回；不能就關掉這個分頁；只剩一個分頁才離開 App */
    private fun goBackOrExit() {
        val s = current
        when {
            s != null && canBack[s] == true -> s.goBack()
            s != null && tabs.size > 1 -> closeTab(s)
            else -> finish()
        }
    }

    @Deprecated("Android 13 以前用這個；之後用 OnBackInvokedCallback（onCreate 註冊）")
    override fun onBackPressed() = goBackOrExit()

    companion object {
        /** 正在存的下載數（整個程序共用：Activity 重建時不要把還在寫的檔案當成半成品清掉） */
        val saving = java.util.concurrent.atomic.AtomicInteger(0)
        /** 正在存的 download.request：id → 資料流（擴充叫中止時關掉它） */
        private val active = java.util.concurrent.ConcurrentHashMap<String, java.io.InputStream>()
        fun abortDownload(id: String) {
            val s = active.remove(id) ?: return
            NativeBridge.log.add(BuiltIns.VIDEO_HELPER.id, "download.abort", false, "擴充要求中止（伺服器位址不安全）")
            Thread { runCatching { s.close() } }.start()
        }
        const val PREF_VH = "builtin_vh"
        const val PREF_UPDATE_AT = "ext_update_at"
        const val PREF_CRASH_CLEAR = "crash_clear_at"
        const val USERSCRIPT = "https://raw.githubusercontent.com/dadanny1122/video-helper/main/video-helper.user.js"
        private var rt: GeckoRuntime? = null
        fun runtime(a: Activity): GeckoRuntime = rt ?: GeckoRuntime.create(
            a.applicationContext,
            GeckoRuntimeSettings.Builder()
                // P5-1：下面的除錯入口只有 debug 版開（.github/android_release_check.py 會核對）
                .consoleOutput(TestHooks.ENABLED)            // 網頁的 console 寫到 logcat
                .remoteDebuggingEnabled(TestHooks.ENABLED)   // 電腦版 Firefox 的 about:debugging
                .aboutConfigEnabled(TestHooks.ENABLED)       // about:config
                .configFilePath(TestHooks.CONFIG_FILE)       // 正式版是空字串＝完全不讀；不設的話，用 adb 設成偵錯 App 就會讀 /data/local/tmp 的設定檔
                .build()
        ).also { rt = it }
    }
}
