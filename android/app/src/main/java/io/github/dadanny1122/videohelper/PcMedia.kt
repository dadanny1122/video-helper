package io.github.dadanny1122.videohelper

import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.util.Base64
import java.util.concurrent.ConcurrentLinkedDeque
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.FutureTask
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket

/*
 * 手機看電腦裡的影片（P7-2c，docs/link/01-手機看電腦裡的影片.md）。電腦那邊是 vh_watch.py。
 * 這個檔案不碰 Android API，JUnit 直接測。影片只放記憶體，不寫進手機的儲存空間。
 */

/** 拿一份內容；失敗丟 PcError */
interface PcSource : AutoCloseable {
    fun get(path: String, max: Int): ByteArray
    fun post(path: String, body: ByteArray): ByteArray = throw PcError("NOT_FOUND")
}

/** 一直開著的加密連線：每塊重新握手太慢。每個請求還是都要簽章，取消配對後下一塊就拿不到 */
class PcStream(private val info: PcInfo, private val key: PcKey, private val connectMs: Int = 4000, private val readMs: Int = 10_000,
               private val clock: () -> Long = System::currentTimeMillis, private val allowed: (String) -> Boolean = PcProto::isLan) : PcSource {
    @Volatile private var raw: Socket? = null
    @Volatile private var closed = false
    private var tls: SSLSocket? = null
    private var input: InputStream? = null
    private var offset = 0L

    private fun open(): SSLSocket {
        tls?.let { return it }
        if (!allowed(info.host)) throw PcError("BAD_ADDRESS")
        val s = Socket().also { raw = it }
        if (closed) throw PcError("CONNECT")
        s.tcpNoDelay = true
        s.connect(InetSocketAddress(InetAddress.getByAddress(UrlGuard.parseIp(info.host)), info.port), connectMs)
        s.soTimeout = readMs
        val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(PcHttp.Pin(info.pin)), SecureRandom()) }
        val t = ctx.socketFactory.createSocket(s, info.host, info.port, true) as SSLSocket
        t.enabledProtocols = t.supportedProtocols.filter { it == "TLSv1.3" || it == "TLSv1.2" }.toTypedArray()
        t.startHandshake()                                     // 指紋不對在這裡就停，一個字都沒送
        input = BufferedInputStream(t.inputStream, 64 * 1024)
        return t.also { tls = it }
    }

    private fun drop() { runCatching { raw?.close() }; tls = null; input = null }
    /** 可以從別的執行緒叫：正在等資料的會馬上醒來 */
    override fun close() { closed = true; runCatching { raw?.close() } }

    override fun get(path: String, max: Int) = ask("GET", path, ByteArray(0), max)
    /** 斷線會重送一次，所以只用在「送兩次也一樣」的請求 */
    override fun post(path: String, body: ByteArray) = ask("POST", path, body, 4096)

    private fun ask(method: String, path: String, body: ByteArray, max: Int): ByteArray {
        val old = tls != null
        try {
            return try { once(method, path, body, max) } catch (e: Exception) {
                drop()
                when {
                    e is PcError && e.code == "CLOCK" -> offset = e.extra - clock()
                    old && !closed && (e !is PcError || e.code == "CONNECT") -> {}    // 暫停太久，電腦先掛斷了：重新連一次
                    else -> throw e
                }
                once(method, path, body, max)
            }
        } catch (e: Exception) {
            drop()
            if (e is PcError) throw e
            var c: Throwable? = e
            repeat(8) { if (c is CertificateException) throw PcError("PIN"); c = c?.cause }
            throw PcError("CONNECT")
        }
    }

    private fun once(method: String, path: String, body: ByteArray, max: Int): ByteArray {
        val s = open()
        val t = clock() + offset
        val n = PcProto.nonce()
        val sig = key.sign(PcProto.signedText(info.pin, method, path, t, n, body))
        s.outputStream.apply {
            write(("$method $path HTTP/1.1\r\nHost: pc\r\nX-VH-Phone: ${PcProto.sha(key.spki).take(16)}\r\nX-VH-Time: $t\r\nX-VH-Nonce: $n\r\n" +
                "X-VH-Sign: ${Base64.getEncoder().encodeToString(sig)}\r\n" +
                (if (method == "POST") "Content-Type: application/json\r\nContent-Length: ${body.size}\r\n" else "") + "\r\n").toByteArray(Charsets.US_ASCII) + body); flush()
        }
        val i = input ?: throw PcError("CONNECT")
        fun bad(): Nothing = throw PcError("BAD_REPLY")
        fun line(): String {
            val b = StringBuilder()
            while (true) {
                val c = i.read()
                if (c < 0) throw PcError("CONNECT")
                if (c == '\n'.code) return b.toString().trimEnd('\r')
                if (b.length > 4096) bad()
                b.append(c.toChar())
            }
        }
        val status = Regex("HTTP/1\\.1 (\\d{3})( .*)?").matchEntire(line())?.groupValues?.get(1)?.toInt() ?: bad()
        var len = -1; var end = false
        for (k in 0..50) {
            val l = line()
            if (l.isEmpty()) break
            if (k == 50) bad()
            if (l.startsWith("Content-Length:", true)) len = l.substringAfter(':').trim().toIntOrNull() ?: bad()
            if (l.equals("Connection: close", true)) end = true
        }
        if (len !in 0..(if (status == 200) max else 64 * 1024)) bad()
        val out = ByteArray(len)
        var got = 0
        while (got < len) { val r = i.read(out, got, len - got); if (r < 0) throw PcError("CONNECT"); got += r }
        if (end) drop()
        if (status == 200) return out
        val j = runCatching { JSONObject(String(out, Charsets.UTF_8)) }.getOrElse { bad() }
        throw PcError(j.optString("error", "BAD_REPLY"), if (j.has("now")) j.optLong("now") else j.optLong("wait"))
    }
}

/** 清單的一部。編號和版本會放進請求的路徑，所以格式不對的整筆不要 */
data class PcVideo(val id: String, val ver: String, val title: String, val site: String, val height: Int, val size: Long, val time: String,
                   /** 這支手機上次看到第幾秒；0＝沒看過或看完了 */ val at: Int = 0) {
    val path get() = "/v1/media/$id/$ver"
    val label get() = listOf(site, if (height > 0) "${height}p" else "", PcVideos.size(size), time).filter { it.isNotEmpty() }.joinToString("・")
}

data class PcVideoPage(val videos: List<PcVideo>, val page: Int, val pages: Int, val history: Boolean)

object PcVideos {
    const val MAX_LIST = 256 * 1024
    const val MAX_THUMB = 256 * 1024
    const val MAX_SECONDS = 86_400
    private val ID = Regex("[0-9a-f]{32}")
    private val VER = Regex("[0-9a-f]{16}")

    fun size(n: Long): String = if (n >= 1_000_000_000) "%.1f GB".format(java.util.Locale.US, n / 1e9) else "${maxOf(1, n / 1_000_000)} MB"
    /** 毫秒 → 1:05、1:02:03 */
    fun clock(ms: Int): String = (maxOf(0, ms) / 1000).let { s ->
        if (s >= 3600) "%d:%02d:%02d".format(java.util.Locale.US, s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(java.util.Locale.US, s / 60, s % 60)
    }

    /** 要記成看到第幾秒：剛開頭 → null（不記）；快到結尾 → 0（看完了，清掉）。頭尾各算 3%，最少 5 秒、最多 30 秒 */
    fun mark(sec: Int, len: Int): Int? {
        if (len !in 1..MAX_SECONDS || sec < 0) return null
        val edge = (len * 3 / 100).coerceIn(5, 30)
        return if (len - sec <= edge) 0 else if (sec < edge) null else sec
    }

    fun parse(b: ByteArray): PcVideoPage {
        val j = runCatching { JSONObject(String(b, Charsets.UTF_8)) }.getOrElse { throw PcError("BAD_REPLY") }
        val l = j.optJSONArray("videos") ?: throw PcError("BAD_REPLY")
        val out = (0 until minOf(l.length(), 100)).mapNotNull { l.optJSONObject(it) }.map {
            PcVideo(it.optString("id"), it.optString("ver"), PcFinder.clean(it.optString("title"), 200).ifEmpty { "（沒有片名）" }, PcFinder.clean(it.optString("site"), 60),
                it.optInt("height").takeIf { h -> h in 1..9999 } ?: 0, it.optLong("size"), PcFinder.clean(it.optString("time"), 16), it.optInt("at").coerceIn(0, MAX_SECONDS))
        }.filter { ID.matches(it.id) && VER.matches(it.ver) && it.size > 0 }
        return PcVideoPage(out, j.optInt("page", 1), j.optInt("pages", 1), j.optBoolean("history", true))
    }
}

/** P7-3 把看到哪裡告訴電腦（手機不存）。在自己的執行緒送；送不出去不打擾播放，下次再送 */
class PcMark(private val v: PcVideo, private val source: () -> PcSource) : AutoCloseable {
    companion object { private val AGAIN = setOf("CONNECT", "RATE_LIMITED", "CLOCK", "BAD_REPLY") }      // 其他（沒有權限、檔案換了、舊版電腦）：不用再送
    private val work = Executors.newSingleThreadExecutor()
    private var line: PcSource? = null
    private var sent = v.at
    private var off = false
    private var want = -1; private var length = 0                    // 只送最新的：連不上時不會越積越多

    /** 回傳記成第幾秒；null＝這個位置不用記 */
    fun put(sec: Int, len: Int): Int? {
        val at = PcVideos.mark(sec, len) ?: return null
        val fresh = synchronized(this) { (want != at).also { want = at; length = len } }
        if (fresh) runCatching { work.execute(::send) }
        return at
    }

    private fun send() {
        val (at, len) = synchronized(this) { want to length }
        if (off || at < 0 || at == sent) return
        try {
            (line ?: source().also { line = it }).post("/v1/seen", JSONObject().put("id", v.id).put("ver", v.ver).put("at", at).put("len", len).toString().toByteArray())
            sent = at
        } catch (e: Exception) {
            if (e is PcError && e.code !in AGAIN) off = true
            synchronized(this) { if (want == at) want = -1 }
        }
    }

    /** 已經排好的還是會送完 */
    override fun close() { runCatching { work.execute { line?.close() } }; work.shutdown() }
}

/** 給播放器的「隨便讀哪裡」：1 MB 一塊，先多讀 2 塊，記憶體最多 16 塊 */
class PcMediaReader(private val path: String, val size: Long, private val giveUpMs: Long = 60_000, private val waitMs: Long = 500, private val block: Int = 1 shl 20,
                    private val source: () -> PcSource) : AutoCloseable {
    companion object {
        const val KEEP = 16
        const val AHEAD = 2
        private val AGAIN = setOf("CONNECT", "RATE_LIMITED")            // 等一下會好的；其他（取消配對、檔案換了…）馬上停
    }
    private val blocks = LinkedHashMap<Long, FutureTask<ByteArray>>(32, 0.75f, true)
    private val idle = ConcurrentLinkedDeque<PcSource>()
    private val all = ConcurrentLinkedDeque<PcSource>()
    private val ahead = Executors.newSingleThreadExecutor()
    @Volatile private var closed = false
    /** 停下來的原因（電腦回的代碼）；播放器只會說「讀不到」，畫面要靠這個說明 */
    @Volatile var failure: String? = null
        private set

    private fun fetch(n: Long): ByteArray {
        if (closed) throw IOException("closed")
        val s = idle.pollFirst() ?: source().also { all.add(it) }
        try {
            if (closed) throw IOException("closed")
            val at = n * block
            val want = minOf(block.toLong(), size - at).toInt()
            return s.get("$path/$at/$want", block).also { if (it.size != want) throw PcError("BAD_REPLY") }
        } finally { if (closed) s.close() else idle.addFirst(s) }
    }

    /** 還沒有就排一個；FutureTask 只會真的跑一次，誰先叫 run() 誰做 */
    private fun task(n: Long): FutureTask<ByteArray> = synchronized(blocks) {
        blocks.getOrPut(n) { FutureTask { fetch(n) } }.also {
            val i = blocks.keys.iterator()
            while (blocks.size > KEEP && i.hasNext()) { if (i.next() != n) i.remove() }
        }
    }

    /** 讀到的長度；-1＝檔尾。Wi-Fi 斷掉時在這裡等它回來，最多 giveUpMs */
    fun read(pos: Long, buf: ByteArray, off: Int, len: Int): Int {
        if (pos >= size) return -1
        if (len == 0) return 0
        val n = pos / block
        val until = System.nanoTime() + giveUpMs * 1_000_000
        while (true) {
            if (closed) throw IOException("closed")
            val t = task(n)
            for (k in 1..AHEAD) if ((n + k) * block < size) task(n + k).let { f -> if (!f.isDone) runCatching { ahead.execute(f) } }
            t.run()
            val b = try { t.get() } catch (e: ExecutionException) {
                synchronized(blocks) { if (blocks[n] === t) blocks.remove(n) }
                val c = (e.cause as? PcError)?.code ?: "CONNECT"
                if (closed || c !in AGAIN || System.nanoTime() > until) { if (!closed) failure = c; throw IOException(c) }
                Thread.sleep(waitMs); continue
            }
            val i = (pos - n * block).toInt()
            return minOf(len, b.size - i).also { System.arraycopy(b, i, buf, off, it) }
        }
    }

    override fun close() { closed = true; ahead.shutdownNow(); all.forEach { it.close() }; synchronized(blocks) { blocks.clear() } }
}
