package io.github.dadanny1122.videohelper

import java.io.BufferedInputStream
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ConcurrentLinkedDeque
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.FutureTask
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket

/**
 * P7-2a 驗證用（不合併；docs/link/01-手機看電腦裡的影片.md §8）：從電腦一塊一塊讀影片。不碰 Android API。
 * 連線一直開著（每塊重新握手太慢），但每一塊都要簽章。
 */
class PcStream(private val info: PcInfo, private val key: PcKey, private val stats: Stats, private val connectMs: Int = 4000, private val readMs: Int = 10_000,
               private val allowed: (String) -> Boolean = PcProto::isLan) : AutoCloseable {
    class Stats {
        val signUs = ArrayList<Long>(); val blockMs = ArrayList<Long>(); val connects = AtomicInteger(); val errors = AtomicInteger()
        @Synchronized fun sign(us: Long) { signUs.add(us) }
        @Synchronized fun block(ms: Long) { blockMs.add(ms) }
        @Synchronized fun summary(): Map<String, Any> = mapOf("blocks" to blockMs.size, "blockMid" to mid(blockMs), "blockMax" to (blockMs.maxOrNull() ?: 0L),
            "signMidMs" to mid(signUs) / 1000.0, "signMaxMs" to (signUs.maxOrNull() ?: 0L) / 1000.0, "connects" to connects.get(), "errors" to errors.get())
        private fun mid(l: List<Long>) = if (l.isEmpty()) 0L else l.sorted()[l.size / 2]
    }

    @Volatile private var raw: Socket? = null
    private var tls: SSLSocket? = null
    private var input: InputStream? = null
    private var offset = 0L

    private fun open(): SSLSocket {
        tls?.let { return it }
        if (!allowed(info.host)) throw PcError("BAD_ADDRESS")
        val s = Socket().also { raw = it }
        s.tcpNoDelay = true
        s.connect(InetSocketAddress(InetAddress.getByAddress(UrlGuard.parseIp(info.host)), info.port), connectMs)
        s.soTimeout = readMs
        val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(PcHttp.Pin(info.pin)), SecureRandom()) }
        val t = ctx.socketFactory.createSocket(s, info.host, info.port, true) as SSLSocket
        t.enabledProtocols = t.supportedProtocols.filter { it == "TLSv1.3" || it == "TLSv1.2" }.toTypedArray()
        t.startHandshake()
        stats.connects.incrementAndGet()
        input = BufferedInputStream(t.inputStream, 64 * 1024)
        return t.also { tls = it }
    }

    override fun close() { runCatching { raw?.close() }; tls = null; input = null }

    /** 回應的內容；失敗丟 PcError，而且關掉連線（下一次重新連） */
    fun get(path: String, max: Int): ByteArray {
        try {
            return try { once(path, max) } catch (e: PcError) {
                if (e.code != "CLOCK") throw e
                offset = e.extra - System.currentTimeMillis(); close(); once(path, max)
            }
        } catch (e: Exception) {
            close(); stats.errors.incrementAndGet()
            throw e as? PcError ?: PcError("CONNECT")
        }
    }

    private fun once(path: String, max: Int): ByteArray {
        val s = open()
        val t = System.currentTimeMillis() + offset
        val n = PcProto.nonce()
        val t0 = System.nanoTime()
        val sig = key.sign(PcProto.signedText(info.pin, "GET", path, t, n, ByteArray(0)))
        stats.sign((System.nanoTime() - t0) / 1000)
        s.outputStream.apply {
            write(("GET $path HTTP/1.1\r\nHost: pc\r\nX-VH-Phone: ${PcProto.sha(key.spki).take(16)}\r\nX-VH-Time: $t\r\nX-VH-Nonce: $n\r\n" +
                "X-VH-Sign: ${Base64.getEncoder().encodeToString(sig)}\r\n\r\n").toByteArray(Charsets.US_ASCII)); flush()
        }
        val i = input!!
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
        if (len !in 0..max) bad()
        val out = ByteArray(len)
        var got = 0
        while (got < len) { val r = i.read(out, got, len - got); if (r < 0) throw PcError("CONNECT"); got += r }
        if (end) close()
        if (status != 200) {
            val j = runCatching { org.json.JSONObject(String(out, Charsets.UTF_8)) }.getOrElse { bad() }
            throw PcError(j.optString("error", "BAD_REPLY"), if (j.has("now")) j.optLong("now") else j.optLong("wait"))
        }
        return out
    }
}

/** 給播放器的「隨便讀哪裡」：1 MB 一塊，先多讀 2 塊，記憶體最多 16 塊，不寫進儲存空間 */
class PcMediaReader(private val path: String, val size: Long, private val giveUpMs: Long = 60_000, private val stream: () -> PcStream) : AutoCloseable {
    companion object { const val BLOCK = 1 shl 20; const val KEEP = 16; const val AHEAD = 2 }
    private val blocks = LinkedHashMap<Long, FutureTask<ByteArray>>(32, 0.75f, true)
    private val idle = ConcurrentLinkedDeque<PcStream>()
    private val all = ConcurrentLinkedDeque<PcStream>()
    private val ahead = Executors.newSingleThreadExecutor()
    @Volatile var closed = false
        private set

    private fun fetch(n: Long): ByteArray {
        if (closed) throw IOException("closed")
        val s = idle.pollFirst() ?: stream().also { all.add(it) }
        val at = n * BLOCK
        val want = minOf(BLOCK.toLong(), size - at).toInt()
        try {
            val t = System.nanoTime()
            val b = s.get("$path/$at/$want", BLOCK)
            if (b.size != want) throw PcError("BAD_REPLY")
            return b.also { took((System.nanoTime() - t) / 1_000_000) }
        } finally { idle.addFirst(s); if (closed) s.close() }
    }
    var took: (Long) -> Unit = {}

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
        val n = pos / BLOCK
        val until = System.nanoTime() + giveUpMs * 1_000_000
        while (true) {
            if (closed) throw IOException("closed")
            val t = task(n)
            for (k in 1..AHEAD) if ((n + k) * BLOCK < size) task(n + k).let { f -> if (!f.isDone) runCatching { ahead.execute(f) } }
            t.run()
            val b = try { t.get() } catch (e: ExecutionException) {
                synchronized(blocks) { if (blocks[n] === t) blocks.remove(n) }
                val c = (e.cause as? PcError)?.code
                if (closed || c !in listOf("CONNECT", "RATE_LIMITED") || System.nanoTime() > until) throw IOException(c ?: "READ")
                Thread.sleep(500); continue
            }
            val i = (pos - n * BLOCK).toInt()
            return minOf(len, b.size - i).also { System.arraycopy(b, i, buf, off, it) }
        }
    }

    override fun close() { closed = true; ahead.shutdownNow(); all.forEach { it.close() }; synchronized(blocks) { blocks.clear() } }
}
