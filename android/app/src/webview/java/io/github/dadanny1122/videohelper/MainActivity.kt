package io.github.dadanny1122.videohelper

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.net.Uri
import android.os.Bundle
import android.provider.MediaStore
import android.util.Base64
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.PopupMenu
import android.widget.Toast
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.ScriptHandler
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URL
import java.util.concurrent.Executors

/**
 * P1 PoC-W（WebView 對照組，精簡版：D2）
 * - addDocumentStartJavaScript 注入「GM 相容層＋mux.js＋原版 video-helper.user.js」
 * - addWebMessageListener 當原生橋接（白名單動作）
 * - shouldInterceptRequest 擋 AD_DOMAINS（只能回空的回應，跟 Gecko 的真封鎖比較）
 */
class MainActivity : Activity() {
    private lateinit var shell: Shell
    private lateinit var web: WebView
    private val pool = Executors.newFixedThreadPool(4)
    private val prefs by lazy { getSharedPreferences("gm", MODE_PRIVATE) }
    private var script: ScriptHandler? = null
    private var userAgent = ""   // 背景執行緒不能碰 WebView → 在主執行緒先記下來（Pixel 實測：下載時當掉）
    private var dirty = true
    private var menuNames = listOf<String>()
    private var menuProxy: JavaScriptReplyProxy? = null
    private var blocked = 0
    private var accepted = 0
    private var rejected = 0
    private val bridgeLog = ArrayDeque<String>()
    private val userscript by lazy { assets.open("video-helper.user.js").bufferedReader().readText() }
    private val shim by lazy { assets.open("gm-shim.js").bufferedReader().readText() }
    private val mux by lazy { runCatching { assets.open("mux.min.js").bufferedReader().readText() }.getOrDefault("") }
    private val adDomains by lazy {
        Regex("const AD_DOMAINS = \\[(.*?)\\];", RegexOption.DOT_MATCHES_ALL).find(userscript)?.groupValues?.get(1)
            ?.let { Regex("'([^']+)'").findAll(it).map { m -> m.groupValues[1] }.toList() }.orEmpty()
    }
    private val origins by lazy {
        val hosts = Regex("^// @match\\s+\\*://\\*\\.([^/]+)/", RegexOption.MULTILINE).findAll(userscript).map { it.groupValues[1] }.toMutableList()
        hosts += listOf("xhamster.com", "xhamster.desi", "xhamster.one", "missav.ws", "missav.ai")   // @include 正規式的網站
        (hosts.flatMap { listOf("https://$it", "https://*.$it") } + "https://dadanny1122.github.io").toSet()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WebView.setWebContentsDebuggingEnabled(true)   // PoC：chrome://inspect 可以檢查
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = true
            settings.javaScriptCanOpenWindowsAutomatically = false
            settings.setSupportMultipleWindows(false)
            webViewClient = Client()
            webChromeClient = Dialogs()   // 沒有這個，網頁的 confirm() 一律回「取消」→ 腳本下載前的確認會失敗
        }
        userAgent = web.settings.userAgentString
        shell = Shell(this, { go(it) }) { anchor -> showMenu(anchor) }
        shell.setContent(web)
        setContentView(shell.root)

        val ok = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
        Metrics.log("webview_features", JSONObject().put("document_start", ok).put("ad_domains", adDomains.size).put("origins", origins.size))
        if (!ok) toast("這台的 WebView 太舊：不支援 document-start 注入")
        else WebViewCompat.addWebMessageListener(web, "vhBridge", origins) { _, msg, origin, isMain, reply -> onBridge(msg, origin, isMain, reply) }
        go(intent?.dataString ?: Shell.HOME)
    }

    private fun go(url: String) { refreshScript(); web.loadUrl(url) }

    /** 設定改過就重新註冊注入腳本（GM_getValue 是同步的 → 設定快照嵌在腳本字串裡） */
    private fun refreshScript() {
        if (!dirty || !WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) return
        script?.remove()
        val store = JSONObject()
        for ((k, v) in prefs.all) runCatching { store.put(k, JSONObject("{\"v\":$v}").get("v")) }
        store.put("__version", Regex("@version\\s+(\\S+)").find(userscript)?.groupValues?.get(1) ?: "?")
        val code = "(function(){\nconst __VH_STORE__=$store;\n$shim\n$mux\n" +
            "if(!/(^|\\.)github\\.io$/.test(location.hostname)){\n$userscript\n}\n})();"
        script = WebViewCompat.addDocumentStartJavaScript(web, code, origins)
        dirty = false
        Metrics.log("inject", JSONObject().put("bytes", code.length))
    }

    // ---------- 原生橋接（V-C：白名單＋參數檢查） ----------
    private val allowed = setOf("set", "menu", "clip", "xhr", "download")

    private fun onBridge(msg: WebMessageCompat, origin: Uri, isMain: Boolean, reply: JavaScriptReplyProxy) {
        val m = runCatching { JSONObject(msg.data ?: "") }.getOrNull()
        val action = m?.optString("action").orEmpty()
        val id = m?.optInt("id") ?: 0
        fun no(why: String) { record(false, "$why｜$origin"); reply.postMessage(JSONObject().put("id", id).put("ok", false).put("error", why).toString()) }
        if (m == null) return no("格式不是物件")
        if (action !in allowed) return no("動作不在白名單：${action.take(40)}")
        when (action) {
            "set" -> { prefs.edit().putString(m.optString("key").take(200), m.optString("value").take(200_000)).apply(); dirty = true }
            "menu" -> { menuNames = (0 until (m.optJSONArray("names")?.length() ?: 0)).map { m.getJSONArray("names").getString(it) }; menuProxy = reply }
            "clip" -> runOnUiThread { (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("vh", m.optString("text"))) }
            // 查 DNS 不能在主執行緒 → 檢查和連線都在背景做
            "xhr", "download" -> pool.execute {
                val u = safeUrl(m.optString("url"))
                if (u == null) runOnUiThread { no("網址不安全（只收 https、不收 IP／本機）") }
                else { record(true, "$action ${u.host}"); if (action == "xhr") xhr(id, u, m, reply) else download(id, u, m, reply) }
            }
        }
    }

    private fun safeUrl(s: String): URL? {
        val u = runCatching { URL(s) }.getOrNull() ?: return null
        if (u.protocol != "https" || u.host.isNullOrEmpty()) return null
        if (Regex("^[0-9.]+$|:").containsMatchIn(u.host) || u.host == "localhost") return null
        val ip = runCatching { InetAddress.getByName(u.host) }.getOrNull() ?: return null
        if (ip.isLoopbackAddress || ip.isSiteLocalAddress || ip.isLinkLocalAddress || ip.isAnyLocalAddress) return null
        return u
    }

    private fun open(u: URL, m: JSONObject): HttpURLConnection {
        val c = u.openConnection() as HttpURLConnection
        c.instanceFollowRedirects = true
        c.requestMethod = m.optString("method", "GET").uppercase().takeIf { it in setOf("GET", "HEAD", "POST") } ?: "GET"
        val to = m.optInt("timeout", 0).takeIf { it > 0 } ?: 20000
        c.connectTimeout = to; c.readTimeout = to
        c.setRequestProperty("User-Agent", userAgent)
        m.optString("referer").takeIf { it.startsWith("https://") }?.let { c.setRequestProperty("Referer", it) }   // v3.27.1：沒 Referer 會拿到錯誤頁
        m.optJSONObject("headers")?.let { h -> h.keys().forEach { k -> if (k.lowercase() !in setOf("host", "cookie")) c.setRequestProperty(k, h.getString(k)) } }
        android.webkit.CookieManager.getInstance().getCookie(u.toString())?.let { c.setRequestProperty("Cookie", it) }
        return c
    }

    private fun xhr(id: Int, u: URL, m: JSONObject, reply: JavaScriptReplyProxy) {
        val out = JSONObject().put("id", id)
        try {
            val c = open(u, m)
            m.optString("data").takeIf { it.isNotEmpty() && c.requestMethod == "POST" }?.let { c.doOutput = true; c.outputStream.use { o -> o.write(it.toByteArray()) } }
            val code = c.responseCode
            val body = (if (code >= 400) c.errorStream else c.inputStream)?.use { it.readBytes() } ?: ByteArray(0)
            val headers = c.headerFields.filterKeys { it != null }.entries.joinToString("\r\n") { "${it.key.lowercase()}: ${it.value.joinToString(", ")}" }
            out.put("status", code).put("headers", headers).put("finalUrl", c.url.toString()).put("body", Base64.encodeToString(body, Base64.NO_WRAP))
        } catch (e: java.net.SocketTimeoutException) { out.put("error", "逾時").put("timeout", true) } catch (e: Exception) { out.put("error", e.message ?: "網路錯誤") }
        runOnUiThread { reply.postMessage(out.toString()) }
    }

    private fun download(id: Int, u: URL, m: JSONObject, reply: JavaScriptReplyProxy) {
        val name = m.optString("name").replace(Regex("[\\\\/:*?\"<>|]"), "_").take(120).ifEmpty { "video.mp4" }
        val t0 = System.currentTimeMillis()
        try {
            val c = open(u, m)
            val total = c.contentLengthLong
            if (c.responseCode !in 200..299) throw Exception("網站拒絕（${c.responseCode}）")
            val cv = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name); put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper"); put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)!!
            var got = 0L; var last = 0L
            contentResolver.openOutputStream(uri)!!.use { out ->
                c.inputStream.use { inp ->
                    val buf = ByteArray(256 * 1024)
                    while (true) {
                        val n = inp.read(buf); if (n < 0) break
                        out.write(buf, 0, n); got += n
                        val now = System.currentTimeMillis()
                        if (now - last > 500) { last = now; val p = JSONObject().put("id", id).put("final", false).put("progress", 1).put("loaded", got).put("total", total); runOnUiThread { reply.postMessage(p.toString()) } }
                    }
                }
            }
            cv.clear(); cv.put(MediaStore.Downloads.IS_PENDING, 0); contentResolver.update(uri, cv, null, null)
            Metrics.log("download", JSONObject().put("bytes", got).put("ms", System.currentTimeMillis() - t0))
            runOnUiThread { reply.postMessage(JSONObject().put("id", id).put("ok", true).toString()); toast("✅ 已存到 下載/VideoHelper：$name") }
        } catch (e: Exception) {
            runOnUiThread { reply.postMessage(JSONObject().put("id", id).put("ok", false).put("error", e.message ?: "下載失敗").toString()) }
        }
    }

    @Synchronized private fun record(ok: Boolean, why: String) {
        if (ok) accepted++ else rejected++
        bridgeLog.addFirst((if (ok) "✅ " else "⛔ ") + why); while (bridgeLog.size > 60) bridgeLog.removeLast()
        Metrics.log("bridge", JSONObject().put("ok", ok).put("why", why.substringBefore('｜')))
    }

    // ---------- 網路層擋廣告（對照組：WebView 只能回空回應） ----------
    private inner class Client : WebViewClient() {
        override fun shouldInterceptRequest(view: WebView, req: WebResourceRequest): WebResourceResponse? {
            val h = req.url.host ?: return null
            if (adDomains.any { h == it || h.endsWith(".$it") }) {
                synchronized(this@MainActivity) { blocked++ }
                return WebResourceResponse("text/plain", "utf-8", 204, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)))
            }
            return null
        }
        override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean {
            if (req.isForMainFrame) refreshScript()
            return req.url.scheme !in setOf("https", "about")   // 只開 https（§7）
        }
        override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) { shell.url.setText(url) }
    }

    /** 網頁的 alert／confirm／prompt（腳本下載前會 confirm） */
    private inner class Dialogs : android.webkit.WebChromeClient() {
        override fun onJsAlert(view: WebView, url: String, message: String, result: android.webkit.JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message).setPositiveButton("確定") { _, _ -> result.confirm() }
                .setOnCancelListener { result.cancel() }.show(); return true
        }
        override fun onJsConfirm(view: WebView, url: String, message: String, result: android.webkit.JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message).setPositiveButton("確定") { _, _ -> result.confirm() }
                .setNegativeButton("取消") { _, _ -> result.cancel() }.setOnCancelListener { result.cancel() }.show(); return true
        }
        override fun onJsPrompt(view: WebView, url: String, message: String, defaultValue: String?, result: android.webkit.JsPromptResult): Boolean {
            val input = android.widget.EditText(this@MainActivity).apply { setText(defaultValue ?: "") }
            AlertDialog.Builder(this@MainActivity).setMessage(message).setView(input)
                .setPositiveButton("確定") { _, _ -> result.confirm(input.text.toString()) }
                .setNegativeButton("取消") { _, _ -> result.cancel() }.setOnCancelListener { result.cancel() }.show(); return true
        }
    }

    // ---------- 選單 ----------
    private fun showMenu(anchor: android.view.View) {
        PopupMenu(this, anchor).apply {
            menu.add("上一頁").setOnMenuItemClickListener { web.goBack(); true }
            menu.add("重新整理").setOnMenuItemClickListener { refreshScript(); web.reload(); true }
            menu.add("腳本選單（${menuNames.size}）…").setOnMenuItemClickListener { scriptMenu(); true }
            menu.add("V-C 隔離測試頁").setOnMenuItemClickListener { go("https://dadanny1122.github.io/video-helper/android/isolation.html"); true }
            menu.add("原生紀錄／擋廣告數").setOnMenuItemClickListener { showLog(); true }
            show()
        }
    }

    private fun scriptMenu() {
        val p = menuProxy ?: return toast("這頁沒有腳本選單")
        AlertDialog.Builder(this).setItems(menuNames.toTypedArray()) { _, i -> p.postMessage(JSONObject().put("menu", i).toString()) }.show()
    }

    private fun showLog() {
        val t = "網路層擋下 $blocked 個廣告請求（AD_DOMAINS ${adDomains.size} 個網域）\n橋接：接受 $accepted｜拒絕 $rejected\n\n" + bridgeLog.joinToString("\n")
        AlertDialog.Builder(this).setTitle("原生紀錄（WebView）").setMessage(t).setNegativeButton("關閉", null).show()
    }

    private fun toast(s: String) = runOnUiThread { Toast.makeText(this, s, Toast.LENGTH_LONG).show() }

    @Deprecated("Activity")
    override fun onBackPressed() { if (web.canGoBack()) web.goBack() else super.onBackPressed() }
}
