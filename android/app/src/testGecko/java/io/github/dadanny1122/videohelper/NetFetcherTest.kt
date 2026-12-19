package io.github.dadanny1122.videohelper

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import okio.Buffer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import java.net.SocketAddress
import java.util.concurrent.TimeUnit
import javax.net.SocketFactory

/**
 * P3-2a：安全連線和下載前探測。假伺服器在本機，但網址、DNS 結果、憑證都照正式的樣子走完檢查：
 * DNS 回「公開 IP」，只有最底層的 socket 偷偷改接到本機的假伺服器，所以正式版的檢查一個都沒關。
 */
class NetFetcherTest {
    private val sites = UrlGuard.Sites.fromJson(JSONObject(File(System.getProperty("user.dir"), "../../nexus/net/sites.json").readText()).getJSONArray("sites"))
    private val page = "https://cn.pornhub.com/view_video.php?viewkey=PAGEKEY"
    private val media = "https://ev.phncdn.com/v.mp4?token=SECRET"
    private val pub = "93.184.216.34"
    private val server = MockWebServer()
    private val dns = HashMap<String, List<String>>()
    private val asked = ArrayList<String>()
    private var dialed = 0

    private val cert = HeldCertificate.Builder().addSubjectAlternativeName("*.phncdn.com").addSubjectAlternativeName("*.pornhub.com").build()
    private val serverTls = HandshakeCertificates.Builder().heldCertificate(cert).build()
    private val clientTls = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()

    private inner class ToMock : SocketFactory() {
        override fun createSocket(): Socket = object : Socket() {
            override fun connect(endpoint: SocketAddress, timeout: Int) { dialed++; super.connect(InetSocketAddress("127.0.0.1", server.port), timeout) }
        }
        override fun createSocket(h: String, p: Int) = error("unused")
        override fun createSocket(h: String, p: Int, l: InetAddress, lp: Int) = error("unused")
        override fun createSocket(h: InetAddress, p: Int) = error("unused")
        override fun createSocket(h: InetAddress, p: Int, l: InetAddress, lp: Int) = error("unused")
    }

    private fun net(proxy: Proxy? = null, trust: Boolean = true) = NetFetcher(sites, "UA-test",
        resolve = { h -> asked += h; (dns[h] ?: listOf(pub)).map { InetAddress.getByName(it) } },
        tune = {
            socketFactory(ToMock())
            if (trust) sslSocketFactory(clientTls.sslSocketFactory(), clientTls.trustManager)
            proxy?.let { proxy(it) }
            followRedirects(true); followSslRedirects(true)       // 故意打開：應該要被正式設定蓋掉
            readTimeout(2, TimeUnit.SECONDS)
        })

    @Before fun up() { server.useHttps(serverTls.sslSocketFactory(), false); server.start() }
    @After fun down() { server.shutdown() }

    private fun mp4(n: Int = 1024) = ByteArray(n).also { "ftypisom".toByteArray().copyInto(it, 4) }
    private fun part(total: String = "20000000", body: ByteArray = mp4()) = MockResponse().setResponseCode(206)
        .setHeader("Content-Range", "bytes 0-${body.size - 1}/$total").setHeader("Content-Type", "video/mp4").setBody(Buffer().write(body))
    private fun to(url: String, code: Int = 302) = MockResponse().setResponseCode(code).setHeader("Location", url)
    private fun probe(n: NetFetcher = net(), url: String = media) = Probe.run(n, page, url)
    private fun stop(reason: StopReason, code: String?, f: () -> Unit): NetStop {
        try { f() } catch (e: NetStop) { assertEquals(e.code, reason, e.reason); code?.let { assertEquals(it, e.code) }; return e }
        fail("應該要停下來：$reason $code"); error("")
    }

    // ---------- 正常 ----------
    @Test fun probeOkAndHeaders() {
        server.enqueue(part().setHeader("ETag", "\"e1\""))
        assertEquals(Probe.Info(20_000_000, true, "\"e1\"", null), probe())
        val r = server.takeRequest()
        assertEquals("https://cn.pornhub.com/", r.getHeader("Referer"))        // 只送網站開頭
        assertEquals("bytes=0-1023", r.getHeader("Range"))
        assertEquals("identity", r.getHeader("Accept-Encoding"))
        assertEquals("UA-test", r.getHeader("User-Agent"))
        assertNull(r.getHeader("Cookie"))
    }

    @Test fun plain200ReadsOnlyHead() {
        server.enqueue(MockResponse().setBody(Buffer().write(mp4(200_000))))
        val i = probe()
        assertEquals(200_000L, i.total); assertFalse(i.ranged)
    }

    @Test fun cookiesNeverKept() {
        val n = net()
        server.enqueue(part().addHeader("Set-Cookie", "a=b; Domain=phncdn.com")); server.enqueue(part())
        probe(n); probe(n)
        server.takeRequest(); assertNull(server.takeRequest().getHeader("Cookie"))
    }

    // ---------- 轉址 ----------
    @Test fun redirectInsideSiteFollowed() {
        server.enqueue(to("https://cv.phncdn.com/x.mp4?k=1")); server.enqueue(to("/y.mp4", 307)); server.enqueue(part())
        probe()
        assertEquals(listOf("ev.phncdn.com", "cv.phncdn.com"), asked.distinct())
        server.takeRequest(); server.takeRequest()
        val last = server.takeRequest()
        assertEquals("/y.mp4", last.path); assertEquals("https://cn.pornhub.com/", last.getHeader("Referer"))
    }

    @Test fun redirectElsewhereBlocked() {
        val bad = mapOf("https://evil.com/x.mp4" to "NET_HOST", "https://192.168.1.1/x.mp4" to "NET_IP_LITERAL", "https://[::1]/x" to "NET_IP_LITERAL",
            "http://ev.phncdn.com/x.mp4" to "NET_SCHEME", "https://ev.phncdn.com:8443/x" to "NET_PORT", "https://a@ev.phncdn.com/x" to "NET_USERINFO",
            "file:///etc/passwd" to "NET_SCHEME", "https://video.xvideos-cdn.com/x.mp4" to "NET_OTHER_SITE", "https://localhost/x" to "NET_HOST")
        for ((u, code) in bad) {
            server.enqueue(to(u))
            val e = stop(StopReason.BLOCKED, null) { probe() }
            assertEquals(u, code, e.code)
        }
        assertEquals(bad.size, server.requestCount)                // 每次都停在第一跳，沒有連出去
    }

    @Test fun redirectLimit() {
        repeat(NetFetcher.MAX_REDIRECTS) { server.enqueue(to("/$it")) }; server.enqueue(part())
        probe()
        repeat(10) { server.enqueue(to("/$it")) }
        stop(StopReason.SERVER_REFUSED, "TOO_MANY_REDIRECTS") { probe() }
        assertEquals(2 * (NetFetcher.MAX_REDIRECTS + 1), server.requestCount)
    }

    @Test fun redirectToHostWithPrivateIpBlocked() {
        dns["cv.phncdn.com"] = listOf("10.0.0.5")
        server.enqueue(to("https://cv.phncdn.com/x.mp4"))
        stop(StopReason.BLOCKED, "NET_PRIVATE_IP") { probe() }
        assertEquals(1, server.requestCount)
    }

    // ---------- DNS ----------
    @Test fun privateDnsNeverDialed() {
        for (ips in listOf(listOf("127.0.0.1"), listOf("10.0.0.1"), listOf("169.254.169.254"), listOf("::1"), listOf("fd00::1"),
            listOf(pub, "192.168.1.1"), listOf("64:ff9b::a00:1"))) {
            dns["ev.phncdn.com"] = ips
            val e = stop(StopReason.BLOCKED, "NET_PRIVATE_IP") { probe() }
            assertFalse("$ips", e.reason.fallback || e.reason.retry)
        }
        assertEquals(0, dialed)
    }

    @Test fun dnsRebindingOnlyFirstAnswerUsed() {
        // 第一次回公開 IP、之後回內網：一條連線只查一次；新連線再查到內網就停
        var n = 0
        val f = NetFetcher(sites, "UA", resolve = { listOf(InetAddress.getByName(if (n++ == 0) pub else "10.0.0.1")) },
            tune = { socketFactory(ToMock()); sslSocketFactory(clientTls.sslSocketFactory(), clientTls.trustManager) })
        server.enqueue(part().setSocketPolicy(SocketPolicy.DISCONNECT_AT_END)); server.enqueue(part())
        probe(f)
        assertEquals(1, n)
        stop(StopReason.BLOCKED, "NET_PRIVATE_IP") { probe(f, "https://cv.phncdn.com/v.mp4") }
        assertEquals(1, server.requestCount)
    }

    @Test fun systemProxyIgnored() {
        server.enqueue(part())
        probe(net(proxy = Proxy(Proxy.Type.HTTP, InetSocketAddress("127.0.0.1", 9))))
        assertTrue(server.takeRequest().requestLine.startsWith("GET /v.mp4"))     // 不是 CONNECT
    }

    // ---------- 假檔、伺服器拒絕 ----------
    @Test fun fakeFilesBlocked() {
        val html = "<html>error</html>".padEnd(213, ' ').toByteArray()
        server.enqueue(MockResponse().setHeader("Content-Type", "video/mp4").setBody(Buffer().write(html)))       // 自稱影片的錯誤頁
        stop(StopReason.FAKE_FILE, "NOT_MP4") { probe() }
        server.enqueue(MockResponse().setHeader("Content-Type", "video/mp4"))                                    // 空的
        stop(StopReason.FAKE_FILE, "NOT_MP4") { probe() }
        server.enqueue(part(total = "2000"))
        stop(StopReason.FAKE_FILE, "TOO_SMALL") { probe() }
    }

    @Test fun tooBigBlocked() {
        server.enqueue(part(total = "${DownloadPolicy.MAX_SIZE + 1}"))
        stop(StopReason.BLOCKED, "TOO_BIG") { probe() }
        server.enqueue(part(total = "${DownloadPolicy.MAX_SIZE}"))
        assertEquals(DownloadPolicy.MAX_SIZE, probe().total)
    }

    @Test fun statusCodes() {
        for ((c, r) in mapOf(403 to StopReason.SERVER_REFUSED, 404 to StopReason.SERVER_REFUSED, 410 to StopReason.SERVER_REFUSED, 416 to StopReason.SERVER_REFUSED,
            429 to StopReason.NETWORK, 500 to StopReason.NETWORK, 304 to StopReason.SERVER_REFUSED)) {
            server.enqueue(MockResponse().setResponseCode(c))
            assertTrue(stop(r, "HTTP_$c") { probe() }.reason.fallback)
        }
        server.enqueue(MockResponse().setResponseCode(302))
        stop(StopReason.SERVER_REFUSED, "BAD_REDIRECT") { probe() }
    }

    @Test fun badContentRange() {
        for (h in listOf("bytes 100-1123/20000000", "bytes 0-1023/500", "items 0-1023/2000000", "bytes 0-1023")) {
            server.enqueue(part().setHeader("Content-Range", h))
            stop(StopReason.SERVER_REFUSED, "BAD_RANGE") { probe() }
        }
        assertEquals(ContentRange(5, 9, null), ContentRange.parse("bytes 5-9/*"))
        assertNull(ContentRange.parse("bytes 0-1/99999999999999999999"))
    }

    // ---------- 網路問題 ----------
    @Test fun networkProblemsCanRetry() {
        server.enqueue(part().setSocketPolicy(SocketPolicy.NO_RESPONSE))
        assertTrue(stop(StopReason.NETWORK, null) { probe() }.reason.retry)
        stop(StopReason.NETWORK, null) { probe(net(trust = false)) }          // 憑證不被信任：不會連下去
    }

    @Test fun stopCodeHasNoUrl() {
        val e = NetStop.of(java.io.IOException("failed https://ev.phncdn.com/v.mp4?token=SECRET"))
        assertFalse((e.toString() + e.code + e.cause).contains("phncdn"))
        val wrapped = java.io.IOException("x", NetStop(StopReason.BLOCKED, "NET_PRIVATE_IP"))
        assertEquals(StopReason.BLOCKED, NetStop.of(wrapped).reason)
    }

    @Test fun badInputUrlNeverConnects() {
        stop(StopReason.BLOCKED, "NET_OTHER_SITE") { probe(url = "https://video.xvideos-cdn.com/v.mp4") }
        stop(StopReason.BLOCKED, "NET_BAD_URL") { probe(url = "https://ev.phncdn.com\\@evil.com/v.mp4") }
        stop(StopReason.BLOCKED, "NET_PAGE_NOT_SITE") { Probe.run(net(), "https://evil.com/", media) }
        assertTrue(asked.isEmpty()); assertEquals(0, dialed)
    }
}
