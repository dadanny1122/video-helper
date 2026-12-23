package io.github.dadanny1122.videohelper

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/** P3-1b：下載工作的狀態規則、重啟恢復、7 天清理、網址不外流（SQLite 本身由模擬器測試涵蓋） */
class DownloadStoreTest {
    private class MemTable : JobTable {
        val m = LinkedHashMap<String, DownloadJob>()
        override fun all() = m.values.toList()
        override fun get(id: String) = m[id]
        override fun put(job: DownloadJob) { m[job.id] = job }
        override fun delete(id: String) { m.remove(id) }
    }

    private val dir: File = Files.createTempDirectory("vhparts").toFile()
    private val table = MemTable()
    private var t = 1_000_000L
    private val store = DownloadStore(table, dir) { t }
    private val url = "https://ev.phncdn.com/v.mp4?token=SECRET&ip=1.2.3.4"
    private val page = "https://www.pornhub.com/view_video.php?viewkey=PAGEKEY"

    @After fun clean() { dir.deleteRecursively() }

    private fun id(n: Int) = n.toString(16).padStart(32, '0')
    private fun add(n: Int) = store.create(DownloadPolicy.Request(id(n), 1, page, url, "影片 $n.mp4", 9000, "ev.phncdn.com"), "Pornhub")!!
    private fun part(n: Int, size: Int) = File(dir, "${id(n)}.part").apply { writeBytes(ByteArray(size)) }
    private fun job(s: JobState, r: StopReason = StopReason.NONE) = add(99).copy(state = s, reason = r).also { table.delete(id(99)) }
    private fun needsReason(s: JobState) = s == JobState.PAUSED || s == JobState.INTERRUPTED || s == JobState.FAILED

    @Test fun everyTransition() {
        val allowed = setOf(
            "queued>running", "queued>paused", "queued>failed", "queued>interrupted",
            "running>verifying", "running>paused", "running>interrupted", "running>failed",
            "verifying>done", "verifying>interrupted", "verifying>failed",
            "paused>queued", "interrupted>queued", "interrupted>running", "failed>queued")
        for (a in JobState.entries) for (b in JobState.entries) {
            val from = job(a, if (needsReason(a)) StopReason.NETWORK else StopReason.NONE)
            val r = JobRules.move(from, b, if (needsReason(b)) StopReason.NETWORK else StopReason.NONE, 5)
            assertEquals("${a.code}>${b.code}", "${a.code}>${b.code}" in allowed, r != null)
        }
    }

    @Test fun reasonRequiredOnlyWhenStopped() {
        assertNull(JobRules.move(job(JobState.RUNNING), JobState.FAILED, StopReason.NONE, 5))
        assertNull(JobRules.move(job(JobState.QUEUED), JobState.RUNNING, StopReason.NETWORK, 5))
    }

    @Test fun blockedCannotRetryOrFallback() {
        for (r in StopReason.entries.filter { it != StopReason.NONE }) {
            val blocked = r == StopReason.BLOCKED || r == StopReason.FAKE_FILE || r == StopReason.UNSUPPORTED || r == StopReason.CANT_PLAY
            assertEquals(r.code, !blocked, JobRules.canMove(job(JobState.FAILED, r), JobState.QUEUED))
            assertEquals(r.code, r == StopReason.NETWORK || r == StopReason.SERVER_REFUSED, r.fallback)
        }
    }

    @Test fun codesRoundTrip() {
        JobState.entries.forEach { assertEquals(it, JobState.of(it.code)) }
        StopReason.entries.forEach { assertEquals(it, StopReason.of(it.code)) }
        assertNull(JobState.of("x"))
    }

    @Test fun createRejectsBadOrDuplicateId() {
        add(1)
        assertNull(store.create(DownloadPolicy.Request(id(1), 1, page, url, "a", null, "h"), "s"))
        assertNull(store.create(DownloadPolicy.Request("../../etc/passwd", 1, page, url, "a", null, "h"), "s"))
        assertEquals(1, store.all().size)
    }

    @Test fun doneClearsUrls() {
        add(1)
        store.move(id(1), JobState.RUNNING); store.move(id(1), JobState.VERIFYING)
        assertEquals(url, store.get(id(1))!!.url)
        val d = store.move(id(1), JobState.DONE)!!
        assertNull(d.url); assertNull(d.pageUrl)
        assertNull(store.move(id(1), JobState.RUNNING))
        assertEquals(JobState.DONE, store.get(id(1))!!.state)
    }

    @Test fun progressOnlyWhileRunning() {
        add(1)
        assertNull(store.progress(id(1), 10, 9000, null, null))
        store.move(id(1), JobState.RUNNING)
        assertEquals(10L, store.progress(id(1), 10, 9000, "\"e\"", "lm")!!.bytes)
        assertNull(store.progress(id(1), -1, 9000, null, null))
        assertNull(store.progress(id(1), 9001, 9000, null, null))
        assertEquals("\"e\"", store.get(id(1))!!.etag)
    }

    @Test fun cancelDeletesRowAndPart() {
        add(1); val f = part(1, 10)
        assertTrue(store.cancel(id(1)))
        assertNull(store.get(id(1))); assertFalse(f.exists()); assertFalse(store.cancel(id(1)))
    }

    @Test fun restartMarksInterruptedAndUsesRealPartSize() {
        (1..4).forEach(::add)
        listOf(1, 2, 3).forEach { store.move(id(it), JobState.RUNNING) }
        store.progress(id(1), 100, 9000, null, null)
        store.move(id(2), JobState.VERIFYING)
        store.move(id(3), JobState.PAUSED, StopReason.USER_PAUSED)
        val f = part(1, 5000); part(3, 7)
        DownloadStore(table, dir) { t }.recover()
        val a = table.get(id(1))!!
        assertEquals(JobState.INTERRUPTED, a.state); assertEquals(StopReason.PROCESS_DIED, a.reason)
        assertEquals(5000L, a.bytes); assertEquals(url, a.url); assertTrue(f.exists())
        assertEquals(JobState.INTERRUPTED, table.get(id(2))!!.state); assertEquals(0L, table.get(id(2))!!.bytes)   // .part 不見了 → 0
        assertEquals(JobState.PAUSED, table.get(id(3))!!.state); assertTrue(File(dir, "${id(3)}.part").exists())
        assertEquals(JobState.QUEUED, table.get(id(4))!!.state)
        assertNotNull(store.move(id(1), JobState.QUEUED))       // 可以重試
        val s2 = DownloadStore(table, dir) { t }
        store.move(id(1), JobState.RUNNING); s2.recover(); assertEquals(listOf(id(1)), s2.cutAtStart)
    }

    @Test fun sevenDayCleanup() {
        (1..5).forEach(::add)
        store.move(id(4), JobState.PAUSED, StopReason.USER_PAUSED)
        store.move(id(1), JobState.FAILED, StopReason.NETWORK)
        store.move(id(2), JobState.RUNNING); store.move(id(2), JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
        store.move(id(3), JobState.RUNNING); store.move(id(3), JobState.VERIFYING); store.move(id(3), JobState.DONE)
        val f1 = part(1, 1); val f2 = part(2, 1)
        t += JobRules.KEEP_MS; store.recover()
        assertEquals(5, store.all().size); assertTrue(f1.exists() && f2.exists())      // 剛好 7 天：還在
        t += 1; store.recover()
        assertEquals(listOf(id(5)), store.all().map { it.id })                         // 超過：停下來的、完成的清掉；還在排隊的留著
        assertFalse(f1.exists() || f2.exists())
    }

    /** P5-5：退回舊程式時，新版留下的資料表能不能照用 */
    @Test fun newerTableUsableOnlyIfWeCanStillWrite() {
        val ours = JobColumns.NAMES.map { JobColumns.Col(it, it == "id", false) }
        fun extra(notNull: Boolean, default: Boolean) = ours + JobColumns.Col("future", notNull, default)
        assertTrue(JobColumns.usable(ours)); assertTrue(JobColumns.usable(extra(false, false))); assertTrue(JobColumns.usable(extra(true, true)))
        assertFalse(JobColumns.usable(extra(true, false)))              // 一定要填的新欄位：舊程式不會填，寫不進去
        assertFalse(JobColumns.usable(ours.drop(1))); assertFalse(JobColumns.usable(emptyList()))
    }

    @Test fun orphanPartsRemovedOtherFilesKept() {
        val orphan = part(7, 3); val other = File(dir, "note.txt").apply { writeText("x") }
        store.recover()
        assertFalse(orphan.exists()); assertTrue(other.exists())
    }

    /** P4-2：切片影片的片段資料夾 */
    @Test fun hlsFolders() {
        fun dir(n: Int, vararg files: String) = File(dir, "${id(n)}.hls").apply { mkdirs(); files.forEach { File(this, it).writeBytes(ByteArray(10)) } }
        (1..3).forEach(::add)
        val a = dir(1, "00000.seg", "00001.seg", "00002.seg.tmp", "list.id"); val b = dir(2, "00000.seg"); val orphan = dir(7, "00000.seg")
        store.move(id(1), JobState.RUNNING)
        store.recover()
        assertEquals(20L, table.get(id(1))!!.bytes)                                 // 只算下載完整的
        assertTrue(a.exists() && b.exists()); assertFalse(orphan.exists())
        store.cancel(id(2)); assertFalse(b.exists())
        t += JobRules.KEEP_MS + 1; store.recover(); assertFalse(a.exists())
    }

    @Test fun urlsNeverInTextOrSecurityLog() {
        val j = add(1)
        val log = SecurityLog().apply { add("video-helper@app", "download.job", false, "$j ${StopReason.BLOCKED.code}", "ev.phncdn.com") }
        val all = "$j" + log.text() + log.toJson()
        listOf("SECRET", "1.2.3.4", "PAGEKEY", "http").forEach { assertFalse(it, all.contains(it)) }
    }
}
