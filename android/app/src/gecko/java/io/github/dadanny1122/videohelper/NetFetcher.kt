package io.github.dadanny1122.videohelper

import okhttp3.Call
import okhttp3.CookieJar
import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.net.InetAddress
import java.net.Proxy
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit

/**
 * 下載停下來的原因。code 只有代碼（不含網址、網域），可以寫進安全紀錄；
 * 不帶 cause：OkHttp 的錯誤訊息可能有網址。
 */
class NetStop(val reason: StopReason, val code: String) : IOException(code) {
    companion object {
        /** 任何例外 → NetStop；包在裡面的安全檢查結果要找出來，不能變成「網路錯誤」（那樣就能退回方案 C） */
        fun of(e: Throwable): NetStop {
            val seen = HashSet<Throwable>()
            fun find(t: Throwable?): NetStop? = when {
                t == null || !seen.add(t) -> null
                t is NetStop -> t
                else -> find(t.cause) ?: t.suppressed.firstNotNullOfOrNull { find(it) }
            }
            return find(e) ?: NetStop(StopReason.NETWORK, e.javaClass.simpleName.take(40))
        }
    }
}

/**
 * App 自己連影片伺服器（P3-2a，docs/mobile/09 §4、§6.2）。還沒接下載按鈕，⬇ 按鈕照舊走方案 C。
 *
 * - 每一跳（含轉址）都要過 UrlGuard.checkMedia：https、443、這個分頁所在網站的網域；最多轉 5 次
 * - 查到的 IP 只要有一個不是公開位址就停；OkHttp 直接連這次查到、檢查過的 IP，不會再查一次（防 DNS rebinding）
 * - 不走系統代理（走代理就不知道實際連到哪個 IP）
 * - 不帶 Cookie；Referer 只送網站開頭
 *
 * resolve、tune 只給單元測試換 DNS 結果和測試憑證；安全設定在 tune 之後才套用，蓋不掉。
 */
class NetFetcher(
    private val sites: UrlGuard.Sites,
    private val userAgent: String,
    private val resolve: (String) -> List<InetAddress> = Dns.SYSTEM::lookup,
    tune: OkHttpClient.Builder.() -> Unit = {},
) {
    companion object {
        const val MAX_REDIRECTS = 5
        private val REDIRECT = setOf(301, 302, 303, 307, 308)
    }

    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .apply(tune)
        .followRedirects(false).followSslRedirects(false)
        .proxy(Proxy.NO_PROXY)
        .cookieJar(CookieJar.NO_COOKIES)
        .cache(null)
        .dns(object : Dns { override fun lookup(hostname: String) = publicOnly(hostname) })
        .addNetworkInterceptor { chain ->
            // 再確認一次真正連上的 IP（送出請求之前）
            val ip = chain.connection()?.route()?.socketAddress?.address?.hostAddress
            if (ip == null || !UrlGuard.ipIsPublic(ip)) throw NetStop(StopReason.BLOCKED, "NET_PRIVATE_IP")
            chain.proceed(chain.request())
        }
        .build()

    private fun publicOnly(host: String): List<InetAddress> {
        val ips = resolve(host)
        if (ips.isEmpty()) throw UnknownHostException("no address")
        // 一樣在連線前就停。可以重試：換回正常的網路後接著下載，不用重抓（重試時照樣再查一次）
        if (ips.any { !UrlGuard.ipIsPublic(it.hostAddress ?: "") }) throw NetStop(StopReason.PRIVATE_IP, "NET_PRIVATE_IP")
        return ips
    }

    /**
     * 送出 GET、處理轉址，回傳最後的回應（不管狀態碼，由呼叫端判斷；呼叫端要 close）。
     * range 例："bytes=0-1023"。timeoutMs＞0：每一跳從連線到讀完內容的總時間上限。失敗一律丟 [NetStop]。
     * onCall：每一跳開始前交出這次連線，讓別的執行緒可以馬上切斷。
     */
    fun open(pageUrl: String, mediaUrl: String, range: String? = null, ifRange: String? = null, timeoutMs: Long = 0,
             onCall: (Call) -> Unit = {}): Response {
        guard(pageUrl, mediaUrl)
        var url = mediaUrl.toHttpUrlOrNull() ?: throw NetStop(StopReason.BLOCKED, "NET_BAD_URL")
        val referer = "https://${UrlGuard.hostOf(pageUrl)}/"
        try {
            repeat(MAX_REDIRECTS + 1) {
                // 檢查的是 OkHttp 解析後、真的會拿去連的網址（兩邊解析不同也騙不過）
                guard(pageUrl, url.toString())
                val rq = Request.Builder().url(url)
                    .header("User-Agent", userAgent).header("Accept", "*/*")
                    .header("Accept-Encoding", "identity")          // 不要壓縮：位元組數要跟 Content-Range 對得上
                    .header("Referer", referer)
                range?.let { rq.header("Range", it) }
                ifRange?.let { rq.header("If-Range", it) }
                val call = client.newCall(rq.build())
                if (timeoutMs > 0) call.timeout().timeout(timeoutMs, TimeUnit.MILLISECONDS)
                onCall(call)
                val r = call.execute()
                if (r.code !in REDIRECT) return r
                url = r.use { next(it, url) }
            }
        } catch (e: Exception) { throw NetStop.of(e) }
        throw NetStop(StopReason.SERVER_REFUSED, "TOO_MANY_REDIRECTS")
    }

    private fun next(r: Response, from: HttpUrl): HttpUrl {
        val loc = r.header("Location") ?: throw NetStop(StopReason.SERVER_REFUSED, "BAD_REDIRECT")
        return from.resolve(loc) ?: throw NetStop(StopReason.BLOCKED, "NET_SCHEME")       // 不是 http／https
    }

    /** 連線前的網址檢查；[open] 每一跳都會做，切片影片還會在開始前先把整份清單檢查一遍 */
    fun guard(pageUrl: String, url: String) {
        UrlGuard.checkMedia(pageUrl, url, sites)?.let { throw NetStop(StopReason.BLOCKED, it) }
    }
}
