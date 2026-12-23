package io.github.dadanny1122.videohelper

import java.io.BufferedInputStream
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer

/** 片段合不起來（code 只有代碼，可以寫進紀錄） */
class HlsBad(val code: String) : IOException(code) {
    /** true＝影片本身的格式不支援，重試也沒用；false＝內容壞了，重新下載可能會好 */
    val unsupported get() = code in setOf("HLS_ENCRYPTED", "HLS_VIDEO_CODEC", "HLS_AUDIO_CODEC", "HLS_SIZE_CHANGED", "HLS_AUDIO_CHANGED", "HLS_TS_FRAMES")
}

/**
 * 把下載好的片段合成一個一般的 MP4（P4-3，docs/mobile/09 §6.9）。不重新壓縮，只換包裝。
 *
 * 自己讀片段，不用 Android 的 MediaExtractor／MediaMuxer：實測會少一格、有 B 畫格時顯示時間重複（12 §4），
 * 而且寫 AV1 要 Android 14。純 Kotlin、不碰 Android API；合成後 [Finisher] 仍會用 Android 的 MediaExtractor 驗一次。
 *
 * - TS（沒有 init）：H.264＋AAC（ADTS）
 * - fMP4（有 init）：編碼設定照抄 init，H.264、HEVC、AV1 都一樣處理
 */
object HlsMerger {
    /** stopped 回 true 就丟例外停下來；片段有問題丟 [HlsBad] 或其他例外；寫不進去丟 [HlsWriteFailed]。回傳影像的秒數 */
    fun merge(init: File?, segments: List<File>, out: File, jumps: (Int) -> Boolean = { false }, stopped: () -> Boolean = { false }): Double {
        Mp4Writer(out).use { w ->
            val r: Reader = if (init != null) Fmp4Reader(init, w) else TsReader(w)
            segments.forEachIndexed { i, s ->
                if (stopped()) throw IOException("stopped")
                r.segment(s, jumps(i))
            }
            val tracks = r.finish()
            w.finish(tracks)
            return tracks.first { it.video }.seconds()
        }
    }

    /** jump＝清單標了「這裡時間可能重來」 */
    private interface Reader { fun segment(f: File, jump: Boolean); fun finish(): List<Mp4Track> }

    /**
     * 影像和聲音的第一格常差幾十毫秒：晚開始的那條，把第一格拉長補上，後面的就都對齊。
     * （用「空白編輯」也可以，但不是每個播放器都支援。）first＝第一格的顯示時間（秒）
     */
    private fun align(tracks: List<Pair<Mp4Track, Double>>): List<Mp4Track> {
        val t0 = tracks.minOf { it.second }
        for ((t, first) in tracks) if (t.durs.size > 1) t.durs[0] += Math.round((first - t0) * t.timescale)
        return tracks.map { it.first }
    }

    // ==================== TS ====================

    private const val HZ = 90_000L                       // TS 的時間單位
    private const val WRAP = 1L shl 33                   // TS 的時間只有 33 位元，約 26.5 小時繞一圈
    private const val MAX_FRAME = 32 shl 20
    private const val PACKET = 188

    private class Bytes {
        var a = ByteArray(1 shl 16)
        var n = 0
        fun add(b: ByteArray, off: Int, len: Int) {
            if (n + len > MAX_FRAME) throw HlsBad("HLS_FRAME_TOO_BIG")
            if (n + len > a.size) a = a.copyOf(maxOf(a.size * 2, n + len))
            System.arraycopy(b, off, a, n, len); n += len
        }
    }

    /** 時間接不起來（廣告、換源、每段從 0 開始）時，把後面整個往後挪，影像聲音挪一樣多 */
    private class Clock {
        var shift = 0L
        var end = 0L                                     // 目前最晚寫到哪裡
        var tagged = false                               // 清單有標 DISCONTINUITY
    }

    private class Stream(val pid: Int, val video: Boolean) {
        var pes = Bytes()
        var open = false                                 // 收到 PES 開頭了
        var body = -1                                    // 內容從哪裡開始；-1＝開頭還沒收齊
        var pts: Long? = null                            // 挪過的時間；null＝這一包沒寫時間
        var dts = 0L
        var counter = -1
        var lastRaw: Long? = null
        var end: Long? = null                            // 這條寫到哪裡（挪過的時間）
    }

    private class TsReader(private val w: Mp4Writer) : Reader {
        private var pmtPid = -1
        private val sections = HashMap<Int, Bytes>()
        private var streams = HashMap<Int, Stream>()
        private var videoPid = -1
        private var audioPid = -1
        private val clock = Clock()
        private val h264 = H264(w)
        private val aac = Aac(w)
        private var known = false                        // 讀到節目表了

        override fun segment(f: File, jump: Boolean) {
            clock.tagged = jump
            streams.values.forEach { it.counter = -1 }
            BufferedInputStream(FileInputStream(f), 1 shl 18).use { s ->
                val p = ByteArray(PACKET)
                while (true) {
                    var n = 0
                    while (n < PACKET) { val k = s.read(p, n, PACKET - n); if (k < 0) break; n += k }
                    if (n < PACKET) break                // 結尾不滿一包的不要
                    if (p[0] != 0x47.toByte()) throw HlsBad("HLS_BAD_TS")
                    packet(p)
                }
            }
        }

        private fun u(p: ByteArray, i: Int) = p[i].toInt() and 0xFF

        private fun packet(p: ByteArray) {
            if (u(p, 1) and 0x80 != 0) return            // 傳輸錯誤
            val start = u(p, 1) and 0x40 != 0
            val pid = (u(p, 1) and 0x1F shl 8) or u(p, 2)
            val s = streams[pid]
            if (pid != 0 && pid != pmtPid && s == null) return
            if (u(p, 3) and 0xC0 != 0) throw HlsBad("HLS_ENCRYPTED")
            if (u(p, 3) and 0x10 == 0) return            // 沒有內容
            val at = if (u(p, 3) and 0x20 != 0) 5 + u(p, 4) else 4
            if (at >= PACKET) return
            if (s == null) { section(pid, p, at, start); return }
            val c = u(p, 3) and 0x0F
            if (c == s.counter) return                   // 同一包送兩次
            s.counter = c
            if (start) { flush(s); s.open = true }
            if (!s.open) return
            s.pes.add(p, at, PACKET - at)
            // 時間在一包開始時就要算：等到收完才算，換段時舊的會排在新的後面
            if (s.body < 0) header(s)
            val len = (u(s.pes.a, 4) shl 8) or u(s.pes.a, 5)
            if (s.body >= 0 && len > 0 && s.pes.n >= 6 + len) flush(s)
        }

        /** PAT、PMT：可能跨好幾包 */
        private fun section(pid: Int, p: ByteArray, from: Int, start: Boolean) {
            var at = from
            if (start) { at += 1 + u(p, at); sections[pid] = Bytes() }
            val b = sections[pid] ?: return
            if (at >= PACKET) return
            b.add(p, at, PACKET - at)
            if (b.n < 3) return
            val len = 3 + ((u(b.a, 1) and 0x0F shl 8) or u(b.a, 2))
            if (b.n < len) return
            sections.remove(pid)
            if (len < 12) return
            val end = len - 4                            // 最後 4 個位元組是檢查碼
            if (pid == 0 && u(b.a, 0) == 0) {
                var i = 8
                while (i + 4 <= end) {
                    if ((u(b.a, i) shl 8) or u(b.a, i + 1) != 0) { pmtPid = (u(b.a, i + 2) and 0x1F shl 8) or u(b.a, i + 3); break }
                    i += 4
                }
            } else if (pid == pmtPid && u(b.a, 0) == 2) program(b.a, end)
        }

        private fun program(a: ByteArray, end: Int) {
            var v = -1; var s = -1
            var i = 12 + ((u(a, 10) and 0x0F shl 8) or u(a, 11))
            while (i + 5 <= end) {
                val pid = (u(a, i + 1) and 0x1F shl 8) or u(a, i + 2)
                when (u(a, i)) {
                    0x1B -> if (v < 0) v = pid
                    0x0F -> if (s < 0) s = pid
                    0xDB, 0xCF, 0xC1, 0xC2 -> throw HlsBad("HLS_ENCRYPTED")                     // SAMPLE-AES
                    0x01, 0x02, 0x10, 0x24, 0x33 -> throw HlsBad("HLS_VIDEO_CODEC")
                    0x03, 0x04, 0x11, 0x81, 0x87 -> throw HlsBad("HLS_AUDIO_CODEC")              // 不要默默變成沒聲音
                }
                i += 5 + ((u(a, i + 3) and 0x0F shl 8) or u(a, i + 4))
            }
            if (v < 0) throw HlsBad("HLS_NO_VIDEO")
            if (known && (audioPid < 0) != (s < 0)) throw HlsBad("HLS_AUDIO_CHANGED")
            known = true
            if (v == videoPid && s == audioPid) return
            // 換了編號：舊的先收完，時間接著算
            val old = streams
            old.values.forEach(::flush)
            streams = HashMap()
            fun take(pid: Int, video: Boolean) { streams[pid] = Stream(pid, video).also { n -> old.values.firstOrNull { it.video == video }?.let { n.lastRaw = it.lastRaw; n.end = it.end } } }
            take(v, true)
            if (s >= 0) take(s, false)
            videoPid = v; audioPid = s
        }

        private fun flush(s: Stream) {
            val b = s.pes
            if (s.open && s.body >= 0) {
                // 有寫長度就照長度，後面多的不要
                val len = (u(b.a, 4) shl 8) or u(b.a, 5)
                val to = if (len > 0) minOf(b.n, 6 + len) else b.n
                if (s.body <= to) pes(s, b.a, s.body, to)
            }
            b.n = 0; s.open = false; s.body = -1; s.pts = null
        }

        private fun stamp(a: ByteArray, i: Int): Long =
            ((u(a, i).toLong() shr 1 and 7) shl 30) or (u(a, i + 1).toLong() shl 22) or ((u(a, i + 2).toLong() shr 1) shl 15) or (u(a, i + 3).toLong() shl 7) or (u(a, i + 4).toLong() shr 1)

        /** PES 開頭：收齊了才讀 */
        private fun header(s: Stream) {
            val a = s.pes.a
            if (s.pes.n < 9 || s.pes.n < 9 + u(a, 8)) return
            if (a[0].toInt() != 0 || a[1].toInt() != 0 || a[2].toInt() != 1) { s.open = false; s.pes.n = 0; return }
            if (u(a, 6) and 0x30 != 0) throw HlsBad("HLS_ENCRYPTED")
            s.body = 9 + u(a, 8)
            val flags = u(a, 7) shr 6
            if (flags and 2 == 0 || u(a, 8) < 5 || (flags == 3 && u(a, 8) < 10)) return
            val pts = stamp(a, 9)
            val dts = if (flags == 3) stamp(a, 14) else pts
            s.dts = time(s, dts)
            s.pts = s.dts + signed(pts - dts)
            s.end = maxOf(s.end ?: s.dts, s.dts)
            clock.end = maxOf(clock.end, s.dts)
        }

        private fun pes(s: Stream, a: ByteArray, from: Int, to: Int) {
            val p = s.pts
            if (!s.video) { val e = aac.pes(a, from, to, p); s.end = maxOf(s.end ?: e, e); clock.end = maxOf(clock.end, e) }
            else if (p != null) h264.frame(a, from, to, p, s.dts)
            else h264.more(a, from, to)
        }

        private fun signed(d: Long): Long { val m = Math.floorMod(d, WRAP); return if (m >= WRAP / 2) m - WRAP else m }

        /** 33 位元的時間 → 一直往前走的時間 */
        private fun time(s: Stream, raw: Long): Long {
            val last = s.lastRaw ?: streams.values.firstNotNullOfOrNull { it.lastRaw }
            val full = if (last == null) raw else last + signed(raw - last)
            s.lastRaw = full
            val end = s.end
            val t = full + clock.shift
            if (end == null || t in end - HZ..end + (if (clock.tagged) 1 else 10) * HZ) return t
            clock.shift = clock.end + FRAME - full
            return clock.end + FRAME
        }

        override fun finish(): List<Mp4Track> {
            streams.values.forEach(::flush)
            h264.finish()
            val v = h264.track?.takeIf { it.sizes.size > 0 } ?: throw HlsBad("HLS_NO_VIDEO")
            val a = aac.track?.takeIf { it.sizes.size > 0 }
            if (audioPid >= 0 && a == null) throw HlsBad("HLS_NO_AUDIO")
            return align(listOfNotNull(v to h264.firstPts / HZ.toDouble(), a?.let { it to aac.first / HZ.toDouble() }))
        }

        private companion object { const val FRAME = 3000L }         // 接起來的地方隔一格
    }

    /** H.264：PES 裡的 NAL → MP4 的一格 */
    private class H264(private val w: Mp4Writer) {
        var track: Mp4Track? = null
        var firstPts = 0L
        private val au = Bytes()                         // 還沒寫出去的那一格（Annex B 原樣）
        private var pts = 0L
        private var dts = 0L
        private var has = false
        private var lastDts = 0L
        private val out = Bytes()
        private var sps: ByteArray? = null
        private var pps: ByteArray? = null
        private var size: Sps? = null

        fun frame(a: ByteArray, from: Int, to: Int, p: Long, d: Long) {
            // 開頭不是新的 NAL＝上一格的尾巴
            val s = startCode(a, from, to)
            var i = from
            while (i < s && a[i].toInt() == 0) i++
            if (i < s) more(a, from, s)
            write()
            au.n = 0; au.add(a, s, to - s)
            pts = p; dts = d; has = true
        }

        fun more(a: ByteArray, from: Int, to: Int) { if (has) au.add(a, from, to - from) }
        fun finish() { write(); track?.let { t -> if (t.sizes.size > 0) t.durs.add(if (t.durs.size > 0) t.durs[t.durs.size - 1] else 3000) } }

        /** 下一個 00 00 01 的位置，沒有就回 to */
        private fun startCode(a: ByteArray, from: Int, to: Int): Int {
            var i = from
            while (i + 3 <= to) {
                val c = a[i + 2].toInt()
                if (c > 1 || c < 0) i += 3
                else if (c == 1) { if (a[i].toInt() == 0 && a[i + 1].toInt() == 0) return i; i += 3 }
                else i++
            }
            return to
        }

        private fun write() {
            if (!has) return
            has = false
            val a = au.a
            out.n = 0
            var key = false; var picture = false; var delimiters = 0
            var s = startCode(a, 0, au.n)
            while (s < au.n) {
                val from = s + 3
                val next = startCode(a, from, au.n)
                var to = next
                while (to > from && a[to - 1].toInt() == 0) to--
                s = next
                if (to <= from) continue
                when (a[from].toInt() and 0x1F) {
                    9 -> { delimiters++; continue }
                    10, 11, 12 -> continue
                    7 -> { val b = a.copyOfRange(from, to); if (sps == null) { sps = b; size = Sps.parse(b) } else if (b.contentEquals(sps)) continue else if (!Sps.parse(b).sameSize(size!!)) throw HlsBad("HLS_SIZE_CHANGED") }
                    8 -> { val b = a.copyOfRange(from, to); if (pps == null) pps = b; if (b.contentEquals(pps)) continue }
                    6 -> if (recovery(a, from + 1, to)) key = true
                    5 -> { key = true; picture = true }
                    1, 2, 3, 4 -> picture = true
                }
                out.add(Mp4Writer.u32((to - from).toLong()), 0, 4); out.add(a, from, to - from)
            }
            if (delimiters > 1) throw HlsBad("HLS_TS_FRAMES")          // 一包好幾格、只有一個時間
            if (!picture) return
            val t = track ?: run {
                if (!key || sps == null || pps == null) return           // 要從可以開始播的格開始
                Mp4Track(true, HZ.toInt(), entry(), size!!.shownWidth, size!!.height).also { track = it }
            }
            if (t.sizes.size == 0) { firstPts = pts; lastDts = dts } else { val d = maxOf(dts, lastDts + 1); t.durs.add(d - lastDts); lastDts = d }
            if (key) t.keys.add(t.sizes.size.toLong())
            t.offs.add(pts - lastDts)
            if (t.sizes.size == 0) t.mediaTime = maxOf(0, pts - lastDts)
            w.sample(t, out.a, 0, out.n)
        }

        /** SEI 裡的「從這裡可以開始播」（recovery point） */
        private fun recovery(a: ByteArray, from: Int, to: Int): Boolean {
            var i = from
            while (i + 2 < to) {
                var type = 0; while (i < to && a[i] == 0xFF.toByte()) { type += 255; i++ }; if (i >= to) return false; type += a[i++].toInt() and 0xFF
                var n = 0; while (i < to && a[i] == 0xFF.toByte()) { n += 255; i++ }; if (i >= to) return false; n += a[i++].toInt() and 0xFF
                if (type == 6) return true
                i += n
            }
            return false
        }

        private fun entry(): ByteArray {
            val z = size!!; val s = sps!!; val p = pps!!
            var c = byteArrayOf(1, s[1], s[2], s[3], 0xFF.toByte(), 0xE1.toByte()) + Mp4Writer.u16(s.size) + s + 1.toByte() + Mp4Writer.u16(p.size) + p
            if (z.high) c = c + byteArrayOf((0xFC or z.chroma).toByte(), (0xF8 or z.luma).toByte(), (0xF8 or z.chromaDepth).toByte(), 0)
            val shape = if (z.sarW != z.sarH) Mp4Writer.box("pasp", Mp4Writer.u32(z.sarW.toLong()), Mp4Writer.u32(z.sarH.toLong())) else ByteArray(0)
            return Mp4Writer.box("avc1", ByteArray(6), Mp4Writer.u16(1), ByteArray(16), Mp4Writer.u16(z.width), Mp4Writer.u16(z.height),
                Mp4Writer.u32(0x480000), Mp4Writer.u32(0x480000), ByteArray(4), Mp4Writer.u16(1), ByteArray(32), Mp4Writer.u16(24), Mp4Writer.u16(0xFFFF), Mp4Writer.box("avcC", c), shape)
        }
    }

    /** H.264 的畫面設定：只讀大小、形狀和 avcC 需要的欄位 */
    internal class Sps(val width: Int, val height: Int, val high: Boolean, val chroma: Int, val luma: Int, val chromaDepth: Int, val sarW: Int, val sarH: Int) {
        val shownWidth get() = (width.toLong() * sarW / sarH).toInt()
        fun sameSize(o: Sps) = width == o.width && height == o.height

        private class Bits(val b: ByteArray, var at: Int = 0) {
            fun bit(): Int { val v = b[at shr 3].toInt() shr (7 - (at and 7)) and 1; at++; return v }
            fun bits(n: Int): Int { var v = 0; repeat(n) { v = v shl 1 or bit() }; return v }
            fun ue(): Int { var z = 0; while (bit() == 0) if (++z > 31) throw HlsBad("HLS_BAD_SPS"); return ((1L shl z) - 1 + (if (z == 0) 0 else bits(z).toLong() and 0xFFFFFFFFL)).toInt() }
            fun se(): Int { val v = ue(); return if (v and 1 == 1) (v + 1) / 2 else -(v / 2) }
        }

        companion object {
            private val HIGH = setOf(100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135)
            private val SAR = arrayOf(1 to 1, 1 to 1, 12 to 11, 10 to 11, 16 to 11, 40 to 33, 24 to 11, 20 to 11, 32 to 11, 80 to 33, 18 to 11, 15 to 11, 64 to 33, 160 to 99, 4 to 3, 3 to 2, 2 to 1)

            fun parse(nal: ByteArray): Sps = try { read(nal) } catch (e: IndexOutOfBoundsException) { throw HlsBad("HLS_BAD_SPS") }

            private fun read(nal: ByteArray): Sps {
                // 拿掉 00 00 03 的 03
                val o = java.io.ByteArrayOutputStream()
                var zeros = 0
                for (i in 1 until nal.size) { val c = nal[i].toInt(); if (zeros >= 2 && c == 3) { zeros = 0; continue }; o.write(c); zeros = if (c == 0) zeros + 1 else 0 }
                val b = Bits(o.toByteArray())
                val profile = b.bits(8); b.bits(16); b.ue()
                val high = profile in HIGH
                var chroma = 1; var luma = 0; var cd = 0; var planes = 0
                if (high) {
                    chroma = b.ue(); if (chroma == 3) planes = b.bit()
                    luma = b.ue(); cd = b.ue(); b.bit()
                    if (b.bit() == 1) for (i in 0 until if (chroma != 3) 8 else 12) if (b.bit() == 1) { var last = 8; var next = 8; repeat(if (i < 6) 16 else 64) { if (next != 0) next = (last + b.se() + 256) % 256; if (next != 0) last = next } }
                }
                b.ue()
                when (b.ue()) { 0 -> b.ue(); 1 -> { b.bit(); b.se(); b.se(); repeat(b.ue().coerceAtMost(255)) { b.se() } } }
                b.ue(); b.bit()
                val mbW = b.ue() + 1; val mapH = b.ue() + 1; val frameOnly = b.bit()
                if (frameOnly == 0) b.bit()
                b.bit()
                var w = mbW * 16; var h = mapH * 16 * (2 - frameOnly)
                if (b.bit() == 1) {
                    val cx = if (chroma == 0 || planes == 1 || chroma == 3) 1 else 2
                    val cy = (if (chroma == 1) 2 else 1) * (2 - frameOnly)
                    val l = b.ue(); val r = b.ue(); val t = b.ue(); val d = b.ue()
                    w -= (l + r) * cx; h -= (t + d) * cy
                }
                var sar = 1 to 1
                if (b.bit() == 1 && b.bit() == 1) { val k = b.bits(8); sar = if (k == 255) b.bits(16) to b.bits(16) else SAR.getOrElse(k) { 1 to 1 } }
                if (sar.first <= 0 || sar.second <= 0) sar = 1 to 1
                if (w !in 16..16384 || h !in 16..16384) throw HlsBad("HLS_BAD_SPS")
                return Sps(w, h, high, chroma, luma, cd, sar.first, sar.second)
            }
        }
    }

    /** AAC：一包裡有好幾個片段，每個前面都有 ADTS 標頭；MP4 要一格一個、不能有標頭 */
    private class Aac(private val w: Mp4Writer) {
        var track: Mp4Track? = null
        var first = 0L
        private val rest = Bytes()                       // 跨到下一包的片段
        private var head = -1                            // 編碼、取樣率、聲道：中途不能變
        private var rate = 0
        private var next = 0L                            // 下一格應該在哪裡（取樣數）

        /** 回傳寫到哪裡（1/90000 秒） */
        fun pes(a: ByteArray, from: Int, to: Int, pts: Long?): Long {
            val carried = rest.n
            rest.add(a, from, to - from)
            val b = rest.a
            var p = 0
            var t = pts
            while (rest.n - p >= 7) {
                fun u(i: Int) = b[p + i].toInt() and 0xFF
                if (u(0) != 0xFF || u(1) and 0xF6 != 0xF0) { p++; continue }          // 找下一個標頭
                val len = (u(3) and 3 shl 11) or (u(4) shl 3) or (u(5) shr 5)
                val skip = if (u(1) and 1 == 1) 7 else 9
                if (len <= skip) { p++; continue }
                if (p + len > rest.n) break
                if (u(6) and 3 != 0) throw HlsBad("HLS_AUDIO_CODEC")
                val h = (u(2) and 0xFD shl 8) or (u(3) and 0xC0)
                if (head < 0) start(h) else if (h != head) throw HlsBad("HLS_AUDIO_CHANGED")
                // 這一包的時間是「從這一包開始的第一個片段」的，上一包剩下的不算
                val stamped = t != null && p >= carried
                add(b, p + skip, len - skip, if (stamped) t else null)
                if (stamped) t = null
                p += len
            }
            System.arraycopy(b, p, b, 0, rest.n - p); rest.n -= p
            return if (track == null) pts ?: 0 else first + next * HZ / rate
        }

        private fun start(h: Int) {
            head = h
            val index = h shr 10 and 0xF
            rate = RATES.getOrNull(index) ?: throw HlsBad("HLS_AUDIO_CODEC")
            val kind = (h shr 14 and 3) + 1
            val ch = (h shr 8 and 1 shl 2) or (h shr 6 and 3)
            if (ch == 0) throw HlsBad("HLS_AUDIO_CODEC")
            val config = Mp4Writer.u16((kind shl 11) or (index shl 7) or (ch shl 3))
            fun tag(id: Int, vararg p: ByteArray): ByteArray { val n = p.sumOf { it.size }; return byteArrayOf(id.toByte(), n.toByte()) + p.fold(ByteArray(0)) { x, y -> x + y } }
            val esds = Mp4Writer.full("esds", 0, 0, tag(3, byteArrayOf(0, 2, 0), tag(4, byteArrayOf(0x40, 0x15), ByteArray(11), tag(5, config)), tag(6, byteArrayOf(2))))
            track = Mp4Track(false, rate, Mp4Writer.box("mp4a", ByteArray(6), Mp4Writer.u16(1), ByteArray(8), Mp4Writer.u16(if (ch == 7) 8 else ch), Mp4Writer.u16(16), ByteArray(4), Mp4Writer.u32(rate.toLong() shl 16), esds))
        }

        private fun add(b: ByteArray, off: Int, len: Int, pts: Long?) {
            val t = track!!
            if (t.sizes.size == 0) { if (pts == null) return; first = pts }
            else if (pts != null) {
                val at = (pts - first) * rate / HZ
                if (at - next >= FRAME / 2) { t.durs[t.durs.size - 1] += at - next; next = at }     // 中間缺一塊：上一格拉長，後面才對得上畫面
                else if (next - at >= FRAME / 2) { over = next - at }                                // 重疊：重複的丟掉
            }
            if (over >= FRAME / 2) { over -= FRAME; return }
            over = 0
            t.durs.add(FRAME); t.offs.add(0); next += FRAME
            w.sample(t, b, off, len)
        }
        private var over = 0L

        private companion object {
            const val FRAME = 1024L
            val RATES = intArrayOf(96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
        }
    }

    // ==================== fMP4 ====================

    /** fMP4 開頭寫的影像編碼（Android 的 MIME）；認不得回 null */
    fun videoMime(init: File): String? {
        if (init.length() > MAX_FRAME) return null
        val b = ByteBuffer.wrap(init.readBytes())
        return try {
            val moov = boxes(b, 0, b.capacity()).firstOrNull { it.type == "moov" } ?: return null
            boxes(b, moov.at, moov.end).filter { it.type == "trak" }.firstNotNullOfOrNull { t ->
                val stsd = b.find(t, "mdia", "minf", "stbl", "stsd") ?: return@firstNotNullOfOrNull null
                boxes(b, stsd.at + 8, stsd.end).firstNotNullOfOrNull { MIMES[it.type] }
            }
        } catch (e: IOException) { null } catch (e: IndexOutOfBoundsException) { null }
    }
    private val MIMES = mapOf("avc1" to "video/avc", "avc3" to "video/avc", "hvc1" to "video/hevc", "hev1" to "video/hevc", "av01" to "video/av01", "vp09" to "video/x-vnd.on2.vp9")

    private class Box(val type: String, val at: Int, val end: Int)

    private fun boxes(b: ByteBuffer, from: Int, to: Int): List<Box> {
        val out = ArrayList<Box>()
        var p = from
        while (p + 8 <= to) {
            var n = b.getInt(p).toLong() and 0xFFFFFFFFL
            var head = 8
            if (n == 1L && p + 16 <= to) { n = b.getLong(p + 8); head = 16 }
            if (n == 0L) n = (to - p).toLong()
            if (n < head || n > to - p) throw HlsBad("HLS_BAD_FMP4")
            val t = String(ByteArray(4) { b.get(p + 4 + it) }, Charsets.ISO_8859_1)
            out += Box(t, p + head, p + n.toInt())
            p += n.toInt()
        }
        return out
    }
    private fun ByteBuffer.find(b: Box, vararg path: String): Box? {
        var x = b
        for (t in path) x = boxes(this, x.at, x.end).firstOrNull { it.type == t } ?: return null
        return x
    }
    private fun ByteBuffer.version(b: Box) = get(b.at).toInt() and 0xFF
    private fun ByteBuffer.flags(b: Box) = getInt(b.at) and 0xFFFFFF
    private fun ByteBuffer.uint(i: Int) = getInt(i).toLong() and 0xFFFFFFFFL
    private fun ByteBuffer.copy(from: Int, to: Int) = ByteArray(to - from) { get(from + it) }

    private class Source(val id: Long, val track: Mp4Track, /** 開頭先空幾秒 */ val wait: Double, val dur: Long, val size: Long, val flags: Long) {
        var first: Long? = null                          // 第一格的解碼時間
        var next = 0L                                    // 下一段應該從哪裡開始
        var shift = 0L
    }

    private class Fmp4Reader(init: File, private val w: Mp4Writer) : Reader {
        private val sources: List<Source>

        init {
            if (init.length() > MAX_FRAME) throw HlsBad("HLS_BAD_FMP4")
            val b = ByteBuffer.wrap(init.readBytes())
            val moov = boxes(b, 0, b.capacity()).firstOrNull { it.type == "moov" } ?: throw HlsBad("HLS_BAD_FMP4")
            val defaults = b.find(moov, "mvex")?.let { m -> boxes(b, m.at, m.end).filter { it.type == "trex" }.associateBy { b.uint(it.at + 4) } } ?: emptyMap()
            val movie = b.find(moov, "mvhd")?.let { b.uint(it.at + if (b.version(it) == 1) 20 else 12) }?.takeIf { it > 0 }?.toDouble() ?: throw HlsBad("HLS_BAD_FMP4")
            val found = ArrayList<Source>()
            for (t in boxes(b, moov.at, moov.end).filter { it.type == "trak" }) {
                val kind = b.find(t, "mdia", "hdlr")?.let { String(b.copy(it.at + 8, it.at + 12), Charsets.ISO_8859_1) }
                val video = kind == "vide"
                if (!video && kind != "soun" || found.any { it.track.video == video }) continue      // 每種只要第一條
                val tkhd = b.find(t, "tkhd") ?: throw HlsBad("HLS_BAD_FMP4")
                val mdhd = b.find(t, "mdia", "mdhd") ?: throw HlsBad("HLS_BAD_FMP4")
                val stsd = b.find(t, "mdia", "minf", "stbl", "stsd") ?: throw HlsBad("HLS_BAD_FMP4")
                val entry = boxes(b, stsd.at + 8, stsd.end).singleOrNull() ?: throw HlsBad("HLS_BAD_FMP4")
                if (entry.type == "encv" || entry.type == "enca") throw HlsBad("HLS_ENCRYPTED")
                val id = b.uint(tkhd.at + if (b.version(tkhd) == 1) 20 else 12)
                val scale = b.uint(mdhd.at + if (b.version(mdhd) == 1) 20 else 12)
                if (scale !in 1..Int.MAX_VALUE.toLong()) throw HlsBad("HLS_BAD_FMP4")
                val track = Mp4Track(video, scale.toInt(), b.copy(entry.at - 8, entry.end), b.getInt(tkhd.end - 8) ushr 16, b.getInt(tkhd.end - 4) ushr 16, b.copy(tkhd.end - 44, tkhd.end - 8))
                var wait = 0.0
                b.find(t, "edts", "elst")?.let { e ->
                    // 可能是「先空一小段」＋「從哪裡開始播」兩筆
                    val v1 = b.version(e) == 1
                    val row = if (v1) 20 else 12
                    for (k in 0 until b.getInt(e.at + 4).coerceIn(0, 4)) {
                        val p = e.at + 8 + k * row
                        val from = if (v1) b.getLong(p + 8) else b.getInt(p + 4).toLong()
                        if (from >= 0) { track.mediaTime = from; break }
                        wait += (if (v1) b.getLong(p) else b.uint(p)) / movie
                    }
                }
                val d = defaults[id]
                found += Source(id, track, wait, d?.let { b.uint(it.at + 12) } ?: 0, d?.let { b.uint(it.at + 16) } ?: 0, d?.let { b.uint(it.at + 20) } ?: 0)
            }
            if (found.none { it.track.video }) throw HlsBad("HLS_NO_VIDEO")
            sources = found
        }

        override fun segment(f: File, jump: Boolean) {
            RandomAccessFile(f, "r").use { r ->
                var p = 0L
                var any = false
                while (p + 8 <= r.length()) {
                    r.seek(p)
                    var n = r.readInt().toLong() and 0xFFFFFFFFL
                    val type = ByteArray(4).also(r::readFully).toString(Charsets.ISO_8859_1)
                    if (n == 1L) n = r.readLong()
                    if (n == 0L) n = r.length() - p
                    if (n < 8 || n > r.length() - p) throw HlsBad("HLS_BAD_FMP4")
                    if (type == "moof") {
                        if (n > MAX_FRAME) throw HlsBad("HLS_BAD_FMP4")
                        val b = ByteArray(n.toInt()); r.seek(p); r.readFully(b)
                        fragment(f, r.length(), p, ByteBuffer.wrap(b)); any = true
                    }
                    p += n
                }
                if (!any) throw HlsBad("HLS_BAD_FMP4")
            }
        }

        private fun fragment(f: File, length: Long, moofAt: Long, b: ByteBuffer) {
            var dataEnd = moofAt
            for (traf in boxes(b, 8, b.capacity()).filter { it.type == "traf" }) {
                val parts = boxes(b, traf.at, traf.end)
                val tfhd = parts.firstOrNull { it.type == "tfhd" } ?: throw HlsBad("HLS_BAD_FMP4")
                val fl = b.flags(tfhd)
                val s = sources.firstOrNull { it.id == b.uint(tfhd.at + 4) }
                var i = tfhd.at + 8
                val base = if (fl and 1 != 0) b.getLong(i).also { i += 8 } else if (fl and 0x20000 != 0) moofAt else dataEnd
                if (fl and 2 != 0) { if (b.getInt(i) != 1) throw HlsBad("HLS_BAD_FMP4"); i += 4 }
                val dur = if (fl and 8 != 0) b.uint(i).also { i += 4 } else s?.dur ?: 0
                val size = if (fl and 0x10 != 0) b.uint(i).also { i += 4 } else s?.size ?: 0
                val flags = if (fl and 0x20 != 0) b.uint(i) else s?.flags ?: 0
                if (s != null) parts.firstOrNull { it.type == "tfdt" }?.let { place(s, if (b.version(it) == 1) b.getLong(it.at + 4) else b.uint(it.at + 4)) }
                var at = base
                for (run in parts.filter { it.type == "trun" }) at = run(f, length, b, run, s, base, at, dur, size, flags)
                dataEnd = at
            }
        }

        /** 這一段寫的開始時間，跟前面接不接得上 */
        private fun place(s: Source, time: Long) {
            if (s.first == null) { s.first = time; s.next = time; return }
            val gap = time + s.shift - s.next
            val d = s.track.durs
            if (gap < -s.track.timescale || gap > 10L * s.track.timescale) s.shift -= gap              // 重新開始計時：直接接在後面
            else if (gap > 0 && d.size > 0) { d[d.size - 1] += gap; s.next += gap }
        }

        private fun run(f: File, length: Long, b: ByteBuffer, box: Box, s: Source?, base: Long, from: Long, dur: Long, size: Long, flags: Long): Long {
            val fl = b.flags(box)
            val signed = b.version(box) == 1
            val n = b.getInt(box.at + 4)
            var i = box.at + 8
            val at = if (fl and 1 != 0) base + b.getInt(i).also { i += 4 } else from
            val firstFlags = if (fl and 4 != 0) b.uint(i).also { i += 4 } else null
            val row = 4 * Integer.bitCount(fl and 0xF00)
            if (n < 0 || n.toLong() * row > box.end - i || n > MAX_RUN) throw HlsBad("HLS_BAD_FMP4")
            var bytes = 0L
            for (k in 0 until n) {
                val d = if (fl and 0x100 != 0) b.uint(i).also { i += 4 } else dur
                val z = if (fl and 0x200 != 0) b.uint(i).also { i += 4 } else size
                val x = if (fl and 0x400 != 0) b.uint(i).also { i += 4 } else if (k == 0 && firstFlags != null) firstFlags else flags
                val o = if (fl and 0x800 != 0) (if (signed) b.getInt(i).toLong() else b.uint(i)).also { i += 4 } else 0L
                bytes += z
                if (s == null) continue
                if (s.first == null) s.first = 0
                val t = s.track
                if (t.video && x and 0x10000L == 0L) t.keys.add(t.sizes.size.toLong())
                t.sizes.add(z); t.durs.add(d); t.offs.add(o); s.next += d
            }
            if (at < 0 || bytes > length - at) throw HlsBad("HLS_BAD_FMP4")
            if (s != null && n > 0) FileInputStream(f).use { x -> x.channel.position(at); w.samples(s.track, x, bytes, n) }
            return at + bytes
        }

        override fun finish(): List<Mp4Track> {
            val got = sources.filter { it.track.sizes.size > 0 }
            if (got.size != sources.size) throw HlsBad(if (got.none { it.track.video }) "HLS_NO_VIDEO" else "HLS_NO_AUDIO")
            return align(got.map { it.track to it.wait + (it.first!! + it.track.offs[0] - it.track.mediaTime) / it.track.timescale.toDouble() })
        }

        private companion object { const val MAX_RUN = 1_000_000 }
    }
}
