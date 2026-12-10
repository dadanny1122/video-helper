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
 * - 內建測試擴充 vh-probe@app ＋ NativeBridge 白名單（V-C）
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
        ctl.list().accept({ list -> list?.forEach { wire(it) } }, {})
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
        // P2-1 技術驗證擴充（只量測，不改產品功能；P2 做完拿掉）
        ctl.ensureBuiltIn(Spike.URI, Spike.ID).accept({ ext ->
            ext?.let { it.setMessageDelegate(Spike.delegate(), NativeBridge.APP); wire(it) }
        }, { e -> toast("vh-spike 安裝失敗：$e") })

        // Android 16 起（targetSdk 36）預設「預測返回」，不再呼叫 onBackPressed → 返回鍵直接離開 App（P2-3 實機發現）
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT) { goBackOrExit() }
        }
        openFirst(intent?.dataString ?: Shell.HOME)
    }

    // ---------- 內建版 Video Helper（P2：預設關，避免跟暴力猴同時跑兩份）----------
    private val prefs by lazy { getSharedPreferences("vh", MODE_PRIVATE) }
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
                if (VhReady.at > 0 || waited > 1000) {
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
            override fun onPageStart(session: GeckoSession, url: String) { if (session === current) shell.url.setText(url) }
        }
        s.navigationDelegate = object : GeckoSession.NavigationDelegate {
            override fun onLocationChange(session: GeckoSession, url: String?, perms: MutableList<GeckoSession.PermissionDelegate.ContentPermission>, hasUserGesture: Boolean) {
                if (url == null) return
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

    /** 網頁或擴充（例如 Violentmonkey 的 GM_download 退回下載連結）觸發的下載 → 存到「下載」 */
    private fun saveDownload(r: WebResponse) {
        if (Spike.onDownload(r, io)) return   // P2-1 V6：驗證中的 blob 下載只數大小、不存檔
        val name = (r.headers["Content-Disposition"]?.substringAfter("filename=", "")?.trim('"', ' ', ';')
            ?.takeIf { it.isNotEmpty() } ?: r.uri.substringAfterLast('/').substringBefore('?').ifEmpty { "download.bin" })
            .replace(Regex("[\\\\/:*?\"<>|]"), "_").take(120)
        val body = r.body ?: run { toast("下載失敗：沒有內容"); return }
        toast("⬇ 下載中：$name")
        io.execute {
            val t0 = System.currentTimeMillis()
            try {
                val cv = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, name)
                    put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper")
                    put(MediaStore.Downloads.IS_PENDING, 1)
                }
                val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)!!
                var n = 0L
                contentResolver.openOutputStream(uri)!!.use { out -> body.use { n = it.copyTo(out) } }
                cv.clear(); cv.put(MediaStore.Downloads.IS_PENDING, 0); contentResolver.update(uri, cv, null, null)
                Metrics.log("download", JSONObject().put("name", name).put("bytes", n).put("ms", System.currentTimeMillis() - t0).put("status", r.statusCode))
                runOnUiThread { toast("✅ 已存到 下載/VideoHelper：$name（${n / 1024} KB）") }
            } catch (e: Exception) {
                runOnUiThread { toast("❌ 下載失敗：${e.message}") }
            }
        }
    }

    // ---------- 選單 ----------
    private fun showMenu(anchor: android.view.View) {
        PopupMenu(this, anchor).apply {
            menu.add("上一頁").setOnMenuItemClickListener { current?.goBack(); true }
            menu.add("重新整理").setOnMenuItemClickListener { current?.reload(); true }
            menu.add("分頁（${tabs.size}）…").setOnMenuItemClickListener { pickTab(); true }
            menu.add("關閉這個分頁").setOnMenuItemClickListener { current?.let { closeTab(it) }; true }
            menu.add("Video Helper 內建版（測試中）：${if (vhOn()) "開" else "關"}").setOnMenuItemClickListener { toggleVh(); true }
            menu.add("腳本選單…").setOnMenuItemClickListener { scriptMenu(); true }
            menu.add("擴充功能…").setOnMenuItemClickListener { extensions(); true }
            menu.add("安裝 Violentmonkey（AMO）").setOnMenuItemClickListener { installAmo("violentmonkey"); true }
            menu.add("安裝 uBlock Origin（AMO，選用）").setOnMenuItemClickListener { installAmo("ublock-origin"); true }
            menu.add("安裝 Video Helper 腳本").setOnMenuItemClickListener { current?.loadUri(USERSCRIPT); true }
            menu.add("V-C 隔離測試頁").setOnMenuItemClickListener { current?.loadUri(ISOLATION_PAGE); true }
            menu.add("原生紀錄（V-C）").setOnMenuItemClickListener { showLog(); true }
            menu.add("P2 驗證：開始（約 3 分鐘）").setOnMenuItemClickListener {
                Spike.run(this@MainActivity, runtime(this@MainActivity).webExtensionController, { u -> current?.loadUri(u) }, ::toast) {
                    runOnUiThread { Spike.show(this@MainActivity, io, ::toast) }
                }
                true
            }
            menu.add("P2 驗證結果").setOnMenuItemClickListener { Spike.show(this@MainActivity, io, ::toast); true }
            // P2-5-0 下載路徑驗證（測試專用，不合併）
            menu.add("P2-5-0 下載測試…").setOnMenuItemClickListener {
                SpikeDownload.choose(this@MainActivity, { current?.let { pageUrl[it] } ?: shell.url.text.toString() }, ::toast); true
            }
            menu.add("P2-5-0 結果").setOnMenuItemClickListener { SpikeDownload.show(this@MainActivity, io, ::toast); true }
            show()
        }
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

    private fun extensions() {
        val ctl = runtime(this).webExtensionController
        ctl.list().accept({ list ->
            val exts = list.orEmpty()
            val items = exts.map { e ->
                val m = e.metaData
                "${m.name} ${m.version}\n${if (m.enabled) "✅ 啟用" else "⬜ 停用"}｜簽章：${signed(m.signedState)}｜${if (e.isBuiltIn) "內建" else "外部"}"
            }.toTypedArray()
            AlertDialog.Builder(this).setTitle("擴充功能（${exts.size}）").setItems(items) { _, i -> extDetail(exts[i]) }
                .setNegativeButton("關閉", null).show()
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
        AlertDialog.Builder(this).setTitle("原生紀錄（V-C）").setMessage(t)
            .setPositiveButton("複製") { _, _ ->
                (getSystemService(CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                    .setPrimaryClip(android.content.ClipData.newPlainText("vh", t))
            }.setNegativeButton("關閉", null).show()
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
        override fun onUpdatePrompt(extension: WebExtension, newPermissions: Array<String>, newOrigins: Array<String>, newDataCollectionPermissions: Array<String>): GeckoResult<AllowOrDeny> =
            GeckoResult.fromValue(AllowOrDeny.DENY)   // PoC：更新要新權限一律先拒絕（之後做成問使用者）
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
        const val PREF_VH = "builtin_vh"
        const val PROBE_ID = "vh-probe@app"
        const val PROBE_URI = "resource://android/assets/vhprobe/"
        const val USERSCRIPT = "https://raw.githubusercontent.com/dadanny1122/video-helper/main/video-helper.user.js"
        const val ISOLATION_PAGE = "https://dadanny1122.github.io/video-helper/android/isolation.html"
        private var rt: GeckoRuntime? = null
        fun runtime(a: Activity): GeckoRuntime = rt ?: GeckoRuntime.create(
            a.applicationContext,
            GeckoRuntimeSettings.Builder()
                .consoleOutput(true)
                .remoteDebuggingEnabled(true)   // PoC：讓電腦版 Firefox 的 about:debugging 檢查擴充（要開 USB 偵錯才有效）
                .build()
        ).also { rt = it }
    }
}
