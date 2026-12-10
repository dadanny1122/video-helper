package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.ContentValues
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import org.json.JSONArray
import org.json.JSONObject
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController
import org.mozilla.geckoview.WebResponse
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executor

/**
 * P2-1 技術驗證（docs/mobile/03 §9 V1～V7）：只量、不改產品功能。
 * 一鍵跑完：依序開幾個測試網頁、測擴充升降版，最後顯示 ✅／❌ 表＋原始 JSON（可複製、可存檔）。
 * 驗證完成、P2 正式擴充做好後整個拿掉（P5 前一定移除）。
 */
object Spike {
    const val ID = "vh-spike@app"
    const val URI = "resource://android/assets/vhspike/"
    const val VER_ID = "vh-spike-ver@app"
    private const val VER1 = "resource://android/assets/vhspike-ver1/"
    private const val VER2 = "resource://android/assets/vhspike-ver2/"

    private val KEEP = setOf("api", "state", "ver", "cold")    // 擴充啟動時送的（含 App 開啟後第一頁），不在驗證期間也要留著
    private val reports = mutableListOf<JSONObject>()
    private val downloads = mutableListOf<JSONObject>()
    private val steps = JSONArray()
    @Volatile var running = false
        private set
    private var startedAt = 0L

    private fun now() = System.currentTimeMillis()
    @Synchronized private fun add(o: JSONObject) { reports += o }
    @Synchronized private fun count() = reports.size
    @Synchronized private fun since(i: Int, kind: String) = reports.drop(i).filter { it.optString("kind") == kind }
    @Synchronized private fun all(kind: String) = reports.filter { it.optString("kind") == kind }

    /** 只收這兩個內建驗證擴充的 background；格式不對一律拒絕 */
    fun delegate() = object : WebExtension.MessageDelegate {
        // P2-5-0 下載路徑驗證（測試專用）：vh-spike 的 background 開的長連線
        override fun onConnect(port: WebExtension.Port) { if (!SpikeDownload.accept(port)) port.disconnect() }
        override fun onMessage(nativeApp: String, message: Any, sender: WebExtension.MessageSender): GeckoResult<Any>? {
            val m = message as? JSONObject
            val ok = nativeApp == NativeBridge.APP && sender.webExtension.id in setOf(ID, VER_ID) &&
                sender.webExtension.isBuiltIn && sender.environmentType == WebExtension.MessageSender.ENV_TYPE_EXTENSION &&
                m != null && m.optString("action") == "spike.report" && m.toString().length < 200_000
            if (!ok) return GeckoResult.fromValue("{\"ok\":false}")
            if (!running && m!!.optString("kind") !in KEEP) return GeckoResult.fromValue("{\"ok\":true}")   // 平常瀏覽不收集
            add(JSONObject().put("kind", m!!.optString("kind")).put("data", m.opt("data")).put("t", now()).put("from", sender.webExtension.id))
            return GeckoResult.fromValue("{\"ok\":true}")
        }
    }

    /** V6：驗證中，網頁的 blob 下載不存檔，只數收到幾個位元組、記下 GeckoView 給了哪些檔名資訊 */
    fun onDownload(r: WebResponse, io: Executor): Boolean {
        if (SpikeDownload.onExternal(r, io)) return true   // P2-5-0：只接「正在測、網域對得上」的那一個，其他照舊
        if (!running || !(r.uri.startsWith("blob:") || r.uri.contains("vh-spike"))) return false
        io.execute {
            var n = 0L
            val err = runCatching { r.body?.use { s -> val b = ByteArray(65536); while (true) { val k = s.read(b); if (k < 0) break; n += k } } }.exceptionOrNull()
            synchronized(this) {
                downloads += JSONObject().put("uriScheme", r.uri.substringBefore(':')).put("bytes", n).put("status", r.statusCode)
                    .put("contentType", r.headers["Content-Type"]).put("contentDisposition", r.headers["Content-Disposition"])
                    .put("hasBody", r.body != null).put("error", err?.toString())
            }
        }
        return true
    }
    @Synchronized private fun downloadCount() = downloads.size

    // ---------- 一鍵執行 ----------
    fun run(a: Activity, ctl: WebExtensionController, load: (String) -> Unit, toast: (String) -> Unit, done: () -> Unit) {
        if (running) { toast("驗證已經在跑了"); return }
        synchronized(this) { reports.removeAll { it.optString("kind") !in KEEP }; downloads.clear() }
        while (steps.length() > 0) steps.remove(0)
        running = true; startedAt = now()
        val h = Handler(Looper.getMainLooper())
        fun waitFor(ms: Long, cond: () -> Boolean, next: (Boolean) -> Unit) {
            val t0 = now()
            h.post(object : Runnable {
                override fun run() { if (cond()) next(true) else if (now() - t0 > ms) next(false) else h.postDelayed(this, 300) }
            })
        }
        fun pageSince(i: Int, prefix: String) = { (since(i, "page") + since(i, "cold")).any { it.optJSONObject("data")?.optString("url")?.startsWith(prefix) == true } }

        // (標題, 網址, 等什麼, 最多等幾毫秒)
        data class Step(val name: String, val url: String, val cond: (Int) -> () -> Boolean, val ms: Long)
        val list = listOf(
            Step("設定 Cookie（httpbin）", "https://httpbin.org/cookies/set/vhspike/1", { _ -> { false } }, 4000),
            Step("V4 背景請求", "https://httpbin.org/html?vh-net=1", { i -> { since(i, "net").isNotEmpty() } }, 30000),
            Step("V6 blob 下載", "https://httpbin.org/html#vh-spike-blob", { i -> { pageSince(i, "https://httpbin.org/html")() && downloadCount() > 0 } }, 25000),
            Step("V2 第三次載入", "https://httpbin.org/html?vh=3", { i -> pageSince(i, "https://httpbin.org/html?vh=3") }, 20000),
            Step("V7 補注入（即時介面）", "https://dadanny1122.github.io/video-helper/dash/", { i -> { since(i, "v7").isNotEmpty() } }, 20000),
            Step("V1 說明書", "https://dadanny1122.github.io/video-helper/manual/", { i -> pageSince(i, "https://dadanny1122.github.io/video-helper/manual/") }, 25000),
            Step("V1 Pornhub", "https://www.pornhub.com/", { i -> pageSince(i, "https://www.pornhub.com") }, 35000),
            Step("V1 XVideos", "https://www.xvideos.com/", { i -> pageSince(i, "https://www.xvideos.com") }, 35000),
        )
        fun finish() {
            running = false
            done()
        }
        fun stepAt(k: Int) {
            if (k >= list.size) { toast("P2 驗證：V5 擴充升降版…"); versions(ctl, h, ::waitFor) { finish() }; return }
            val s = list[k]
            val mark = count()
            toast("P2 驗證 ${k + 1}/${list.size + 1}：${s.name}")
            val t0 = now()
            load(s.url)
            waitFor(s.ms, s.cond(mark)) { ok ->
                steps.put(JSONObject().put("step", s.name).put("ok", ok || s.ms <= 4000).put("ms", now() - t0))
                stepAt(k + 1)
            }
        }
        stepAt(0)
    }

    /** V5：同一個 id，v1 → 再 v1 → v2（升版）→ v1（降版），看 ensureBuiltIn 有沒有重裝、storage 有沒有留著 */
    private fun versions(ctl: WebExtensionController, h: Handler,
                         waitFor: (Long, () -> Boolean, (Boolean) -> Unit) -> Unit, done: () -> Unit) {
        val res = JSONObject()
        fun lastVer() = all("ver").lastOrNull()?.optJSONObject("data")
        fun end() {
            add(JSONObject().put("kind", "versions").put("data", res).put("t", now()))
            ctl.list().accept({ l -> l?.find { it.id == VER_ID }?.let { ctl.uninstall(it) } }, {})
            done()
        }
        fun install(uri: String, key: String, expectReport: Boolean, waitMs: Long, next: () -> Unit) {
            val mark = count()
            ctl.ensureBuiltIn(uri, VER_ID).accept({ ext ->
                ext?.setMessageDelegate(delegate(), NativeBridge.APP)
                res.put("${key}Returned", ext?.metaData?.version)
                waitFor(waitMs, { since(mark, "ver").isNotEmpty() }) { got ->
                    res.put("${key}Reported", got)
                    if (got) res.put("${key}Report", lastVer())
                    if (!expectReport) res.put("${key}Reinstalled", got)
                    next()
                }
            }, { e -> res.put("${key}Error", e.toString()); next() })
        }
        ctl.list().accept({ l ->
            val old = l?.find { it.id == VER_ID }
            val start = {
                install(VER1, "v1", true, 10000) {
                    install(VER1, "v1again", false, 5000) {
                        install(VER2, "v2", true, 10000) {
                            install(VER1, "v1down", true, 10000) { end() }
                        }
                    }
                }
            }
            if (old == null) start() else ctl.uninstall(old).accept({ h.postDelayed({ start() }, 1500) }, { e -> res.put("uninstallError", e.toString()); start() })
        }, { e -> res.put("listError", e.toString()); end() })
    }

    // ---------- 結果 ----------
    private fun mark(b: Boolean?) = when (b) { true -> "✅"; false -> "❌"; null -> "⚠" }

    @Synchronized fun raw(): JSONObject = JSONObject()
        .put("startedAt", startedAt).put("steps", steps).put("reports", JSONArray(reports)).put("downloads", JSONArray(downloads))

    @Synchronized fun summary(): String {
        if (reports.isEmpty() && downloads.isEmpty()) return "還沒有結果。選單 →「P2 驗證：開始」。"
        val sb = StringBuilder()
        val api = all("api").lastOrNull()?.optJSONObject("data")
        val br = api?.optJSONObject("browser")
        sb.append("P2-1 驗證結果｜${br?.optString("name") ?: "?"} ${br?.optString("version") ?: ""}\n")
        sb.append("（✅ 通過　❌ 不通過　⚠ 沒資料／測試不成立）\n\n")

        val pages = (all("page") + all("cold").filter { it.optLong("t") >= startedAt }).sortedBy { it.optLong("t") }.mapNotNull { it.optJSONObject("data") }
        // V1：動態註冊（快照＋main.js 同一筆）和固定註冊（early.js）各自注入時網頁已經有幾個 <script>
        fun host(p: JSONObject) = p.optString("url").substringAfter("://").substringBefore('/')
        val v1 = pages.map { p -> Triple(host(p), p.optJSONObject("main")?.optInt("scriptsBefore", -9) ?: -9, p.optJSONObject("main")?.optJSONObject("early")?.optInt("scriptsBefore", -9) ?: -9) }
        val v1ok = v1.isNotEmpty() && v1.all { it.second == 0 }
        sb.append("${mark(if (v1.isEmpty()) null else v1ok)} V1 MAIN 比網頁程式早（動態註冊）：${v1.count { it.second == 0 }}/${v1.size} 頁；固定註冊 ${v1.count { it.third == 0 }}/${v1.size}\n")
        v1.forEach { sb.append("    ${it.first}：動態 ${it.second}、固定 ${it.third}（-9＝沒跑）\n") }
        // V2b：App 一開啟的第一頁，動態註冊來不來得及
        all("cold").lastOrNull()?.optJSONObject("data")?.let { c ->
            val m = c.optJSONObject("main")
            val st0 = all("state").lastOrNull()?.optJSONObject("data")
            sb.append("${mark(m != null && m.optInt("scriptsBefore", -9) == 0)} V2b App 開啟後第一頁（${host(c)}）：動態腳本${if (m == null) "沒跑到" else "有跑，注入時 ${m.optInt("scriptsBefore")} 個 script"}；擴充啟動後 ${c.optLong("msSinceBgStart")} ms 才回報；註冊花 ${st0?.opt("snapReadyMs")} ms\n")
        }
        // V2
        val snaps = pages.map { it.optJSONObject("main")?.optJSONObject("snap")?.optInt("n", -1) ?: -1 }
        val v2ok = snaps.size >= 2 && snaps.all { it > 0 } && snaps.zipWithNext().all { (x, y) -> y > x }
        val st = all("state").lastOrNull()?.optJSONObject("data")
        sb.append("${mark(if (snaps.isEmpty()) null else v2ok)} V2 動態設定快照：${snaps.joinToString("→")}（註冊：${st?.optJSONObject("snap")?.let { if (it.optBoolean("ok")) "成功" else it.optString("error") } ?: "?"}）\n")
        sb.append("    替代 scripting.registerContentScripts：${st?.optJSONObject("snap2")?.let { if (it.optBoolean("ok")) "可註冊" else it.optString("error") } ?: "?"}；頁面收到 ${pages.count { it.optJSONObject("main")?.optBoolean("snap2") == true }}/${pages.size}\n")
        // V3
        val hs = pages.count { it.optJSONObject("main")?.optBoolean("hsReady") == true && it.optJSONObject("main")?.optBoolean("hsGone") == true }
        val echo = pages.count { it.optJSONObject("main")?.optBoolean("echoOk") == true }
        val first = pages.groupingBy { p ->
            val m = p.optJSONObject("main")?.optDouble("t") ?: 0.0; val r = p.optJSONObject("relay")?.optDouble("t") ?: 0.0
            if (r <= m) "ISOLATED 先" else "MAIN 先"
        }.eachCount()
        sb.append("${mark(if (pages.isEmpty()) null else hs == pages.size && echo == pages.size)} V3 私密通道：握手 $hs/${pages.size}、64KB 往返 $echo/${pages.size}；順序 $first\n")
        pages.firstOrNull { it.optJSONObject("main")?.has("echoErr") == true || it.optJSONObject("main")?.has("hsErr") == true }?.let {
            sb.append("    錯誤例：${it.optJSONObject("main")?.optString("hsErr")} ${it.optJSONObject("main")?.optString("echoErr")}\n")
        }
        // V4
        val net = all("net").lastOrNull()?.optJSONObject("data")
        val big = pages.count { it.optJSONObject("main")?.optBoolean("bigOk") == true }
        if (net == null) sb.append("⚠ V4 背景請求：沒結果（httpbin 連不到？）\n") else {
            sb.append("${mark(net.optBoolean("cookieInclude") && net.optBoolean("refererOk") && !net.optBoolean("markerLeaked"))} V4 背景請求：" +
                "Cookie ${mark(net.optBoolean("cookieInclude"))}（不帶時 ${net.optBoolean("cookieOmit")}）、改 Referer ${mark(net.optBoolean("refererOk"))}、" +
                "內部記號沒外洩 ${mark(!net.optBoolean("markerLeaked"))}、Range ${net.opt("rangeStatus")}/${net.opt("rangeLen")}\n")
            sb.append("    一般請求的 Referer：${net.opt("plainReferer")}；Origin：${net.opt("originHeader")}；webRequest 看到的 tabId：${net.opt("listenerTabIds")}\n")
        }
        sb.append("${mark(if (pages.isEmpty()) null else big == pages.size)} V4b 1MB 從 background 傳到網頁：$big/${pages.size}（${pages.mapNotNull { it.optJSONObject("main")?.optInt("bigMs", -1)?.takeIf { x -> x >= 0 } }.maxOrNull() ?: "?"} ms 最久）\n")
        // V5
        val ver = all("versions").lastOrNull()?.optJSONObject("data")
        if (ver == null) sb.append("⚠ V5 升降版：沒結果\n") else {
            fun seen(k: String) = ver.optJSONObject("${k}Report")?.optJSONArray("seen")?.let { a -> (0 until a.length()).map { a.optString(it) } } ?: emptyList()
            val up = ver.optBoolean("v2Reported") && seen("v2").contains("1.0.0")
            val same = ver.has("v1againReinstalled") && !ver.optBoolean("v1againReinstalled")
            val down = ver.optBoolean("v1downReported") && ver.optJSONObject("v1downReport")?.optString("version") == "1.0.0"
            val downKeep = seen("v1down").contains("2.0.0")
            sb.append("${mark(up)} V5 升版且設定保留（${seen("v2")}）\n${mark(same)} V5 同版本不重裝\n")
            sb.append("${mark(down)} V5 降版（回傳 ${ver.opt("v1downReturned")}${ver.optString("v1downError").let { if (it.isNotEmpty()) "，錯誤：$it" else "" }}）；設定保留 ${mark(downKeep)}\n")
        }
        // V6
        val dl = downloads.firstOrNull()
        sb.append(if (dl == null) "❌ V6 blob 存檔：App 沒收到下載\n"
            else "${mark(dl.optLong("bytes") == 1048576L)} V6 blob 存檔：收到 ${dl.optLong("bytes")} bytes（應 1048576）；檔名資訊：${dl.opt("contentDisposition")}；類型：${dl.opt("contentType")}\n")
        // V7
        val v7 = all("v7").lastOrNull()?.optJSONObject("data")
        if (v7 == null) sb.append("⚠ V7 補注入：沒結果\n") else {
            val r = v7.optJSONObject("rec")
            sb.append("${mark(r != null && r.optInt("scriptsBefore", -1) == 0)} V7 網址符合才補注入：注入時已有 ${r?.opt("scriptsBefore")} 個 script、readyState=${r?.opt("readyState")}、MAIN 看到 ${r?.opt("mainSaw")}${v7.optString("error").let { if (it.isNotEmpty()) "；錯誤：$it" else "" }}\n")
        }
        // API
        if (api != null) {
            sb.append("\nGeckoView 實際有的擴充 API：\n")
            api.keys().asSequence().filter { it.contains('.') || it == "userScripts" }.sorted().forEach { k -> sb.append("    $k：${api.opt(k)}\n") }
            sb.append("    manifest_version：${api.opt("manifest_version")}\n")
        }
        sb.append("\n步驟：")
        for (i in 0 until steps.length()) steps.optJSONObject(i)?.let { sb.append("\n    ${mark(it.optBoolean("ok"))} ${it.optString("step")}（${it.optLong("ms") / 1000.0} 秒）") }
        return sb.toString()
    }

    fun show(a: Activity, io: Executor, toast: (String) -> Unit) {
        val text = summary()
        AlertDialog.Builder(a).setTitle("P2 驗證結果").setMessage(text)
            .setPositiveButton("複製（含原始資料）") { _, _ ->
                (a.getSystemService(Activity.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                    .setPrimaryClip(android.content.ClipData.newPlainText("vh-p2", text + "\n\n" + raw().toString()))
                toast("已複製，貼給 Claude 就好")
            }
            .setNeutralButton("存檔") { _, _ -> save(a, io, toast) }
            .setNegativeButton("關閉", null).show()
    }

    private fun save(a: Activity, io: Executor, toast: (String) -> Unit) {
        val name = "p2-spike-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date()) + ".json"
        val body = JSONObject().put("summary", summary()).put("raw", raw()).toString(2)
        io.execute {
            runCatching {
                val cv = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, name)
                    put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper")
                }
                val uri = a.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)!!
                a.contentResolver.openOutputStream(uri)!!.use { it.write(body.toByteArray()) }
            }.onSuccess { toast("✅ 已存：下載/VideoHelper/$name") }.onFailure { toast("❌ 存檔失敗：${it.message}") }
        }
    }
}
