package io.github.dadanny1122.videohelper

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread

/** P7-2c：清單解析、播放器讀檔。加密連線在 PcHttpTest；真的電腦服務由模擬器測試走一遍 */
class PcMediaTest {
    private val data = ByteArray(1050) { (it * 31 % 251).toByte() }
    private val id = "a".repeat(32); private val ver = "b".repeat(16)

    /** 假電腦：照路徑的起點和長度給；fail 決定第幾次要失敗 */
    private inner class Fake(val fail: (Int) -> String? = { null }, val hold: CountDownLatch? = null) : PcSource {
        override fun get(path: String, max: Int): ByteArray {
            if (hold != null) { hold.await(10, TimeUnit.SECONDS); throw PcError("CONNECT") }        // 真的連線被關掉時也是這樣
            fail(calls.incrementAndGet())?.let { throw PcError(it) }
            val (at, n) = path.removePrefix("/v/").split('/').map { it.toInt() }
            assertTrue(n in 1..max && at + n <= data.size)
            seen.add(at)
            return data.copyOfRange(at, at + n)
        }
        override fun close() { shut.incrementAndGet(); hold?.countDown() }
    }
    private val calls = AtomicInteger(); private val shut = AtomicInteger()
    private val seen = java.util.concurrent.CopyOnWriteArrayList<Int>()      // 背景還在先讀時也數得了
    private fun reader(giveUp: Long = 2000, f: () -> PcSource = { Fake() }) = PcMediaReader("/v", data.size.toLong(), giveUp, 5, 100, f)

    @Test fun readsTheSameBytesFromAnywhere() = reader().use { r ->
        val out = ByteArray(data.size); var at = 0
        while (at < out.size) at += r.read(at.toLong(), out, at, minOf(33, out.size - at)).also { assertTrue(it > 0) }
        assertArrayEquals(data, out)
        assertEquals(-1, r.read(data.size.toLong(), out, 0, 9)); assertEquals(0, r.read(5, out, 0, 0))
        val rnd = java.util.Random(1)
        repeat(200) {
            val p = rnd.nextInt(data.size); val b = ByteArray(1 + rnd.nextInt(150)); val n = r.read(p.toLong(), b, 0, b.size)
            assertTrue(n >= 1); assertArrayEquals(data.copyOfRange(p, p + n), b.copyOf(n))
        }
    }

    @Test fun blocksAreFetchedOnce() = reader().use { r ->
        val b = ByteArray(10)
        repeat(5) { r.read(200, b, 0, 10) }
        val end = System.currentTimeMillis() + 3000
        while (seen.size < 3 && System.currentTimeMillis() < end) Thread.sleep(5)          // 先多讀後面兩塊
        r.read(300, b, 0, 10); r.read(400, b, 0, 10)
        assertEquals(1, seen.count { it == 200 }); assertEquals(1, seen.count { it == 300 }); assertEquals(1, seen.count { it == 400 })
    }

    @Test fun waitsForWifiToComeBack() = reader { Fake({ if (it < 8) "CONNECT" else null }) }.use { r ->
        assertEquals(10, r.read(0, ByteArray(10), 0, 10)); assertNull(r.failure)
    }

    @Test fun stopsAndSaysWhy() {
        for (c in listOf("NOT_ALLOWED", "GONE", "CHANGED", "BUSY", "NOT_PAIRED", "PIN")) reader(60_000) { Fake({ c }) }.use { r ->
            assertTrue(runCatching { r.read(0, ByteArray(10), 0, 10) }.exceptionOrNull() is IOException); assertEquals(c, r.failure)
        }
        reader(50) { Fake({ "CONNECT" }) }.use { r -> assertTrue(runCatching { r.read(0, ByteArray(10), 0, 10) }.isFailure); assertEquals("CONNECT", r.failure) }
    }

    @Test fun closingWakesAWaitingPlayer() {
        val r = reader(60_000) { Fake(hold = CountDownLatch(1)) }
        var error: Throwable? = null
        val t = thread { error = runCatching { r.read(0, ByteArray(10), 0, 10) }.exceptionOrNull() }
        Thread.sleep(100); assertTrue(t.isAlive)
        r.close(); t.join(5000)
        assertFalse(t.isAlive); assertTrue(error is IOException); assertNull(r.failure); assertTrue(shut.get() >= 1)
        assertTrue(runCatching { r.read(0, ByteArray(10), 0, 10) }.isFailure)
    }

    /** 假電腦收到的位置；fail 決定第幾次要失敗 */
    private inner class Box(val fail: (Int) -> String? = { null }) : PcSource {
        override fun get(path: String, max: Int) = throw PcError("NOT_FOUND")
        override fun post(path: String, body: ByteArray): ByteArray {
            assertEquals("/v1/seen", path)
            fail(calls.incrementAndGet())?.let { throw PcError(it) }
            val j = org.json.JSONObject(String(body))
            assertEquals(4, j.length()); assertEquals(id, j.getString("id")); assertEquals(ver, j.getString("ver"))
            seen.add(j.getInt("at")); assertEquals(1500, j.getInt("len"))
            return "{}".toByteArray()
        }
        override fun close() { shut.incrementAndGet() }
    }
    private fun film(at: Int = 0) = PcVideo(id, ver, "片", "x", 0, 9, "", at)
    private fun until(what: () -> Boolean) { val end = System.currentTimeMillis() + 5000; while (!what() && System.currentTimeMillis() < end) Thread.sleep(5); assertTrue(what()) }

    @Test fun whatCountsAsWatched() {
        assertNull(PcVideos.mark(29, 1500)); assertEquals(30, PcVideos.mark(30, 1500)); assertEquals(1469, PcVideos.mark(1469, 1500)); assertEquals(0, PcVideos.mark(1470, 1500)); assertEquals(0, PcVideos.mark(1500, 1500))
        assertNull(PcVideos.mark(4, 60)); assertEquals(5, PcVideos.mark(5, 60)); assertEquals(0, PcVideos.mark(55, 60))
        assertEquals(0, PcVideos.mark(9, 8)); assertNull(PcVideos.mark(5, 0)); assertNull(PcVideos.mark(-1, 60)); assertNull(PcVideos.mark(5, 86_401))
    }

    @Test fun tellsThePcWhereWeAre() {
        val m = PcMark(film()) { Box() }
        assertNull(m.put(3, 1500)); assertEquals(754, m.put(754, 1500)); until { seen.toList() == listOf(754) }
        repeat(3) { m.put(754, 1500) }                                                 // 暫停著：不用一直送
        m.put(800, 1500); m.close(); until { shut.get() == 1 }                         // 關掉時排好的還是會送
        assertEquals(listOf(754, 800), seen.toList())
        assertEquals(900, m.put(900, 1500)); Thread.sleep(50); assertEquals(2, seen.size)
    }

    @Test fun finishingClearsAndSameSpotIsNotSentAgain() {
        PcMark(film(754)) { Box() }.apply { put(754, 1500); put(1499, 1500); close() }; until { shut.get() == 1 }
        assertEquals(0, seen.last()); assertFalse(seen.contains(754))
    }

    @Test fun triesAgainOnlyWhenItCanHelp() {
        var m = PcMark(film()) { Box({ if (it == 1) "CONNECT" else null }) }
        m.put(100, 1500); until { calls.get() == 1 }; until { m.put(100, 1500); seen.toList() == listOf(100) }; m.close()
        for (c in listOf("NOT_ALLOWED", "NOT_FOUND", "CHANGED", "GONE")) {
            calls.set(0); m = PcMark(film()) { Box({ c }) }
            m.put(100, 1500); until { calls.get() == 1 }; Thread.sleep(50); m.put(200, 1500); Thread.sleep(50); assertEquals(1, calls.get()); m.close()
        }
        PcMark(film()) { throw PcError("NOT_PAIRED") }.apply { put(100, 1500); close() }          // 連線都開不起來：不會當掉
    }

    private fun page(vararg v: String) = PcVideos.parse("{\"videos\":[${v.joinToString(",")}],\"page\":1,\"pages\":3,\"history\":true}".toByteArray())
    private fun row(i: String = id, v: String = ver, size: Long = 681_877_197, title: String = "片名") =
        "{\"id\":\"$i\",\"ver\":\"$v\",\"title\":\"$title\",\"site\":\"xvideos.com\",\"height\":1080,\"size\":$size,\"time\":\"2026-12-25 01:00\"}"

    @Test fun list() {
        val p = page(row(), row(title = ""), row(title = "a\\u202eb\\nc"))
        assertEquals(3, p.pages); assertEquals(listOf("片名", "（沒有片名）", "abc"), p.videos.map { it.title })
        assertEquals("/v1/media/$id/$ver", p.videos[0].path); assertEquals("xvideos.com・1080p・681 MB・2026-12-25 01:00", p.videos[0].label)
        assertEquals(listOf(0, 754, 0, 0), page(row(), *listOf("754", "-3", "\"x\"").map { row().dropLast(1) + ",\"at\":$it}" }.toTypedArray()).videos.map { it.at })
        // 會改到請求路徑的東西一律不要
        assertEquals(0, page(row(i = "../x"), row(i = id.uppercase()), row(v = "$ver/0"), row(i = "$id "), row(size = 0), row(size = -5), "5", "null").videos.size)
        for (bad in listOf("", "[]", "{}", "<html>")) assertTrue(runCatching { PcVideos.parse(bad.toByteArray()) }.exceptionOrNull() is PcError)
    }

    @Test fun words() {
        assertEquals("0:00", PcVideos.clock(-5)); assertEquals("1:05", PcVideos.clock(65_999)); assertEquals("1:02:03", PcVideos.clock(3_723_000))
        assertEquals("1 MB", PcVideos.size(5)); assertEquals("1.2 GB", PcVideos.size(1_234_000_000))
        assertTrue(PcText.error(PcError("NOT_ALLOWED")).contains("可以看這台電腦下載好的影片"))
        for (c in listOf("GONE", "CHANGED", "BUSY")) assertFalse(PcText.error(PcError(c)).contains(c))
    }
}
