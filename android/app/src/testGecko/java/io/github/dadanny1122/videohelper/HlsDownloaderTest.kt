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
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException
import java.nio.file.Files

/** P4-2：切片影片的下載、續傳、停止條件。假網站見 [MockSite] */
class HlsDownloaderTest : MockSite() {
    private class MemTable : JobTable {
        val m = LinkedHashMap<String, DownloadJob>()
        override fun all() = synchronized(m) { m.values.toList() }
        override fun get(id: String) = synchronized(m) { m[id] }
        override fun put(job: DownloadJob) { synchronized(m) { m[job.id] = job } }
        override fun delete(id: String) { synchronized(m) { m.remove(id) } }
    }

    private val dir: File = Files.createTempDirectory("vhhls").toFile()
    private val store = DownloadStore(MemTable(), dir)
    private val id = "d".repeat(32)
    private val part get() = File(dir, "$id.part")
    private val hls get() = File(dir, "$id.hls")
    private var free = 10L shl 30
    private var merges = 0
    private var canPlay: (String) -> Boolean = { true }
    private var merge: (HlsParts, File, Downloader.Control) -> Unit = { p, out, _ ->
        out.outputStream().use { o -> (listOfNotNull(p.init) + p.segments).forEach { f -> o.write(f.readBytes()) } }
    }

    private fun ts(n: Int, packets: Int = 200) = ByteArray(188 * packets) { if (it % 188 == 0) 0x47 else (it * 7 + n).toByte() }
    private fun box(type: String, n: Int) = ByteArray(5000) { (it + n).toByte() }.also { type.toByteArray().copyInto(it, 4) }
    private fun list(n: Int, head: String = "", seconds: Int = 4) = "#EXTM3U\n$head" + (0 until n).joinToString("") { "#EXTINF:$seconds,\n$it.ts?sig=S\n" } + "#EXT-X-ENDLIST\n"

    /** files＝檔名 → 內容；hook 回傳非 null 就蓋掉正常回應（times＝這個檔第幾次被要，從 1 開始） */
    private inner class Site(val files: MutableMap<String, ByteArray>, val slowMs: Long = 0, val hook: (String, Int, MockResponse) -> MockResponse? = { _, _, _ -> null }) : Dispatcher() {
        val asks = ArrayList<String>()
        val ranges = ArrayList<String?>()
        private var now = 0
        var most = 0
        fun count(name: String) = synchronized(this) { asks.count { it == name } }
        override fun dispatch(request: RecordedRequest): MockResponse {
            val name = request.path!!.substringBefore('?').substringAfterLast('/')
            val range = request.getHeader("Range")
            val times = synchronized(this) { asks += name; ranges += range; now++; most = maxOf(most, now); asks.count { it == name } }
            if (slowMs > 0) Thread.sleep(slowMs)
            val d = files[name]
            val m = range?.let { Regex("bytes=(\\d+)-(\\d+)").matchEntire(it) }
            val r = when {
                d == null -> MockResponse().setResponseCode(404)
                m != null -> {
                    val (a, b) = m.destructured.toList().map { it.toInt() }
                    MockResponse().setResponseCode(206).setHeader("Content-Range", "bytes $a-$b/${d.size}").setBody(Buffer().write(d, a, b - a + 1))
                }
                else -> MockResponse().setBody(Buffer().write(d))
            }
            synchronized(this) { now-- }
            return hook(name, times, r) ?: r
        }
    }

    private fun site(n: Int, text: String = list(n), slowMs: Long = 0, hook: (String, Int, MockResponse) -> MockResponse? = { _, _, _ -> null }) =
        Site(((0 until n).associate { "$it.ts" to ts(it) } + ("index.m3u8" to text.toByteArray())).toMutableMap(), slowMs, hook).also { server.dispatcher = it }
    private fun whole(n: Int) = (0 until n).map(::ts).fold(ByteArray(0)) { a, b -> a + b }
    private fun add(url: String = "https://ev.phncdn.com/v/index.m3u8?token=SECRET") =
        store.create(DownloadPolicy.Request(id, 1, page, url, "a.mp4", null, "ev.phncdn.com"), "Pornhub")!!
    private fun run(c: Downloader.Control = Downloader.Control(), waits: List<Long> = listOf(1, 1, 1), onProgress: (Long, Long?) -> Unit = { _, _ -> }) =
        HlsDownloader(net(), store, { free }, { p, o, ctl -> merges++; merge(p, o, ctl) }, canPlay, waits).run(id, c, onProgress)!!
    private fun again() = store.move(id, JobState.QUEUED)!!
    private fun complete(d: ByteArray) {
        val j = store.get(id)!!
        assertEquals(JobState.VERIFYING, j.state); assertArrayEquals(d, part.readBytes())
        assertEquals(d.size.toLong(), j.bytes); assertEquals(d.size.toLong(), j.total); assertFalse(hls.exists())
    }
    private fun failed(reason: StopReason, code: String, r: Downloader.Result, kept: Boolean) {
        assertEquals(Downloader.Result(JobState.FAILED, reason, code), r)
        assertEquals(kept, hls.exists()); assertFalse(part.exists()); assertEquals(0, merges)
    }

    @After fun clean() { dir.deleteRecursively() }

    // ---------- 下載 ----------
    @Test fun allSegmentsInOrder() {
        val s = site(12); add()
        val seen = ArrayList<Pair<Long, Long?>>()
        assertEquals(Downloader.Result(JobState.VERIFYING), run { b, t -> synchronized(seen) { seen += b to t } })
        complete(whole(12))
        assertEquals(13, s.asks.size)                                        // 清單一次、每段剛好一次
        assertTrue(seen.zipWithNext().all { (a, b) -> a.first <= b.first })
        assertEquals(null, seen.first().second); assertEquals(whole(12).size.toLong(), seen[7].second)      // 抓了幾段之後才估總大小
    }

    @Test fun threeAtATime() {
        server.protocols = listOf(Protocol.HTTP_1_1)
        val s = site(12, slowMs = 60); add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(whole(12)); assertEquals(3, s.most)
    }

    @Test fun brokenSegmentIsFetchedAgain() {
        val s = site(8) { n, times, r -> if (n == "3.ts" && times <= 2) r.setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY) else null }; add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(whole(8)); assertTrue(s.count("3.ts") >= 3)
    }

    @Test fun fmp4WithInit() {
        val s = site(0, "#EXTM3U\n#EXT-X-MAP:URI=\"init.mp4\"\n#EXTINF:4,\na.m4s\n#EXTINF:4,\nb.m4s\n#EXT-X-ENDLIST\n")
        s.files += mapOf("init.mp4" to box("ftyp", 1), "a.m4s" to box("moof", 2), "b.m4s" to box("styp", 3)); add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(box("ftyp", 1) + box("moof", 2) + box("styp", 3))
    }

    @Test fun noDecoderStopsAfterInit() {                 // P4-4：手機播不了 AV1 → 只抓了開頭就停
        val s = site(0, "#EXTM3U\n#EXT-X-MAP:URI=\"init.mp4\"\n#EXTINF:2,\na.m4s\n#EXTINF:2,\nb.m4s\n#EXT-X-ENDLIST\n")
        s.files += mapOf("init.mp4" to fx("avinit.mp4"), "a.m4s" to fx("av0.m4s"), "b.m4s" to fx("av1.m4s")); add()
        val asked = ArrayList<String>(); canPlay = { asked += it; false }
        failed(StopReason.CANT_PLAY, "NO_DECODER", run(), kept = false)
        assertEquals(listOf("index.m3u8", "init.mp4"), s.asks); assertEquals(listOf("video/av01"), asked)
        store.cancel(id); add(); canPlay = { true }; merge = ::mergeHls
        assertEquals(JobState.VERIFYING, run().state); assertEquals(null, Mp4Check.problem(part))
    }

    @Test fun byteRanges() {
        val all = whole(3); val n = ts(0).size
        val text = "#EXTM3U\n" + (0 until 3).joinToString("") { "#EXTINF:4,\n#EXT-X-BYTERANGE:$n${if (it == 0) "@0" else ""}\nall.ts\n" } + "#EXT-X-ENDLIST\n"
        val s = site(0, text); s.files["all.ts"] = all; add()
        assertEquals(JobState.VERIFYING, run().state)
        complete(all)
        assertEquals(setOf("bytes=0-${n - 1}", "bytes=$n-${2 * n - 1}", "bytes=${2 * n}-${3 * n - 1}"), s.ranges.filterNotNull().toSet())
    }

    @Test fun serverIgnoresRange() {
        val s = site(0, "#EXTM3U\n#EXTINF:4,\n#EXT-X-BYTERANGE:376@0\nall.ts\n#EXT-X-ENDLIST\n") { n, _, _ -> if (n == "all.ts") MockResponse().setBody(Buffer().write(ts(0))) else null }
        s.files["all.ts"] = ts(0); add()
        failed(StopReason.SERVER_REFUSED, "NO_RANGE", run(), kept = true)
    }

    @Test fun shortRangeIsNotAccepted() {              // 標頭說給了整段，內容卻少一截
        val s = site(0, "#EXTM3U\n#EXTINF:4,\n#EXT-X-BYTERANGE:1880@0\nall.ts\n#EXT-X-ENDLIST\n") { n, _, r -> if (n == "all.ts") r.setBody(Buffer().write(ts(0), 0, 940)) else null }
        s.files["all.ts"] = ts(0); add()
        failed(StopReason.NETWORK, "SHORT", run(), kept = true)
    }

    // ---------- 畫質總表 ----------
    @Test fun masterPicksHighest() {
        val s = site(3); s.files["master.m3u8"] = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=9,RESOLUTION=1x360\nlow.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=5,RESOLUTION=1x1080\nindex.m3u8\n".toByteArray()
        add("https://ev.phncdn.com/v/master.m3u8")
        assertEquals(JobState.VERIFYING, run().state)
        complete(whole(3)); assertEquals(0, s.count("low.m3u8"))
    }

    @Test fun masterProblems() {
        val s = site(3); add("https://ev.phncdn.com/v/master.m3u8")
        s.files["master.m3u8"] = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=5,RESOLUTION=1x720\nmaster.m3u8\n".toByteArray()      // 自己指自己
        failed(StopReason.UNSUPPORTED, "HLS_TOO_DEEP", run(), kept = false)
        store.cancel(id); add("https://ev.phncdn.com/v/master.m3u8")
        s.files["master.m3u8"] = "#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID=\"a\",URI=\"a.m3u8\"\n#EXT-X-STREAM-INF:BANDWIDTH=5,RESOLUTION=1x720,AUDIO=\"a\"\nindex.m3u8\n".toByteArray()
        failed(StopReason.UNSUPPORTED, "HLS_SEPARATE_AUDIO", run(), kept = false)
        assertEquals(0, s.count("index.m3u8"))
    }

    // ---------- 不能下載的，一段都不抓 ----------
    @Test fun encryptedStopsBeforeAnything() {
        val s = site(3, list(3, "#EXT-X-KEY:METHOD=AES-128,URI=\"secret.key\"\n")); s.files["secret.key"] = ByteArray(16); add()
        failed(StopReason.UNSUPPORTED, "HLS_ENCRYPTED", run(), kept = false)
        assertEquals(listOf("index.m3u8"), s.asks)                           // 金鑰也沒去要
    }

    @Test fun liveStops() {
        val s = site(3, list(3).replace("#EXT-X-ENDLIST\n", "")); add()
        failed(StopReason.UNSUPPORTED, "HLS_LIVE", run(), kept = false); assertEquals(1, s.asks.size)
    }

    @Test fun oneBadAddressStopsEverything() {
        for ((bad, code) in listOf("https://evil.example/2.ts" to "NET_HOST", "https://10.0.0.1/2.ts" to "NET_IP_LITERAL", "http://ev.phncdn.com/2.ts" to "NET_SCHEME", "https://ev.xvideos-cdn.com/2.ts" to "NET_OTHER_SITE")) {
            store.cancel(id); asked.clear()
            val s = site(3, list(3).replace("2.ts?sig=S", bad)); add()
            failed(StopReason.BLOCKED, code, run(), kept = false)
            assertEquals(listOf("index.m3u8"), s.asks); assertEquals(setOf("ev.phncdn.com"), asked.toSet())
        }
    }

    @Test fun segmentRedirectToOtherHostIsBlocked() {
        site(6) { n, _, _ -> if (n == "4.ts") MockResponse().setResponseCode(302).setHeader("Location", "https://evil.example/x.ts") else null }; add()
        failed(StopReason.BLOCKED, "NET_HOST", run(), kept = false); assertFalse("evil.example" in asked)
    }

    @Test fun errorPageInsteadOfList() {
        site(3, "<html>login</html>"); add()
        failed(StopReason.SERVER_REFUSED, "HLS_NOT_PLAYLIST", run(), kept = false)
    }

    // ---------- 少一段就不合成 ----------
    @Test fun errorPageInsteadOfSegment() {
        val s = site(6) { n, _, _ -> if (n == "2.ts") MockResponse().setBody("<html>" + "x".repeat(500)) else null }; add()
        failed(StopReason.SERVER_REFUSED, "BAD_SEGMENT", run(), kept = true); assertEquals(4, s.count("2.ts"))
    }

    @Test fun missingSegment() {
        site(12) { n, _, _ -> if (n == "9.ts") MockResponse().setResponseCode(404) else null }; add()
        failed(StopReason.URL_EXPIRED, "HTTP_404", run(), kept = true)
    }

    @Test fun firstSegmentRefused() {
        site(6) { n, _, _ -> if (n.endsWith(".ts")) MockResponse().setResponseCode(410) else null }; add()      // RedTube 就是這樣（12 §1）
        failed(StopReason.SERVER_REFUSED, "HTTP_410", run(), kept = true)
    }

    @Test fun oneFailureStopsTheOthersWaiting() {
        site(6) { n, _, _ -> if (n == "0.ts") MockResponse().setResponseCode(503) else if (n == "1.ts") { Thread.sleep(300); MockResponse().setResponseCode(403) } else null }; add()
        val t = System.nanoTime()
        val r = run(waits = listOf(30_000))
        assertEquals("HTTP_403", r.code); assertTrue((System.nanoTime() - t) / 1_000_000 < 5_000)       // 不用等 0 號的 30 秒
    }

    @Test fun privateDnsMidwayKeepsSegmentsAndCanRetry() {   // 下載到一半開了 VPN、擋廣告 DNS、遇到 Wi-Fi 登入頁
        server.protocols = listOf(Protocol.HTTP_1_1)
        val s = site(12) { n, times, r ->
            if (n == "6.ts" && times == 1) dns["ev.phncdn.com"] = listOf("198.18.0.5")          // 一半的時候，之後再查 DNS 變成內部位址
            r.setHeader("Connection", "close")                                     // 每個檔開一條新連線（才會再查 DNS）
        }; add()
        val r = run()
        assertEquals(JobState.FAILED, r.state); assertEquals("NET_PRIVATE_IP", r.code)
        assertTrue(hls.exists())
        val done = hls.list()!!.filter { it.endsWith(".seg") }.map { "${it.take(5).toInt()}.ts" }     // 抓完的片段還在
        assertTrue("$done", done.size in 4..11)
        assertTrue(r.reason.retry); assertFalse(r.reason.fallback)
        assertFalse("198.18.0.5" in dialedTo)

        val connections = dialedTo.size
        again(); assertEquals("NET_PRIVATE_IP", run().code)                              // DNS 還沒恢復就重試：照樣擋
        assertEquals(connections, dialedTo.size); assertEquals(1, s.count("index.m3u8"))     // 一條連線都沒開、一個請求都沒發
        assertEquals(done.size, hls.list()!!.count { it.endsWith(".seg") })

        dns.remove("ev.phncdn.com"); again()
        s.files["index.m3u8"] = list(12).replace("sig=S", "sig=NEW").toByteArray()
        assertEquals(JobState.VERIFYING, run().state)
        complete(whole(12))
        done.forEach { assertEquals(it, 1, s.count(it)) }                                 // 只補剩下的
        assertFalse("198.18.0.5" in dialedTo)
    }

    // ---------- 暫停、續傳、取消 ----------
    private fun pauseAfter(bytes: Int, stop: Downloader.Stop = Downloader.Stop.PAUSE): Downloader.Result {
        val c = Downloader.Control()
        return run(c) { b, _ -> if (b >= bytes) c.stop(stop) }
    }

    @Test fun pauseThenOnlyMissingSegments() {
        val s = site(12); add()
        assertEquals(Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED), pauseAfter(ts(0).size * 4)); assertEquals(0, merges)
        val done = hls.list()!!.filter { it.endsWith(".seg") }.map { "${it.take(5).toInt()}.ts" }
        assertTrue(done.size in 4..11)
        s.files["index.m3u8"] = list(12).replace("sig=S", "sig=NEW").toByteArray()      // 簽章換了還是同一部
        again(); assertEquals(JobState.VERIFYING, run().state)
        complete(whole(12))
        done.forEach { assertEquals(it, 1, s.count(it)) }; assertEquals(2, s.count("index.m3u8"))      // 抓完的沒有再抓
    }

    @Test fun systemStop() {
        site(12); add()
        assertEquals(Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED), pauseAfter(ts(0).size, Downloader.Stop.SYSTEM)); assertTrue(hls.exists())
    }

    @Test fun differentVideoStartsOver() {
        val s = site(12); add(); pauseAfter(ts(0).size * 4)
        s.files["index.m3u8"] = list(8, seconds = 5).toByteArray()
        (0 until 8).forEach { s.files["$it.ts"] = ts(it + 50) }
        again(); assertEquals(JobState.VERIFYING, run().state)
        complete((0 until 8).map { ts(it + 50) }.fold(ByteArray(0)) { a, b -> a + b })
    }

    @Test fun expiredWhenResuming() {
        val s = site(12); add(); pauseAfter(ts(0).size)
        s.files.remove("index.m3u8")
        again(); failed(StopReason.URL_EXPIRED, "HTTP_404", run(), kept = true)
    }

    @Test fun cancelLeavesNothing() {
        site(12); add()
        assertEquals(Downloader.Result(null), pauseAfter(ts(0).size * 2, Downloader.Stop.CANCEL))
        assertEquals(null, store.get(id)); assertFalse(hls.exists()); assertFalse(part.exists())
    }

    // ---------- 空間、合成 ----------
    @Test fun lowSpaceKeepsSegments() {
        site(12); add(); free = Downloader.RESERVE + ts(0).size * 3
        failed(StopReason.NO_SPACE, "LOW_SPACE", run(), kept = true)
    }

    @Test fun mergeFailureStartsOver() {
        site(3); add(); val ok = merge; merge = { _, o, _ -> o.writeText("half"); throw IOException("x") }
        assertEquals(Downloader.Result(JobState.FAILED, StopReason.VERIFY_FAILED, "MERGE_FAILED"), run())
        assertFalse(part.exists()); assertFalse(hls.exists())
        merge = ok; again(); run(); complete(whole(3))
    }

    // 用真的合成（P4-3）
    private fun fx(n: String) = File(System.getProperty("user.dir"), "src/geckoDebug/assets/vhtest/hls/$n").readBytes()
    private fun real(seconds: Int = 2) = site(0, list(2, seconds = seconds)).also { it.files["0.ts"] = fx("ts0.ts"); it.files["1.ts"] = fx("ts1.ts"); merge = ::mergeHls }

    @Test fun realMergeMakesAnMp4() {
        real(); add()
        assertEquals(Downloader.Result(JobState.VERIFYING), run())
        assertEquals(null, Mp4Check.problem(part)); assertEquals(part.length(), store.get(id)!!.total); assertFalse(hls.exists())
    }

    @Test fun realMergeTooShort() {                       // 清單說 200 秒，合起來只有 4 秒
        real(seconds = 100); add()
        assertEquals(Downloader.Result(JobState.FAILED, StopReason.VERIFY_FAILED, "HLS_SHORT"), run()); assertFalse(hls.exists()); assertFalse(part.exists())
    }

    @Test fun mergeProblemsHaveTheRightReason() {
        for ((e, want) in listOf(HlsBad("HLS_VIDEO_CODEC") to (StopReason.UNSUPPORTED to false), HlsBad("HLS_BAD_TS") to (StopReason.VERIFY_FAILED to false), HlsWriteFailed() to (StopReason.NO_SPACE to true))) {
            store.cancel(id); site(3); add(); merge = { _, _, _ -> throw e }
            assertEquals(want.first, run().reason); assertEquals(want.second, hls.exists())       // 只有空間不夠會留著片段
        }
    }

    @Test fun stopWhileMergingKeepsSegments() {
        val s = site(3); add(); val ok = merge; merge = { _, _, c -> c.stop(Downloader.Stop.SYSTEM); throw IOException("stopped") }
        assertEquals(JobState.INTERRUPTED, run().state); assertFalse(part.exists())
        merge = ok; again(); run(); complete(whole(3)); assertEquals(1, s.count("0.ts"))
    }

    @Test fun alreadyMergedNeedsNoNetwork() {              // 合成完、存檔前 App 被關掉
        val s = site(3); add(); hls.mkdirs(); part.writeBytes(whole(3))
        assertEquals(JobState.VERIFYING, run().state); complete(whole(3)); assertEquals(0, s.asks.size); assertEquals(0, merges)
    }
}
