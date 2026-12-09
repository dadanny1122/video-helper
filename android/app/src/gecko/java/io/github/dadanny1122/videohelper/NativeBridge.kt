package io.github.dadanny1122.videohelper

import android.app.Activity
import org.json.JSONObject
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.WebExtension
import java.net.URI
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Android 原生端的守門員（docs/mobile/01 §7、03 §4）
 * 1. 只有登記在 BuiltIns 的內建擴充拿得到（setMessageDelegate 只設在它們身上；外部擴充、網頁都沒有 Native Messaging）
 *    而且要真的是內建（isBuiltIn）——同 id 的外部擴充不算
 * 2. 只收 background（ENV_TYPE_EXTENSION），內容腳本直接送一律拒絕
 * 3. 每個擴充各自的動作白名單＋參數檢查；其他全部拒絕並記錄
 */
object NativeBridge {
    const val APP = "videohelper"
    private val DOWNLOAD_HOSTS = setOf("dadanny1122.github.io")   // PoC：只有測試頁；正式版讀 nexus/net/sites.json
    private val log = ArrayDeque<String>()
    private var accepted = 0
    private var rejected = 0

    fun delegate(a: Activity) = object : WebExtension.MessageDelegate {
        override fun onConnect(port: WebExtension.Port) {
            val ok = VhPort.accept(port)
            record(ok, if (ok) "長連線（腳本選單）" else "長連線不收：${port.sender.webExtension.id.take(40)}", port.sender)
            if (!ok) port.disconnect()
        }
        override fun onMessage(nativeApp: String, message: Any, sender: WebExtension.MessageSender): GeckoResult<Any>? {
            // 回覆一律用 JSON 文字：Pixel 實測直接回 JSONObject，擴充那邊收到「An unexpected error occurred」
            return try {
                val (ok, why, reply) = check(a, nativeApp, message, sender)
                record(ok, why, sender)
                GeckoResult.fromValue(reply.toString())
            } catch (e: Exception) {
                record(false, "原生端出錯：${e.javaClass.simpleName}", sender)
                GeckoResult.fromValue(JSONObject().put("ok", false).put("error", "native").toString())
            }
        }
    }

    private fun check(a: Activity, app: String, message: Any, s: WebExtension.MessageSender): Triple<Boolean, String, Any> {
        fun no(why: String) = Triple(false, why, JSONObject().put("ok", false).put("error", why) as Any)
        if (app != APP) return no("nativeApp 不對：$app")
        val ext = BuiltIns.byId(s.webExtension.id) ?: return no("不是登記的內建擴充：${s.webExtension.id.take(60)}")
        if (!s.webExtension.isBuiltIn) return no("同 id 但不是內建擴充：${ext.id}")
        if (s.environmentType != WebExtension.MessageSender.ENV_TYPE_EXTENSION) return no("不是 background（內容腳本不能直接叫原生）")
        val m = message as? JSONObject ?: return no("格式不是物件")
        val action = m.optString("action")
        if (action !in ext.actions) return no("${ext.id} 不能用這個動作：${action.take(40)}")
        return when (action) {
            "ping" -> Triple(true, "ping", JSONObject().put("ok", true).put("pong", true))
            "clipboard.set" -> {
                // 只收純文字、16KB 以內、每分鐘 30 次（background 也有同樣限制；這裡再擋一次）
                val text = m.opt("text") as? String ?: return no("剪貼簿內容不是文字")
                if (text.length > 16384) return no("剪貼簿內容太長（${text.length}）")
                if (!clipRate()) return no("剪貼簿太頻繁")
                a.runOnUiThread {
                    (a.getSystemService(Activity.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                        .setPrimaryClip(android.content.ClipData.newPlainText("Video Helper", text))
                }
                Triple(true, "clipboard.set ${text.length} 字", JSONObject().put("ok", true))   // 不記內容
            }
            "ext.ready" -> {
                VhReady.mark(m)
                Triple(true, "ext.ready ${m.optString("version").take(40)}", JSONObject().put("ok", true))
            }
            else -> {
                val url = m.optString("url")
                val u = runCatching { URI(url) }.getOrNull() ?: return no("網址壞了")
                if (u.scheme != "https") return no("只收 https")
                if (u.host !in DOWNLOAD_HOSTS) return no("網域不在白名單：${u.host}")
                if (!m.optBoolean("trusted")) return no("不是使用者真的點擊")
                Triple(true, "download.start ${u.host}", JSONObject().put("ok", true).put("queued", true))
            }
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

    @Synchronized private fun record(ok: Boolean, why: String, s: WebExtension.MessageSender) {
        if (ok) accepted++ else rejected++
        val t = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
        log.addFirst("$t ${if (ok) "✅ 接受" else "⛔ 拒絕"}｜$why｜來源 ${s.webExtension.id.take(40)} env=${s.environmentType}")
        while (log.size > 60) log.removeLast()
        Metrics.log("bridge", JSONObject().put("ok", ok).put("why", why).put("env", s.environmentType))
    }

    /** App 自己的紀錄（不算接受／拒絕），例如腳本選單找不到的原因 */
    @Synchronized fun note(text: String) {
        val t = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
        log.addFirst("$t ℹ $text")
        while (log.size > 60) log.removeLast()
    }

    @Synchronized fun summary() = "接受 $accepted｜拒絕 $rejected\n\n" + log.joinToString("\n")
}
