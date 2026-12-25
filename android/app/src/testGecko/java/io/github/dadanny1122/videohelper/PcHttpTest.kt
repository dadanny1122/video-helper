package io.github.dadanny1122.videohelper

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64

/** P7-1b：連電腦的那一層。假電腦在本機；真的電腦服務（vh_link.py）由模擬器測試走一遍 */
class PcHttpTest {
    private val server = MockWebServer()
    private val cert = HeldCertificate.Builder().commonName("local").build()
    private val pin = PcProto.sha(cert.certificate.publicKey.encoded)
    private val http = PcHttp(2000, 1500) { it == "127.0.0.1" }
    private val key = object : PcKey {
        val kp = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
        override val spki: ByteArray get() = kp.public.encoded
        override fun sign(data: ByteArray): ByteArray = Signature.getInstance("SHA256withECDSA").run { initSign(kp.private); update(data); sign() }
    }

    @Before fun up() { server.useHttps(HandshakeCertificates.Builder().heldCertificate(cert).build().sslSocketFactory(), false); server.start() }
    @After fun down() { server.shutdown() }
    private fun info(port: Int = server.port) = PcInfo(pin, "127.0.0.1", port, "PC")
    private fun json(s: String, code: Int = 200) = MockResponse().setResponseCode(code).setBody(s)
    private fun stops(code: String, f: () -> Unit) {
        try { f() } catch (e: PcError) { assertEquals(code, e.code); return }
        fail("應該要停：$code")
    }

    @Test fun wrongPcGetsNothing() {
        stops("PIN") { http.send("127.0.0.1", server.port, "0".repeat(64), "GET", "/v1/info", emptyMap(), ByteArray(0)) }
        assertEquals(0, server.requestCount)
    }

    @Test fun onlyHomeNetwork() {
        for (h in listOf("8.8.8.8", "example.com", "127.0.0.1")) stops("BAD_ADDRESS") { PcHttp().send(h, server.port, pin, "GET", "/", emptyMap(), ByteArray(0)) }
        assertEquals(0, server.requestCount)
    }

    @Test fun requestIsSignedAndSaysNothingExtra() {
        server.enqueue(json("{\"ok\":true,\"ticket\":\"t\"}"))
        PcClient(http, key, info(), clock = { 1000L }).send("a".repeat(32), "https://www.xvideos.com/v", null, 720, "片名")
        val r = server.takeRequest()
        val body = r.body.readByteArray()
        assertEquals("片名", JSONObject(String(body)).getString("title"))
        assertEquals(PcProto.sha(key.spki).take(16), r.getHeader("X-VH-Phone")); assertEquals("1000", r.getHeader("X-VH-Time"))
        val text = PcProto.signedText(pin, "POST", "/v1/jobs", 1000L, r.getHeader("X-VH-Nonce")!!, body)
        assertTrue(Signature.getInstance("SHA256withECDSA").run { initVerify(key.kp.public); update(text); verify(Base64.getDecoder().decode(r.getHeader("X-VH-Sign"))) })
        for (h in listOf("User-Agent", "Cookie", "Referer", "Accept-Language")) assertNull(h, r.getHeader(h))
    }

    @Test fun clockIsCorrectedOnce() {
        server.enqueue(json("{\"error\":\"CLOCK\",\"now\":9000000}", 401)); server.enqueue(json("{\"name\":\"PC\"}")); server.enqueue(json("{}"))
        val c = PcClient(http, key, info(), clock = { 1000L })
        assertEquals("PC", c.call("GET", "/v1/info").getString("name"))
        c.call("GET", "/v1/info")                                                      // 之後直接用校正過的時間
        assertEquals(listOf("1000", "9000000", "9000000"), List(3) { server.takeRequest().getHeader("X-VH-Time") })
        repeat(2) { server.enqueue(json("{\"error\":\"CLOCK\",\"now\":5}", 401)) }
        stops("CLOCK") { c.call("GET", "/v1/info") }                                    // 一直說不準：不會沒完沒了
    }

    @Test fun findsThePcAgainWhenItsAddressChanges() {
        server.enqueue(json("{\"name\":\"PC\"}"))
        var saved: PcInfo? = null
        val c = PcClient(http, key, info(1), { p -> assertEquals(pin, p); PcFinder.Found("127.0.0.1", server.port, "") }, { saved = it })
        assertEquals("PC", c.call("GET", "/v1/info").getString("name"))
        assertEquals(info(), saved)
        stops("CONNECT") { PcClient(http, key, info(1)).call("GET", "/v1/info") }
    }

    @Test fun strangeRepliesStop() {
        val send = { http.send("127.0.0.1", server.port, pin, "GET", "/v1/info", emptyMap(), ByteArray(0)); Unit }
        server.enqueue(json("<html>")); stops("BAD_REPLY", send)
        server.enqueue(json("x".repeat(PcHttp.MAX_REPLY + 1))); stops("BAD_REPLY", send)
        server.enqueue(json("{}").setChunkedBody("{}", 1)); stops("BAD_REPLY", send)
        server.enqueue(json("{}", 302).setHeader("Location", "https://example.com/")); assertEquals(302, http.send("127.0.0.1", server.port, pin, "GET", "/", emptyMap(), ByteArray(0)).status)
        server.takeRequest()
        assertEquals(4, server.requestCount)                                            // 不跟轉址
    }

    /** P7-2c 看影片用的連線：開著重複用，但每個請求都簽章；電腦掛斷了會自己重連一次 */
    @Test fun streamKeepsOneConnectionAndSignsEveryRequest() {
        fun open(p: String = pin, t: Long = 1000L) = PcStream(info().copy(pin = p), key, 2000, 1500, { t }) { it == "127.0.0.1" }
        repeat(2) { server.enqueue(json("abc")) }
        server.enqueue(json("bye").setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_AT_END)); server.enqueue(json("again"))
        open().use { s ->
            assertEquals(listOf("abc", "abc", "bye"), List(3) { String(s.get("/v1/media/$it", 10)) })
            assertEquals("again", String(s.get("/v1/media/3", 10)))
        }
        val r = List(4) { server.takeRequest() }
        assertEquals(listOf(0, 1, 2, 0), r.map { it.sequenceNumber })
        assertEquals(4, r.map { it.getHeader("X-VH-Nonce") }.toSet().size)
        for (q in r) assertTrue(Signature.getInstance("SHA256withECDSA").run {
            initVerify(key.kp.public); update(PcProto.signedText(pin, "GET", q.path!!, 1000L, q.getHeader("X-VH-Nonce")!!, ByteArray(0))); verify(Base64.getDecoder().decode(q.getHeader("X-VH-Sign"))) })

        server.enqueue(json("{}")); server.enqueue(json("abc"))                              // P7-3：同一條連線也能送東西，內容有簽章
        val body = "{\"at\":5}".toByteArray()
        open().use { s -> assertEquals("{}", String(s.post("/v1/seen", body))); assertEquals("abc", String(s.get("/v1/x", 10))) }
        val sent = server.takeRequest(); val got = sent.body.readByteArray()
        assertArrayEquals(body, got); assertEquals("application/json", sent.getHeader("Content-Type")); assertEquals(1, server.takeRequest().sequenceNumber)
        assertTrue(Signature.getInstance("SHA256withECDSA").run {
            initVerify(key.kp.public); update(PcProto.signedText(pin, "POST", "/v1/seen", 1000L, sent.getHeader("X-VH-Nonce")!!, got)); verify(Base64.getDecoder().decode(sent.getHeader("X-VH-Sign"))) })

        server.enqueue(json("{\"error\":\"CLOCK\",\"now\":9000000}", 401)); server.enqueue(json("ok"))
        open().use { assertEquals("ok", String(it.get("/v1/x", 10))) }
        server.takeRequest(); assertEquals("9000000", server.takeRequest().getHeader("X-VH-Time"))
        server.enqueue(json("{\"error\":\"NOT_ALLOWED\"}", 403)); open().use { s -> stops("NOT_ALLOWED") { s.get("/v1/x", 10) } }
        server.enqueue(json("x".repeat(11))); open().use { s -> stops("BAD_REPLY") { s.get("/v1/x", 10) } }
        val n = server.requestCount
        open("0".repeat(64)).use { s -> stops("PIN") { s.get("/v1/x", 10) } }                // 不是原本那台：一個字都不送
        PcStream(info(), key).use { s -> stops("BAD_ADDRESS") { s.get("/v1/x", 10) } }        // 只准家裡網路的位址
        assertEquals(n, server.requestCount)
    }

    @Test fun pairingRemembersTheFirstPc() {
        val nc = "0123456789abcdef".repeat(2)
        server.enqueue(json("{\"sid\":\"s\",\"nonce\":\"$nc\",\"name\":\"我的電腦\"}")); server.enqueue(json("{\"ok\":true}")); server.enqueue(json("{\"state\":\"approved\"}"))
        val p = PcPairing(http, key, "127.0.0.1", server.port)
        val code = p.start("Pixel")
        assertEquals("approved", p.state()); assertEquals(PcInfo(pin, "127.0.0.1", server.port, "我的電腦"), p.info())
        val a = JSONObject(server.takeRequest().body.readUtf8()); val np = JSONObject(server.takeRequest().body.readUtf8()).getString("nonce")
        val fp = PcProto.sha(key.spki)
        assertArrayEquals(key.spki, Base64.getDecoder().decode(a.getString("pub")))
        assertEquals(PcProto.commit(fp, np), a.getString("commit"))                     // 先交承諾值，之後才公開
        assertEquals(PcProto.code(pin, fp, np, nc), code)
    }
}
