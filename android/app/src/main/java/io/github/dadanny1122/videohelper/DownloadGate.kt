package io.github.dadanny1122.videohelper

/**
 * 存檔關卡（P2-5c，docs/mobile/03 §4.4）：哪些 onExternalResponse 可以直接存、存之前檢查什麼。
 *
 * - 使用者在原生確認畫面按「下載」→ [approve]：登記「這一個請求可以放行」，60 秒內有效、只用一次。
 * - GeckoView 收到下載回應 → [match]：網址完全一樣優先；轉址後網址不同時，只有「剛好一個」已確認請求、
 *   而且回應網址屬於那個請求的分頁網站，才算對上。對不上 → 呼叫端另外跳確認，不會直接存。
 * - [preflight]：讀資料前檢查狀態碼、類型、大小（擋 213 B 假檔、檔案大小跟查到的不一樣）。
 * - [isDownloadNavigation]：下載用的導覽不要更新網址列（P2-5-0 §2-1：影片網址含使用者 IP 參數）。
 * 純 Kotlin，JUnit 直接測。
 */
class DownloadGate(private val sites: UrlGuard.Sites, private val now: () -> Long = System::currentTimeMillis) {
    companion object {
        const val APPROVAL_MS = 60_000L
        const val MIN_BYTES = 64 * 1024L                       // 比這小的「影片」幾乎一定是錯誤頁或假檔（213 B 問題）
        private val OCTET = setOf("application/octet-stream", "binary/octet-stream")
        // 後面那幾段是文字方向控制字元：可以讓「…apk」顯示成「…mp4」（跟 DownloadPolicy 拿掉的是同一組）
        private val BAD = Regex("[\\\\/:*?\"<>|\\u0000-\\u001f\\u007f\\u061c\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]")

        /** Content-Disposition 的檔名（filename*=UTF-8'' 優先）→ 網址最後一段 → fallback；去掉不能用的字元、最多 120 字 */
        fun fileName(contentDisposition: String?, uri: String, fallback: String = "download.bin"): String {
            val cd = contentDisposition.orEmpty()
            val star = Regex("(?i)filename\\*\\s*=\\s*(?:utf-8|UTF-8)''([^;]+)").find(cd)?.groupValues?.get(1)
                ?.let { runCatching { java.net.URLDecoder.decode(it.trim(), "UTF-8") }.getOrNull() }
            val plain = Regex("(?i)(?:^|;)\\s*filename\\s*=\\s*(\"([^\"]*)\"|[^;]+)").find(cd)?.let { m ->
                m.groupValues[2].ifEmpty { m.groupValues[1] }.trim().trim('"')
            }
            val fromUri = if (uri.startsWith("blob:") || uri.startsWith("data:")) "" else
                uri.substringBefore('#').substringBefore('?').substringAfterLast('/')
                    .let { runCatching { java.net.URLDecoder.decode(it, "UTF-8") }.getOrDefault(it) }
            val raw = listOfNotNull(star, plain, fromUri).firstOrNull { it.isNotBlank() } ?: fallback
            return raw.replace(BAD, "_").trim().trimStart('.').take(120).trim().ifEmpty { fallback }
        }

        /** 確認畫面上「來源」那一行：只顯示網域，不顯示完整網址 */
        fun sourceText(uri: String): String = when {
            uri.startsWith("blob:") -> "網頁產生的檔案（${hostOrEmpty(uri.removePrefix("blob:")).ifEmpty { "不明網站" }}）"
            uri.startsWith("data:") -> "網頁內嵌的資料"
            else -> hostOrEmpty(uri).ifEmpty { "不明來源" }
        }

        fun hostOrEmpty(u: String): String {
            val i = u.indexOf("://")
            if (i < 0) return ""
            val rest = u.substring(i + 3)
            val auth = rest.substring(0, rest.indexOfFirst { it == '/' || it == '?' || it == '#' }.let { if (it < 0) rest.length else it })
            return auth.substringAfterLast('@').substringBefore(':').lowercase().trimEnd('.').takeIf { Regex("[a-z0-9.-]+").matches(it) } ?: ""
        }

        fun sizeText(bytes: Long?): String = when {
            bytes == null || bytes < 0 -> "不知道"
            bytes >= 1L shl 30 -> String.format(java.util.Locale.US, "%.2f GB", bytes / 1073741824.0)
            bytes >= 1L shl 20 -> String.format(java.util.Locale.US, "%.1f MB", bytes / 1048576.0)
            else -> "${(bytes + 1023) / 1024} KB"
        }
    }

    private val approved = LinkedHashMap<String, Pair<Long, DownloadPolicy.Request>>()

    private fun purge() { val t = now(); approved.entries.removeAll { t - it.value.first > APPROVAL_MS } }

    @Synchronized fun approve(r: DownloadPolicy.Request) { purge(); approved[r.id] = now() to r }

    @Synchronized fun pending(): Int { purge(); return approved.size }

    /** 對上就拿走（只用一次）；對不上回 null */
    @Synchronized
    fun match(uri: String): DownloadPolicy.Request? {
        purge()
        val hit = approved.values.firstOrNull { it.second.url == uri }
            ?: approved.values.singleOrNull()?.takeIf { UrlGuard.checkMedia(it.second.pageUrl, uri, sites) == null }
        hit?.let { approved.remove(it.second.id) }
        return hit?.second
    }

    @Synchronized fun isDownloadNavigation(url: String): Boolean { purge(); return approved.values.any { it.second.url == url } }

    /** 讀資料前檢查；通過回 null，否則回原因代碼 */
    fun preflight(r: DownloadPolicy.Request, status: Int, contentType: String?, contentLength: Long?): String? {
        if (status !in 200..299) return "HTTP_STATUS"
        val type = contentType?.substringBefore(';')?.trim()?.lowercase()
        if (type == null || !(type.startsWith("video/") || type in OCTET)) return "BAD_TYPE"
        if (contentLength != null && contentLength >= 0) {
            if (contentLength < MIN_BYTES) return "TOO_SMALL"
            if (r.size != null && r.size != contentLength) return "SIZE_MISMATCH"
        }
        return null
    }
}
