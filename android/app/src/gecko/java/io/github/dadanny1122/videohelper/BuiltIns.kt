package io.github.dadanny1122.videohelper

import org.json.JSONObject
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController

/**
 * 內建擴充登記表（docs/mobile/03 §2.3）：每個自有擴充各自一張「原生指令白名單」，
 * A 擴充不能叫 B 擴充的指令；沒登記的擴充（包含從 AMO 裝的）一律叫不到原生。
 */
object BuiltIns {
    data class Ext(
        val id: String,
        val uri: String,
        val actions: Set<String>,
        /** 使用者可以從選單開關（P2 期間預設關，避免跟暴力猴同時跑兩份腳本） */
        val userToggle: Boolean,
    )

    val VIDEO_HELPER = Ext("video-helper@app", "resource://android/assets/videohelper/", setOf("ext.ready", "clipboard.set", "download.request"), userToggle = true)
    val ALL = listOf(VIDEO_HELPER)
    /** P5-1 拿掉的測試擴充：不再登記，叫不到原生 */
    val RETIRED = setOf("vh-probe@app", "vh-spike@app", "vh-spike-ver@app")

    /** 舊版 APK 裝過的測試擴充，檔案已經不在 APK 裡，登記還留在瀏覽器資料裡 → 開 App 時移除；回傳其他要照常使用的擴充 */
    fun removeRetired(ctl: WebExtensionController, list: List<WebExtension>): List<WebExtension> {
        val (old, keep) = list.partition { it.isBuiltIn && it.id in RETIRED }
        fun done(id: String, ok: Boolean) {
            Metrics.log("ext-retired", JSONObject().put("id", id).put("ok", ok))
            NativeBridge.note("移除舊的測試擴充 $id：${if (ok) "好了" else "失敗，下次開啟再試"}")
        }
        old.forEach { e -> ctl.uninstall(e).accept({ done(e.id, true) }, { done(e.id, false) }) }
        return keep
    }

    fun byId(id: String): Ext? = ALL.firstOrNull { it.id == id }
}

/** video-helper@app 的 background 註冊好內容腳本後回報（docs/mobile/05 D1：App 等它才開第一頁） */
object VhReady {
    @Volatile var at = 0L
        private set
    @Volatile var info: JSONObject? = null
        private set

    fun mark(m: JSONObject) {
        val i = JSONObject().put("ok", m.optBoolean("ok")).put("version", m.optString("version").take(40))
            .put("matches", m.optInt("matches")).put("ms", m.optLong("ms"))
            .put("error", if (m.isNull("error")) "" else m.optString("error").take(200))   // 沒錯誤時是 JSON null，不要顯示成「null」
        info = i
        at = System.currentTimeMillis()
        Metrics.log("ext-ready", JSONObject(i.toString()))   // P2-8：模擬器 CI 用 logcat 等這行（不含網址）
    }

    fun reset() { at = 0L }
}

/**
 * App ↔ video-helper@app background 的長連線（background 用 connectNative 開）：
 * App 問「目前分頁的腳本選單」、使用者點了哪一項。只接受內建、登記過、從 background 開的連線。
 */
object VhPort {
    private var port: WebExtension.Port? = null
    private val pending = mutableMapOf<Int, (Int, List<String>, String) -> Unit>()
    private val sentAt = mutableMapOf<Int, Long>()      // 每個請求什麼時候送出（量回覆花多久、晚到多久）
    private var seq = 0
    private val main = android.os.Handler(android.os.Looper.getMainLooper())

    /** 長連線的訊息內容只有 debug 版寫到 logcat（P5-1） */
    private fun trace(s: String) { if (TestHooks.ENABLED) android.util.Log.i("VHPort", s) }

    fun accept(p: WebExtension.Port): Boolean {
        val s = p.sender
        if (s.webExtension.id != BuiltIns.VIDEO_HELPER.id || !s.webExtension.isBuiltIn ||
            s.environmentType != WebExtension.MessageSender.ENV_TYPE_EXTENSION) return false
        trace("app accept port (replacing=${port != null})")
        port = p
        p.setDelegate(object : WebExtension.PortDelegate {
            override fun onPortMessage(message: Any, port: WebExtension.Port) {
                trace("app rx ${message.javaClass.simpleName} ${message.toString().take(160)}")
                val m = message as? JSONObject ?: return
                // P2-5d：擴充發現伺服器 IP 不安全 → 中止正在存的那一個（App 刪掉半成品）
                if (m.optString("type") == "download.abort") { MainActivity.abortDownload(m.optString("id").take(32)); return }
                if (m.optString("type") != "menu.list") return
                val req = m.optInt("req", -1)
                val took = synchronized(this@VhPort) { sentAt.remove(req) }?.let { System.currentTimeMillis() - it }
                val cb = synchronized(this@VhPort) { pending.remove(req) }
                if (cb == null) {
                    // 已經逾時才回來：記下晚了多久（P2-3 實機查「沒回應」的原因）
                    main.post { NativeBridge.note("腳本選單回覆晚到（${took ?: "?"} ms，background 自己花 ${m.optLong("ms")} ms）") }
                    return
                }
                val arr = m.optJSONArray("names")
                val names = (0 until (arr?.length() ?: 0)).mapNotNull { arr?.opt(it) as? String }.take(50).map { it.take(120) }
                val tab = m.optInt("tabId", -1)
                // 怎麼找到分頁的（active／url／recent／none）＋診斷資料：找不到時寫進原生紀錄，方便查原因
                val how = m.optString("how").take(20) + "、來回 ${took ?: "?"} ms（background ${m.optLong("ms")} ms）" +
                    (m.optString("dbg").takeIf { it.isNotEmpty() }?.let { " " + it.take(900) } ?: "")
                main.post { cb(tab, names, how) }
            }
            override fun onDisconnect(port: WebExtension.Port) {
                trace("app port disconnected (current=${this@VhPort.port === port})")
                main.post { NativeBridge.note("長連線斷了（background 會自己重連）") }
                if (this@VhPort.port === port) this@VhPort.port = null
            }
        })
        return true
    }

    val connected get() = port != null

    /** 問 background 目前分頁的腳本選單；5 秒沒回就當沒有（cb 收到 tabId=-1）；晚到的回覆也會記下來 */
    fun requestMenu(url: String, cb: (Int, List<String>, String) -> Unit) {
        val p = port ?: return cb(-1, emptyList(), "沒有長連線")
        val id = synchronized(this) { ++seq }
        synchronized(this) { pending[id] = cb; sentAt[id] = System.currentTimeMillis() }
        trace("app tx menu.get req=$id")
        p.postMessage(JSONObject().put("type", "menu.get").put("url", url.take(2048)).put("req", id))
        main.postDelayed({ synchronized(this) { pending.remove(id) }?.invoke(-1, emptyList(), "5 秒沒回應") }, 5000)
    }

    /** 下載的決定／結果送給 background（沒有長連線就丟掉；background 那邊有逾時） */
    fun send(m: JSONObject) { main.post { runCatching { port?.postMessage(m) } } }   // GeckoView 的 Port 要在主執行緒用；存檔在背景執行緒

    fun invoke(tabId: Int, index: Int) {
        port?.postMessage(JSONObject().put("type", "menu.invoke").put("tabId", tabId).put("i", index))
    }
}
