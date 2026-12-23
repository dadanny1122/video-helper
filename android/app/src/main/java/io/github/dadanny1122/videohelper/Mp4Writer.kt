package io.github.dadanny1122.videohelper

import java.io.BufferedOutputStream
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.RandomAccessFile

/** 寫不進去（多半是空間不夠），跟「片段有問題」分開 */
class HlsWriteFailed : IOException("write failed")

/** 自動變長的數字陣列：兩小時的影片有幾十萬格，不用 List<Long> 省記憶體 */
class Longs {
    private var a = LongArray(1024)
    var size = 0
        private set
    fun add(v: Long) { if (size == a.size) a = a.copyOf(size * 2); a[size++] = v }
    operator fun get(i: Int): Long = if (i in 0 until size) a[i] else throw IndexOutOfBoundsException()
    operator fun set(i: Int, v: Long) { if (i in 0 until size) a[i] = v else throw IndexOutOfBoundsException() }
}

/**
 * 一條影像或聲音。entry＝stsd 裡的那一個描述盒（編碼、大小、解碼設定）。
 * 時間的單位都是 1/timescale 秒；第 i 格的解碼時間＝前面所有 durs 加起來，顯示時間＝解碼時間＋offs[i]－mediaTime。
 */
class Mp4Track(val video: Boolean, val timescale: Int, val entry: ByteArray, val width: Int = 0, val height: Int = 0, val matrix: ByteArray? = null) {
    val sizes = Longs()
    val durs = Longs()
    val offs = Longs()
    /** 可以從這裡開始播的格（影像用） */
    val keys = Longs()
    internal val chunkAt = Longs()
    internal val chunkCount = Longs()
    /** 開頭要略過多少（有 B 畫格時，第一格的顯示時間比解碼時間晚） */
    var mediaTime = 0L

    fun total(): Long { var t = 0L; for (i in 0 until durs.size) t += durs[i]; return t }
    /** 播放長度：到「最晚顯示的那一格」播完為止。有 B 畫格時比 [total] 晚一點，少算會切掉結尾幾格 */
    fun seconds(): Double {
        var t = 0L; var end = 0L
        for (i in 0 until durs.size) { end = maxOf(end, t + offs[i] + durs[i]); t += durs[i] }
        return (end - mediaTime).coerceAtLeast(0) / timescale.toDouble()
    }
}

/**
 * 寫一般的 MP4（P4-3，docs/mobile/09 §6.9）：影音資料邊收邊寫，索引（moov）最後放檔尾，記憶體用量跟影片大小無關。
 * 純 Kotlin、不碰 Android API。
 */
class Mp4Writer(file: File) : Closeable {
    private val raf = RandomAccessFile(file, "rw").apply { setLength(0) }
    private val out = BufferedOutputStream(object : java.io.OutputStream() {
        override fun write(b: Int) = raf.write(b)
        override fun write(b: ByteArray, off: Int, len: Int) = raf.write(b, off, len)
    }, 1 shl 18)
    private var pos = 0L
    private val mdatAt: Long
    private var last: Mp4Track? = null
    private var inChunk = 0L

    init {
        put(box("ftyp", ascii("isom"), u32(512), ascii("isomiso2mp41")))
        mdatAt = pos
        put(u32(1) + ascii("mdat") + u64(0))                 // 長度用 64 位元，最後再填
    }

    private fun put(b: ByteArray, off: Int = 0, len: Int = b.size) {
        try { out.write(b, off, len) } catch (e: IOException) { throw HlsWriteFailed() }
        pos += len
    }

    private fun begin(t: Mp4Track, bytes: Long, samples: Long) {
        if (last !== t || inChunk + bytes > MAX_CHUNK) { t.chunkAt.add(pos); t.chunkCount.add(0); last = t; inChunk = 0 }
        t.chunkCount[t.chunkCount.size - 1] += samples
        inChunk += bytes
    }

    /** 一格的內容；durs、offs、keys 由呼叫端自己記 */
    fun sample(t: Mp4Track, b: ByteArray, off: Int, len: Int) { begin(t, len.toLong(), 1); t.sizes.add(len.toLong()); put(b, off, len) }

    /** 連續好幾格一次複製（格的大小由呼叫端記到 sizes） */
    fun samples(t: Mp4Track, from: InputStream, bytes: Long, count: Int) {
        begin(t, bytes, count.toLong())
        val buf = ByteArray(1 shl 16)
        var left = bytes
        while (left > 0) {
            val k = from.read(buf, 0, minOf(left, buf.size.toLong()).toInt())
            if (k < 0) throw IOException("short fragment")
            put(buf, 0, k); left -= k
        }
    }

    fun finish(tracks: List<Mp4Track>) {
        val end = pos
        val movie = tracks.maxOf { it.seconds() }
        val traks = tracks.mapIndexed { i, t -> trak(t, i + 1) }.toTypedArray()
        put(box("moov", full("mvhd", 0, 0, u32(0), u32(0), u32(MOVIE), u32(ms(movie)), u32(0x10000), u16(0x100), ByteArray(10), MATRIX, ByteArray(24), u32(tracks.size + 1L)), *traks))
        try {
            out.flush()
            raf.seek(mdatAt + 8); raf.writeLong(end - mdatAt)
            raf.fd.sync()
        } catch (e: IOException) { throw HlsWriteFailed() }
    }

    override fun close() { runCatching { raf.close() } }     // 沒寫完的不用補寫，檔案會被丟掉

    private fun trak(t: Mp4Track, id: Int): ByteArray {
        val total = t.total()
        val tkhd = full("tkhd", 0, 3, u32(0), u32(0), u32(id.toLong()), u32(0), u32(ms(t.seconds())), ByteArray(8), u16(0), u16(0), u16(if (t.video) 0 else 0x100), u16(0),
            t.matrix ?: MATRIX, u32(t.width.toLong() shl 16), u32(t.height.toLong() shl 16))
        val edts = if (t.mediaTime > 0) box("edts", full("elst", 1, 0, u32(1), u64(ms(t.seconds())), u64(t.mediaTime), u32(0x10000))) else ByteArray(0)
        val long = total > MAX_U32
        val mdhd = full("mdhd", if (long) 1 else 0, 0, *(if (long) arrayOf(u64(0), u64(0), u32(t.timescale.toLong()), u64(total)) else arrayOf(u32(0), u32(0), u32(t.timescale.toLong()), u32(total))), u16(0x55C4), u16(0))
        val hdlr = full("hdlr", 0, 0, u32(0), ascii(if (t.video) "vide" else "soun"), ByteArray(12), ascii(if (t.video) "Video" else "Sound"), ByteArray(1))
        val head = if (t.video) full("vmhd", 0, 1, ByteArray(8)) else full("smhd", 0, 0, ByteArray(4))
        val dinf = box("dinf", full("dref", 0, 0, u32(1), full("url ", 0, 1)))
        return box("trak", tkhd, edts, box("mdia", mdhd, hdlr, box("minf", head, dinf, stbl(t))))
    }

    private fun stbl(t: Mp4Track): ByteArray {
        val n = t.sizes.size
        check(t.durs.size == n && t.offs.size == n) { "track tables differ" }
        val parts = arrayListOf(full("stsd", 0, 0, u32(1), t.entry), runs("stts", 0, n) { t.durs[it] })
        if ((0 until n).any { t.offs[it] != 0L }) parts += runs("ctts", if ((0 until n).any { t.offs[it] < 0 }) 1 else 0, n) { t.offs[it] }
        if (t.video && t.keys.size < n) parts += table("stss", t.keys.size) { o, i -> o.write(u32(t.keys[i] + 1)) }
        val stsc = ByteArrayOutputStream()
        var groups = 0L
        for (i in 0 until t.chunkCount.size) if (i == 0 || t.chunkCount[i] != t.chunkCount[i - 1]) { stsc.write(u32(i + 1L)); stsc.write(u32(t.chunkCount[i])); stsc.write(u32(1)); groups++ }
        parts += full("stsc", 0, 0, u32(groups), stsc.toByteArray())
        val sz = ByteArrayOutputStream(n * 4)
        for (i in 0 until n) sz.write(u32(t.sizes[i]))
        parts += full("stsz", 0, 0, u32(0), u32(n.toLong()), sz.toByteArray())
        val c = t.chunkAt.size
        parts += if (c > 0 && t.chunkAt[c - 1] > MAX_U32) table("co64", c) { o, i -> o.write(u64(t.chunkAt[i])) } else table("stco", c) { o, i -> o.write(u32(t.chunkAt[i])) }
        return box("stbl", *parts.toTypedArray())
    }

    private fun table(type: String, n: Int, f: (ByteArrayOutputStream, Int) -> Unit): ByteArray {
        val o = ByteArrayOutputStream()
        for (i in 0 until n) f(o, i)
        return full(type, 0, 0, u32(n.toLong()), o.toByteArray())
    }

    /** 連續一樣的值合成一組（stts、ctts） */
    private fun runs(type: String, version: Int, n: Int, v: (Int) -> Long): ByteArray {
        val o = ByteArrayOutputStream()
        var groups = 0L
        var i = 0
        while (i < n) {
            var j = i + 1
            while (j < n && v(j) == v(i)) j++
            o.write(u32((j - i).toLong())); o.write(u32(v(i))); groups++
            i = j
        }
        return full(type, version, 0, u32(groups), o.toByteArray())
    }

    companion object {
        private const val MAX_CHUNK = 1L shl 20
        private const val MAX_U32 = 0xFFFFFFFFL
        private const val MOVIE = 1000L
        private fun ms(s: Double) = Math.round(s * MOVIE)
        private val MATRIX = byteArrayOf(0, 1, 0, 0) + ByteArray(12) + byteArrayOf(0, 1, 0, 0) + ByteArray(12) + byteArrayOf(0x40, 0, 0, 0)

        fun ascii(s: String) = s.toByteArray(Charsets.ISO_8859_1)
        fun u8(v: Int) = byteArrayOf(v.toByte())
        fun u16(v: Int) = byteArrayOf((v shr 8).toByte(), v.toByte())
        fun u32(v: Long) = ByteArray(4) { (v shr (24 - 8 * it)).toByte() }
        fun u64(v: Long) = ByteArray(8) { (v shr (56 - 8 * it)).toByte() }
        fun box(type: String, vararg parts: ByteArray): ByteArray {
            val o = ByteArrayOutputStream(8 + parts.sumOf { it.size })
            o.write(u32(8L + parts.sumOf { it.size })); o.write(ascii(type)); parts.forEach { o.write(it) }
            return o.toByteArray()
        }
        fun full(type: String, version: Int, flags: Int, vararg parts: ByteArray) = box(type, u32((version.toLong() shl 24) or flags.toLong()), *parts)
    }
}
