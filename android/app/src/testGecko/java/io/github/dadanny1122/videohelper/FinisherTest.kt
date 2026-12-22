package io.github.dadanny1122.videohelper

import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.nio.ByteBuffer
import java.nio.file.Files
import java.security.MessageDigest

/** P3-4：驗證、存檔、每一步被砍都能接回來。真的 MediaStore／MediaExtractor 由模擬器測試涵蓋 */
class FinisherTest {
    private class MemTable : JobTable {
        val m = LinkedHashMap<String, DownloadJob>()
        override fun all() = m.values.toList()
        override fun get(id: String) = m[id]
        override fun put(job: DownloadJob) { m[job.id] = job }
        override fun delete(id: String) { m.remove(id) }
    }
    private class Killed : Error("程序被砍")

    /** 記憶體裡的「下載」資料夾；killAt：執行到那一步就當作程序被砍 */
    private inner class MemShelf : Shelf {
        val files = LinkedHashMap<String, ByteArray>(); val shown = HashSet<String>(); var killAt = ""; var failAt = ""; var n = 0; var onWrite: () -> Unit = {}
        private fun at(s: String) { if (killAt == s) throw Killed(); if (failAt == s) throw IOException(s) }
        override fun create(name: String): String { at("create"); return "uri${++n}".also { files[it] = ByteArray(0) } }
        override fun open(uri: String): OutputStream = object : ByteArrayOutputStream() {
            override fun write(b: ByteArray, off: Int, len: Int) { onWrite(); at("write"); super.write(b, off, len) }
            override fun close() { files[uri] = toByteArray() }
        }
        override fun publish(uri: String) { at("publish"); shown += uri; at("published") }
        override fun state(uri: String) = if (uri !in files) Shelf.State.GONE else if (uri in shown) Shelf.State.PUBLISHED else Shelf.State.PENDING
        override fun remove(uri: String) { if (killAt == "") files -= uri }        // 程序都被砍了，不會有人收拾
        override fun done(uri: String) {}
    }

    private val dir: File = Files.createTempDirectory("vhfin").toFile()
    private val store = DownloadStore(MemTable(), dir)
    private val shelf = MemShelf()
    private val id = "c".repeat(32)
    private val part get() = File(dir, "$id.part")
    private var info: MediaInfo? = MediaInfo(true, 1_000_000)
    private var free = 10L shl 30
    private val good = File(System.getProperty("user.dir"), "src/geckoDebug/assets/vhtest/video.mp4").readBytes()
    private fun fin() = Finisher(store, shelf, { free }) { info }
    private fun finish(c: Downloader.Control = Downloader.Control()) = fin().finish(id, c)

    private fun ready(d: ByteArray = good, total: Long? = d.size.toLong()) {
        store.cancel(id); part.parentFile!!.mkdirs()
        store.create(DownloadPolicy.Request(id, 1, "https://p/", "https://u/", "a.mp4", null, "h"), "s")
        store.move(id, JobState.RUNNING); store.progress(id, 0, total, null, null); part.writeBytes(d); store.move(id, JobState.VERIFYING)
    }
    /** 重新啟動：中斷 → 排隊 → 又回到驗證中（.part 是完整的，不會重新下載） */
    private fun restart() { shelf.killAt = ""; store.recover(); store.move(id, JobState.QUEUED); store.move(id, JobState.RUNNING); store.move(id, JobState.VERIFYING) }
    private fun bad(code: String) {
        assertEquals(Downloader.Result(JobState.FAILED, StopReason.VERIFY_FAILED, code), finish())
        assertFalse(part.exists()); assertTrue(shelf.files.isEmpty())
    }
    private fun box(type: String, size: Int = 16) = ByteBuffer.allocate(size).putInt(size).put(type.toByteArray()).array()

    @Before fun up() = ready()
    @After fun clean() { dir.deleteRecursively() }

    @Test fun savesAndRecords() {
        assertEquals(Downloader.Result(JobState.DONE), finish())
        val j = store.get(id)!!
        assertEquals(JobState.DONE, j.state); assertNull(j.url); assertEquals("uri1", j.savedUri)
        assertEquals(MessageDigest.getInstance("SHA-256").digest(good).joinToString("") { "%02x".format(it) }, j.sha256)
        assertArrayEquals(good, shelf.files["uri1"]); assertTrue("uri1" in shelf.shown); assertFalse(part.exists())
    }

    // ---------- 驗證 ----------
    @Test fun wrongSize() { ready(total = good.size + 1L); bad("SIZE") }
    @Test fun missingPart() { part.delete(); bad("SIZE") }
    @Test fun truncatedWithoutKnownSize() { ready(good.copyOf(good.size - 500), total = null); bad("MP4_TRUNCATED") }
    @Test fun audioOnly() { info = MediaInfo(false, 1_000_000); bad("NO_VIDEO") }
    @Test fun zeroDuration() { info = MediaInfo(true, 0); bad("NO_DURATION") }
    @Test fun playerCannotRead() { info = null; bad("UNREADABLE") }

    @Test fun mp4Structure() {
        fun p(vararg b: ByteArray) = File(dir, "x").run { writeBytes(b.fold(ByteArray(0)) { a, c -> a + c }); Mp4Check.problem(this) }
        val f = box("ftyp"); val m = box("moov"); val d = box("mdat")
        assertNull(p(f, m, d)); assertNull(p(f, d, box("free"), m))
        assertEquals("NO_MOOV", p(f, d)); assertEquals("NO_DATA", p(f, m)); assertEquals("NOT_MP4", p(m, f, d)); assertEquals("NOT_MP4", p())
        assertEquals("NOT_MP4", p("<html>not found</html>".toByteArray()))
        assertEquals("MP4_TRUNCATED", p(f, m, d.copyOf(12)))
        assertNull(p(f, m, ByteBuffer.allocate(24).putInt(0).put("mdat".toByteArray()).array()))                  // 長度 0＝到結尾
        assertNull(p(f, m, ByteBuffer.allocate(32).putInt(1).put("mdat".toByteArray()).putLong(32).array()))      // 64 位元長度
        assertEquals("MP4_TRUNCATED", p(f, m, ByteBuffer.allocate(32).putInt(1).put("mdat".toByteArray()).putLong(1L shl 40).array()))
        assertEquals("NO_DATA", p(f, m, ByteBuffer.allocate(32).putInt(1).put("mdat".toByteArray()).putLong(-5).array()))
        assertNull(p(f, m, d, ByteArray(20)))                                                                     // 尾巴多幾個 0 沒關係
    }

    // ---------- 存檔失敗 ----------
    @Test fun saveErrorKeepsPartAndLeavesNothing() {
        for (s in listOf("create", "write", "publish")) {
            ready(); shelf.failAt = s
            val r = finish()
            assertEquals(s, StopReason.SAVE_FAILED, r.reason); assertTrue(s, part.exists()); assertTrue(s, shelf.files.isEmpty())
            shelf.failAt = ""; store.move(id, JobState.QUEUED); store.move(id, JobState.RUNNING); store.move(id, JobState.VERIFYING)
            assertEquals(s, JobState.DONE, finish().state); shelf.files.clear(); shelf.shown.clear()
        }
    }

    @Test fun noSpaceKeepsPart() {
        free = Downloader.RESERVE + good.size - 1
        assertEquals(StopReason.NO_SPACE, finish().reason); assertTrue(part.exists()); assertTrue(shelf.files.isEmpty())
    }

    // ---------- 中途被砍 ----------
    @Test fun killedAnywhereEndsWithExactlyOneFile() {
        for (s in listOf("create", "write", "publish", "published")) {
            ready(); shelf.killAt = s
            assertTrue(s, runCatching { finish() }.exceptionOrNull() is Killed)
            if (s != "published") assertTrue(s, shelf.shown.isEmpty())                  // 使用者看不到半成品
            restart()
            assertEquals(s, JobState.DONE, finish().state)
            assertEquals(s, 1, shelf.files.size); assertArrayEquals(s, good, shelf.files.values.single()); assertEquals(shelf.files.keys, shelf.shown)
            assertEquals(shelf.files.keys.single(), store.get(id)!!.savedUri); assertEquals(64, store.get(id)!!.sha256!!.length)
            shelf.files.clear(); shelf.shown.clear()
        }
    }

    @Test fun userDeletedSavedFileBeforeRestart() {
        shelf.killAt = "published"; runCatching { finish() }; shelf.files.clear(); shelf.shown.clear(); restart()
        assertEquals(JobState.DONE, finish().state); assertEquals(1, shelf.shown.size)
    }

    // ---------- 叫停 ----------
    @Test fun cancelWhileSaving() {
        val c = Downloader.Control(); shelf.onWrite = { c.stop(Downloader.Stop.CANCEL) }
        assertNull(finish(c).state); assertNull(store.get(id)); assertFalse(part.exists()); assertTrue(shelf.files.isEmpty())
    }

    @Test fun systemStopWhileSavingResumesWithoutDownload() {
        val c = Downloader.Control(); shelf.onWrite = { c.stop(Downloader.Stop.SYSTEM) }
        assertEquals(Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED), finish(c))
        assertTrue(part.exists()); assertTrue(shelf.files.isEmpty())
        shelf.onWrite = {}; restart(); assertEquals(JobState.DONE, finish().state)
    }

    @Test fun pauseWhileSavingJustFinishes() {
        val c = Downloader.Control(); shelf.onWrite = { c.stop(Downloader.Stop.PAUSE) }
        assertEquals(JobState.DONE, finish(c).state)
    }

    @Test fun onlyRunsAfterDownloadCompletes() {
        fun run(r: Downloader.Result?) = thenFinish({ _, _, _ -> r }, fin())(id, Downloader.Control()) { _, _ -> }
        assertNull(run(null)); val paused = Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED); assertEquals(paused, run(paused))
        assertTrue(shelf.files.isEmpty()); assertEquals(JobState.DONE, run(Downloader.Result(JobState.VERIFYING))!!.state)
        assertNull(finish().state)                         // 已經完成的不會再存一次
        assertEquals(1, shelf.files.size)
    }

    @Test fun recordsRealResolution() {         // P3-6：網站標的畫質常不準 → 完成時記下實際解析度
        info = MediaInfo(true, 1_000_000, 854, 480)
        assertEquals(Downloader.Result(JobState.DONE, StopReason.NONE, "854x480"), finish())
    }
}
