package io.github.dadanny1122.videohelper

import okhttp3.Dns
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketAddress
import javax.net.SocketFactory

/** P5-3：檢查新版只准連 api.github.com。假伺服器在本機，只換最底層的 socket、DNS 結果和測試憑證 */
class GithubApiTest {
    private val server = MockWebServer()
    private val cert = HeldCertificate.Builder().addSubjectAlternativeName("api.github.com").build()
    private val asked = ArrayList<String>()
    private val api = GithubApi {
        val tls = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()
        sslSocketFactory(tls.sslSocketFactory(), tls.trustManager)
        dns(object : Dns { override fun lookup(hostname: String): List<InetAddress> { asked += hostname; return listOf(InetAddress.getByName("93.184.216.34")) } })
        socketFactory(object : SocketFactory() {
            override fun createSocket(): Socket = object : Socket() {
                override fun connect(endpoint: SocketAddress, timeout: Int) = super.connect(InetSocketAddress("127.0.0.1", server.port), timeout)
            }
            override fun createSocket(h: String, p: Int) = error("unused")
            override fun createSocket(h: String, p: Int, l: InetAddress, lp: Int) = error("unused")
            override fun createSocket(h: InetAddress, p: Int) = error("unused")
            override fun createSocket(h: InetAddress, p: Int, l: InetAddress, lp: Int) = error("unused")
        })
        followRedirects(true); followSslRedirects(true)            // 故意打開：應該要被正式設定蓋掉
    }

    @Before fun up() { server.useHttps(HandshakeCertificates.Builder().heldCertificate(cert).build().sslSocketFactory(), false); server.start() }
    @After fun down() { server.shutdown() }
    private fun stops(code: String, url: String = UpdateRules.TAGS) {
        try { api.get(url) } catch (e: IOException) { assertEquals(code, e.message); return }
        fail("應該要停：$code")
    }

    @Test fun sendsNothingPersonal() {
        server.enqueue(MockResponse().setBody("[]").addHeader("Set-Cookie", "a=b")); server.enqueue(MockResponse().setBody("[]"))
        assertEquals("[]", api.get(UpdateRules.TAGS)); api.get(UpdateRules.TAGS)
        repeat(2) {
            val r = server.takeRequest()
            assertEquals("GET", r.method); assertEquals("/repos/dadanny1122/video-helper/git/matching-refs/tags/android-v", r.path)
            assertEquals("VideoHelper-Android", r.getHeader("User-Agent"))
            assertNull(r.getHeader("Cookie")); assertNull(r.getHeader("Referer")); assertNull(r.getHeader("Accept-Language"))
        }
        assertEquals(setOf("api.github.com"), asked.toSet())
    }

    @Test fun onlyGithubApi() {
        for (u in listOf("https://github.com/x", "http://api.github.com/x", "https://api.github.com:8443/x", "https://api.github.com.evil.example/x")) stops("BAD_HOST", u)
        assertEquals(0, server.requestCount); assertEquals(0, asked.size)
    }

    @Test fun redirectAndErrorsStop() {
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", "https://api.github.com/other")); stops("HTTP_302")
        server.enqueue(MockResponse().setResponseCode(403)); stops("HTTP_403")
        server.enqueue(MockResponse().setBody("x".repeat(GithubApi.MAX.toInt() + 1))); stops("TOO_BIG")
        assertEquals(3, server.requestCount)
    }
}
