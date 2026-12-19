package io.github.dadanny1122.videohelper

import okhttp3.Call
import okhttp3.Response

/** Content-Range: bytes 起點-終點/總大小（總大小可能是 *） */
data class ContentRange(val start: Long, val end: Long, val total: Long?) {
    companion object {
        private val FORM = Regex("bytes (\\d{1,18})-(\\d{1,18})/(\\d{1,18}|\\*)")
        fun parse(h: String?): ContentRange? {
            val (a, b, t) = FORM.matchEntire(h?.trim() ?: return null)?.destructured ?: return null
            val r = ContentRange(a.toLong(), b.toLong(), t.toLongOrNull())
            return r.takeIf { it.start <= it.end && (it.total == null || it.end < it.total) }
        }
    }
}

/**
 * 下載前先抓開頭 1 KB，確認真的是 MP4、大小合理（P3-2a）。通過才會開始下載、才會建檔。
 * 伺服器說的 Content-Type 不可信，所以看檔頭的 ftyp（完成後 P3-4 還會再驗一次整個檔案）。
 */
object Probe {
    const val BYTES = 1024
    private const val TIMEOUT_MS = 60_000L

    /** ranged＝伺服器支援分段（續傳的前提）。total 不知道就是 null */
    data class Info(val total: Long?, val ranged: Boolean, val etag: String?, val lastModified: String?)

    fun run(net: NetFetcher, pageUrl: String, mediaUrl: String, onCall: (Call) -> Unit = {}): Info =
        net.open(pageUrl, mediaUrl, range = "bytes=0-${BYTES - 1}", timeoutMs = TIMEOUT_MS, onCall = onCall).use { r ->
            try { check(r) } catch (e: Exception) { throw NetStop.of(e) }
        }

    private fun check(r: Response): Info {
        val total = when (r.code) {
            206 -> {
                val cr = ContentRange.parse(r.header("Content-Range"))
                if (cr == null || cr.start != 0L) throw NetStop(StopReason.SERVER_REFUSED, "BAD_RANGE")
                cr.total
            }
            200 -> r.body?.contentLength()?.takeIf { it >= 0 }
            else -> throw refused(r.code)
        }
        if (total != null && total > DownloadPolicy.MAX_SIZE) throw NetStop(StopReason.BLOCKED, "TOO_BIG")
        // 不管伺服器送多少，最多只讀 1 KB
        val src = r.body!!.source()
        src.request(BYTES.toLong())
        val head = src.buffer.readByteArray(minOf(src.buffer.size, BYTES.toLong()))
        if (!isMp4(head)) throw NetStop(StopReason.FAKE_FILE, "NOT_MP4")
        if (total != null && total < DownloadGate.MIN_BYTES) throw NetStop(StopReason.FAKE_FILE, "TOO_SMALL")
        return Info(total, r.code == 206, r.header("ETag"), r.header("Last-Modified"))
    }

    /** 伺服器忙或逾時算網路問題，其他算網站拒絕；兩種都可以重試、可以退回方案 C */
    fun refused(code: Int) = NetStop(if (code >= 500 || code == 408 || code == 429) StopReason.NETWORK else StopReason.SERVER_REFUSED, "HTTP_$code")

    fun isMp4(head: ByteArray) = head.size >= 8 && String(head, 4, 4, Charsets.ISO_8859_1) == "ftyp"
}
