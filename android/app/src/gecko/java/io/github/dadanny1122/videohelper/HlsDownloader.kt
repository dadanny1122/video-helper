package io.github.dadanny1122.videohelper

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread

/** 下載好的片段，照播放順序。init＝fMP4 的開頭（TS 沒有） */
class HlsParts(val init: File?, val segments: List<File>, val list: Hls.Media)

/** 正式版的合成。合成後比清單寫的短很多＝中間有片段是壞的，不能當成完整的影片 */
fun mergeHls(p: HlsParts, out: File, ctl: Downloader.Control) {
    val got = HlsMerger.merge(p.init, p.segments, out, jumps = { p.list.segments[it].jump }, stopped = { ctl.stop != null })
    if (got < p.list.seconds * 0.95 - 2) throw HlsBad("HLS_SHORT")
}

/**
 * 下載切片影片（P4-2，docs/mobile/09 §6.8），再合成 MP4（P4-3，§6.9）。由 [Downloads] 呼叫（P4-4，§6.10）。
 *
 * - 先讀清單、檢查裡面每一個網址，全部通過才開始抓；有加密就停，不讀金鑰
 * - 同時抓 [PARALLEL] 段；每段下載完整才改成正式檔名，所以中斷後只補沒抓完的
 * - 少一段都不合成；合成好的檔放到 .part，之後跟一般 MP4 走一樣的驗證和存檔（[Finisher]）
 *
 * 暫停、取消、失敗的規則跟 [Downloader] 共用（[runJob]）。
 */
class HlsDownloader(
    private val net: NetFetcher,
    private val store: DownloadStore,
    private val freeBytes: () -> Long,
    private val merge: (HlsParts, File, Downloader.Control) -> Unit = ::mergeHls,
    /** 這支手機能不能播這種編碼（例如 video/av01） */
    private val canPlay: (String) -> Boolean = { true },
    private val retryWaitMs: List<Long> = listOf(2_000, 5_000, 15_000),
) {
    companion object {
        const val PARALLEL = 3                       // 使用者決定，2026-12-23
        const val MAX_LIST = 4 shl 20                // 清單最多 4 MB
        private const val MAX_DEPTH = 3
        private const val LIST_TIMEOUT_MS = 60_000L
        private const val GUESS_AFTER = 5            // 抓完幾段之後才估總大小
        private const val TS_PACKET = 188
        private val BOXES = setOf("ftyp", "styp", "moov", "moof", "sidx", "emsg", "prft")
        /** 這兩種比較像網站給了錯誤頁，可以重試；其他是影片本身不能下載 */
        private val MAYBE_LATER = setOf("HLS_NOT_PLAYLIST", "HLS_EMPTY")
    }

    private class Item(val file: File, val part: Hls.Part, val seconds: Double)

    fun run(id: String, ctl: Downloader.Control = Downloader.Control(), onProgress: (Long, Long?) -> Unit = { _, _ -> }): Downloader.Result? =
        runJob(store, id, ctl, { store.partFile(it).delete(); store.hlsDir(it).deleteRecursively() }) { download(it, ctl, onProgress) }

    private fun download(job: DownloadJob, ctl: Downloader.Control, onProgress: (Long, Long?) -> Unit) {
        val part = store.partFile(job)
        val dir = store.hlsDir(job)
        if (!part.exists()) {                        // 有 .part＝上次已經合成好
            val page = job.pageUrl ?: throw NetStop(StopReason.URL_EXPIRED, "NO_URL")
            val url = job.url ?: throw NetStop(StopReason.URL_EXPIRED, "NO_URL")
            val list = readList(page, url, ctl, started = dir.exists())
            (list.segments.map { it.part } + listOfNotNull(list.init)).map { it.url }.distinct().forEach { net.guard(page, it) }
            sameVideo(dir, list)

            val init = list.init?.let { Item(File(dir, "init" + HlsDownloadFiles.DONE), it, 0.0) }
            val segs = list.segments.mapIndexed { i, s -> Item(File(dir, "%05d".format(i) + HlsDownloadFiles.DONE), s.part, s.seconds) }
            if (init != null) {
                // 清單不一定寫編碼（xHamster 就沒寫）→ 先抓很小的開頭，播不了就不要下載幾百 MB
                Fetch(job.id, page, listOf(init), fmp4 = true, ctl).all()
                val mime = HlsMerger.videoMime(init.file)
                if (mime != null && !canPlay(mime)) throw NetStop(StopReason.CANT_PLAY, "NO_DECODER")
            }
            Fetch(job.id, page, listOfNotNull(init) + segs, fmp4 = init != null, ctl, onProgress).all()
            join(HlsParts(init?.file, segs.map { it.file }, list), dir, part, ctl)
        }
        dir.deleteRecursively()                      // 存檔時還要再放一份，先把片段的空間讓出來
        store.progress(job.id, part.length(), part.length(), null, null) ?: throw Gone()
    }

    /** 先合成到資料夾裡，完整了才改名成 .part */
    private fun join(parts: HlsParts, dir: File, part: File, ctl: Downloader.Control) {
        val out = File(dir, "merged.tmp")
        out.delete()
        try {
            merge(parts, out, ctl)
        } catch (e: Exception) {
            if (ctl.stop != null || e is NetStop) throw e
            if (e is HlsWriteFailed) { out.delete(); throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED") }      // 片段沒問題，留著
            if (e is HlsBad && e.unsupported) throw NetStop(StopReason.UNSUPPORTED, e.code)
            dir.deleteRecursively()                  // 合不起來：重試要從頭下載
            throw NetStop(StopReason.VERIFY_FAILED, (e as? HlsBad)?.code ?: "MERGE_FAILED")
        }
        if (ctl.stop != null) throw stopped()
        if (!out.renameTo(part)) throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED")
    }

    // ---------- 清單 ----------

    /** 給的是畫質總表就選最高畫質 */
    private fun readList(page: String, url: String, ctl: Downloader.Control, started: Boolean): Hls.Media {
        var at = url
        repeat(MAX_DEPTH) {
            val (text, base) = retrying(ctl) { fetchText(page, at, ctl, started) }
            if (!Hls.isMaster(text)) return Hls.parseMedia(text, base).also { usable(it.problem) }
            val m = Hls.parseMaster(text, base)
            usable(m.problem)
            val v = m.variants.maxWith(compareBy({ it.height }, { it.bw }))
            if (v.audio != null) throw NetStop(StopReason.UNSUPPORTED, "HLS_SEPARATE_AUDIO")      // 只抓畫面會沒聲音
            at = v.url
        }
        throw NetStop(StopReason.UNSUPPORTED, "HLS_TOO_DEEP")
    }

    private fun usable(problem: String?) {
        if (problem != null) throw NetStop(if (problem in MAYBE_LATER) StopReason.SERVER_REFUSED else StopReason.UNSUPPORTED, problem)
    }

    /** 內容和最後真正的網址（轉址後，相對網址要從那裡算） */
    private fun fetchText(page: String, url: String, ctl: Downloader.Control, started: Boolean): Pair<String, String> =
        net.open(page, url, timeoutMs = LIST_TIMEOUT_MS, onCall = ctl::attach).use { r ->
            if (r.code != 200) throw refused(r.code, started)
            val buf = ByteArray(MAX_LIST + 1)
            val n = r.body!!.byteStream().fill(buf)
            if (n > MAX_LIST) throw NetStop(StopReason.UNSUPPORTED, "HLS_LIST_TOO_BIG")
            String(buf, 0, n, Charsets.UTF_8) to r.request.url.toString()
        }

    /** 繼續下載時確認還是同一部：網址的簽章每次不同，所以比檔名、秒數、範圍。不一樣就從頭來 */
    private fun sameVideo(dir: File, list: Hls.Media) {
        val md = MessageDigest.getInstance("SHA-256")
        fun add(p: Hls.Part, more: String) = md.update("${p.url.substringBefore('?').substringAfterLast('/')}|${p.offset}|${p.length}|$more\n".toByteArray())
        list.init?.let { add(it, "init") }
        list.segments.forEach { add(it.part, "${it.seconds}") }
        val now = md.digest().joinToString("") { "%02x".format(it) }
        val f = File(dir, "list.id")
        if (runCatching { f.readText() }.getOrNull() == now) return
        dir.deleteRecursively()
        try { dir.mkdirs(); f.writeText(now) } catch (e: IOException) { throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED") }
    }

    // ---------- 片段 ----------

    private inner class Fetch(private val id: String, private val page: String, private val items: List<Item>, private val fmp4: Boolean,
                              private val ctl: Downloader.Control, private val onProgress: (Long, Long?) -> Unit = { _, _ -> }) {
        private val lock = Any()
        private val allSeconds = items.sumOf { it.seconds }
        private var bytes = 0L                       // 已經完整的片段
        private var seconds = 0.0
        private var count = 0

        fun all() {
            val (have, todo) = items.partition { it.file.exists() }
            have.forEach { bytes += it.file.length(); seconds += it.seconds; count++ }
            report()
            val next = AtomicInteger()
            val errors = ArrayList<Throwable>()
            (0 until minOf(PARALLEL, todo.size)).map { slot ->
                thread(name = "hls-$slot") {
                    try {
                        while (!ctl.over) {
                            val item = todo.getOrNull(next.getAndIncrement()) ?: break
                            retrying(ctl) { one(slot, item) }
                            synchronized(lock) { bytes += item.file.length(); seconds += item.seconds; count++; report() }
                        }
                    } catch (e: Throwable) {
                        synchronized(errors) { errors += e }
                        ctl.halt()                   // 少一段就不能用，其他的不用再抓
                    }
                }
            }.forEach { it.join() }
            errors.firstOrNull { it is Gone }?.let { throw it }
            // 第一個錯誤才是原因（後面的多半是被切斷）；但安全檢查擋下的一定要報出來
            val stops = errors.map(NetStop::of)
            // 內部位址那個雖然可以重試，也要排在一般網路錯誤前面：報成網路錯誤就會出現「改用舊方式」
            (stops.firstOrNull { !it.reason.retry } ?: stops.firstOrNull { it.reason == StopReason.PRIVATE_IP } ?: stops.firstOrNull())?.let { throw it }
            if (ctl.stop != null || items.any { !it.file.exists() }) throw stopped()
        }

        /** 記進度、看空間。清單沒有寫總大小，用「已抓的大小÷已抓的秒數」估 */
        private fun report() {
            val total = when {
                count == items.size -> bytes
                count < GUESS_AFTER || seconds <= 0 -> null
                else -> maxOf(bytes, (bytes * (allSeconds / seconds)).toLong())
            }
            store.progress(id, bytes, total, null, null) ?: throw Gone()
            onProgress(bytes, total)
            // 片段＋合成好的檔要同時放得下
            if (freeBytes() - (if (total != null) (total - bytes) + total else bytes) < Downloader.RESERVE) throw NetStop(StopReason.NO_SPACE, "LOW_SPACE")
        }

        private fun one(slot: Int, item: Item) {
            val p = item.part
            val ranged = p.offset >= 0
            val tmp = File(item.file.path + ".tmp")
            net.open(page, p.url, range = if (ranged) "bytes=${p.offset}-${p.offset + p.length - 1}" else null, onCall = { ctl.attachTo(slot, it) }).use { r ->
                if (r.code != if (ranged) 206 else 200) {
                    if (ranged && r.code == 200) throw NetStop(StopReason.SERVER_REFUSED, "NO_RANGE")     // 會把整個檔送來
                    throw refused(r.code, synchronized(lock) { bytes > 0 })
                }
                if (ranged) {
                    val cr = ContentRange.parse(r.header("Content-Range"))
                    if (cr == null || cr.start != p.offset || cr.end != p.offset + p.length - 1) throw NetStop(StopReason.SERVER_REFUSED, "BAD_RANGE")
                }
                val want = if (ranged) p.length else r.body!!.contentLength()
                val n = save(r.body!!.byteStream(), tmp, want)
                if (want >= 0 && n < want) throw NetStop(StopReason.NETWORK, "SHORT")
            }
            if (!tmp.renameTo(item.file)) throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED")
        }

        private fun save(input: java.io.InputStream, tmp: File, want: Long): Long {
            val before = synchronized(lock) { bytes }
            val buf = ByteArray(128 * 1024)
            var k = input.fill(buf, TS_PACKET + 1)
            if (!looksRight(buf, k)) throw NetStop(StopReason.SERVER_REFUSED, "BAD_SEGMENT")
            var n = 0L
            var mark = 0L
            FileOutputStream(tmp).use { out ->
                while (k >= 0) {
                    if (want >= 0 && n + k > want) throw NetStop(StopReason.SERVER_REFUSED, "BAD_SEGMENT")
                    if (before + n + k > DownloadPolicy.MAX_SIZE) throw NetStop(StopReason.BLOCKED, "TOO_BIG")
                    try { out.write(buf, 0, k) } catch (e: IOException) { throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED") }
                    n += k
                    if (n - mark >= Downloader.STEP) { mark = n; if (freeBytes() < Downloader.RESERVE) throw NetStop(StopReason.NO_SPACE, "LOW_SPACE") }
                    k = input.read(buf)
                }
                runCatching { out.fd.sync() }        // 改名之後就當成完整的，內容要先真的寫進去
            }
            return n
        }

        /** 擋掉「狀態 200 但內容是錯誤頁」 */
        private fun looksRight(b: ByteArray, n: Int): Boolean =
            if (fmp4) n >= 8 && String(b, 4, 4, Charsets.ISO_8859_1) in BOXES
            else n >= TS_PACKET && b[0] == 0x47.toByte() && (n == TS_PACKET || b[TS_PACKET] == 0x47.toByte())
    }

    // ---------- 共用 ----------

    private fun stopped() = NetStop(StopReason.NETWORK, "STOPPED")

    /** 之前抓得到、現在不給＝網址過期，要回網頁重新取得 */
    private fun refused(code: Int, started: Boolean) =
        if (started && code in Downloader.GONE) NetStop(StopReason.URL_EXPIRED, "HTTP_$code") else Probe.refused(code)

    /** 網路問題、內容不對，等一下再試；其他直接停 */
    private fun <T> retrying(ctl: Downloader.Control, f: () -> T): T {
        var fails = 0
        while (true) {
            if (ctl.over) throw stopped()
            try { return f() } catch (e: Exception) {
                val s = NetStop.of(e)
                if ((s.reason != StopReason.NETWORK && s.code != "BAD_SEGMENT") || ctl.over || fails >= retryWaitMs.size) throw s
                ctl.sleep(retryWaitMs[fails++])
            }
        }
    }

    private fun java.io.InputStream.fill(buf: ByteArray, want: Int = buf.size): Int {
        var n = 0
        while (n < want) { val k = read(buf, n, want - n); if (k < 0) break; n += k }
        return n
    }
}
