package io.github.dadanny1122.videohelper

import android.app.Activity
import org.json.JSONObject
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.WebExtension

/**
 * Android 原生端的守門員（docs/mobile/01 §7、03 §4）
 * 1. 只有登記在 BuiltIns 的內建擴充拿得到（setMessageDelegate 只設在它們身上；外部擴充、網頁都沒有 Native Messaging）
 *    而且要真的是內建（isBuiltIn）——同 id 的外部擴充不算
 * 2. 只收 background（ENV_TYPE_EXTENSION），內容腳本直接送一律拒絕
 * 3. 每個擴充各自的動作白名單＋參數檢查；其他全部拒絕並記錄（SecurityLog：200 筆、不記網址和檔名）
 * P2-5b：download.request 照 03 §4.2 檢查（DownloadPolicy＋UrlGuard）；通過只是「等確認」，確認畫面與存檔是 P2-5c。
 *        PoC 的 download.start（自報 trusted、寫死網域）移除。
 */
object NativeBridge {
    const val APP = "videohelper"
    val log = SecurityLog()

    /** 網站清單：APK 內 assets/videohelper/config.json 的 xhr.sites（打包時從 nexus/net/sites.json 產生，跟擴充同一份） */
    @Volatile private var policy: DownloadPolicy? = null
    private fun policy(a: Activity): DownloadPolicy = policy ?: synchronized(this) {
        policy ?: DownloadPolicy(UrlGuard.Sites.fromJson(
            JSONObject(a.assets.open("videohelper/config.json").bufferedReader().use { it.readText() })
                .getJSONObject("xhr").getJSONArray("sites"))).also { policy = it }
    }

    /** 檢查通過、等使用者確認的下載（P2-5c 的確認畫面從這裡拿）；10 分鐘沒處理就丟掉 */
    object Pending {
        private val map = LinkedHashMap<String, Pair<Long, DownloadPolicy.Request>>()
        @Synchronized fun put(r: DownloadPolicy.Request) {
            val now = System.currentTimeMillis()
            map.entries.removeAll { now - it.value.first > DownloadPolicy.REPLAY_MS }
            map[r.id] = now to r
            while (map.size > 20) map.remove(map.keys.first())
        }
        @Synchronized fun take(id: String): DownloadPolicy.Request? = map.remove(id)?.second
        @Synchronized fun size() = map.size
    }

    fun delegate(a: Activity) = object : WebExtension.MessageDelegate {
        override fun onConnect(port: WebExtension.Port) {
            val ok = VhPort.accept(port)
            log.add(port.sender.webExtension.id, "port", ok, if (ok) "長連線（腳本選單）" else "長連線不收")
            if (!ok) port.disconnect()
        }
        override fun onMessage(nativeApp: String, message: Any, sender: WebExtension.MessageSender): GeckoResult<Any>? {
            // 回覆一律用 JSON 文字：Pixel 實測直接回 JSONObject，擴充那邊收到「An unexpected error occurred」
            val ext = sender.webExtension.id
            val action = ((message as? JSONObject)?.optString("action") ?: "").take(40)
            return try {
                val r = check(a, nativeApp, message, sender)
                log.add(ext, action, r.ok, r.why, r.host)
                Metrics.log("bridge", JSONObject().put("ok", r.ok).put("action", action).put("why", r.why).put("env", sender.environmentType))
                GeckoResult.fromValue(r.reply.toString())
            } catch (e: Exception) {
                log.add(ext, action, false, "原生端出錯：${e.javaClass.simpleName}")
                GeckoResult.fromValue(JSONObject().put("ok", false).put("error", "native").toString())
            }
        }
    }

    private class R(val ok: Boolean, val why: String, val reply: JSONObject, val host: String = "")

    private fun check(a: Activity, app: String, message: Any, s: WebExtension.MessageSender): R {
        fun no(why: String, host: String = "") = R(false, why, JSONObject().put("ok", false).put("error", why), host)
        if (app != APP) return no("nativeApp 不對")
        val ext = BuiltIns.byId(s.webExtension.id) ?: return no("不是登記的內建擴充")
        if (!s.webExtension.isBuiltIn) return no("同 id 但不是內建擴充")
        if (s.environmentType != WebExtension.MessageSender.ENV_TYPE_EXTENSION) return no("不是 background（內容腳本不能直接叫原生）")
        val m = message as? JSONObject ?: return no("格式不是物件")
        val action = m.optString("action")
        if (action !in ext.actions) return no("這個擴充不能用這個動作")
        return when (action) {
            "ping" -> R(true, "ping", JSONObject().put("ok", true).put("pong", true))
            "clipboard.set" -> {
                // 只收純文字、16KB 以內、每分鐘 30 次（background 也有同樣限制；這裡再擋一次）
                val text = m.opt("text") as? String ?: return no("剪貼簿內容不是文字")
                if (text.length > 16384) return no("剪貼簿內容太長")
                if (!clipRate()) return no("剪貼簿太頻繁")
                a.runOnUiThread {
                    (a.getSystemService(Activity.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                        .setPrimaryClip(android.content.ClipData.newPlainText("Video Helper", text))
                }
                R(true, "clipboard.set ${text.length} 字", JSONObject().put("ok", true))   // 不記內容
            }
            "ext.ready" -> {
                VhReady.mark(m)
                R(true, "ext.ready", JSONObject().put("ok", true))
            }
            "download.request" -> {
                val r = policy(a).check(m)
                val q = r.req
                if (!r.ok || q == null) return no(r.code)
                Pending.put(q)
                R(true, "等確認", JSONObject().put("ok", true).put("pending", true).put("id", q.id), q.host)
            }
            else -> no("沒有實作的動作")
        }
    }

    private val clipTimes = ArrayDeque<Long>()
    @Synchronized private fun clipRate(): Boolean {
        val now = System.currentTimeMillis()
        while (clipTimes.isNotEmpty() && now - clipTimes.first() > 60_000) clipTimes.removeFirst()
        if (clipTimes.size >= 30) return false
        clipTimes.addLast(now)
        return true
    }

    /** App 自己的紀錄（不算接受／拒絕），例如腳本選單找不到的原因；網址會被換成 <網址> */
    fun note(text: String) = log.add("", "note", null, text)

    fun summary() = log.text()
}
