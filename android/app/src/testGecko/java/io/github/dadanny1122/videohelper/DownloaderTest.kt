package io.github.dadanny1122.videohelper

import okhttp3.Protocol
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** P3-2b：下載、續傳、暫停、取消、空間不足。假網站見 [MockSite] */
class DownloaderTest : MockSite() {
    private class MemTable : JobTable {
        val m = LinkedHashMap<String, DownloadJob>()
        override fun all() = synchronized(m) { m.values.toList() }
        override fun get(id: String) = synchronized(m) { m[id] }
        override fun put(job: DownloadJob) { synchronized(m) { m[job.id] = job } }
        override fun delete(id: String) { synchronized(m) { m.remove(id) } }
    }

    private val mb = 1 shl 20
    private val dir: File = Files.createTempDirectory("vhdl").toFile()
    private val store = DownloadStore(MemTable(), dir)
    private val id = "a".repeat(32)
    private val part get() = File(dir, "$id.part")
    private var free = 10L shl 30
    private val progress = ArrayList<Long>()

    private fun video(size: Int, seed: Int = 1) = ByteArray(size).also { java.util.Random(seed.toLong()).nextBytes(it); "ftypisom".toByteArray().copyInto(it, 4) }

    /** 假的影片檔伺服器；hook 回傳非 null 就蓋掉正常回應（n＝第幾個請求，從 1 開始） */
    private inner class Files_(var data: ByteArray, var etag: String? = "\"v1\"", val hook: (Int, RecordedRequest, MockResponse) -> MockResponse? = { _, _, _ -> null }) : Dispatcher() {
        var n = 0
        val ranges = ArrayList<String?>()
        override fun dispatch(request: RecordedRequest): MockResponse {
            n++
            val range = request.getHeader("Range"); ranges += range
            val r = MockResponse()
            etag?.let { r.setHeader("ETag", it) }
            val ifr = request.getHeader("If-Range")
            val m = range?.let { Regex("bytes=(\\d+)-(\\d*)").matchEntire(it) }
            if (m != null && (ifr == null || ifr == etag)) {
                val a = m.groupValues[1].toInt()
                val b = minOf(m.groupValues[2].toIntOrNull() ?: Int.MAX_VALUE, data.size - 1)
                r.setResponseCode(206).setHeader("Content-Range", "bytes $a-$b/${data.size}").setBody(Buffer().write(data, a, b - a + 1))
            } else r.setBody(Buffer().write(data))
            return hook(n, request, r) ?: r
        }
    }

    private fun serve(d: Files_) = d.also { server.dispatcher = it }
    private fun cut(r: MockResponse) = r.setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY)      // 送一半就斷線
    private fun add(size: Long? = null) = store.create(DownloadPolicy.Request(id, 1, page, media, "a.mp4", size, "ev.phncdn.com"), "Pornhub")!!
    private fun dl(waits: List<Long> = listOf(1, 1, 1)) = Downloader(net(), store, { free }, waits)
    private fun run(c: Downloader.Control = Downloader.Control()) = dl().run(id, c) { b, _ -> synchronized(progress) { progress += b } }!!
    private fun halfway(f: Files_) {           // 先下載一半、暫停在那裡，再排回等待
        part.parentFile!!.mkdirs(); part.writeBytes(f.data.copyOf(f.data.size / 2))
        store.move(id, JobState.RUNNING)
        store.progress(id, f.data.size / 2L, f.data.size.toLong(), f.etag, null)
        store.move(id, JobState.PAUSED, StopReason.USER_PAUSED); store.move(id, JobState.QUEUED)
    }
    private fun complete(d: ByteArray) {
        assertEquals(JobState.VERIFYING, store.get(id)!!.state)
        assertArrayEquals(d, part.readBytes()); assertEquals(d.size.toLong(), store.get(id)!!.bytes)
    }
    private fun failed(reason: StopReason, code: String, r: Downloader.Result, keepPart: Boolean) {
        assertEquals(Downloader.Result(JobState.FAILED, reason, code), r)
        assertEquals(reason, store.get(id)!!.reason); assertEquals(keepPart, part.exists())
    }

    @After fun clean() { dir.deleteRecursively() }

    // ---------- 下載 ----------
    @Test fun fullDownload() {
        val f = serve(Files_(video(3 * mb + 123))); add(size = 5)           // 網頁說的大小不準，以伺服器為準
        assertEquals(Downloader.Result(JobState.VERIFYING), run())
        complete(f.data)
        assertEquals(listOf("bytes=0-1023", null), f.ranges)
        assertEquals(f.data.size.toLong(), store.get(id)!!.total); assertEquals(f.data.size.toLong(), progress.last())
        assertTrue(progress.size in 3..5)                                   // 約每 1 MB 一次，不是每次讀取都寫資料庫
    }

    @Test fun onlyQueuedOrInterrupted() {
        assertNull(dl().run(id))
        serve(Files_(video(mb))); add(); run()
        assertNull(dl().run(id))
    }

    @Test fun dropsThenResumesFromWhereItStopped() {
        val f = serve(Files_(video(4 * mb), hook = { n, _, r -> if (n in 2..3) cut(r) else null })); add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(f.data)
        assertEquals(4, f.n)
        assertNull(f.ranges[1]); assertTrue(f.ranges[2]!!.matches(Regex("bytes=[1-9]\\d*-"))); assertTrue(f.ranges[3]!!.matches(Regex("bytes=[1-9]\\d*-")))
    }

    @Test fun sameOverHttp1() {                     // 上面都是 HTTP/2；有些影片伺服器只有 HTTP/1.1，斷線的樣子不同
        server.protocols = listOf(Protocol.HTTP_1_1)
        val f = serve(Files_(video(4 * mb), hook = { n, _, r -> if (n in 2..3) cut(r) else null })); add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(f.data); assertEquals(4, f.n)
    }

    @Test fun givesUpAfterRepeatedFailuresKeepsPart() {
        val f = serve(Files_(video(2 * mb), hook = { n, _, r -> if (n == 2) cut(r) else if (n > 2) MockResponse().setResponseCode(503) else null })); add()
        failed(StopReason.NETWORK, "HTTP_503", run(), keepPart = true)
        assertEquals(2 + 3, f.n)                                              // 探測、下載、重試 3 次
        assertTrue(part.length() in 1 until 2L * mb)
    }

    // ---------- 續傳 ----------
    @Test fun resumeWithEtag() {
        val f = serve(Files_(video(3 * mb))); add(); halfway(f)
        run(); complete(f.data)
        assertEquals(listOf<String?>("bytes=${f.data.size / 2}-"), f.ranges)
        assertEquals("\"v1\"", server.takeRequest().getHeader("If-Range"))
    }

    @Test fun resumeWithoutEtagChecksTotal() {
        val f = serve(Files_(video(3 * mb), etag = null)); add(); halfway(f)
        run(); complete(f.data); assertEquals(1, f.n)
    }

    @Test fun weakEtagNotSentAsIfRange() {
        val f = serve(Files_(video(2 * mb), etag = "W/\"v1\"")); add(); halfway(f)
        run(); complete(f.data); assertNull(server.takeRequest().getHeader("If-Range"))
    }

    @Test fun fileReplacedRestartsFromZero() {
        for (etag in listOf("\"v1\"", null)) {                                // 有 ETag：伺服器回 200；沒有：總大小不同
            val f = serve(Files_(video(3 * mb), etag)); add(); halfway(f)
            f.data = video(2 * mb, seed = 9); if (etag != null) f.etag = "\"v2\""
            run(); complete(f.data); store.cancel(id)
            assertEquals(listOf("bytes=${3 * mb / 2}-", "bytes=0-1023", null), f.ranges)      // 馬上發現、從頭來，沒有先接上去
        }
    }

    @Test fun etagChangedButStill206Restarts() {
        val f = serve(Files_(video(2 * mb), hook = { n, _, r -> if (n == 1) r.setResponseCode(206).setHeader("ETag", "\"other\"") else null })); add(); halfway(f)
        run(); complete(f.data); assertEquals(3, f.n)
    }

    @Test fun wrongOffsetNeverAppended() {
        val f = serve(Files_(video(2 * mb), hook = { n, _, r -> if (n == 1) r.setHeader("Content-Range", "bytes 0-${2 * mb - 1}/${2 * mb}").setBody(Buffer().write(video(2 * mb))) else null })); add(); halfway(f)
        run(); complete(f.data); assertEquals(3, f.n)                         // 續傳不合 → 重新探測 → 從頭下載
    }

    @Test fun serverWithoutRangeRestarts() {
        val d = video(2 * mb)
        val f = serve(Files_(d, hook = { _, _, _ -> MockResponse().setBody(Buffer().write(d)) })); add(); halfway(f)
        run(); complete(d)
    }

    @Test fun alreadyCompleteNoRequest() {
        val f = serve(Files_(video(mb))); add(); halfway(f); part.writeBytes(f.data)
        assertEquals(JobState.VERIFYING, run().state); assertEquals(0, f.n)
    }

    @Test fun expiredUrlOnResume() {
        for (c in listOf(403, 404, 410)) {
            val f = serve(Files_(video(mb), hook = { _, _, _ -> MockResponse().setResponseCode(c) })); add(); halfway(f)
            failed(StopReason.URL_EXPIRED, "HTTP_$c", run(), keepPart = true); store.cancel(id)
        }
    }

    @Test fun alwaysChangingGivesUp() {
        val f = serve(Files_(video(2 * mb), hook = { n, q, r -> if (q.getHeader("Range") == null) MockResponse().setBody(Buffer().write(video(2 * mb + n))) else r })); add()
        assertEquals("FILE_CHANGED", run().code); assertTrue(f.n <= 6)
    }

    // ---------- 安全 ----------
    @Test fun fakeAfterGoodProbeBlocked() {
        val html = "<html>".padEnd(2 * mb, ' ').toByteArray()
        val f = serve(Files_(video(2 * mb), hook = { _, q, _ -> if (q.getHeader("Range") == null) MockResponse().setBody(Buffer().write(html)) else null })); add()
        failed(StopReason.FAKE_FILE, "NOT_MP4", run(), keepPart = false); assertEquals(2, f.n)       // 不重試
    }

    @Test fun moreDataThanDeclaredBlocked() {
        val big = video(3 * mb)
        serve(Files_(video(2 * mb), hook = { _, q, _ -> if (q.getHeader("Range") == null) MockResponse().setBody(Buffer().write(big)).removeHeader("Content-Length") else null })); add()
        failed(StopReason.BLOCKED, "TOO_MUCH_DATA", run(), keepPart = false)
    }

    @Test fun redirectInsideResumeStillChecked() {
        val f = serve(Files_(video(mb), hook = { _, _, _ -> MockResponse().setResponseCode(302).setHeader("Location", "https://192.168.1.1/x") })); add(); halfway(f)
        failed(StopReason.BLOCKED, "NET_IP_LITERAL", run(), keepPart = false); assertEquals(1, f.n)
    }

    @Test fun privateDnsMidwayKeepsPartAndCanRetry() {      // 下載到一半開了 VPN、擋廣告 DNS、遇到 Wi-Fi 登入頁
        server.protocols = listOf(Protocol.HTTP_1_1)
        val f = serve(Files_(video(4 * mb), hook = { n, _, r ->
            if (n == 2) { dns["ev.phncdn.com"] = listOf("198.18.0.5"); cut(r) } else null })); add()   // 下載到 50% 斷線，再查 DNS 變成內部位址
        val r = run()
        assertEquals(JobState.FAILED, r.state); assertEquals("NET_PRIVATE_IP", r.code)
        val got = part.length(); assertTrue("$got", got in mb.toLong() until 4L * mb)     // 半成品還在
        assertTrue(r.reason.retry); assertFalse(r.reason.fallback)                       // 可重試；不能改走舊方式
        assertEquals(2, f.n); assertFalse("198.18.0.5" in dialedTo)
        val connections = dialedTo.size

        store.move(id, JobState.QUEUED)!!                                                // DNS 還沒恢復就重試：照樣擋
        assertEquals("NET_PRIVATE_IP", run().code)
        assertEquals(got, part.length()); assertEquals(2, f.n); assertEquals(connections, dialedTo.size)    // 一條連線都沒開

        dns.remove("ev.phncdn.com"); store.move(id, JobState.QUEUED)!!
        assertEquals(JobState.VERIFYING, run().state); complete(f.data)
        assertEquals(3, f.n); assertEquals("bytes=$got-", f.ranges.last())                // 只補剩下的
        assertFalse("198.18.0.5" in dialedTo)
    }

    // ---------- 空間 ----------
    @Test fun noSpaceBeforeStart() {
        val f = serve(Files_(video(2 * mb))); add(); free = Downloader.RESERVE + 4 * mb - 1             // 下載一份、存檔再一份
        failed(StopReason.NO_SPACE, "LOW_SPACE", run(), keepPart = false); assertEquals(1, f.n)      // 只有探測
        free++; store.move(id, JobState.QUEUED)
        assertEquals(JobState.VERIFYING, run().state)
    }

    @Test fun unknownSizeRemembersTotalAfterwards() {
        val d = video(2 * mb)
        serve(Files_(d, hook = { _, q, r -> if (q.getHeader("Range") == null) MockResponse().setBody(Buffer().write(d)).removeHeader("Content-Length") else r.setHeader("Content-Range", "bytes 0-1023/*") })); add()
        run(); complete(d); assertEquals(d.size.toLong(), store.get(id)!!.total)
    }

    @Test fun spaceRunsOutKeepsPartThenResumes() {
        val f = serve(Files_(video(4 * mb))); add()
        val r = dl().run(id) { b, _ -> if (b >= 2 * mb) free = Downloader.RESERVE - 1 }!!
        failed(StopReason.NO_SPACE, "LOW_SPACE", r, keepPart = true)
        assertTrue(part.length() in 2L * mb until 4L * mb)
        free = 10L shl 30; store.move(id, JobState.QUEUED); run(); complete(f.data)
    }

    // ---------- 暫停、取消 ----------
    private fun slow(size: Int = 4 * mb) = serve(Files_(video(size), hook = { _, q, r -> if (q.getHeader("Range") == null) r.throttleBody(mb.toLong(), 300, TimeUnit.MILLISECONDS) else null }))

    private fun stopMidway(s: Downloader.Stop): Pair<Downloader.Result, Long> {
        val c = Downloader.Control(); var t0 = 0L
        val r = dl().run(id, c) { b, _ -> if (b >= mb && t0 == 0L) { t0 = System.nanoTime(); thread { c.stop(s) } } }!!
        return r to (System.nanoTime() - t0) / 1_000_000
    }

    @Test fun pauseThenContinue() {
        val f = slow(); add()
        val (r, ms) = stopMidway(Downloader.Stop.PAUSE)
        assertEquals(Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED), r); assertTrue("$ms", ms < 1500)
        val got = part.length(); assertTrue(got in 1 until f.data.size.toLong())
        store.move(id, JobState.QUEUED); run(); complete(f.data)
        assertEquals("bytes=$got-", f.ranges.last())
    }

    @Test fun systemStopBecomesInterrupted() {
        slow(); add()
        assertEquals(Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED), stopMidway(Downloader.Stop.SYSTEM).first)
        assertTrue(part.exists())
    }

    @Test fun cancelDeletesEverything() {
        slow(); add()
        assertNull(stopMidway(Downloader.Stop.CANCEL).first.state)
        assertNull(store.get(id)); assertFalse(part.exists())
    }

    @Test fun removedElsewhereStops() {
        slow(); add()
        val r = dl().run(id) { b, _ -> if (b >= mb) store.cancel(id) }!!
        assertNull(r.state); assertFalse(part.exists()); assertNull(store.get(id))
    }

    @Test fun pauseWhileWaitingToRetry() {
        serve(Files_(video(mb), hook = { _, _, _ -> MockResponse().setResponseCode(503) })); add()
        val c = Downloader.Control(); thread { Thread.sleep(200); c.stop(Downloader.Stop.PAUSE) }
        val t0 = System.nanoTime()
        assertEquals(JobState.PAUSED, dl(listOf(60_000)).run(id, c)!!.state)
        assertTrue((System.nanoTime() - t0) / 1_000_000 < 5_000)
    }

    @Test fun stoppedBeforeStart() {
        val f = serve(Files_(video(mb))); add()
        assertEquals(JobState.PAUSED, run(Downloader.Control().apply { stop(Downloader.Stop.PAUSE) }).state); assertEquals(0, f.n)
    }
}
