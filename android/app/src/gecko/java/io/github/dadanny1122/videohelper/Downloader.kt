package io.github.dadanny1122.videohelper

import okhttp3.Call
import okhttp3.Response
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile

/**
 * 下載一個工作到 .part，斷線會接著下載（P3-2b，docs/mobile/09 §6.3）。還沒有人呼叫，P3-3 的背景工作才會用。
 *
 * 下載完停在「驗證中」，由 [Finisher] 驗證後才存到 下載/VideoHelper。
 * run 會一直佔住執行緒到結束；暫停、取消、系統要求停止，從別的執行緒呼叫 [Control.stop]。
 */
class Downloader(
    private val net: NetFetcher,
    private val store: DownloadStore,
    private val freeBytes: () -> Long,
    private val retryWaitMs: List<Long> = listOf(2_000, 5_000, 15_000),
) {
    companion object {
        const val RESERVE = 500L shl 20          // 手機至少留 500 MB
        const val STEP = 1L shl 20               // 每 1 MB 記一次進度、看一次剩餘空間
        private const val MAX_RESTARTS = 2       // 檔案一直變就不要一直重來
        internal val GONE = setOf(401, 403, 404, 410)
    }

    enum class Stop { PAUSE, SYSTEM, CANCEL }

    /** 一次下載用一個。stop 會馬上切斷連線，不用等讀取逾時 */
    class Control {
        private val lock = Object()
        private val calls = HashMap<Int, Call>()      // 切片影片會同時有好幾個連線（P4-2），一個位置一個
        private var halted = false
        @Volatile var stop: Stop? = null
            private set

        fun stop(s: Stop) = synchronized(lock) {
            if (stop == null || s == Stop.CANCEL) stop = s
            calls.values.forEach(Call::cancel)
            lock.notifyAll()
        }

        internal fun attach(c: Call) = attachTo(0, c)
        internal fun attachTo(slot: Int, c: Call) = synchronized(lock) { calls[slot] = c; if (stop != null || halted) c.cancel() }

        /** 同時下載的其中一個失敗了：其他的也馬上停（跟使用者、系統叫停不一樣，不改 [stop]） */
        internal fun halt() = synchronized(lock) { halted = true; calls.values.forEach(Call::cancel); lock.notifyAll() }
        internal val over: Boolean get() = synchronized(lock) { stop != null || halted }

        internal fun sleep(ms: Long) = synchronized(lock) {
            val end = System.nanoTime() + ms * 1_000_000
            while (stop == null && !halted) {
                val left = (end - System.nanoTime()) / 1_000_000
                if (left <= 0) break
                lock.wait(left)
            }
        }
    }

    /** state＝null：工作已經不在（取消）。code 只有代碼，可以寫進安全紀錄 */
    data class Result(val state: JobState?, val reason: StopReason = StopReason.NONE, val code: String = "")

    /** 續傳時發現伺服器上的檔案跟原本不一樣（或不支援續傳）→ 從頭下載 */
    private class Changed : IOException("changed")
    /** 只接受「等待」或「已中斷」的工作，其他回 null */
    fun run(id: String, ctl: Control = Control(), onProgress: (Long, Long?) -> Unit = { _, _ -> }): Result? =
        runJob(store, id, ctl, { store.partFile(it).delete() }) { job ->
            val part = store.partFile(job)
            part.parentFile?.mkdirs()
            loop(id, part, ctl, onProgress)
        }

    /** 下載到完整為止；斷線等一下再接，連續幾次都沒有進展才放棄 */
    private fun loop(id: String, part: File, ctl: Control, onProgress: (Long, Long?) -> Unit) {
        var fails = 0
        var restarts = 0
        while (true) {
            if (ctl.stop != null) throw NetStop(StopReason.NETWORK, "STOPPED")
            val before = part.length()
            try {
                attempt(id, part, ctl, onProgress)
                return
            } catch (e: Gone) {
                throw e
            } catch (e: Changed) {
                if (++restarts > MAX_RESTARTS) throw NetStop(StopReason.SERVER_REFUSED, "FILE_CHANGED")
                part.delete()
            } catch (e: Exception) {
                val s = NetStop.of(e)
                if (s.reason != StopReason.NETWORK || ctl.stop != null) throw s
                if (part.length() - before >= STEP) fails = 0
                if (fails >= retryWaitMs.size) throw s
                ctl.sleep(retryWaitMs[fails++])
            }
        }
    }

    private fun attempt(id: String, part: File, ctl: Control, onProgress: (Long, Long?) -> Unit) {
        val job = store.get(id) ?: throw Gone()
        val page = job.pageUrl ?: throw NetStop(StopReason.URL_EXPIRED, "NO_URL")
        val url = job.url ?: throw NetStop(StopReason.URL_EXPIRED, "NO_URL")
        val have = part.length()

        if (have == 0L) {
            val i = Probe.run(net, page, url, ctl::attach)
            needSpace(i.total, 0)
            store.progress(id, 0, i.total, i.etag, i.lastModified) ?: throw Gone()
            net.open(page, url, onCall = ctl::attach).use { r ->
                if (r.code != 200) throw if (r.code == 206) Changed() else Probe.refused(r.code)
                val len = r.body!!.contentLength()
                if (i.total != null && len >= 0 && len != i.total) throw Changed()
                copy(id, r, part, 0, i.total, i.etag, i.lastModified, onProgress)
            }
            return
        }

        // 續傳：一定要知道總大小，才能確認是同一個檔案
        val total = job.total ?: throw Changed()
        if (have == total) return
        if (have > total) throw Changed()
        needSpace(total, have)
        // If-Range 只能用強 ETag；沒有就用 Last-Modified
        val check = job.etag?.takeIf { !it.startsWith("W/") } ?: job.lastModified
        net.open(page, url, range = "bytes=$have-", ifRange = check, onCall = ctl::attach).use { r ->
            if (r.code in GONE) throw NetStop(StopReason.URL_EXPIRED, "HTTP_${r.code}")      // 之前下載過、現在不給 → 網址過期
            if (r.code == 200 || r.code == 416) throw Changed()
            if (r.code != 206) throw Probe.refused(r.code)
            val cr = ContentRange.parse(r.header("Content-Range"))
            fun differs(old: String?, new: String?) = old != null && new != null && old != new
            if (cr == null || cr.start != have || cr.total != total ||
                differs(job.etag, r.header("ETag")) || differs(job.lastModified, r.header("Last-Modified"))) throw Changed()
            copy(id, r, part, have, total, job.etag, job.lastModified, onProgress)
        }
    }

    private fun copy(id: String, r: Response, part: File, from: Long, total: Long?, etag: String?, lm: String?, onProgress: (Long, Long?) -> Unit) {
        val input = r.body!!.byteStream()
        var n = from
        var mark = from
        fun save() {
            store.progress(id, n, total, etag, lm) ?: throw Gone()
            onProgress(n, total)
            mark = n
        }
        RandomAccessFile(part, "rw").use { out ->
            out.setLength(from); out.seek(from)
            val buf = ByteArray(128 * 1024)
            // 開頭先湊滿 8 個位元組再確認一次：探測時給影片、真的下載時給錯誤頁也擋得住
            var k = if (from == 0L) input.readNBytesCompat(buf, 8) else 0
            if (from == 0L && !Probe.isMp4(buf.copyOf(k))) throw NetStop(StopReason.FAKE_FILE, "NOT_MP4")
            while (k >= 0) {
                if (n + k > (total ?: DownloadPolicy.MAX_SIZE)) throw NetStop(StopReason.BLOCKED, if (total == null) "TOO_BIG" else "TOO_MUCH_DATA")
                try { out.write(buf, 0, k) } catch (e: IOException) { throw NetStop(StopReason.NO_SPACE, "WRITE_FAILED") }
                n += k
                if (n - mark >= STEP) { save(); needSpace(total, n) }
                k = input.read(buf)
            }
            runCatching { out.fd.sync() }
        }
        save()
        if (total != null && n < total) throw NetStop(StopReason.NETWORK, "SHORT")
        if (n < DownloadGate.MIN_BYTES) throw NetStop(StopReason.FAKE_FILE, "TOO_SMALL")
        if (total == null) store.progress(id, n, n, etag, lm)          // 伺服器沒說大小：下載完就知道了（存檔中斷後才不會重新下載）
    }

    /** 還要下載的＋存檔時要多放一份的，放得下才繼續（使用者決定，2026-12-20）。不知道總大小時，以已下載的量算 */
    private fun needSpace(total: Long?, have: Long) {
        val more = if (total != null) (total - have) + total else have
        if (freeBytes() - more < RESERVE) throw NetStop(StopReason.NO_SPACE, "LOW_SPACE")
    }

    /** 讀滿 want 個位元組，或讀到結尾為止（InputStream.readNBytes 要 Android 13） */
    private fun java.io.InputStream.readNBytesCompat(buf: ByteArray, want: Int): Int {
        var n = 0
        while (n < want) { val k = read(buf, n, want - n); if (k < 0) break; n += k }
        return n
    }
}

/** 工作在別的地方被取消了 */
internal class Gone : IOException("gone")

/**
 * 一個下載工作從開始到停下來的規則，一般 MP4（[Downloader]）和切片影片（[HlsDownloader]）共用。
 * work 正常結束＝下載完，進「驗證中」；discard＝刪掉已下載的內容（取消、不能重試時）。
 */
internal fun runJob(store: DownloadStore, id: String, ctl: Downloader.Control, discard: (DownloadJob) -> Unit, work: (DownloadJob) -> Unit): Downloader.Result? {
    val job = store.move(id, JobState.RUNNING) ?: return null
    val end = try {
        work(job)
        Downloader.Result(JobState.VERIFYING)
    } catch (e: Gone) {
        Downloader.Result(null)
    } catch (e: Exception) {
        val s = NetStop.of(e)
        Downloader.Result(JobState.FAILED, s.reason, s.code)
    }
    // 使用者或系統叫停時，連線被切斷會變成各種錯誤 → 以叫停的原因為準；但安全檢查擋下的照樣算擋下
    val r = when {
        end.state == null || ctl.stop == Downloader.Stop.CANCEL -> Downloader.Result(null)
        end.state == JobState.VERIFYING || !end.reason.retry || end.reason == StopReason.PRIVATE_IP -> end
        ctl.stop == Downloader.Stop.PAUSE -> Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED)
        ctl.stop == Downloader.Stop.SYSTEM -> Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
        else -> end
    }
    if (r.state == null) { store.cancel(id); discard(job); return r }
    if (!r.reason.retry) discard(job)                    // 不能重試的（假檔、被擋）不留內容
    if (store.move(id, r.state, r.reason) == null) { discard(job); return Downloader.Result(null) }
    return r
}
