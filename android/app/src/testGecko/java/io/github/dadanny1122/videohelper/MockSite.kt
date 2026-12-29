package io.github.dadanny1122.videohelper

import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONObject
import org.junit.After
import org.junit.Before
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import java.net.SocketAddress
import java.util.concurrent.TimeUnit
import javax.net.SocketFactory

/**
 * P3-2 測試共用的假影片網站。假伺服器在本機，但網址、DNS 結果、憑證都照正式的樣子走完檢查：
 * DNS 回「公開 IP」，只有最底層的 socket 偷偷改接到本機的假伺服器，所以正式版的檢查一個都沒關。
 */
abstract class MockSite {
    protected val sites = UrlGuard.Sites.fromJson(JSONObject(File(System.getProperty("user.dir"), "../../nexus/net/sites.json").readText()).getJSONArray("sites"))
    protected val page = "https://cn.pornhub.com/view_video.php?viewkey=PAGEKEY"
    protected val media = "https://ev.phncdn.com/v.mp4?token=SECRET"
    protected val pub = "93.184.216.34"
    protected val server = MockWebServer()
    protected val dns = HashMap<String, List<String>>()
    protected val asked: MutableList<String> = java.util.Collections.synchronizedList(ArrayList())      // P4-2 會同時連好幾個
    protected var dialed = 0
    /** App 實際要連的位址（改接到假伺服器之前），用來確認某個 IP 一次都沒連 */
    protected val dialedTo: MutableList<String> = java.util.Collections.synchronizedList(ArrayList())

    private val cert = HeldCertificate.Builder().addSubjectAlternativeName("*.phncdn.com").addSubjectAlternativeName("*.pornhub.com").build()
    protected val serverTls = HandshakeCertificates.Builder().heldCertificate(cert).build()
    protected val clientTls = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()

    protected inner class ToMock : SocketFactory() {
        override fun createSocket(): Socket = object : Socket() {
            override fun connect(endpoint: SocketAddress, timeout: Int) { dialed++; (endpoint as InetSocketAddress).address?.hostAddress?.let { dialedTo += it }; super.connect(InetSocketAddress("127.0.0.1", server.port), timeout) }
        }
        override fun createSocket(h: String, p: Int) = error("unused")
        override fun createSocket(h: String, p: Int, l: InetAddress, lp: Int) = error("unused")
        override fun createSocket(h: InetAddress, p: Int) = error("unused")
        override fun createSocket(h: InetAddress, p: Int, l: InetAddress, lp: Int) = error("unused")
    }

    protected fun net(proxy: Proxy? = null, trust: Boolean = true) = NetFetcher(sites, "UA-test",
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
}
