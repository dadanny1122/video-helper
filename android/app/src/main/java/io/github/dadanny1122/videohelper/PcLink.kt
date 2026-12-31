package io.github.dadanny1122.videohelper

import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Base64
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

/**
 * 手機連動（P7-1b，docs/link/00-手機電腦一套.md）：把影片交給家裡的電腦下載。電腦那邊是 vh_link.py。
 * 這個檔案不碰 Android API，JUnit 直接測；算法的固定答案跟電腦版同一份（docs/link/vectors.json）。
 */
object PcProto {
    const val PORT = 47341
    private val PORTS = PORT..PORT + 4
    private val rnd = SecureRandom()

    fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }
    fun sha(b: ByteArray) = hex(MessageDigest.getInstance("SHA-256").digest(b))
    private fun h(vararg s: String) = sha(s.joinToString("|").toByteArray())
    fun commit(phoneFp: String, phoneNonce: String) = h("vhlink-commit", phoneFp, phoneNonce)
    /** 兩邊各自算的 6 位數；中間有人冒充的話，兩邊會不一樣 */
    fun code(pcFp: String, phoneFp: String, phoneNonce: String, pcNonce: String): String =
        "%06d".format(java.util.Locale.US, java.math.BigInteger(h("vhlink-code", pcFp, phoneFp, phoneNonce, pcNonce).take(16), 16).mod(java.math.BigInteger.valueOf(1_000_000)).toInt())
    fun findTag(pcFp: String, nonce: String) = h("vhlink-find", pcFp, nonce).take(32)
    fun signedText(pcFp: String, method: String, path: String, timeMs: Long, nonce: String, body: ByteArray) =
        listOf("vhlink1", pcFp, method, path, timeMs.toString(), nonce, sha(body)).joinToString("\n").toByteArray()

    fun randomHex() = hex(ByteArray(16).also(rnd::nextBytes))
    fun nonce(): String = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(16).also(rnd::nextBytes))

    /** 只准家裡網路的位址（標準寫法的 IPv4）；公網、網域名稱、簡寫都不收 */
    fun isLan(ip: String): Boolean {
        val a = UrlGuard.parseIp(ip)?.takeIf { it.size == 4 }?.map { it.toInt() and 0xff } ?: return false
        return a[0] == 10 || (a[0] == 192 && a[1] == 168) || (a[0] == 172 && a[1] in 16..31)
    }

    /** 使用者自己輸入的電腦位址："192.168.1.5" 或加 ":47342"；不對回 null */
    fun address(s: String): Pair<String, Int>? {
        val p = s.trim().split(':')
        val port = if (p.size == 1) PORT else p.getOrNull(1)?.toIntOrNull() ?: return null
        return (p[0] to port).takeIf { p.size <= 2 && port in PORTS && isLan(p[0]) }
    }

    /** 檔名（腳本給的「片名_720p.mp4」）→ 片名、畫質 */
    fun titleOf(name: String): Pair<String, Int?> {
        val base = name.removeSuffix(".mp4")
        val m = Regex("^(.+)_(\\d{3,4})p$").matchEntire(base) ?: return base to null
        return m.groupValues[1] to m.groupValues[2].toInt().takeIf { it in 100..4320 }
    }
}

/** 失敗原因：電腦回的代碼，或 CONNECT（連不到）、PIN（不是原本那台）、BAD_REPLY（看不懂） */
class PcError(val code: String, val extra: Long = 0) : IOException(code)

/** 手機自己的金鑰（Android 上放在 Keystore，拿不出來）；spki＝公鑰的標準格式 */
interface PcKey {
    val spki: ByteArray
    fun sign(data: ByteArray): ByteArray
}

/** 配對好的電腦。host 會變（路由器重新發位址），pin 不會 */
data class PcInfo(val pin: String, val host: String, val port: Int, val name: String)

/** 一次連線一個請求；電腦的指紋在握手時就核對，不對的話一個字都不會送出去 */
class PcHttp(private val connectMs: Int = 4000, private val readMs: Int = 10_000, private val allowed: (String) -> Boolean = PcProto::isLan) {
    companion object { const val MAX_REPLY = 256 * 1024 }

    /** pin＝null 只用在配對的第一步：記下看到的指紋，之後都要一樣 */
    internal class Pin(val want: String?) : X509TrustManager {
        var seen = ""
        override fun checkServerTrusted(chain: Array<X509Certificate>, type: String) {
            seen = PcProto.sha(chain[0].publicKey.encoded)
            if (want != null && want != seen) throw CertificateException("PIN")
        }
        override fun checkClientTrusted(chain: Array<X509Certificate>, type: String) = throw CertificateException("unused")
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    data class Reply(val status: Int, val body: JSONObject, val pin: String)

    fun send(host: String, port: Int, pin: String?, method: String, path: String, headers: Map<String, String>, body: ByteArray): Reply {
        if (!allowed(host)) throw PcError("BAD_ADDRESS")
        val tm = Pin(pin)
        val until = System.nanoTime() + (connectMs + readMs * 2L) * 1_000_000
        try {
            Socket().use { raw ->
                raw.connect(InetSocketAddress(InetAddress.getByAddress(UrlGuard.parseIp(host)), port), connectMs)
                raw.soTimeout = readMs
                val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), SecureRandom()) }
                (ctx.socketFactory.createSocket(raw, host, port, true) as SSLSocket).use { s ->
                    s.enabledProtocols = s.supportedProtocols.filter { it == "TLSv1.3" || it == "TLSv1.2" }.toTypedArray()
                    s.startHandshake()
                    val head = StringBuilder("$method $path HTTP/1.1\r\nHost: pc\r\nConnection: close\r\n")
                    if (body.isNotEmpty()) head.append("Content-Type: application/json\r\nContent-Length: ${body.size}\r\n")
                    headers.forEach { (k, v) -> head.append("$k: $v\r\n") }
                    s.outputStream.apply { write(head.append("\r\n").toString().toByteArray(Charsets.US_ASCII) + body); flush() }
                    return read(BufferedInputStream(s.inputStream), until, tm.seen)
                }
            }
        } catch (e: PcError) { throw e } catch (e: Exception) {
            var c: Throwable? = e
            repeat(8) { if (c is CertificateException) throw PcError("PIN"); c = c?.cause }
            throw PcError("CONNECT")
        }
    }

    private fun read(i: InputStream, until: Long, pin: String): Reply {
        fun bad(): Nothing = throw PcError("BAD_REPLY")
        fun line(): String {
            val b = StringBuilder()
            while (true) {
                val c = i.read()
                if (c < 0) throw PcError("CONNECT")
                if (c == '\n'.code) return b.toString().trimEnd('\r')
                if (b.length > 4096 || System.nanoTime() > until) bad()
                b.append(c.toChar())
            }
        }
        val status = Regex("HTTP/1\\.1 (\\d{3})( .*)?").matchEntire(line())?.groupValues?.get(1)?.toInt() ?: bad()
        var len = -1
        for (n in 0..50) {
            val l = line()
            if (l.isEmpty()) break
            if (n == 50) bad()
            if (l.startsWith("Content-Length:", true)) len = l.substringAfter(':').trim().toIntOrNull() ?: bad()
        }
        if (len !in 0..MAX_REPLY) bad()
        val out = ByteArrayOutputStream()
        val buf = ByteArray(8192)
        while (out.size() < len) {
            val n = i.read(buf, 0, minOf(buf.size, len - out.size()))
            if (n < 0) throw PcError("CONNECT")
            if (System.nanoTime() > until) bad()
            out.write(buf, 0, n)
        }
        return Reply(status, runCatching { JSONObject(out.toString("UTF-8")) }.getOrElse { bad() }, pin)
    }
}

/** 找電腦：在家裡網路上廣播，配對過的電腦（或正在配對的）才會回答。回答不可信也沒關係，真的連上時還要核對指紋 */
class PcFinder(private val allowed: (String) -> Boolean = PcProto::isLan) {
    data class Found(val host: String, val port: Int, val name: String)

    fun find(pin: String?, targets: List<InetAddress>, udpPort: Int = PcProto.PORT, waitMs: Long = 2500): List<Found> {
        val n = PcProto.nonce()
        val q = JSONObject().put("q", "vhlink1").put("n", n).apply { pin?.let { put("t", PcProto.findTag(it, n)) } }.toString().toByteArray()
        val out = LinkedHashMap<String, Found>()
        runCatching {
            DatagramSocket().use { s ->
                s.broadcast = true
                val t0 = System.nanoTime()
                var sent = 0
                while (true) {
                    val ms = (System.nanoTime() - t0) / 1_000_000
                    if (ms >= waitMs || (pin != null && out.isNotEmpty())) break
                    if (sent < 4 && ms >= sent * 400L) { sent++; targets.forEach { a -> runCatching { s.send(DatagramPacket(q, q.size, a, udpPort)) } } }
                    s.soTimeout = minOf(200L, waitMs - ms).toInt().coerceAtLeast(1)
                    val p = DatagramPacket(ByteArray(1024), 1024)
                    try { s.receive(p) } catch (e: java.net.SocketTimeoutException) { continue }
                    val host = p.address.hostAddress ?: continue
                    val r = runCatching { JSONObject(String(p.data, 0, p.length)) }.getOrNull() ?: continue
                    if (!allowed(host) || r.optString("r") != "vhlink1" || r.optString("n") != n) continue
                    val port = r.optInt("p", 0)
                    if (port !in 1024..65535) continue
                    out[host] = Found(host, port, cleanName(r.optString("name")))
                }
            }
        }
        return out.values.toList()
    }

    companion object {
        /** 電腦的名稱會顯示在畫面上：去掉控制字元和會反轉文字方向的字元 */
        /** 拿掉換行、控制字元、會讓字倒過來的字 */
        fun clean(s: String, max: Int): String = s.filter { it.code >= 0x20 && it.code !in 0x7f..0x9f && it !in '\u202A'..'\u202E' && it !in '\u2066'..'\u2069' && it != '\u200E' && it != '\u200F' && it != '\u061C' }
            .trim().take(max)
        fun cleanName(s: String): String = clean(s, 40).ifEmpty { "電腦" }
    }
}

/** 配對：start() → 手機上顯示的 6 位數；state() 每秒問一次；使用者確認電腦也顯示「配對完成」才算 */
class PcPairing(private val http: PcHttp, private val key: PcKey, private val host: String, private val port: Int) {
    private var pin = ""
    private var sid = ""
    var pcName = ""
        private set

    private fun post(path: String, d: JSONObject, first: Boolean = false): JSONObject {
        val r = http.send(host, port, if (first) null else pin, "POST", path, emptyMap(), d.toString().toByteArray())
        if (first) pin = r.pin                              // 從這裡開始，這次配對都只跟同一台講
        if (r.status != 200) throw PcError(r.body.optString("error", "BAD_REPLY"))
        return r.body
    }

    fun start(phoneName: String): String {
        val fp = PcProto.sha(key.spki)
        val np = PcProto.randomHex()
        val a = post("/v1/pair/start", JSONObject().put("name", phoneName).put("pub", Base64.getEncoder().encodeToString(key.spki)).put("commit", PcProto.commit(fp, np)), true)
        sid = a.optString("sid"); pcName = PcFinder.cleanName(a.optString("name"))
        val nc = a.optString("nonce")
        if (!Regex("[0-9a-f]{32}").matches(nc)) throw PcError("BAD_REPLY")
        post("/v1/pair/reveal", JSONObject().put("sid", sid).put("nonce", np))
        return PcProto.code(pin, fp, np, nc)
    }

    /** waiting／approved／denied */
    fun state(): String = post("/v1/pair/wait", JSONObject().put("sid", sid)).optString("state", "denied")

    fun info() = PcInfo(pin, host, port, pcName)
}

/** 配對好之後的請求：每個都由手機的私鑰簽章。時鐘不準會照電腦的時間再送一次；電腦換了位址會自己找回來 */
class PcClient(private val http: PcHttp, private val key: PcKey, info: PcInfo, private val find: (String) -> PcFinder.Found? = { null },
               private val moved: (PcInfo) -> Unit = {}, private val clock: () -> Long = System::currentTimeMillis) {
    @Volatile var info = info
        private set
    @Volatile private var offset = 0L

    private fun once(method: String, path: String, body: ByteArray): JSONObject {
        val i = info
        val t = clock() + offset
        val n = PcProto.nonce()
        val sig = key.sign(PcProto.signedText(i.pin, method, path, t, n, body))
        val r = http.send(i.host, i.port, i.pin, method, path, mapOf("X-VH-Phone" to PcProto.sha(key.spki).take(16), "X-VH-Time" to t.toString(),
            "X-VH-Nonce" to n, "X-VH-Sign" to Base64.getEncoder().encodeToString(sig)), body)
        if (r.status == 200) return r.body
        val code = r.body.optString("error", "BAD_REPLY")
        throw PcError(code, if (code == "CLOCK") r.body.optLong("now") else r.body.optLong("wait"))
    }

    fun call(method: String, path: String, data: JSONObject? = null): JSONObject {
        val body = data?.toString()?.toByteArray() ?: ByteArray(0)
        return try { once(method, path, body) } catch (e: PcError) {
            when (e.code) {
                "CLOCK" -> { offset = e.extra - clock(); once(method, path, body) }
                // 連不到，或那個位址現在是別台 → 電腦可能換了位址，找一次
                "CONNECT", "PIN" -> {
                    val f = find(info.pin) ?: throw e
                    if (f.host == info.host && f.port == info.port && e.code == "PIN") throw e
                    val next = info.copy(host = f.host, port = f.port)
                    info = next
                    once(method, path, body).also { moved(next) }
                }
                else -> throw e
            }
        }
    }

    /** id 由呼叫端先決定：Wi-Fi 斷一下重送，電腦不會加兩次 */
    fun send(id: String, pageUrl: String, media: String?, height: Int?, title: String?): JSONObject = call("POST", "/v1/jobs",
        JSONObject().put("id", id).put("url", pageUrl).apply { media?.let { put("media", it) }; height?.let { put("height", it) }; title?.let { put("title", it.take(300)) } })
}

/** 畫面上的字（純文字規則，JUnit 直接測） */
object PcText {
    fun error(e: Throwable): String = when (val c = (e as? PcError)?.code ?: e.javaClass.simpleName) {
        "CONNECT" -> "連不到電腦。請確認：電腦版開著、「手機連動」有打開、手機和電腦連同一個 Wi-Fi。第一次用時，電腦要在 Windows 的詢問按「允許」"
        "PIN" -> "這台不是原本配對的電腦，沒有送出任何東西。電腦重灌或換過的話，請取消配對再重新配對"
        "NOT_PAIRED" -> "電腦那邊已經取消這支手機的配對，請重新配對"
        "NOT_ALLOWED" -> "電腦還沒有允許這支手機看影片。請到電腦版的設定 →「手機連動」，在這支手機下面勾「可以看這台電腦下載好的影片」"
        "GONE" -> "電腦上找不到這部影片了（可能刪掉、移走，或不是影片檔）"
        "CHANGED" -> "電腦上的這個檔案換過了，已經重新讀清單，請再點一次"
        "BUSY" -> "已經有兩支手機在看，請等其中一支看完"
        "NOT_PAIRING" -> "電腦現在沒有在等配對。請先在電腦版的設定按「手機連動」→「配對手機」"
        "RATE_LIMITED" -> "太頻繁了，等${(e as PcError).extra.let { if (it > 0) " $it 秒" else "一下" }}再試"
        "BAD_ADDRESS" -> "只能連家裡網路的位址（192.168、10、172.16～31 開頭）"
        "CLOCK" -> "手機和電腦的時間差太多，請把兩邊都設成自動校正時間"
        "NET_HOST", "NET_BAD_URL", "NET_SCHEME", "NET_IP_LITERAL", "NET_PORT", "NET_USERINFO" -> "電腦只收支援下載的 9 個網站的影片頁"
        "NET_OTHER_SITE" -> "影片位址跟網頁不是同一個網站，電腦沒有收"
        "DISK_ERROR" -> "電腦存不進硬碟（可能滿了），這部沒有加入。請先清出空間再送一次"
        else -> "電腦的回覆有問題（$c），請確認電腦版是最新版"
    }

    /** 電腦還沒讀到片名時，給的是網址 */
    fun title(t: String): String = PcFinder.cleanName(t).let { if (it.startsWith("https://")) "（讀取中的影片）" else it }

    /** 電腦回的一列 → (狀態文字, 進度條 0～1000，沒有就 null) */
    fun row(status: String, progress: Double, error: String): Pair<String, Int?> {
        val bar = (progress.coerceIn(0.0, 100.0) * 10).toInt()
        val why = error.trim().let { if (it.isEmpty()) "" else "：$it" }
        return when (status) {
            "reading" -> "電腦正在讀取影片" to null
            "waiting" -> "排隊中" to null
            "running" -> "下載中 ${progress.toInt()}%" to bar
            "paused" -> "已暫停 ${progress.toInt()}%" to bar
            "retry" -> "等一下會自動重試$why" to bar
            "action" -> "需要處理$why" to null
            "failed" -> "沒有下載$why" to null
            "done" -> (if (error.isBlank()) "✅ 完成，存在電腦裡" else "⚠ ${error.trim()}") to null      // 可能缺一段：電腦會說原因
            "cancelled" -> "已在電腦取消" to null
            else -> "電腦重開過，沒有這一筆的紀錄了" to null
        }
    }
}
