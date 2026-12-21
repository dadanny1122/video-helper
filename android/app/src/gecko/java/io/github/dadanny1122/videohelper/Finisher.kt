package io.github.dadanny1122.videohelper

import java.io.EOFException
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.io.RandomAccessFile
import java.security.MessageDigest

/** MP4 的最外層結構（P3-4）：一定要有檔頭、目錄（moov）、影音資料（mdat），而且資料沒有被截斷 */
object Mp4Check {
    /** 沒問題回 null，不然回代碼 */
    fun problem(f: File): String? = try {
        RandomAccessFile(f, "r").use { walk(it, it.length()) }
    } catch (e: EOFException) { "MP4_TRUNCATED" }

    private fun walk(r: RandomAccessFile, len: Long): String? {
        val seen = HashSet<String>()
        var at = 0L
        while (at + 8 <= len) {
            r.seek(at)
            var size = r.readInt().toLong() and 0xffffffffL
            val type = ByteArray(4).also(r::readFully).toString(Charsets.ISO_8859_1)
            var head = 8L
            if (size == 1L) { size = r.readLong(); head = 16 }        // 超過 4 GB 的用 64 位元長度
            if (size == 0L) size = len - at                           // 0＝一直到檔案結尾
            if (at == 0L && type != "ftyp") return "NOT_MP4"
            if (size < head) break                                    // 後面是垃圾：前面該有的都有就算了
            if (size > len - at) { if ("moov" in seen && "mdat" in seen) break else return "MP4_TRUNCATED" }
            seen += type
            at += size
        }
        return if ("ftyp" !in seen) "NOT_MP4" else if ("moov" !in seen) "NO_MOOV" else if ("mdat" !in seen) "NO_DATA" else null
    }
}

/** 播放器看到的內容（正式版用 Android 的 MediaExtractor） */
data class MediaInfo(val video: Boolean, val durationUs: Long, val width: Int = 0, val height: Int = 0)

/** 「下載/VideoHelper」。新檔先是隱藏的（pending），publish 之後使用者才看得到 */
interface Shelf {
    enum class State { GONE, PENDING, PUBLISHED }
    fun create(name: String): String
    fun open(uri: String): OutputStream
    fun publish(uri: String)
    fun state(uri: String): State
    fun remove(uri: String)
    /** 這次存檔結束（不管成功失敗） */
    fun done(uri: String)
}

/**
 * 下載完的 .part → 驗證 → 存到「下載/VideoHelper」（P3-4，docs/mobile/09 §6.5）。
 * 順序：驗證 → 建隱藏的檔 → 資料庫記下位置 → 複製 → 記下 SHA-256 → 公開 → 完成 → 刪 .part。
 * 哪一步被砍都能接回來：公開前被砍，使用者看不到半成品；公開後才被砍，重來時認得出來，不會存兩份。
 */
class Finisher(
    private val store: DownloadStore,
    private val shelf: Shelf,
    private val freeBytes: () -> Long,
    private val media: (File) -> MediaInfo?,
) {
    /** 只處理「驗證中」的工作；暫停在這裡不理會（很快就做完） */
    fun finish(id: String, ctl: Downloader.Control): Downloader.Result {
        val job = store.get(id)?.takeIf { it.state == JobState.VERIFYING } ?: return Downloader.Result(null)
        val part = store.partFile(job)
        val r = try {
            // 實際解析度寫進紀錄（網站標的畫質常不準，例如標 240p 實際 320x180）
            Downloader.Result(JobState.DONE, StopReason.NONE, save(job, part, ctl))
        } catch (e: Stopped) {
            if (ctl.stop == Downloader.Stop.CANCEL) Downloader.Result(null)
            else Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
        } catch (e: NetStop) {
            Downloader.Result(JobState.FAILED, e.reason, e.code)
        } catch (e: Exception) {
            Downloader.Result(JobState.FAILED, StopReason.SAVE_FAILED, e.javaClass.simpleName.take(40))
        }
        if (r.state == null) { store.cancel(id); return r }
        if (r.reason == StopReason.VERIFY_FAILED) part.delete()        // 壞的檔接著下載也沒用：重試要從頭
        if (store.move(id, r.state, r.reason) == null) return Downloader.Result(null)
        if (r.state == JobState.DONE) part.delete()
        return r
    }

    private class Stopped : IOException("stopped")

    private fun stopIfAsked(ctl: Downloader.Control) {
        if (ctl.stop == Downloader.Stop.CANCEL || ctl.stop == Downloader.Stop.SYSTEM) throw Stopped()
    }

    /** 回傳實際解析度（例如「854x480」），不知道回空字串 */
    private fun save(job: DownloadJob, part: File, ctl: Downloader.Control): String {
        job.savedUri?.let { old ->
            when (shelf.state(old)) {
                Shelf.State.PUBLISHED -> if (job.sha256 != null) return ""     // 上次已經存好，只差沒記成完成
                Shelf.State.PENDING -> shelf.remove(old)
                Shelf.State.GONE -> {}
            }
        }
        val m = verify(job, part)
        stopIfAsked(ctl)
        if (freeBytes() - part.length() < Downloader.RESERVE) throw NetStop(StopReason.NO_SPACE, "LOW_SPACE")
        val uri = shelf.create(job.name)
        var ok = false
        try {
            store.saved(job.id, uri, null) ?: throw Stopped()
            val sha = copy(part, uri, ctl)
            store.saved(job.id, uri, sha) ?: throw Stopped()
            stopIfAsked(ctl)
            shelf.publish(uri)
            ok = true
        } finally {
            if (!ok) runCatching { shelf.remove(uri) }
            shelf.done(uri)
        }
        return if (m.width > 0 && m.height > 0) "${m.width}x${m.height}" else ""
    }

    private fun verify(job: DownloadJob, part: File): MediaInfo {
        fun bad(code: String): Nothing = throw NetStop(StopReason.VERIFY_FAILED, code)
        if (!part.exists() || (job.total != null && part.length() != job.total)) bad("SIZE")
        Mp4Check.problem(part)?.let { bad(it) }
        val m = runCatching { media(part) }.getOrNull() ?: bad("UNREADABLE")
        if (!m.video) bad("NO_VIDEO")
        if (m.durationUs <= 0) bad("NO_DURATION")
        return m
    }

    private fun copy(part: File, uri: String, ctl: Downloader.Control): String {
        val md = MessageDigest.getInstance("SHA-256")
        var n = 0L
        part.inputStream().use { input ->
            shelf.open(uri).use { out ->
                val buf = ByteArray(256 * 1024)
                while (true) {
                    stopIfAsked(ctl)
                    val k = input.read(buf); if (k < 0) break
                    out.write(buf, 0, k); md.update(buf, 0, k); n += k
                }
            }
        }
        if (n != part.length()) throw IOException("short copy")
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}

/** 下載完接著驗證、存檔，合成一個工作 */
fun thenFinish(download: JobRunner, f: Finisher): JobRunner = { id, ctl, onProgress ->
    val r = download(id, ctl, onProgress)
    if (r?.state == JobState.VERIFYING) f.finish(id, ctl) else r
}
