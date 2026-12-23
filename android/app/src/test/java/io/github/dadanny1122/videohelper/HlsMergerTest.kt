package io.github.dadanny1122.videohelper

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.file.Files

/**
 * P4-3：片段 → MP4。樣本由 ffmpeg 產生（160x90、4 秒、29.97 fps、兩段）：
 * ts0/ts1＝H.264（每 3 格有 2 個 B 畫格）＋AAC；avinit/av0/av1＝fMP4 的 AV1＋AAC。
 * 開發時另外跟 ffmpeg 的結果逐格比對過（格數、時間、關鍵畫格、解碼後的畫面和聲音，09 §6.9）。
 */
class HlsMergerTest {
    private val dir: File = Files.createTempDirectory("vhmerge").toFile()
    private val out = File(dir, "out.mp4")
    private fun fx(n: String) = File(System.getProperty("user.dir"), "src/geckoDebug/assets/vhtest/hls/$n")
    private val ts = listOf(fx("ts0.ts"), fx("ts1.ts"))
    private val av = listOf(fx("av0.m4s"), fx("av1.m4s"))
    private fun file(n: String, b: ByteArray) = File(dir, n).apply { writeBytes(b) }

    @After fun clean() { dir.deleteRecursively() }

    /** 只讀測試要看的表：每一格的顯示時間（毫秒）、大小、位置、關鍵畫格 */
    private class Seen(val entry: String, val ms: List<Double>, val sizes: List<Int>, val at: List<Long>, val keys: List<Int>?, val bytes: ByteArray, /** 檔案寫的播放長度（毫秒） */ val shown: Long?) {
        fun sample(i: Int) = bytes.copyOfRange(at[i].toInt(), at[i].toInt() + sizes[i])
        val sorted get() = ms.sorted()
    }

    private fun read(f: File = out): Map<String, Seen> {
        val b = f.readBytes(); val bb = ByteBuffer.wrap(b)
        fun kids(from: Int, to: Int): List<Triple<String, Int, Int>> { val l = ArrayList<Triple<String, Int, Int>>(); var p = from
            while (p < to) { val n = bb.getInt(p); val size = if (n == 1) bb.getLong(p + 8).toInt() else n; l += Triple(String(b, p + 4, 4), p + 8, p + size); p += size }
            assertEquals(to, p); return l }
        fun find(at: Triple<String, Int, Int>, vararg path: String): Triple<String, Int, Int>? { var x = at; for (n in path) x = kids(x.second, x.third).firstOrNull { it.first == n } ?: return null; return x }
        fun rows(x: Triple<String, Int, Int>?, cols: Int) = x?.let { (0 until bb.getInt(it.second + 4)).map { r -> IntArray(cols) { c -> bb.getInt(x.second + 8 + 4 * (r * cols + c)) } } }
        val top = kids(0, b.size); assertEquals(listOf("ftyp", "mdat", "moov"), top.map { it.first })
        return kids(top[2].second, top[2].third).filter { it.first == "trak" }.associate { t ->
            val scale = bb.getInt(find(t, "mdia", "mdhd")!!.second + 12).toDouble()
            val skip = find(t, "edts", "elst")?.let { bb.getLong(it.second + 16) } ?: 0
            val stbl = find(t, "mdia", "minf", "stbl")!!
            val dur = rows(find(stbl, "stts"), 2)!!.flatMap { r -> List(r[0]) { r[1] } }
            val off = rows(find(stbl, "ctts"), 2)?.flatMap { r -> List(r[0]) { r[1] } } ?: List(dur.size) { 0 }
            val z = find(stbl, "stsz")!!; val sizes = (0 until bb.getInt(z.second + 8)).map { bb.getInt(z.second + 12 + 4 * it) }
            val stsc = rows(find(stbl, "stsc"), 3)!!; val at = ArrayList<Long>()
            rows(find(stbl, "stco"), 1)!!.forEachIndexed { c, r -> var p = r[0].toLong(); repeat(stsc.last { it[0] <= c + 1 }[1]) { p.let { x -> at += x }; p += sizes[at.size - 1] } }
            assertEquals(dur.size, off.size); assertEquals(dur.size, sizes.size); assertEquals(dur.size, at.size)
            var d = 0L
            val kind = String(b, find(t, "mdia", "hdlr")!!.second + 8, 4)
            kind to Seen(kids(find(stbl, "stsd")!!.second + 8, find(stbl, "stsd")!!.third).single().first, dur.mapIndexed { i, v -> ((d + off[i] - skip) * 1000 / scale).also { d += v } }, sizes, at, rows(find(stbl, "stss"), 1)?.map { it[0] - 1 }, b, find(t, "edts", "elst")?.let { bb.getLong(it.second + 8) })
        }
    }
    private fun steps(ms: List<Double>) = ms.zipWithNext { a, b -> b - a }
    private fun even(ms: List<Double>, step: Double) = steps(ms).drop(1).forEach { assertEquals(step, it, 0.05) }
    private fun bad(code: String, init: File?, segs: List<File>) = assertEquals(code, runCatching { HlsMerger.merge(init, segs, out) }.exceptionOrNull()?.let { (it as? HlsBad)?.code ?: it.javaClass.simpleName })

    // ---------- 正常 ----------
    @Test fun tsKeepsEveryFrameEvenlySpaced() {
        val s = HlsMerger.merge(null, ts, out)
        val v = read().getValue("vide"); val a = read().getValue("soun")
        assertEquals("avc1", v.entry); assertEquals("mp4a", a.entry)
        assertEquals(120, v.ms.size)                                         // P4-0 用內建工具會少 1 格
        assertEquals(120, v.ms.distinct().size); even(v.sorted, 1001 / 30.0)  // 也沒有重複的時間
        assertTrue(v.ms != v.sorted)                                         // 樣本真的有 B 畫格
        assertEquals(listOf(0, 30, 60, 90), v.keys); assertEquals(4.0, s, 0.1)
        assertTrue(v.shown!! >= v.sorted.last() + 33)                        // 寫的長度要蓋到最後一格，不然播放器會切掉結尾
        even(a.sorted, 1024 / 44.1); assertEquals(4.0, a.sorted.last() / 1000, 0.1)
        assertEquals(0.0, v.sorted.first(), 0.05); assertEquals(0.0, a.sorted.first(), 0.05)
    }

    @Test fun samplesAreMp4Style() {
        HlsMerger.merge(null, ts, out)
        val v = read().getValue("vide"); val a = read().getValue("soun")
        for (i in v.sizes.indices) {                                         // 每個 NAL 前面是長度，加起來剛好一格；沒有分隔用的 NAL
            val b = ByteBuffer.wrap(v.sample(i)); var p = 0
            while (p < b.capacity()) { assertTrue(b.get(p + 4).toInt() and 0x1F != 9); p += 4 + b.getInt(p) }
            assertEquals(b.capacity(), p)
        }
        a.sizes.indices.forEach { val b = a.sample(it); assertTrue(!(b[0] == 0xFF.toByte() && b[1].toInt() and 0xF0 == 0xF0)) }      // 沒有 ADTS 標頭
    }

    @Test fun fmp4Av1() {
        val s = HlsMerger.merge(fx("avinit.mp4"), av, out)
        val v = read().getValue("vide")
        assertEquals("av01", v.entry); assertEquals(120, v.ms.size); even(v.sorted, 1001 / 30.0); assertEquals(4.0, s, 0.1)
        assertEquals(0, v.keys!!.first()); assertTrue(read().getValue("soun").sizes.size > 170)
    }

    @Test fun codecFromInit() {
        assertEquals("video/av01", HlsMerger.videoMime(fx("avinit.mp4")))
        for (b in listOf(ByteArray(0), ByteArray(100), "<html>".repeat(50).toByteArray())) assertEquals(null, HlsMerger.videoMime(file("i", b)))
    }

    // ---------- 時間 ----------
    @Test fun everySegmentStartsFromZero() {                                 // 有的網站每段都重新計時，有標或沒標都要接得起來
        for (tagged in listOf(true, false)) {
            val s = HlsMerger.merge(null, ts + ts + ts, out, jumps = { tagged && it > 0 })
            assertEquals(12.0, s, 0.5)
            val r = read()
            for (t in r.values) steps(t.sorted).forEach { assertTrue("$it", it in 0.0..250.0) }
            assertEquals(r.getValue("vide").sorted.last(), r.getValue("soun").sorted.last(), 120.0)      // 影音沒有越差越多
        }
    }

    @Test fun startsInTheMiddle() {
        assertEquals(2.0, HlsMerger.merge(null, ts.drop(1), out), 0.1); assertEquals(0.0, read().getValue("vide").sorted.first(), 0.05)
        assertEquals(2.0, HlsMerger.merge(fx("avinit.mp4"), av.drop(1), out), 0.1); assertEquals(0.0, read().getValue("vide").sorted.first(), 0.05)
    }

    /** 後面的片段晚 1 秒開始：影像、聲音都要停 1 秒，不能只挪其中一個 */
    @Test fun gapKeepsSoundInSync() {
        val b = av[1].readBytes(); val text = String(b, Charsets.ISO_8859_1); val bb = ByteBuffer.wrap(b)
        var i = text.indexOf("tfdt")
        for (scale in listOf(30_000L, 44_100L)) { assertEquals(1, b[i + 4].toInt()); bb.putLong(i + 8, bb.getLong(i + 8) + scale); i = text.indexOf("tfdt", i + 4) }
        HlsMerger.merge(fx("avinit.mp4"), listOf(av[0], file("late.m4s", b)), out)
        for (t in read().values) { assertEquals(1, steps(t.sorted).count { it > 900 }); assertEquals(5.0, t.sorted.last() / 1000, 0.1) }
    }

    // ---------- 不能合成的 ----------
    private fun packets(pid: Int, change: (ByteArray, Int) -> Unit): ByteArray = ts[0].readBytes().also { b ->
        for (p in b.indices step 188) if ((b[p + 1].toInt() and 0x1F shl 8) or (b[p + 2].toInt() and 0xFF) == pid) change(b, p)
    }
    private val pmt: Int by lazy { val b = ts[0].readBytes(); val p = b.indices.step(188).first { b[it + 1].toInt() and 0x1F == 0 && b[it + 2].toInt() == 0 }; (b[p + 15].toInt() and 0x1F shl 8) or (b[p + 16].toInt() and 0xFF) }
    /** 把節目表裡的一種格式改成另一種 */
    private fun type(from: Int, to: Int) = file("t.ts", packets(pmt) { b, p -> val i = (p + 5 until p + 60).first { b[it].toInt() and 0xFF == from && b[it + 1].toInt() and 0xE0 == 0xE0 }; b[i] = to.toByte() })

    @Test fun encryptedOrUnknownFormatsStop() {
        bad("HLS_ENCRYPTED", null, listOf(file("s.ts", packets(0x100) { b, p -> b[p + 3] = (b[p + 3].toInt() or 0x80).toByte() })))
        bad("HLS_ENCRYPTED", null, listOf(type(0x1B, 0xDB)))
        bad("HLS_VIDEO_CODEC", null, listOf(type(0x1B, 0x24)))
        bad("HLS_AUDIO_CODEC", null, listOf(type(0x0F, 0x03)))               // 不能默默變成沒聲音
        val b = fx("avinit.mp4").readBytes(); val x = String(b, Charsets.ISO_8859_1); val i = x.indexOf("av01", x.indexOf("stsd")); "encv".toByteArray().copyInto(b, i)
        bad("HLS_ENCRYPTED", file("i.mp4", b), av)
    }

    @Test fun brokenFilesStop() {
        bad("HLS_BAD_TS", null, listOf(file("h.ts", "<html>".repeat(100).toByteArray())))
        bad("HLS_NO_VIDEO", null, listOf(file("e.ts", ByteArray(0))))
        bad("HLS_BAD_FMP4", fx("avinit.mp4"), listOf(file("h.m4s", "<html>".repeat(100).toByteArray())))
        bad("HLS_BAD_FMP4", file("x.mp4", ByteArray(100)), av)
        bad("HLS_BAD_FMP4", fx("avinit.mp4"), listOf(file("c.m4s", av[0].readBytes().copyOf(3000))))
    }

    /** 亂改內容：只能正常做完或丟例外，不能卡住、不能要一大塊記憶體 */
    @Test(timeout = 60_000) fun randomDamageNeverHangs() {
        val r = java.util.Random(7)
        val sources = listOf(null to ts[0].readBytes(), fx("avinit.mp4").readBytes() to av[0].readBytes())
        repeat(400) { k ->
            val (i, s) = sources[k % 2]; val seg = s.copyOf(); val init = i?.copyOf()
            repeat(1 + r.nextInt(8)) { if (init != null && it % 2 == 0) init[r.nextInt(init.size)] = r.nextInt().toByte() else seg[r.nextInt(minOf(seg.size, 3000))] = r.nextInt().toByte() }
            val e = runCatching { HlsMerger.merge(init?.let { file("ri", it) }, listOf(file("rs", seg)), out) }.exceptionOrNull()
            assertTrue("$e", e == null || e is Exception)
        }
    }

    @Test fun stops() {
        var n = 0
        assertTrue(runCatching { HlsMerger.merge(null, ts, out, stopped = { ++n > 1 }) }.exceptionOrNull() is IOException); assertEquals(2, n)
    }

    @Test fun longVideo() {                                                   // 約 40 分鐘
        val s = HlsMerger.merge(null, List(1200) { ts[it % 2] }, out)
        assertEquals(2400.0, s, 80.0); assertEquals(72_000, read().getValue("vide").ms.size)
    }
}
