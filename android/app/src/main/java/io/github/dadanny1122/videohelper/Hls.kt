package io.github.dadanny1122.videohelper

/**
 * 讀 HLS 播放清單（P4-1，docs/mobile/09 §5、12 §5）。只解析文字，不連網；清單裡的網址要不要連由 [UrlGuard] 決定（下載時每個都要檢查）。
 *
 * 跟腳本的 parseMaster／parseMedia 共用測試案例（.github/hls/cases.json）。原生端**只能比腳本更嚴**：
 * 有加密、直播、缺片段、看不懂的網址都回錯誤代碼，不會合成出少一段的影片。**不處理任何加密**，也不讀金鑰網址。
 * 純 Kotlin、不碰 Android API，JUnit 直接跑。
 */
object Hls {
    const val MAX_VARIANTS = 200
    const val MAX_SEGMENTS = 20_000

    /** 一個畫質。codecs 是清單自己寫的，可能是空的（xHamster 就沒寫），不能只靠它判斷是不是 AV1 */
    data class Variant(val url: String, val height: Int, val bw: Long, val audio: String?, val codecs: String)

    /** problem＝不能用的原因代碼（null＝可以用） */
    data class Master(val variants: List<Variant>, val problem: String?)

    /** 一塊資料：整個檔（offset＝-1）或檔案的一部分（BYTERANGE） */
    data class Part(val url: String, val offset: Long = -1, val length: Long = -1)

    /** jump＝這一段前面有 EXT-X-DISCONTINUITY（時間可能重新開始） */
    data class Segment(val part: Part, val seconds: Double, val jump: Boolean)

    data class Media(
        val segments: List<Segment>, val seconds: Double, val init: Part?,
        val encrypted: Boolean, val byterange: Boolean, val problem: String?,
    )

    private val LINE = Regex("\\r?\\n")
    private val ATTR = Regex("([A-Z0-9-]+)\\s*=\\s*(\"[^\"]*\"|[^,]*)")
    private val RESOLUTION = Regex("\\d+x(\\d+)")
    private val NAME = Regex("(\\d+)p?")
    private val NUMBER = Regex("\\d+(\\.\\d+)?")

    private fun lines(text: String) = text.split(LINE).map { l -> l.trim { it.isWhitespace() || it == '\uFEFF' } }
    private fun isPlaylist(lines: List<String>) = lines.firstOrNull { it.isNotEmpty() }?.startsWith("#EXTM3U") == true

    /** 標籤冒號後面的 KEY=VALUE；引號裡的逗號、等號不會被當成分隔；同一個名稱留第一個 */
    private fun attrs(line: String): Map<String, String> {
        val out = HashMap<String, String>()
        for (m in ATTR.findAll(line.substringAfter(':', ""))) out.putIfAbsent(m.groupValues[1], m.groupValues[2].trim().removeSurrounding("\""))
        return out
    }

    /** 加密方式不是明確寫 NONE 就算加密（沒寫、看不懂也算） */
    private fun locked(line: String) = attrs(line)["METHOD"] != "NONE"

    /** 是不是切片影片的清單網址。工作的種類從網址看，不另外存（資料庫不用改版，裝回舊版也打得開） */
    fun isList(url: String?) = url != null && url.substringBefore('#').substringBefore('?').endsWith(".m3u8", ignoreCase = true)

    fun isMaster(text: String) = "#EXT-X-STREAM-INF" in text

    /** 畫質總表。規則跟腳本一樣：只有聲音的不列、同一個畫質留頻寬最高的、一個網址壞掉只跳過那一個 */
    fun parseMaster(text: String, base: String): Master {
        val lines = lines(text)
        if (!isPlaylist(lines)) return Master(emptyList(), "HLS_NOT_PLAYLIST")
        if (lines.any { it.startsWith("#EXT-X-SESSION-KEY") && locked(it) }) return Master(emptyList(), "HLS_ENCRYPTED")
        val audio = HashMap<String, String>()
        for (l in lines) {
            if (!l.startsWith("#EXT-X-MEDIA:")) continue
            val a = attrs(l)
            val group = a["GROUP-ID"].orEmpty()
            val uri = a["URI"].orEmpty()
            if (a["TYPE"] == "AUDIO" && group.isNotEmpty() && uri.isNotEmpty()) resolve(uri, base)?.let { audio.putIfAbsent(group, it) }
        }
        val all = ArrayList<Variant>()
        for ((i, l) in lines.withIndex()) {
            if (all.size >= MAX_VARIANTS) break
            if (!l.startsWith("#EXT-X-STREAM-INF")) continue
            // 下一個不是註解的行就是網址；先遇到下一個畫質＝這一項沒有網址
            var j = i + 1
            while (j < lines.size && (lines[j].isEmpty() || lines[j].startsWith("#")) && !lines[j].startsWith("#EXT-X-STREAM-INF")) j++
            if (j >= lines.size || lines[j].startsWith("#")) continue
            val url = resolve(lines[j], base) ?: continue
            val a = attrs(l)
            val height = (a["RESOLUTION"]?.let(RESOLUTION::matchEntire) ?: a["NAME"]?.let(NAME::matchEntire))?.groupValues?.get(1)?.toIntOrNull() ?: 0
            all += Variant(url, height, a["BANDWIDTH"]?.toLongOrNull() ?: 0, a["AUDIO"]?.let(audio::get), a["CODECS"].orEmpty())
        }
        val best = LinkedHashMap<Int, Variant>()
        for (v in if (all.any { it.height > 0 }) all.filter { it.height > 0 } else all) {
            val old = best[v.height]
            if (old == null || v.bw > old.bw) best[v.height] = v
        }
        return Master(best.values.toList(), if (best.isEmpty()) "HLS_EMPTY" else null)
    }

    /** 片段清單。problem 不是 null 就不能下載（其他欄位只給測試和紀錄用） */
    fun parseMedia(text: String, base: String): Media {
        val lines = lines(text)
        val segs = ArrayList<Segment>()
        val inits = LinkedHashSet<Part>()
        var total = 0.0
        var dur = 0.0
        var range: String? = null
        var last: Part? = null          // 上一段（BYTERANGE 沒寫起點時接在它後面）
        var jump = false
        var encrypted = false
        var byterange = false
        var ended = false
        var bad: String? = null         // 第一個遇到的問題
        fun fail(code: String) { if (bad == null) bad = code }

        for (l in lines) when {
            l.isEmpty() -> {}
            l.startsWith("#EXTINF:") -> { dur = NUMBER.matchAt(l.substring(8).trimStart(), 0)?.value?.toDouble() ?: 0.0; total += dur }
            l.startsWith("#EXT-X-BYTERANGE") -> { byterange = true; range = l.substringAfter(':', "") }
            l.startsWith("#EXT-X-MAP") -> {
                val a = attrs(l)
                val r = a["BYTERANGE"]
                if (r != null) byterange = true
                val part = a["URI"]?.let { resolve(it, base) }?.let { if (r == null) Part(it) else cut(it, r, null) }
                if (part == null) fail("HLS_BAD_INIT") else {
                    // 開頭要在第一段之前就有，而且全片只能有一個；中途換掉代表後面的格式不一樣
                    if (segs.isNotEmpty() && part !in inits) fail("HLS_MULTI_INIT")
                    inits += part
                }
            }
            l.startsWith("#EXT-X-KEY") -> if (locked(l)) encrypted = true
            l.startsWith("#EXT-X-SESSION-KEY") -> if (locked(l)) encrypted = true
            l.startsWith("#EXT-X-DISCONTINUITY-SEQUENCE") -> {}
            l.startsWith("#EXT-X-DISCONTINUITY") -> jump = true
            l.startsWith("#EXT-X-GAP") -> fail("HLS_GAP")
            l.startsWith("#EXT-X-I-FRAMES-ONLY") -> fail("HLS_UNSUPPORTED")
            l.startsWith("#EXT-X-ENDLIST") -> ended = true
            l.startsWith("#") -> {}
            else -> {
                if (segs.size >= MAX_SEGMENTS) { fail("HLS_TOO_LONG"); break }
                val url = resolve(l, base)
                val part = url?.let { u -> range?.let { cut(u, it, last) } ?: if (range == null) Part(u) else null }
                if (part == null) fail(if (url == null) "HLS_BAD_URL" else "HLS_BAD_RANGE")
                else { segs += Segment(part, dur, jump); last = part }
                dur = 0.0; range = null; jump = false
            }
        }
        val problem = when {
            !isPlaylist(lines) -> "HLS_NOT_PLAYLIST"
            encrypted -> "HLS_ENCRYPTED"
            bad != null -> bad
            segs.isEmpty() -> "HLS_EMPTY"
            !ended -> "HLS_LIVE"        // 沒有 ENDLIST＝直播或還沒播完，片段會一直變
            inits.size > 1 -> "HLS_MULTI_INIT"
            else -> null
        }
        return Media(segs, total, inits.lastOrNull(), encrypted, byterange, problem)
    }

    /** BYTERANGE「長度@起點」；沒寫起點＝接在同一個檔的上一段後面 */
    private fun cut(url: String, range: String, last: Part?): Part? {
        val p = range.trim().split('@')
        val n = p[0].toLongOrNull()?.takeIf { it > 0 } ?: return null
        val at = when {
            p.size == 2 -> p[1].toLongOrNull() ?: return null
            p.size > 2 || last == null || last.url != url || last.offset < 0 -> return null
            else -> last.offset + last.length
        }
        return if (at < 0 || at > Long.MAX_VALUE - n) null else Part(url, at, n)
    }

    private val SCHEME = Regex("[A-Za-z][A-Za-z0-9+.-]*:.*")
    private val HOST = Regex("[A-Za-z0-9.-]+(:[0-9]+)?")

    /**
     * 相對網址 → 完整網址；只收 http／https，看不懂回 null。
     * 不用 java.net.URI：它遇到「?a=1」這種只有參數的網址會丟掉檔名，遇到「|」會整個失敗。
     */
    fun resolve(ref: String, base: String): String? {
        val r = ref.trim()
        if (r.isEmpty() || r.any { it.code < 0x20 || it.code == 0x7f || it == '\\' }) return null
        if (SCHEME.matches(r)) return normal(r)
        val b = normal(base) ?: return null
        val hostEnd = b.indexOf('/', b.indexOf("://") + 3)      // normal() 保證網域後面有 /
        val clean = b.substringBefore('#')
        val path = clean.substringBefore('?')
        return normal(when {
            r.startsWith("//") -> b.substringBefore("//") + r
            r.startsWith("/") -> b.substring(0, hostEnd) + r
            r.startsWith("?") -> path + r
            r.startsWith("#") -> clean + r
            else -> path.substring(0, path.lastIndexOf('/') + 1) + r
        })
    }

    /** 網域小寫、算掉路徑裡的 . 和 ..、空白和非英文字改成 %XX */
    private fun normal(url: String): String? {
        val scheme = url.substringBefore(':').lowercase()
        if (scheme != "https" && scheme != "http") return null
        if (!url.startsWith("://", scheme.length)) return null
        val rest = url.substring(scheme.length + 3)
        val end = rest.indexOfFirst { it == '/' || it == '?' || it == '#' }.let { if (it < 0) rest.length else it }
        val host = rest.substring(0, end)
        if (!HOST.matches(host)) return null
        val tail = rest.substring(end)
        val pathEnd = tail.indexOfFirst { it == '?' || it == '#' }.let { if (it < 0) tail.length else it }
        val out = ArrayList<String>()
        val parts = tail.substring(0, pathEnd).removePrefix("/").split('/')
        parts.forEachIndexed { i, p ->
            when (p) {
                "." -> if (i == parts.lastIndex) out += ""
                ".." -> { out.removeLastOrNull(); if (i == parts.lastIndex) out += "" }
                else -> out += p
            }
        }
        return scheme + "://" + host.lowercase() + "/" + escape(out.joinToString("/"), "\"<>^`{}") + query(tail.substring(pathEnd))
    }

    /** 「?參數#錨點」 */
    private fun query(s: String): String {
        val q = s.substringBefore('#')
        return escape(q, "\"<>'") + escape(s.substring(q.length), "\"<>`")
    }

    /** 要編碼的字元照瀏覽器的規則（網址標準）：路徑和參數不一樣 */
    private fun escape(s: String, more: String): String {
        val o = StringBuilder()
        for (b in s.toByteArray(Charsets.UTF_8)) {
            val c = b.toInt() and 0xFF
            if (c in 0x21..0x7e && c.toChar() !in more) o.append(c.toChar()) else o.append("%%%02X".format(c))
        }
        return o.toString()
    }
}
