package io.github.dadanny1122.videohelper

import org.json.JSONObject

/**
 * download.request 的原生端檢查（P2-5b，docs/mobile/03 §4.2 第 3、4、5、6、8、9 條；§4.4）。
 *
 * 訊息由 video-helper@app 的 background 送來（來源、白名單由 NativeBridge 先檢查）：
 *   {action:"download.request", id: 32 hex, tabId, frameId, pageUrl, url, name, size?, ts}
 * 網頁只給 url／name／size；id、tabId、frameId、pageUrl、ts 是 background 用瀏覽器填的 sender 補上的。
 * 不收 referer（Referer 由瀏覽器自己送）。多一個欄位、少一個欄位都拒絕。
 * 通過只代表「可以跳確認畫面」，不會下載（確認畫面與存檔是 P2-5c）。
 * 純 Kotlin（只用 org.json），JUnit 直接測。
 */
class DownloadPolicy(private val sites: UrlGuard.Sites, private val now: () -> Long = System::currentTimeMillis) {
    data class Request(val id: String, val tabId: Long, val pageUrl: String, val url: String, val name: String, val size: Long?, val host: String)

    /** code：OK 或拒絕原因（只有代碼，不含網址、檔名，可以直接寫進安全紀錄） */
    data class Result(val ok: Boolean, val code: String, val req: Request? = null)

    companion object {
        val KEYS = setOf("action", "id", "tabId", "frameId", "pageUrl", "url", "name", "size", "ts")
        val REQUIRED = KEYS - "size"
        const val MAX_NAME = 120
        const val MAX_SIZE = 8L shl 30            // 8 GiB：再大就不是 P2 的單一 MP4
        const val REPLAY_MS = 10 * 60_000L
        const val SKEW_MS = 60_000L
        const val RATE = 5
        const val RATE_MS = 60_000L
        private val ID = Regex("[0-9a-f]{32}")
        private const val BAD_NAME_CHARS = "\\/:*?\"<>|"

        /** JSON 數字（GeckoView 可能給 Integer、Long 或 Double）→ 整數；不是整數回 null */
        fun whole(v: Any?): Long? {
            if (v !is Number) return null
            val d = v.toDouble()
            if (d.isNaN() || d.isInfinite() || d != Math.floor(d) || kotlin.math.abs(d) > 9.0e15) return null
            return d.toLong()
        }

        fun nameOk(n: String): Boolean =
            n.isNotEmpty() && n.length <= MAX_NAME && n == n.trim() && !n.startsWith(".") &&
                n.none { it.code < 0x20 || it.code == 0x7f || it in BAD_NAME_CHARS }
    }

    private val seen = LinkedHashMap<String, Long>()           // id → 收到時間（10 分鐘內重複就拒絕）
    private val perTab = HashMap<Long, ArrayDeque<Long>>()     // tabId → 最近一分鐘通過的時間

    @Synchronized
    fun check(m: JSONObject): Result {
        fun no(code: String) = Result(false, code)
        val keys = m.keys().asSequence().toSet()
        if (!keys.containsAll(REQUIRED) || !KEYS.containsAll(keys)) return no("BAD_FIELDS")
        if (m.opt("action") != "download.request") return no("BAD_FIELDS")
        val id = m.opt("id") as? String ?: return no("BAD_ID")
        if (!ID.matches(id)) return no("BAD_ID")
        val tabId = whole(m.opt("tabId"))?.takeIf { it >= 0 } ?: return no("BAD_TAB")
        if (whole(m.opt("frameId")) != 0L) return no("NOT_TOP_FRAME")
        val ts = whole(m.opt("ts")) ?: return no("BAD_TS")
        val t = now()
        if (kotlin.math.abs(t - ts) > SKEW_MS) return no("STALE")
        val pageUrl = m.opt("pageUrl") as? String ?: return no("BAD_URL")
        val url = m.opt("url") as? String ?: return no("BAD_URL")
        UrlGuard.checkMedia(pageUrl, url, sites)?.let { return no(it) }
        val name = m.opt("name") as? String ?: return no("BAD_NAME")
        if (!nameOk(name)) return no("BAD_NAME")
        val size = if (m.has("size")) (whole(m.opt("size"))?.takeIf { it in 0..MAX_SIZE } ?: return no("BAD_SIZE")) else null

        seen.entries.removeAll { t - it.value > REPLAY_MS }
        if (id in seen) return no("REPLAY")
        val q = perTab.getOrPut(tabId) { ArrayDeque() }
        while (q.isNotEmpty() && t - q.first() >= RATE_MS) q.removeFirst()
        if (q.size >= RATE) return no("RATE")
        seen[id] = t
        q.addLast(t)
        perTab.entries.removeAll { it.value.isEmpty() }
        return Result(true, "OK", Request(id, tabId, pageUrl, url, name, size, UrlGuard.hostOf(url)))
    }
}
