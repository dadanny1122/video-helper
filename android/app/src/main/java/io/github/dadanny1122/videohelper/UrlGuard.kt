package io.github.dadanny1122.videohelper

import org.json.JSONArray

/**
 * 原生端的網址／IP 檢查（P2-5a，docs/mobile/03 §4.2-4、§4.4）。
 *
 * 跟 nexus/net/guard.py 同一套規則、同一份測試案例（nexus/net/guard_cases.json）；原生端**只能比 Python 更嚴、不能更鬆**：
 * 看不懂或各家解析器可能解讀不同的網址（空白、反斜線、% 編碼網域、非 ASCII、簡寫／十六進位 IPv4）一律拒絕。
 * 不查 DNS：方案 C 由 GeckoView 自己連線，轉址與實際 IP 由擴充在 webRequest 檢查（§4.2-4），這裡的 [ipIsPublic] 給原生端複查用。
 * 純 Kotlin、不碰 Android API（[Sites.fromJson] 只用 org.json），JUnit 直接跑。
 */
object UrlGuard {
    const val MAX_URL = 2048

    /** 一個網站：page＝影片頁網域，media＝影片伺服器網域（子網域自動算） */
    data class Site(val name: String, val page: List<String>, val media: List<String>)

    class Sites(val list: List<Site>) {
        val pageHosts: List<String> = list.flatMap { it.page }.distinct()
        val anyHosts: List<String> = (pageHosts + list.flatMap { it.media }).distinct()
        fun siteOfPage(host: String): Site? = list.firstOrNull { hostMatches(host, it.page) }

        companion object {
            private val DOMAIN = Regex("[a-z0-9.-]+")

            /** sites.json 的 "sites" 或 APK 內 config.json 的 xhr.sites（同樣格式）；網域格式不對就丟例外（打包時就該擋下） */
            fun fromJson(arr: JSONArray): Sites = Sites((0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                fun doms(k: String) = o.getJSONArray(k).let { a -> (0 until a.length()).map { a.getString(it) } }
                    .onEach { require(DOMAIN.matches(it)) { "網域格式不對：$it" } }
                Site(o.getString("name"), doms("page"), doms("media"))
            })
        }
    }

    /** host 是 domains 裡某個網域本身或子網域（evilpornhub.com 不算 pornhub.com） */
    fun hostMatches(host: String, domains: List<String>): Boolean {
        val h = host.lowercase().trimEnd('.')
        return h.isNotEmpty() && domains.any { h == it || h.endsWith(".$it") }
    }

    private val HOST_CHARS = Regex("[a-z0-9.-]+")
    private val NUMERIC_LABEL = Regex("(0x[0-9a-f]*|[0-9]+)")

    /**
     * 不查 DNS 的網址檢查。kind="page" 只准影片頁網域，"any" 准頁面＋影片伺服器網域。
     * 通過回傳 null；不通過回傳錯誤代碼（NET_SCHEME、NET_USERINFO、NET_PORT、NET_IP_LITERAL、NET_HOST、NET_BAD_URL）。
     */
    fun check(url: String, sites: Sites, kind: String = "page"): String? {
        if (url.length > MAX_URL) return "NET_BAD_URL"
        val colon = url.indexOf(':')
        if (colon <= 0 || !url.substring(0, colon).equals("https", ignoreCase = true)) return "NET_SCHEME"
        if (url.any { it.code <= 0x20 || it.code == 0x7f || it == '\\' }) return "NET_BAD_URL"
        if (url.any { it.code > 0x7e }) return "NET_BAD_URL"
        if (!url.regionMatches(colon, "://", 0, 3)) return "NET_BAD_URL"
        val rest = url.substring(colon + 3)
        val end = rest.indexOfFirst { it == '/' || it == '?' || it == '#' }.let { if (it < 0) rest.length else it }
        val authority = rest.substring(0, end)
        if ('@' in authority) return "NET_USERINFO"
        if (authority.startsWith("[")) return if (authority.indexOf(']') > 0) "NET_IP_LITERAL" else "NET_BAD_URL"
        var host = authority
        val pc = authority.lastIndexOf(':')
        if (pc >= 0) {
            val port = authority.substring(pc + 1)
            host = authority.substring(0, pc)
            if (port.isEmpty()) return "NET_BAD_URL"
            if (!port.all { it in '0'..'9' }) return "NET_BAD_URL"
            if (port != "443") return "NET_PORT"
        }
        host = host.lowercase()
        if (host.endsWith(".")) host = host.dropLast(1)
        if (host.isEmpty()) return "NET_BAD_URL"
        if (!HOST_CHARS.matches(host)) return "NET_BAD_URL"
        val labels = host.split('.')
        if (labels.any { it.isEmpty() } || host.length > 253) return "NET_BAD_URL"
        if (labels.all { NUMERIC_LABEL.matches(it) }) return "NET_IP_LITERAL"
        val allowed = if (kind == "page") sites.pageHosts else sites.anyHosts
        if (!hostMatches(host, allowed)) return "NET_HOST"
        return null
    }

    /** 網址的網域（已通過 [check] 才呼叫）；小寫、去掉結尾的點 */
    fun hostOf(url: String): String {
        val rest = url.substring(url.indexOf("://") + 3)
        val end = rest.indexOfFirst { it == '/' || it == '?' || it == '#' }.let { if (it < 0) rest.length else it }
        return rest.substring(0, end).substringBeforeLast(':').lowercase().trimEnd('.')
    }

    /**
     * 影片網址必須是「發出請求的分頁所在網站」的網域（§4.2-5：Pornhub 分頁不能叫下載 XVideos 的檔）。
     * 通過回傳 null；分頁不是支援的網站 → NET_PAGE_NOT_SITE；影片網址本身不合規 → 對應代碼；別的網站 → NET_OTHER_SITE。
     */
    fun checkMedia(pageUrl: String, mediaUrl: String, sites: Sites): String? {
        if (check(pageUrl, sites, "page") != null) return "NET_PAGE_NOT_SITE"
        val site = sites.siteOfPage(hostOf(pageUrl)) ?: return "NET_PAGE_NOT_SITE"
        check(mediaUrl, sites, "any")?.let { return it }
        return if (hostMatches(hostOf(mediaUrl), site.media + site.page)) null else "NET_OTHER_SITE"
    }

    // ---- IP：只有真正的公開網路位址才算（對應 Python ipaddress 的 is_global＋不是 multicast）----

    private class Net(val addr: ByteArray, val bits: Int) {
        fun contains(a: ByteArray): Boolean {
            if (a.size != addr.size) return false
            var b = bits; var i = 0
            while (b >= 8) { if (a[i] != addr[i]) return false; b -= 8; i++ }
            if (b == 0) return true
            val mask = (0xff shl (8 - b)) and 0xff
            return (a[i].toInt() and mask) == (addr[i].toInt() and mask)
        }
    }

    private fun net(s: String): Net {
        val (a, b) = s.split('/')
        return Net(parseIp(a) ?: error("bad net $s"), b.toInt())
    }

    // 要放在下面的網段清單之前：object 依宣告順序初始化，net() 會用到它
    private val V4 = Regex("(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}")

    // IANA 特殊用途位址（不是公開網路）；寧可多擋
    private val V4_NOT_GLOBAL = listOf(
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
        "192.0.0.0/24", "192.0.2.0/24", "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
        "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    ).map(::net)
    private val V6_NOT_GLOBAL = listOf(
        "::/96", "::ffff:0:0/96", "64:ff9b:1::/48", "100::/64", "2001::/23", "2001:db8::/32",
        "2002::/16", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
    ).map(::net)
    private val V4_MAPPED = net("::ffff:0:0/96")
    private val NAT64 = net("64:ff9b::/96")          // 只有 IPv6 的行動網路：最後 4 個位元組是真正要連的 IPv4（P3-2a）

    /** 只解析「標準寫法」的 IP 字串，不查 DNS；看不懂回 null */
    fun parseIp(s: String): ByteArray? {
        if (V4.matches(s)) return s.split('.').map { it.toInt().toByte() }.toByteArray()
        if (':' !in s || s.length > 45) return null
        var t = s
        var tail = ByteArray(0)
        val lastColon = t.lastIndexOf(':')
        if ('.' in t.substring(lastColon + 1)) {           // ::ffff:1.2.3.4
            tail = parseIp(t.substring(lastColon + 1))?.takeIf { it.size == 4 } ?: return null
            t = t.substring(0, lastColon + 1) + "0:0"
        }
        if (!t.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' || it == ':' }) return null
        val dbl = t.indexOf("::")
        if (dbl >= 0 && t.indexOf("::", dbl + 1) >= 0) return null
        fun groups(p: String) = if (p.isEmpty()) emptyList() else p.split(':')
        val parts: List<String> = if (dbl >= 0) {
            val l = groups(t.substring(0, dbl)); val r = groups(t.substring(dbl + 2))
            if (l.size + r.size > 7) return null
            l + List(8 - l.size - r.size) { "0" } + r
        } else groups(t)
        if (parts.size != 8 || parts.any { it.isEmpty() || it.length > 4 }) return null
        val out = ByteArray(16)
        parts.forEachIndexed { i, g -> val v = g.toInt(16); out[2 * i] = (v shr 8).toByte(); out[2 * i + 1] = v.toByte() }
        if (tail.isNotEmpty()) tail.copyInto(out, 12)
        return out
    }

    fun ipIsPublic(ip: String): Boolean {
        var a = parseIp(ip.substringBefore('%')) ?: return false
        if (a.size == 16 && (V4_MAPPED.contains(a) || NAT64.contains(a))) a = a.copyOfRange(12, 16)
        return if (a.size == 4) V4_NOT_GLOBAL.none { it.contains(a) } else V6_NOT_GLOBAL.none { it.contains(a) }
    }
}
