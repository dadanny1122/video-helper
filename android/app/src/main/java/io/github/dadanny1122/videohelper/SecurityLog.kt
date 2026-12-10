package io.github.dadanny1122.videohelper

import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 原生端安全紀錄（docs/mobile/03 §4.2 第 12 條）：環形 200 筆。
 * 只記時間、擴充 id、動作、結果、原因、網域；**不記完整網址、查詢字串、檔名**（呼叫端只能傳網域）。
 * App「原生紀錄」頁看、可清除、可匯出 JSON 給驗收用。純 Kotlin，JUnit 直接測。
 */
class SecurityLog(private val cap: Int = 200, private val now: () -> Long = System::currentTimeMillis) {
    /** ok＝null 代表 App 自己的備註（不算接受／拒絕） */
    data class Entry(val t: Long, val ext: String, val action: String, val ok: Boolean?, val reason: String, val host: String)

    private val buf = ArrayDeque<Entry>()
    var accepted = 0
        private set
    var rejected = 0
        private set

    companion object {
        private val HOST = Regex("[a-z0-9.-]{0,253}")
        private val URLISH = Regex("(?i)\\b[a-z][a-z0-9+.-]*://\\S*")
        /** 去掉控制字元；原因欄裡萬一混進網址（例如診斷文字）一律換掉，不進紀錄 */
        private fun clean(s: String, n: Int) = s.replace(URLISH, "<網址>").filter { it.code >= 0x20 && it.code != 0x7f }.take(n)
    }

    @Synchronized
    fun add(ext: String, action: String, ok: Boolean?, reason: String, host: String = "") {
        val h = host.lowercase().let { if (HOST.matches(it)) it else "" }        // 只收網域；不像網域就不記
        when (ok) { true -> accepted++; false -> rejected++; null -> {} }
        buf.addFirst(Entry(now(), clean(ext, 60), clean(action, 40), ok, clean(reason, 120), h))
        while (buf.size > cap) buf.removeLast()
    }

    @Synchronized fun entries(): List<Entry> = buf.toList()
    @Synchronized fun clear() { buf.clear(); accepted = 0; rejected = 0 }

    @Synchronized
    fun text(): String {
        val f = SimpleDateFormat("HH:mm:ss", Locale.US)
        return "接受 $accepted｜拒絕 $rejected\n\n" + buf.joinToString("\n") { e ->
            val mark = when (e.ok) { true -> "✅ 接受"; false -> "⛔ 拒絕"; null -> "ℹ" }
            "${f.format(Date(e.t))} $mark｜${e.action}｜${e.reason}" + (if (e.host.isNotEmpty()) "｜${e.host}" else "") +
                (if (e.ext.isNotEmpty()) "｜來源 ${e.ext}" else "")
        }
    }

    @Synchronized
    fun toJson(): JSONObject = JSONObject().put("accepted", accepted).put("rejected", rejected).put("entries", JSONArray().apply {
        buf.forEach { put(JSONObject().put("t", it.t).put("ext", it.ext).put("action", it.action).put("ok", it.ok ?: JSONObject.NULL)
            .put("reason", it.reason).put("host", it.host)) }
    })
}
