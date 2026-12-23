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
    data class Request(val id: String, val tabId: Long, val pageUrl: String, val url: String, val name: String, val size: Long?, val host: String) {
        /** 切片影片：size 只是估計，而且只能走背景下載（P4-4） */
        val hls: Boolean get() = Hls.isList(url)
    }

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

        private val ENTITY = Regex("&(#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z]{2,8});")
        private val NAMED = mapOf("amp" to "&", "lt" to "<", "gt" to ">", "quot" to "\"", "apos" to "'", "nbsp" to " ",
            "szlig" to "ß", "iexcl" to "¡", "iquest" to "¿", "hellip" to "…", "ndash" to "–", "mdash" to "—",
            "lsquo" to "‘", "rsquo" to "’", "ldquo" to "“", "rdquo" to "”", "copy" to "©", "reg" to "®", "trade" to "™",
            "aelig" to "æ", "AElig" to "Æ", "oslash" to "ø", "Oslash" to "Ø")
        private val MARKS = mapOf("acute" to '\u0301', "grave" to '\u0300', "circ" to '\u0302', "uml" to '\u0308',
            "tilde" to '\u0303', "ring" to '\u030A', "cedil" to '\u0327')
        /** 文字方向控制字元：可以把「…mp4.exe」顯示成「…exe.mp4」，檔名一律拿掉 */
        private fun bidi(c: Char) = c in '\u202A'..'\u202E' || c in '\u2066'..'\u2069' || c == '\u200E' || c == '\u200F' || c == '\u061C'

        private fun entity(e: String): String? {
            if (e.startsWith("#")) {
                val cp = (if (e[1] == 'x' || e[1] == 'X') e.substring(2).toLongOrNull(16) else e.substring(1).toLongOrNull()) ?: return null
                if (cp < 0x20 || cp in 0x7F..0x9F || cp in 0xD800..0xDFFF || cp > 0x10FFFF) return null
                return String(Character.toChars(cp.toInt()))
            }
            NAMED[e]?.let { return it }
            val m = MARKS[e.substring(1)] ?: return null
            if (!e[0].isLetter()) return null
            return java.text.Normalizer.normalize("${e[0]}$m", java.text.Normalizer.Form.NFC).takeIf { it.length == 1 }
        }

        /**
         * 網頁標題常帶 HTML 字元碼（XVideos：compa&ntilde;erita）→ 換回原字，只換一層。
         * 換完再去掉不能當檔名的字元和方向控制字元；結果不能用就保留原本的名字
         */
        fun cleanName(n: String): String {
            val s = ENTITY.replace(n) { entity(it.groupValues[1]) ?: it.value }
                .filterNot(::bidi)
                .map { if (it.code < 0x20 || it.code == 0x7f || it in BAD_NAME_CHARS) '_' else it }.joinToString("")
                .trim().trimStart('.').take(MAX_NAME).trim()
            return if (nameOk(s)) s else n.filterNot(::bidi).ifEmpty { n }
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
        return Result(true, "OK", Request(id, tabId, pageUrl, url, cleanName(name), size, UrlGuard.hostOf(url)))
    }
}
