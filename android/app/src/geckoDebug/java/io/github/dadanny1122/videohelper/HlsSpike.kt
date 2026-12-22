package io.github.dadanny1122.videohelper

import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer

/** P4-0 驗證（spike，不合併）：第 2 輪實測後的兩個修正。不用任何 Android 類別，電腦上也能測。 */
object HlsSpike {
    private val RATES = intArrayOf(96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)

    /** 一個 AAC 片段（已扣掉 ADTS 標頭）在緩衝區的位置 */
    class Aac(val off: Int, val len: Int)
    /** ok=false：不是從頭到尾剛好都是完整的 ADTS 片段（這時不要用 frames） */
    class Split(val frames: List<Aac>, val rate: Int, val ok: Boolean)

    /**
     * MediaExtractor 從 TS 拿出來的一包聲音裡有好幾個 AAC 片段（實測約 10 個），每個前面都有 ADTS 標頭。
     * MP4 一格只能放一個片段、不能有標頭。沒有 ADTS 標頭（例如 fMP4 來的）回 null。
     */
    fun splitAdts(b: ByteBuffer, n: Int): Split? {
        fun u(i: Int) = b.get(i).toInt() and 0xFF
        if (n < 7 || u(0) != 0xFF || u(1) and 0xF6 != 0xF0) return null
        val rate = RATES.getOrNull(u(2) shr 2 and 0xF) ?: return null
        val out = ArrayList<Aac>()
        var p = 0
        while (p + 7 <= n) {
            if (u(p) != 0xFF || u(p + 1) and 0xF6 != 0xF0) return Split(out, rate, false)
            val head = if (u(p + 1) and 1 == 1) 7 else 9
            val len = (u(p + 3) and 3 shl 11) or (u(p + 4) shl 3) or (u(p + 5) shr 5)
            // 最後 2 bits 不是 0＝一個標頭後面接好幾個片段（很少見），這裡不處理
            if (len <= head || p + len > n || u(p + 6) and 3 != 0) return Split(out, rate, false)
            out += Aac(p + head, len - head)
            p += len
        }
        return Split(out, rate, p == n)
    }

    /**
     * MediaMuxer 不收解碼時間：有 B 畫格時它自己編（不能比上一格早，不然就只加一點點），畫格長度會變成 9、9000 這種忽大忽小的值。
     * 這裡把解碼時間改成「顯示時間由小到大排好」，每一格的顯示時間不變。
     * 舊的 moov 改名成 free，新的 moov 接在檔尾，影音資料的位置都不動。
     * 回傳：null＝沒有 B 畫格，不用改；"ok …"＝改好了；其他＝沒改的原因（檔案沒動）。
     */
    fun evenDecodeTimes(f: File): String? {
        RandomAccessFile(f, "rw").use { r ->
            var pos = 0L
            var at = -1L
            var moov = ByteArray(0)
            while (pos + 8 <= r.length()) {
                r.seek(pos)
                var size = r.readInt().toLong() and 0xFFFFFFFFL
                val type = ByteArray(4).also { r.readFully(it) }.toString(Charsets.ISO_8859_1)
                if (size == 1L) size = r.readLong()
                if (size < 8 || pos + size > r.length()) return "box $type size=$size"
                if (type == "moov") {
                    if (size > 64L shl 20) return "moov too big"
                    at = pos; moov = ByteArray(size.toInt()); r.seek(pos); r.readFully(moov)
                }
                pos += size
            }
            if (at < 0) return "no moov"
            val note = arrayOfNulls<String>(1)
            val fixed = children(moov, 8, moov.size) { type, box -> if (type == "trak") trak(box, note) else box }
            val n = note[0] ?: return null
            if (!n.startsWith("ok")) return n
            // 先接上新的，再把舊的改名：中途失敗時舊的還在
            r.seek(r.length()); r.write(box("moov", fixed))
            r.seek(at + 4); r.write("free".toByteArray(Charsets.ISO_8859_1))
            return n
        }
    }

    private fun trak(t: ByteArray, note: Array<String?>): ByteArray {
        val mdia = find(t, "mdia") ?: return t
        val hdlr = find(mdia, "hdlr") ?: return t
        if (String(hdlr, 16, 4, Charsets.ISO_8859_1) != "vide") return t
        val stbl = find(find(mdia, "minf") ?: return t, "stbl") ?: return t
        val stts = runs(find(stbl, "stts") ?: return t)
        val cttsBox = find(stbl, "ctts") ?: return t       // 沒有 ctts＝沒有 B 畫格
        val ctts = runs(cttsBox)
        if (stts.size != ctts.size || stts.isEmpty()) { note[0] = "stts ${stts.size} != ctts ${ctts.size}"; return t }
        var d = 0L
        val pts = LongArray(stts.size) { i -> (d + ctts[i]).also { d += stts[i] } }
        val sorted = pts.sortedArray()
        if (sorted.contentEquals(pts)) return t             // 順序一樣＝沒有 B 畫格
        val durs = LongArray(pts.size) { i -> if (i + 1 < pts.size) sorted[i + 1] - sorted[i] else stts[i].coerceAtLeast(1) }
        val offs = LongArray(pts.size) { i -> pts[i] - (sorted[i] - sorted[0]) }
        if (offs.any { it < 0 || it > Int.MAX_VALUE }) { note[0] = "negative offset"; return t }
        note[0] = "ok frames=${pts.size} before=${stts.min()}..${stts.max()} after=${durs.min()}..${durs.max()}"
        val total = durs.sum()
        fun walk(b: ByteArray): ByteArray = box(type(b), children(b, 8, b.size) { ty, c ->
            when (ty) {
                "mdia", "minf", "stbl" -> walk(c)
                "stts" -> table("stts", durs)
                "ctts" -> table("ctts", offs)
                "mdhd" -> c.copyOf().also { ByteBuffer.wrap(it).run { if (it[8].toInt() == 1) putLong(32, total) else putInt(24, total.toInt()) } }
                else -> c
            }
        })
        return walk(t)
    }

    private fun type(b: ByteArray) = String(b, 4, 4, Charsets.ISO_8859_1)
    private fun box(type: String, body: ByteArray) = ByteBuffer.allocate(8 + body.size).putInt(8 + body.size).put(type.toByteArray(Charsets.ISO_8859_1)).put(body).array()

    private fun children(b: ByteArray, from: Int, to: Int, f: (String, ByteArray) -> ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        var p = from
        while (p + 8 <= to) {
            val size = ByteBuffer.wrap(b).getInt(p)
            require(size >= 8 && p + size <= to) { "bad box in moov" }
            val c = b.copyOfRange(p, p + size)
            out.write(f(type(c), c))
            p += size
        }
        return out.toByteArray()
    }

    private fun find(b: ByteArray, want: String): ByteArray? {
        var hit: ByteArray? = null
        children(b, 8, b.size) { t, c -> if (t == want && hit == null) hit = c; c }
        return hit
    }

    /** stts／ctts：「幾格、值」一組一組的 → 每格一個值 */
    private fun runs(b: ByteArray): LongArray {
        val bb = ByteBuffer.wrap(b)
        val signed = b[8].toInt() == 1
        val out = ArrayList<Long>()
        for (i in 0 until bb.getInt(12)) {
            val v = bb.getInt(20 + i * 8)
            repeat(bb.getInt(16 + i * 8)) { out += if (signed) v.toLong() else v.toLong() and 0xFFFFFFFFL }
        }
        return out.toLongArray()
    }

    private fun table(type: String, v: LongArray): ByteArray {
        val groups = ArrayList<LongArray>()
        for (x in v) if (groups.isNotEmpty() && groups.last()[1] == x) groups.last()[0]++ else groups += longArrayOf(1, x)
        val o = ByteArrayOutputStream()
        DataOutputStream(o).run { writeInt(0); writeInt(groups.size); groups.forEach { writeInt(it[0].toInt()); writeInt(it[1].toInt()) } }
        return box(type, o.toByteArray())
    }
}
